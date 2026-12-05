from __future__ import annotations

import asyncio
import logging
import signal
from typing import Any

from aiohttp import web

from . import __version__
from .config import RadarConfig
from .db import RadarDB
import io
from .channels_tool import ToolkitDB, fetch_public_channel_posts, translate_to_fa
from .domain_tool import inspect_domain
from .exif_tool import inspect_and_strip_exif
from .formatters import HELP_TEXT, fmt_datetime, fmt_duration, format_domain_report, format_exif_report, parse_radar_command, target_label
from .keyboards import back_home_kb, ig_list_kb, main_panel_kb, public_channels_kb, sync_pairs_kb, target_detail_kb, targets_list_kb
from .watcher import RadarWatcher
from .web import build_web_app

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
log = logging.getLogger("radar")


def _home_text(db: RadarDB) -> str:
    targets = db.list_targets()
    online = sum(1 for t in targets if t.get("is_online"))
    igs = db.list_ig_targets()
    return (
        f"◈ **پنل شیشه‌ای رادار شخصی · v{__version__} Pro**\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"┌ **اهداف تلگرام** ▸ **{len(targets)} نفر** (**{online} آنلاین**)\n"
        f"├ **پیج‌های اینستاگرام** ▸ **{len(igs)} پیج**\n"
        f"└ **وضعیت موتور** ▸ **فعال و بی‌صدا**\n\n"
        f"✦ **برای مدیریت هر بخش از دکمه‌های شیشه‌ای زیر استفاده کنید.**"
    )


def _target_report_text(db: RadarDB, cfg: RadarConfig, t: dict[str, Any]) -> str:
    uid = int(t["user_id"])
    today = db.today_summary(uid, cfg.tz_offset_minutes)
    hm = db.hourly_heatmap(uid, tz_offset_minutes=cfg.tz_offset_minutes)
    rec = db.recent_sessions(uid, limit=5)
    peak_txt = f"ساعت {hm['peak_hour']:02d}:00" if hm["peak_hour"] >= 0 else "—"
    sleep_txt = f"{hm['sleep_start']:02d}:00 تا {hm['sleep_end']:02d}:00" if hm["sleep_start"] >= 0 else "—"
    lines = [
        f"◈ **گزارش فعالیت** · **{target_label(t)}**",
        "━━━━━━━━━━━━━━━━━━━━",
        f"┌ **وضعیت فعلی** ▸ **{'آنلاین' if t['is_online'] else 'آفلاین'}**",
        f"├ **دفعات آنلاین امروز** ▸ **{today['sessions']} بار**",
        f"├ **مجموع زمان آنلاین امروز** ▸ **{fmt_duration(today['duration_sec'])}**",
        f"├ **ساعت اوج فعالیت** ▸ **{peak_txt}**",
        f"├ **تخمین بازه خواب** ▸ **{sleep_txt}**",
        f"└ **تغییرات پروفایل امروز** ▸ **{today['changes']} مورد**",
    ]
    if rec:
        lines.append("\n◈ **آخرین حضورها**")
        for s in rec:
            dur = fmt_duration(s["duration_sec"]) if s["ended_at"] else "در حال آنلاین"
            lines.append(f"▸ `{fmt_datetime(s['started_at'], cfg.tz_offset_minutes)}` · **{dur}**")
    return "\n".join(lines)


