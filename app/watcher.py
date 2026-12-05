from __future__ import annotations

import asyncio
import logging
import random
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .config import RadarConfig
from .db import RadarDB
from .formatters import fmt_duration, fmt_time, target_label
from .instagram import fetch_instagram_profile

log = logging.getLogger("radar.watcher")
PHOTOS_DIR = Path("data/photos")


class RadarWatcher:
    def __init__(self, config: RadarConfig, db: RadarDB) -> None:
        self.config = config
        self.db = db
        self.user_client: Any = None
        self.bot_client: Any = None
        self._tasks: list[asyncio.Task] = []
        self._running = False
        self._last_digest_day: str = ""

    async def notify_owners(self, text: str, *, photo_path: str | None = None, video_path: str | None = None) -> None:
        if not self.bot_client:
            return
        for oid in self.config.owner_ids:
            try:
                if video_path and Path(video_path).exists():
                    await self.bot_client.send_video(oid, video_path, caption=text)
                elif photo_path and Path(photo_path).exists():
                    await self.bot_client.send_photo(oid, photo_path, caption=text)
                else:
                    await self.bot_client.send_message(oid, text)
            except Exception as exc:
                log.warning("Failed notifying owner %s: %s", oid, exc)

    async def _archive_photo(self, user_id: int, photo_id: str) -> str | None:
        if not self.user_client or not photo_id:
            return None
        try:
            PHOTOS_DIR.mkdir(parents=True, exist_ok=True)
            fname = f"{user_id}_{int(time.time())}.jpg"
            dest = PHOTOS_DIR / fname
            saved = await self.user_client.download_media(photo_id, file_name=str(dest))
            if saved:
                actual_name = Path(saved).name
                self.db.add_archived_photo(int(user_id), actual_name, photo_id)
                return str(saved)
        except Exception as exc:
            log.debug("Photo archive failed for %s: %s", user_id, exc)
        return None

    async def add_target_by_query(self, query: str) -> dict[str, Any]:
        if not self.user_client:
            raise RuntimeError("Watcher client is not running")
        q = query.strip().lstrip("@")
        target_ref: int | str = int(q) if q.lstrip("-").isdigit() else q
        chat = await self.user_client.get_chat(target_ref)
        user = await self.user_client.get_users(chat.id)
        status_name = str(getattr(getattr(user, "status", None), "value", getattr(user, "status", ""))).lower()
        is_online = "online" in status_name and "offline" not in status_name
        photo_id = getattr(getattr(chat, "photo", None), "big_file_id", "") or ""
        t = self.db.upsert_target(
            chat.id,
            username=getattr(chat, "username", "") or "",
            first_name=getattr(chat, "first_name", "") or "",
            last_name=getattr(chat, "last_name", "") or "",
            bio=getattr(chat, "bio", "") or "",
            photo_id=photo_id,
            is_online=is_online,
        )
        if photo_id:
            await self._archive_photo(chat.id, photo_id)
        return t

    async def check_stories_once(self, user_id: int) -> int:
        if not self.user_client or not hasattr(self.user_client, "get_chat_stories"):
            return 0
        t = self.db.get_target(user_id)
        if not t:
            return 0
        captured = 0
        try:
            stories_iter = self.user_client.get_chat_stories(int(user_id))
            stories = [s async for s in stories_iter] if hasattr(stories_iter, "__aiter__") else list(await stories_iter)
        except Exception as exc:
            log.debug("Story fetch skipped for %s: %s", user_id, exc)
            return 0
        for st in stories:
            sid = int(getattr(st, "id", 0) or 0)
            if not sid or self.db.has_seen_story(user_id, sid):
                continue
            self.db.mark_story_seen(user_id, sid)
            captured += 1
            caption = (
                f"◈ **استوری جدید شکار شد** · **{target_label(t)}**\n"
                f"└ **شناسه استوری** ▸ `{sid}`"
            )
            dl_path: str | None = None
            try:
                Path("tmp").mkdir(exist_ok=True)
                dl_path = await self.user_client.download_media(st, file_name=f"tmp/st_{user_id}_{sid}")
                is_vid = bool(getattr(st, "video", None)) or (dl_path and dl_path.endswith(".mp4"))
                if is_vid:
                    await self.notify_owners(caption, video_path=dl_path)
                else:
                    await self.notify_owners(caption, photo_path=dl_path)
            except Exception as exc:
                log.debug("Story download failed %s/%s: %s", user_id, sid, exc)
                await self.notify_owners(caption)
            finally:
                if dl_path:
                    try:
                        Path(dl_path).unlink(missing_ok=True)
                    except Exception:
                        pass
        return captured

    async def check_profile_once(self, user_id: int) -> list[dict[str, str]]:
        if not self.user_client:
            return []
        t = self.db.get_target(user_id)
        if not t:
            return []
        try:
            chat = await self.user_client.get_chat(int(user_id))
        except Exception as exc:
            log.debug("Profile poll failed for %s: %s", user_id, exc)
            return []
        photo_id = getattr(getattr(chat, "photo", None), "big_file_id", "") or ""
        diffs = self.db.apply_profile_snapshot(
            int(user_id),
            username=getattr(chat, "username", "") or "",
            first_name=getattr(chat, "first_name", "") or "",
            last_name=getattr(chat, "last_name", "") or "",
            bio=getattr(chat, "bio", "") or "",
            photo_id=photo_id,
        )
        if diffs and t.get("notify_profile", 1):
            updated = self.db.get_target(user_id) or t
            lines = [f"◈ **تغییر پروفایل ثبت شد** · **{target_label(updated)}**", "━━━━━━━━━━━━━━━━━━━━"]
            photo_file: str | None = None
            field_labels = {"username": "یوزرنیم", "name": "نام", "bio": "بیو", "photo": "عکس پروفایل"}
            for d in diffs:
                lbl = field_labels.get(d["field"], d["field"])
                if d["field"] == "photo":
                    lines.append(f"▸ **{lbl}** ▸ **تصویر جدید آرشیو شد**")
                    if photo_id:
                        photo_file = await self._archive_photo(user_id, photo_id)
                else:
                    lines.append(f"▸ **{lbl}** ▸ `{d['old'] or '—'}` ← `{d['new'] or '—'}`")
            await self.notify_owners("\n".join(lines), photo_path=photo_file)
        await self.check_stories_once(user_id)
        return diffs

    async def check_instagram_once(self, username: str, *, notify: bool = True) -> tuple[dict[str, Any], list[dict[str, str]]]:
        snap = await fetch_instagram_profile(username)
        rec, diffs = self.db.upsert_ig_target(snap)
        if diffs and notify:
            fl = {"full_name": "نام", "bio": "بیو", "followers": "فالوور", "following": "فالوینگ", "posts": "تعداد پست", "is_private": "وضعیت پیج"}
            lines = [f"◈ **تغییر پیج اینستاگرام** · `@{rec['username']}`", "━━━━━━━━━━━━━━━━━━━━"]
            for d in diffs:
                lines.append(f"▸ **{fl.get(d['field'], d['field'])}** ▸ `{d['old'] or '—'}` ← `{d['new'] or '—'}`")
            await self.notify_owners("\n".join(lines))
        return rec, diffs

    def build_nightly_digest(self) -> str:
        targets = self.db.list_targets()
        if not targets:
            return "◈ **گزارش شبانه رادار** ▸ **هیچ هدفی ثبت نشده است.**"
        lines = ["◈ **گزارش شبانه فعالیت اهداف**", "━━━━━━━━━━━━━━━━━━━━"]
        for t in targets:
            td = self.db.today_summary(int(t["user_id"]), self.config.tz_offset_minutes)
            lines.append(
                f"▸ **{target_label(t)}** · **{td['sessions']} بار** ({fmt_duration(td['duration_sec'])}) · **{td['changes']} تغییر**"
            )
        return "\n".join(lines)

    async def handle_status_update(self, user_id: int, is_online: bool) -> None:
        t = self.db.get_target(user_id)
        if not t:
            return
        changed, duration = self.db.record_status(user_id, is_online)
        if not changed or not t.get("notify_online", 1):
            return
        updated = self.db.get_target(user_id) or t
        if is_online:
            msg = (
                f"◈ **آنلاین شد** · **{target_label(updated)}**\n"
                f"└ **ساعت** ▸ `{fmt_time(updated['last_online_at'], self.config.tz_offset_minutes)}`"
            )
        else:
            msg = (
                f"◈ **آفلاین شد** · **{target_label(updated)}**\n"
                f"├ **ساعت** ▸ `{fmt_time(updated['last_offline_at'], self.config.tz_offset_minutes)}`\n"
                f"└ **مدت آنلاین** ▸ **{fmt_duration(duration)}**"
            )
        await self.notify_owners(msg)

    async def _poll_loop(self) -> None:
        while self._running:
            base = self.config.profile_poll_seconds
            jitter = random.uniform(-0.15 * base, 0.15 * base)
            await asyncio.sleep(max(30.0, base + jitter))
            for t in self.db.list_targets():
                if not self._running:
                    break
                await self.check_profile_once(int(t["user_id"]))
                await asyncio.sleep(random.uniform(2.5, 5.0))

    async def _ig_poll_loop(self) -> None:
        while self._running:
            base = self.config.ig_poll_seconds
            await asyncio.sleep(max(120.0, base + random.uniform(-0.1 * base, 0.1 * base)))
            for ig in self.db.list_ig_targets():
                if not self._running:
                    break
                try:
                    await self.check_instagram_once(ig["username"], notify=True)
                except Exception as exc:
                    log.debug("IG poll skipped for %s: %s", ig["username"], exc)
                await asyncio.sleep(random.uniform(4.0, 8.0))

    async def _nightly_digest_loop(self) -> None:
        tz = timezone(timedelta(minutes=self.config.tz_offset_minutes))
        while self._running:
            await asyncio.sleep(60.0)
            now_local = datetime.now(tz)
            day_key = now_local.strftime("%Y-%m-%d")
            if now_local.hour == 23 and now_local.minute >= 30 and self._last_digest_day != day_key:
                self._last_digest_day = day_key
                if self.db.list_targets():
                    await self.notify_owners(self.build_nightly_digest())

    async def start(self, user_client: Any, bot_client: Any) -> None:
        self.user_client = user_client
        self.bot_client = bot_client
        self._running = True

        @user_client.on_user_status()
        async def _on_status(_client: Any, user: Any) -> None:
            uid = getattr(user, "id", 0)
            if not uid or not self.db.get_target(uid):
                return
            st = str(getattr(getattr(user, "status", None), "value", getattr(user, "status", ""))).lower()
            if "online" in st and "offline" not in st:
                await self.handle_status_update(uid, True)
            elif "offline" in st:
                await self.handle_status_update(uid, False)

        self._tasks = [
            asyncio.create_task(self._poll_loop(), name="radar-profile-poll"),
            asyncio.create_task(self._ig_poll_loop(), name="radar-ig-poll"),
            asyncio.create_task(self._nightly_digest_loop(), name="radar-nightly-digest"),
        ]

    async def stop(self) -> None:
        self._running = False
        for t in self._tasks:
            t.cancel()
            try:
                await t
            except asyncio.CancelledError:
                pass
        self._tasks.clear()
