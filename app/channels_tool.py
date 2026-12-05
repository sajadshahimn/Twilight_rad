from __future__ import annotations

import html as html_lib
import re
import sqlite3
import time
from pathlib import Path
from typing import Any


SCHEMA = """
CREATE TABLE IF NOT EXISTS public_channels (
    username TEXT PRIMARY KEY,
    title TEXT DEFAULT '',
    last_post_id INTEGER DEFAULT 0,
    translate_fa INTEGER DEFAULT 0,
    added_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS channel_posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL,
    post_id INTEGER NOT NULL,
    text TEXT NOT NULL,
    url TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    UNIQUE(username, post_id)
);
"""


class ToolkitDB:
    def __init__(self, path: str = "data/toolkit.db") -> None:
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def add_channel(self, username: str, *, translate_fa: bool = False) -> dict[str, Any]:
        u = (username or "").strip().lstrip("@").lower()
        now = int(time.time())
        self.conn.execute(
            """INSERT INTO public_channels (username, translate_fa, added_at)
               VALUES (?, ?, ?)
               ON CONFLICT(username) DO UPDATE SET translate_fa=excluded.translate_fa""",
            (u, 1 if translate_fa else 0, now),
        )
        self.conn.commit()
        row = self.conn.execute("SELECT * FROM public_channels WHERE username=?", (u,)).fetchone()
        return dict(row) if row else {}

    def remove_channel(self, username: str) -> bool:
        u = (username or "").strip().lstrip("@").lower()
        cur = self.conn.execute("DELETE FROM public_channels WHERE username=?", (u,))
        self.conn.commit()
        return cur.rowcount > 0

    def list_channels(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM public_channels ORDER BY added_at DESC").fetchall()]

    def record_posts(self, username: str, posts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        u = (username or "").strip().lstrip("@").lower()
        row = self.conn.execute("SELECT last_post_id FROM public_channels WHERE username=?", (u,)).fetchone()
        last_id = int(row["last_post_id"]) if row else 0
        fresh: list[dict[str, Any]] = []
        max_id = last_id
        now = int(time.time())
        for p in sorted(posts, key=lambda x: int(x["post_id"])):
            pid = int(p["post_id"])
            if pid > last_id:
                self.conn.execute(
                    "INSERT OR IGNORE INTO channel_posts (username, post_id, text, url, created_at) VALUES (?, ?, ?, ?, ?)",
                    (u, pid, p["text"][:1800], p["url"], now),
                )
                if last_id > 0:
                    fresh.append(p)
                if pid > max_id:
                    max_id = pid
        if max_id > last_id:
            self.conn.execute("UPDATE public_channels SET last_post_id=? WHERE username=?", (max_id, u))
            self.conn.commit()
        return fresh

    def recent_posts(self, limit: int = 30) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM channel_posts ORDER BY id DESC LIMIT ?", (limit,)).fetchall()]


def parse_public_channel_html(username: str, page_html: str) -> list[dict[str, Any]]:
    """Parses posts from Telegram's public web preview https://t.me/s/<username>."""
    u = username.strip().lstrip("@").lower()
    posts: list[dict[str, Any]] = []
    blocks = re.findall(
        r'data-post="' + re.escape(u) + r'/(\d+)"[\s\S]*?<div class="tgme_widget_message_text[^"]*"[^>]*>([\s\S]*?)</div>',
        page_html,
        re.I,
    )
    for pid_s, raw_txt in blocks[-10:]:
        clean = re.sub(r"<br\s*/?>", "\n", raw_txt)
        clean = re.sub(r"<[^>]+>", "", clean)
        clean = html_lib.unescape(clean).strip()
        if clean:
            posts.append({"post_id": int(pid_s), "text": clean, "url": f"https://t.me/{u}/{pid_s}"})
    return posts


async def fetch_public_channel_posts(username: str) -> list[dict[str, Any]]:
    import aiohttp

    u = (username or "").strip().lstrip("@").lower()
    if not u or not re.match(r"^[a-z0-9_]{4,32}$", u):
        raise ValueError("نام کاربری کانال معتبر نیست")
    timeout = aiohttp.ClientTimeout(total=12)
    async with aiohttp.ClientSession(timeout=timeout) as sess:
        async with sess.get(f"https://t.me/s/{u}") as resp:
            if resp.status != 200:
                raise RuntimeError("کانال عمومی قابل دسترس نیست")
            body = await resp.text(errors="ignore")
            return parse_public_channel_html(u, body)


async def translate_to_fa(text: str) -> str:
    import aiohttp
    import urllib.parse

    q = urllib.parse.quote(text[:900])
    url = f"https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&tl=fa&dt=t&q={q}"
    timeout = aiohttp.ClientTimeout(total=8)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as sess:
            async with sess.get(url) as resp:
                if resp.status == 200:
                    data = await resp.json(content_type=None)
                    return "".join(part[0] for part in data[0] if part and part[0])
    except Exception:
        pass
    return text