async def run() -> None:
    from pyrogram import Client, filters

    cfg = RadarConfig.load(require_credentials=True)
    db = RadarDB(cfg.db_path)
    tk_db = ToolkitDB(cfg.db_path)
    watcher = RadarWatcher(cfg, db)

    user_client = Client(
        "radar_watcher",
        api_id=cfg.api_id,
        api_hash=cfg.api_hash,
        session_string=cfg.watcher_session,
        in_memory=True,
    )
    bot_client = Client(
        "radar_bot",
        api_id=cfg.api_id,
        api_hash=cfg.api_hash,
        bot_token=cfg.bot_token,
        workdir="data",
    )

    async def _safe_edit(cb: Any, text: str, markup: Any) -> None:
        try:
            await cb.message.edit_text(text, reply_markup=markup)
        except Exception:
            pass

    @bot_client.on_callback_query()
    async def _on_cb(_client: Any, cb: Any) -> None:
        uid = getattr(getattr(cb, "from_user", None), "id", 0)
        if not cfg.is_owner(uid):
            return
        data = str(cb.data or "")
        parts = data.split(":")
        if not parts or parts[0] != "r":
            return
        act = parts[1] if len(parts) > 1 else "home"

        if act == "close":
            await cb.answer()
            try:
                await cb.message.delete()
            except Exception:
                pass
            return

        if act == "home":
            await cb.answer()
            await _safe_edit(cb, _home_text(db), main_panel_kb(cfg.panel_public_url))
            return

        if act == "help":
            await cb.answer()
            await _safe_edit(cb, HELP_TEXT, back_home_kb())
            return

        if act == "digest":
            await cb.answer()
            await _safe_edit(cb, watcher.build_nightly_digest(), back_home_kb())
            return

        if act == "list":
            await cb.answer()
            items = db.list_targets()
            txt = (
                "◈ **فهرست اهداف زیر نظر**\n━━━━━━━━━━━━━━━━━━━━\n✦ **روی هر نام بزنید تا گزارش و کنترل‌های شیشه‌ای آن باز شود.**"
                if items else
                "◈ **فهرست رصد خالی است**\n└ **برای افزودن بنویسید** ▸ `افزودن @username`"
            )
            await _safe_edit(cb, txt, targets_list_kb(items))
            return

        if act == "view" and len(parts) >= 3:
            t = db.get_target(int(parts[2]))
            if not t:
                await cb.answer("هدف پیدا نشد", show_alert=True)
                return
            await cb.answer()
            await _safe_edit(cb, _target_report_text(db, cfg, t), target_detail_kb(t))
            return

        if act == "tog" and len(parts) >= 3:
            tid = int(parts[2])
            val = db.toggle_notify(tid, "notify_online")
            t = db.get_target(tid)
            await cb.answer("اعلان روشن شد" if val else "اعلان سایلنت شد")
            if t:
                await _safe_edit(cb, _target_report_text(db, cfg, t), target_detail_kb(t))
            return

        if act == "chk" and len(parts) >= 3:
            tid = int(parts[2])
            await cb.answer("در حال بررسی پروفایل و استوری...")
            diffs = await watcher.check_profile_once(tid)
            t = db.get_target(tid)
            if t:
                note = f"\n\n✦ **{len(diffs)} تغییر جدید ثبت شد.**" if diffs else "\n\n✦ **بررسی انجام شد · تغییر جدیدی نبود.**"
                await _safe_edit(cb, _target_report_text(db, cfg, t) + note, target_detail_kb(t))
            return

        if act == "chg" and len(parts) >= 3:
            tid = int(parts[2])
            t = db.get_target(tid)
            if not t:
                await cb.answer("هدف پیدا نشد", show_alert=True)
                return
            await cb.answer()
            chgs = db.recent_changes(tid, limit=12)
            fl = {"username": "یوزرنیم", "name": "نام", "bio": "بیو", "photo": "عکس پروفایل"}
            if not chgs:
                txt = f"◈ **تغییرات پروفایل** · **{target_label(t)}**\n└ **هنوز تغییری ثبت نشده است.**"
            else:
                lines = [f"◈ **تغییرات پروفایل** · **{target_label(t)}**", "━━━━━━━━━━━━━━━━━━━━"]
                for c in chgs:
                    val_str = "تصویر جدید آرشیو شد" if c["field"] == "photo" else f"`{c['old_value'] or '—'}` ← `{c['new_value'] or '—'}`"
                    lines.append(f"▸ **{fl.get(c['field'], c['field'])}** · `{fmt_datetime(c['created_at'], cfg.tz_offset_minutes)}`\n   {val_str}")
                txt = "\n".join(lines)
            await _safe_edit(cb, txt, target_detail_kb(t))
            return

        if act == "del" and len(parts) >= 3:
            db.remove_target(int(parts[2]))
            await cb.answer("هدف حذف شد")
            items = db.list_targets()
            await _safe_edit(cb, "◈ **هدف از فهرست رصد حذف شد.**", targets_list_kb(items))
            return

        if act == "sync":
            await cb.answer()
            items = db.list_targets()
            if len(items) < 2:
                await _safe_edit(cb, "◈ **برای تحلیل هم‌زمانی حداقل ۲ هدف لازم است.**", back_home_kb())
            else:
                await _safe_edit(cb, "◈ **تحلیل هم‌زمانی دو نفر (۴۸ ساعته)**\n└ **جفت موردنظر را انتخاب کنید:**", sync_pairs_kb(items))
            return

        if act == "syn" and len(parts) >= 4:
            ta = db.get_target(int(parts[2]))
            tb = db.get_target(int(parts[3]))
            if not ta or not tb:
                await cb.answer("کاربر پیدا نشد", show_alert=True)
                return
            await cb.answer()
            res = db.sync_analysis(int(ta["user_id"]), int(tb["user_id"]), hours=48)
            txt = (
                f"◈ **نتیجه هم‌زمانی ۴۸ ساعته**\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"┌ **کاربر اول** ▸ **{target_label(ta)}** ({res['sessions_a']} نشست)\n"
                f"├ **کاربر دوم** ▸ **{target_label(tb)}** ({res['sessions_b']} نشست)\n"
                f"├ **برخورد هم‌زمان** ▸ **{res['sync_hits']} بار**\n"
                f"├ **زمان مشترک آنلاین** ▸ **{fmt_duration(res['overlap_sec'])}**\n"
                f"└ **ضریب هم‌زمانی** ▸ **{res['score']}%**"
            )
            await _safe_edit(cb, txt, sync_pairs_kb(db.list_targets()))
            return

        if act == "ig":
            await cb.answer()
            igs = db.list_ig_targets()
            txt = (
                "◈ **پیج‌های اینستاگرام زیر نظر**\n━━━━━━━━━━━━━━━━━━━━\n✦ **روی هر پیج بزنید تا فوری چک شود یا از دستور** `اینستا افزودن username` **استفاده کنید.**"
                if igs else
                "◈ **فهرست اینستاگرام خالی است**\n└ **برای افزودن بنویسید** ▸ `اینستا افزودن username`"
            )
            await _safe_edit(cb, txt, ig_list_kb(igs))
            return

        if act == "igc" and len(parts) >= 3:
            uname = parts[2]
            await cb.answer("در حال بررسی پیج اینستاگرام...")
            try:
                rec, diffs = await watcher.check_instagram_once(uname, notify=False)
                txt = (
                    f"◈ **وضعیت پیج اینستاگرام** · `@{rec['username']}`\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"┌ **فالوور** ▸ **{rec['followers']}** · **فالوینگ** ▸ **{rec['following']}**\n"
                    f"├ **پست‌ها** ▸ **{rec['posts']}** · **وضعیت** ▸ **{'خصوصی' if rec['is_private'] else 'عمومی'}**\n"
                    f"└ **تغییرات جدید** ▸ **{len(diffs)} مورد**"
                )
                await _safe_edit(cb, txt, ig_list_kb(db.list_ig_targets()))
            except Exception as exc:
                await _safe_edit(cb, f"◈ **خطای اینستاگرام** ▸ `{str(exc)[:140]}`", ig_list_kb(db.list_ig_targets()))
            return


        if act == "pubch":
            await cb.answer()
            chs = tk_db.list_channels()
            txt = "◈ **کانال‌های خبری عمومی**\n━━━━━━━━━━━━━━━━━━━━\n✦ **افزودن:** `کانال افزودن @ch` · **با ترجمه:** `کانال ترجمه @ch`" if chs else "◈ **کانال خبری ثبت نشده است**\n└ `کانال افزودن @channel`"
            await _safe_edit(cb, txt, public_channels_kb(chs))
            return

        if act == "pcd" and len(parts) >= 3:
            tk_db.remove_channel(parts[2])
            await cb.answer("کانال حذف شد")
            await _safe_edit(cb, "◈ **کانال خبری حذف شد.**", public_channels_kb(tk_db.list_channels()))
            return

        if act == "igd" and len(parts) >= 3:
            db.remove_ig_target(parts[2])
            await cb.answer("پیج حذف شد")
            await _safe_edit(cb, "◈ **پیج اینستاگرام حذف شد.**", ig_list_kb(db.list_ig_targets()))
            return


    @bot_client.on_message(filters.private & (filters.document | filters.photo))
    async def _on_owner_media(_client: Any, message: Any) -> None:
        uid = getattr(getattr(message, "from_user", None), "id", 0)
        if not cfg.is_owner(uid):
            return
        doc = getattr(message, "document", None)
        if doc and not str(getattr(doc, "mime_type", "")).startswith("image/"):
            return
        try:
            dl = await message.download(in_memory=True)
            raw = dl.getvalue() if hasattr(dl, "getvalue") else bytes(dl)
            info, clean = inspect_and_strip_exif(raw)
            ext = "jpg" if info["format"] == "JPEG" else "png"
            buf = io.BytesIO(clean)
            buf.name = f"clean_no_exif.{ext}"
            await message.reply_document(buf, caption=format_exif_report(info))
        except Exception as exc:
            await message.reply_text(f"◈ **خطا در پردازش EXIF** ▸ `{str(exc)[:140]}`")

    @bot_client.on_message(filters.private & filters.text)
    async def _on_owner_msg(_client: Any, message: Any) -> None:
        uid = getattr(getattr(message, "from_user", None), "id", 0)
        if not cfg.is_owner(uid):
            return
        parsed = parse_radar_command(message.text or "")
        if not parsed:
            return
        action, arg = parsed

        if action in {"help", "panel"}:
            await message.reply_text(_home_text(db), reply_markup=main_panel_kb(cfg.panel_public_url))
            return

        if action == "digest":
            await message.reply_text(watcher.build_nightly_digest(), reply_markup=back_home_kb())
            return

        if action == "add":
            if not arg:
                await message.reply_text("◈ **استفاده** ▸ `افزودن @username`", reply_markup=back_home_kb())
                return
            try:
                t = await watcher.add_target_by_query(arg)
                await message.reply_text(_target_report_text(db, cfg, t), reply_markup=target_detail_kb(t))
            except Exception as exc:
                await message.reply_text(f"◈ **خطا در افزودن کاربر** ▸ `{str(exc)[:140]}`", reply_markup=back_home_kb())
            return

        if action == "del":
            t = db.find_target(arg)
            if not t:
                await message.reply_text("◈ **کاربر در فهرست رصد پیدا نشد.**", reply_markup=targets_list_kb(db.list_targets()))
                return
            db.remove_target(int(t["user_id"]))
            await message.reply_text(f"◈ **از فهرست رصد حذف شد** ▸ **{target_label(t)}**", reply_markup=targets_list_kb(db.list_targets()))
            return

        if action == "list":
            items = db.list_targets()
            txt = "◈ **فهرست افراد زیر نظر** · **روی هر نام لمس کنید:**" if items else "◈ **فهرست رصد خالی است** ▸ `افزودن @username`"
            await message.reply_text(txt, reply_markup=targets_list_kb(items))
            return

        if action == "notify":
            t = db.find_target(arg)
            if not t:
                await message.reply_text("◈ **کاربر در فهرست رصد پیدا نشد.**", reply_markup=targets_list_kb(db.list_targets()))
                return
            db.toggle_notify(int(t["user_id"]), "notify_online")
            t = db.get_target(int(t["user_id"])) or t
            await message.reply_text(_target_report_text(db, cfg, t), reply_markup=target_detail_kb(t))
            return

        if action == "check":
            t = db.find_target(arg)
            if not t:
                await message.reply_text("◈ **کاربر در فهرست رصد پیدا نشد.**", reply_markup=targets_list_kb(db.list_targets()))
                return
            diffs = await watcher.check_profile_once(int(t["user_id"]))
            note = f"\n\n✦ **{len(diffs)} تغییر جدید ثبت شد.**" if diffs else "\n\n✦ **بررسی پروفایل و استوری انجام شد · تغییر جدیدی نبود.**"
            await message.reply_text(_target_report_text(db, cfg, t) + note, reply_markup=target_detail_kb(t))
            return

        if action == "sync":
            toks = arg.split()
            if len(toks) < 2:
                await message.reply_text("◈ **جفت موردنظر را انتخاب کنید یا بنویسید** `مقایسه @u1 @u2`", reply_markup=sync_pairs_kb(db.list_targets()))
                return
            ta = db.find_target(toks[0])
            tb = db.find_target(toks[1])
            if not ta or not tb:
                await message.reply_text("◈ **هر دو کاربر باید ابتدا در فهرست رصد باشند.**", reply_markup=targets_list_kb(db.list_targets()))
                return
            res = db.sync_analysis(int(ta["user_id"]), int(tb["user_id"]), hours=48)
            await message.reply_text(
                f"◈ **تحلیل هم‌زمانی ۴۸ ساعته**\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"┌ **کاربر اول** ▸ **{target_label(ta)}** ({res['sessions_a']} نشست)\n"
                f"├ **کاربر دوم** ▸ **{target_label(tb)}** ({res['sessions_b']} نشست)\n"
                f"├ **برخورد هم‌زمان** ▸ **{res['sync_hits']} بار**\n"
                f"├ **زمان مشترک آنلاین** ▸ **{fmt_duration(res['overlap_sec'])}**\n"
                f"└ **ضریب هم‌زمانی** ▸ **{res['score']}%**",
                reply_markup=sync_pairs_kb(db.list_targets()),
            )
            return

        if action == "ig":
            sub = arg.split(maxsplit=1)
            if not sub:
                await message.reply_text("◈ **مدیریت پیج‌های اینستاگرام**", reply_markup=ig_list_kb(db.list_ig_targets()))
                return
            op = sub[0].lower()
            val = sub[1].strip() if len(sub) > 1 else ""
            if op in {"list", "لیست"}:
                await message.reply_text("◈ **پیج‌های اینستاگرام زیر نظر**", reply_markup=ig_list_kb(db.list_ig_targets()))
                return
            if op in {"del", "remove", "حذف"}:
                ok = db.remove_ig_target(val)
                await message.reply_text("◈ **پیج اینستاگرام حذف شد.**" if ok else "◈ **پیج پیدا نشد.**", reply_markup=ig_list_kb(db.list_ig_targets()))
                return
            uname = val if op in {"add", "افزودن", "check", "چک"} else op
            try:
                rec, diffs = await watcher.check_instagram_once(uname, notify=False)
                await message.reply_text(
                    f"◈ **پیج اینستاگرام ثبت و بررسی شد** · `@{rec['username']}`\n"
                    f"├ **فالوور** ▸ **{rec['followers']}** · **فالوینگ** ▸ **{rec['following']}** · **پست** ▸ **{rec['posts']}**\n"
                    f"└ **وضعیت** ▸ **{'خصوصی' if rec['is_private'] else 'عمومی'}** ({len(diffs)} تغییر جدید)",
                    reply_markup=ig_list_kb(db.list_ig_targets()),
                )
            except Exception as exc:
                await message.reply_text(f"◈ **خطای اینستاگرام** ▸ `{str(exc)[:140]}`", reply_markup=ig_list_kb(db.list_ig_targets()))
            return


        if action == "domain":
            if not arg:
                await message.reply_text("◈ **استفاده** ▸ `دامنه example.com`", reply_markup=back_home_kb())
                return
            try:
                info = await inspect_domain(arg)
                await message.reply_text(format_domain_report(info), reply_markup=back_home_kb())
            except Exception as exc:
                await message.reply_text(f"◈ **خطای دامنه** ▸ `{str(exc)[:140]}`", reply_markup=back_home_kb())
            return

        if action == "channel":
            sub = arg.split(maxsplit=1)
            op = sub[0].lower() if sub else "list"
            val = sub[1].strip() if len(sub) > 1 else ""
            if op in {"list", "لیست"}:
                await message.reply_text("◈ **کانال‌های خبری عمومی**", reply_markup=public_channels_kb(tk_db.list_channels()))
                return
            if op in {"del", "remove", "حذف"}:
                ok = tk_db.remove_channel(val)
                await message.reply_text("◈ **کانال حذف شد.**" if ok else "◈ **کانال پیدا نشد.**", reply_markup=public_channels_kb(tk_db.list_channels()))
                return
            tr_fa = op in {"translate", "ترجمه"}
            uname = val if op in {"add", "افزودن", "translate", "ترجمه"} else op
            try:
                posts = await fetch_public_channel_posts(uname)
                tk_db.add_channel(uname, translate_fa=tr_fa)
                tk_db.record_posts(uname, posts)
                await message.reply_text(f"◈ **کانال عمومی `@{uname.lstrip('@')}` ثبت شد** ({len(posts)} پست اولیه خوانده شد)", reply_markup=public_channels_kb(tk_db.list_channels()))
            except Exception as exc:
                await message.reply_text(f"◈ **خطای کانال** ▸ `{str(exc)[:140]}`", reply_markup=public_channels_kb(tk_db.list_channels()))
            return

        if action == "report":
            t = db.find_target(arg)
            if not t:
                await message.reply_text("◈ **کاربر موردنظر را از لیست شیشه‌ای انتخاب کنید:**", reply_markup=targets_list_kb(db.list_targets()))
                return
            await message.reply_text(_target_report_text(db, cfg, t), reply_markup=target_detail_kb(t))

    await user_client.start()
    await bot_client.start()
    await watcher.start(user_client, bot_client)

    app = build_web_app(cfg, db, watcher)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, cfg.panel_host, cfg.panel_port)
    await site.start()
    log.info("Twilight Radar v%s Pro running on %s:%s", __version__, cfg.panel_host, cfg.panel_port)

    stop_ev = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_ev.set)
        except NotImplementedError:
            pass


    async def _pub_channel_loop() -> None:
        while not stop_ev.is_set():
            await asyncio.sleep(300)
            for ch in tk_db.list_channels():
                try:
                    posts = await fetch_public_channel_posts(ch["username"])
                    fresh = tk_db.record_posts(ch["username"], posts)
                    for p in fresh:
                        body = await translate_to_fa(p["text"]) if ch.get("translate_fa") else p["text"]
                        await watcher.notify_owners(f"◈ **پست جدید کانال** · `@{ch['username']}`\n━━━━━━━━━━━━━━━━━━━━\n{body[:1200]}\n\n└ `{p['url']}`")
                except Exception:
                    pass

    pub_task = asyncio.create_task(_pub_channel_loop(), name='radar-pub-ch')
    await stop_ev.wait()
    pub_task.cancel()
    await watcher.stop()
    await runner.cleanup()
    await bot_client.stop()
    await user_client.stop()
    tk_db.close()
    db.close()


if __name__ == "__main__":
    asyncio.run(run())
