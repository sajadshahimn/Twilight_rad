from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any


def fmt_time(ts: int, tz_offset_minutes: int = 210) -> str:
    if not ts:
        return "—"
    tz = timezone(timedelta(minutes=tz_offset_minutes))
    return datetime.fromtimestamp(int(ts), tz=tz).strftime("%H:%M:%S")


def fmt_datetime(ts: int, tz_offset_minutes: int = 210) -> str:
    if not ts:
        return "—"
    tz = timezone(timedelta(minutes=tz_offset_minutes))
    return datetime.fromtimestamp(int(ts), tz=tz).strftime("%Y/%m/%d · %H:%M")


def fmt_duration(sec: int) -> str:
    s = max(0, int(sec))
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    parts: list[str] = []
    if h:
        parts.append(f"{h} ساعت")
    if m:
        parts.append(f"{m} دقیقه")
    if s or not parts:
        parts.append(f"{s} ثانیه")
    return " و ".join(parts)


def target_label(t: dict[str, Any]) -> str:
    name = f"{t.get('first_name', '')} {t.get('last_name', '')}".strip() or str(t.get("user_id", ""))
    u = t.get("username") or ""
    return f"{name} (@{u})" if u else f"{name} (`{t.get('user_id', '')}`)"


def parse_radar_command(text: str) -> tuple[str, str] | None:
    raw = (text or "").strip()
    if not raw:
        return None
    if raw.startswith("/"):
        raw = raw[1:].strip()
    if raw.startswith("خلاصه شبانه") or raw.startswith("گزارش شبانه"):
        return "digest", ""
    parts = raw.split(maxsplit=1)
    cmd = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""
    mapping = {
        "start": "help", "help": "help", "شروع": "help", "راهنما": "help",
        "panel": "panel", "پنل": "panel",
        "add": "add", "افزودن": "add", "اضافه": "add", "رصد": "add",
        "del": "del", "remove": "del", "حذف": "del",
        "list": "list", "لیست": "list", "اهداف": "list",
        "report": "report", "گزارش": "report",
        "notify": "notify", "اعلان": "notify", "سایلنت": "notify",
        "check": "check", "چک": "check",
        "sync": "sync", "مقایسه": "sync", "همزمانی": "sync",
        "ig": "ig", "اینستا": "ig", "اینستاگرام": "ig",
        "digest": "digest", "خلاصه": "digest",
        "domain": "domain", "دامنه": "domain", "ssl": "domain",
        "channel": "channel", "کانال": "channel",
    }
    action = mapping.get(cmd)
    if not action:
        return None
    return action, arg


HELP_TEXT = (
    "◈ **راهنمای رصدگر شخصی · Twilight Radar v2.0 Pro**\n"
    "━━━━━━━━━━━━━━━━━━━━\n"
    "┌ **افزودن کاربر به رصد** ▸ `افزودن @username`\n"
    "├ **حذف کاربر از رصد** ▸ `حذف @username`\n"
    "├ **فهرست افراد زیر نظر** ▸ `لیست`\n"
    "├ **گزارش آنلاین و تغییرات** ▸ `گزارش @username`\n"
    "├ **تحلیل هم‌زمانی دو نفر** ▸ `مقایسه @u1 @u2`\n"
    "├ **قطع یا وصل اعلان آنلاین** ▸ `اعلان @username`\n"
    "├ **بررسی فوری پروفایل و استوری** ▸ `چک @username`\n"
    "├ **گزارش جامع روزانه** ▸ `خلاصه شبانه`\n"
    "├ **رصد پیج اینستاگرام** ▸ `اینستا افزودن username`\n"
    "├ **حذف یا لیست اینستاگرام** ▸ `اینستا لیست` · `اینستا حذف username`\n"
    "├ **بررسی دامنه، DNS و SSL** ▸ `دامنه example.com`\n"
    "├ **پاک‌سازی EXIF عکس** ▸ **ارسال عکس به‌صورت فایل (Document)**\n"
    "├ **رصد کانال خبری عمومی** ▸ `کانال افزودن @ch` · `کانال ترجمه @ch`\n"
    "└ **لینک پنل وب رز گلد** ▸ `پنل`\n\n"
    "✦ **برای کپی هر دستور، روی بخش مونو لمس کنید.**"
)


def format_domain_report(info: dict[str, Any]) -> str:
    ssl_i = info.get("ssl") or {}
    http_i = info.get("http") or {}
    wb = info.get("wayback") or {}
    ips = ", ".join(info.get("ips") or []) or "—"
    ssl_st = f"معتبر ({ssl_i.get('days_left')} روز مانده · {ssl_i.get('issuer')})" if ssl_i.get("valid") else "نامعتبر یا غیرفعال"
    wb_st = f"موجود ({wb.get('timestamp', '')[:8]})" if wb.get("available") else "ثبت نشده"
    return (
        f"◈ **گزارش فنی دامنه** · `{info['domain']}`\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"┌ **آی‌پی‌ها (DNS)** ▸ `{ips}`\n"
        f"├ **گواهی SSL** ▸ **{ssl_st}**\n"
        f"├ **وضعیت HTTP** ▸ `{http_i.get('status', 0)}` · `{http_i.get('server', '—')}`\n"
        f"├ **عنوان صفحه** ▸ **{http_i.get('title') or '—'}**\n"
        f"└ **آرشیو Wayback** ▸ **{wb_st}**"
    )


def format_exif_report(info: dict[str, Any]) -> str:
    gps_txt = "دارد (پاک‌سازی شد)" if info.get("has_gps") else "ندارد"
    cam = f"{info.get('make', '')} {info.get('model', '')}".strip() or "—"
    return (
        f"◈ **گزارش متادیتا و پاک‌سازی EXIF**\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"┌ **ابعاد و فرمت** ▸ `{info['width']}x{info['height']}` · `{info['format']}`\n"
        f"├ **تعداد تگ EXIF** ▸ **{info['exif_count']} مورد (همگی حذف شد)**\n"
        f"├ **دستگاه / دوربین** ▸ `{cam}`\n"
        f"├ **موقعیت GPS** ▸ **{gps_txt}**\n"
        f"└ **حجم فایل** ▸ `{info['orig_kb']}KB` ← `{info['clean_kb']}KB`"
    )
