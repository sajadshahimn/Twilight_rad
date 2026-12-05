from __future__ import annotations

from typing import Any


def _kb(rows: list[list[dict[str, str]]]) -> Any:
    try:
        from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

        built = []
        for row in rows:
            b_row = []
            for item in row:
                if "url" in item:
                    b_row.append(InlineKeyboardButton(item["text"], url=item["url"]))
                else:
                    b_row.append(InlineKeyboardButton(item["text"], callback_data=item["cb"]))
            if b_row:
                built.append(b_row)
        return InlineKeyboardMarkup(built)
    except Exception:
        # Pure-data fallback for unit tests without pyrogram installed
        return {"inline_keyboard": rows}


def main_panel_kb(panel_url: str = "") -> Any:
    rows: list[list[dict[str, str]]] = [
        [{"text": "◈ اهداف زیر نظر", "cb": "r:list"}, {"text": "◈ پیج‌های اینستاگرام", "cb": "r:ig"}],
        [{"text": "◈ تحلیل هم‌زمانی", "cb": "r:sync"}, {"text": "◈ گزارش شبانه", "cb": "r:digest"}],
        [{"text": "◈ کانال‌های خبری", "cb": "r:pubch"}, {"text": "◈ راهنمای دستورها", "cb": "r:help"}],
    ]
    if panel_url and panel_url.startswith("http"):
        rows.append([{"text": "◈ پنل وب رز گلد", "url": panel_url}])
    rows.append([{"text": "◈ بروزرسانی", "cb": "r:home"}, {"text": "✕ بستن", "cb": "r:close"}])
    return _kb(rows)


def targets_list_kb(targets: list[dict[str, Any]]) -> Any:
    rows: list[list[dict[str, str]]] = []
    for t in targets[:24]:
        name = f"{t.get('first_name', '')} {t.get('last_name', '')}".strip() or str(t.get("user_id", ""))
        st = "آنلاین" if t.get("is_online") else "آفلاین"
        rows.append([{"text": f"◈ {name[:22]} · {st}", "cb": f"r:view:{t['user_id']}"}])
    rows.append([{"text": "◂ منوی اصلی", "cb": "r:home"}, {"text": "◈ بروزرسانی", "cb": "r:list"}])
    return _kb(rows)


def target_detail_kb(target: dict[str, Any]) -> Any:
    uid = int(target["user_id"])
    nt = "اعلان: روشن" if target.get("notify_online") else "اعلان: سایلنت"
    return _kb([
        [{"text": f"◈ {nt}", "cb": f"r:tog:{uid}"}, {"text": "◈ چک پروفایل و استوری", "cb": f"r:chk:{uid}"}],
        [{"text": "◈ تغییرات پروفایل", "cb": f"r:chg:{uid}"}, {"text": "✕ حذف هدف", "cb": f"r:del:{uid}"}],
        [{"text": "◂ بازگشت به اهداف", "cb": "r:list"}, {"text": "◈ منوی اصلی", "cb": "r:home"}],
    ])


def sync_pairs_kb(targets: list[dict[str, Any]]) -> Any:
    rows: list[list[dict[str, str]]] = []
    for i in range(len(targets)):
        for j in range(i + 1, len(targets)):
            if len(rows) >= 10:
                break
            a, b = targets[i], targets[j]
            na = (a.get("first_name") or str(a["user_id"]))[:12]
            nb = (b.get("first_name") or str(b["user_id"]))[:12]
            rows.append([{"text": f"◈ {na} ∶ {nb}", "cb": f"r:syn:{a['user_id']}:{b['user_id']}"}])
    rows.append([{"text": "◂ منوی اصلی", "cb": "r:home"}])
    return _kb(rows)


def ig_list_kb(ig_targets: list[dict[str, Any]]) -> Any:
    rows: list[list[dict[str, str]]] = []
    for g in ig_targets[:20]:
        u = g["username"]
        rows.append([
            {"text": f"◈ @{u} ({g.get('followers', 0)})", "cb": f"r:igc:{u}"},
            {"text": "✕ حذف", "cb": f"r:igd:{u}"},
        ])
    rows.append([{"text": "◂ منوی اصلی", "cb": "r:home"}, {"text": "◈ بروزرسانی", "cb": "r:ig"}])
    return _kb(rows)


def back_home_kb() -> Any:
    return _kb([[{"text": "◂ منوی اصلی", "cb": "r:home"}, {"text": "✕ بستن", "cb": "r:close"}]])


def public_channels_kb(channels: list[dict[str, Any]]) -> Any:
    rows: list[list[dict[str, str]]] = []
    for c in channels[:18]:
        u = c["username"]
        tr_lbl = "ترجمه" if c.get("translate_fa") else "اصلی"
        rows.append([
            {"text": f"◈ @{u} ({tr_lbl})", "cb": "r:pubch"},
            {"text": "✕ حذف", "cb": f"r:pcd:{u}"},
        ])
    rows.append([{"text": "◂ منوی اصلی", "cb": "r:home"}, {"text": "◈ بروزرسانی", "cb": "r:pubch"}])
    return _kb(rows)
