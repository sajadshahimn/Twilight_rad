from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


SCHEMA = """
CREATE TABLE IF NOT EXISTS targets (
    user_id INTEGER PRIMARY KEY,
    username TEXT DEFAULT '',
    first_name TEXT DEFAULT '',
    last_name TEXT DEFAULT '',
    bio TEXT DEFAULT '',
    photo_id TEXT DEFAULT '',
    is_online INTEGER DEFAULT 0,
    last_online_at INTEGER DEFAULT 0,
    last_offline_at INTEGER DEFAULT 0,
    notify_online INTEGER DEFAULT 1,
    notify_profile INTEGER DEFAULT 1,
    added_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS status_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    started_at INTEGER NOT NULL,
    ended_at INTEGER DEFAULT 0,
    duration_sec INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON status_sessions(user_id, started_at DESC);

CREATE TABLE IF NOT EXISTS profile_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    field TEXT NOT NULL,
    old_value TEXT DEFAULT '',
    new_value TEXT DEFAULT '',
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_changes_user ON profile_changes(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS photo_archive (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    file_name TEXT NOT NULL,
    photo_id TEXT DEFAULT '',
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_photos_user ON photo_archive(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS seen_stories (
    user_id INTEGER NOT NULL,
    story_id INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (user_id, story_id)
);

CREATE TABLE IF NOT EXISTS ig_targets (
    username TEXT PRIMARY KEY,
    full_name TEXT DEFAULT '',
    bio TEXT DEFAULT '',
    followers INTEGER DEFAULT 0,
    following INTEGER DEFAULT 0,
    posts INTEGER DEFAULT 0,
    is_private INTEGER DEFAULT 0,
    pic_url TEXT DEFAULT '',
    last_checked INTEGER DEFAULT 0,
    added_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS ig_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL,
    field TEXT NOT NULL,
    old_value TEXT DEFAULT '',
    new_value TEXT DEFAULT '',
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ig_changes ON ig_changes(username, created_at DESC);
"""


class RadarDB:
    def __init__(self, path: str = "data/radar.db") -> None:
        self.path = path
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def upsert_target(
        self,
        user_id: int,
        *,
        username: str = "",
        first_name: str = "",
        last_name: str = "",
        bio: str = "",
        photo_id: str = "",
        is_online: bool = False,
    ) -> dict[str, Any]:
        now = int(time.time())
        uname = (username or "").lstrip("@").strip()
        existing = self.get_target(user_id)
        if existing is None:
            self.conn.execute(
                """INSERT INTO targets
                   (user_id, username, first_name, last_name, bio, photo_id, is_online, last_online_at, added_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (user_id, uname, first_name or "", last_name or "", bio or "", photo_id or "", 1 if is_online else 0, now if is_online else 0, now, now),
            )
        else:
            self.conn.execute(
                """UPDATE targets
                   SET username=?, first_name=?, last_name=?, bio=?, photo_id=?, updated_at=?
                   WHERE user_id=?""",
                (uname, first_name or "", last_name or "", bio or "", photo_id or "", now, user_id),
            )
        self.conn.commit()
        return self.get_target(user_id) or {}

    def get_target(self, user_id: int) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM targets WHERE user_id = ?", (int(user_id),)).fetchone()
        return dict(row) if row else None

    def find_target(self, query: str) -> dict[str, Any] | None:
        q = (query or "").strip().lstrip("@")
        if not q:
            return None
        if q.lstrip("-").isdigit():
            return self.get_target(int(q))
        row = self.conn.execute("SELECT * FROM targets WHERE lower(username) = lower(?)", (q,)).fetchone()
        return dict(row) if row else None

    def list_targets(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM targets ORDER BY is_online DESC, updated_at DESC").fetchall()
        return [dict(r) for r in rows]

    def remove_target(self, user_id: int) -> bool:
        cur = self.conn.execute("DELETE FROM targets WHERE user_id = ?", (int(user_id),))
        self.conn.commit()
        return cur.rowcount > 0

    def toggle_notify(self, user_id: int, field: str = "notify_online") -> bool | None:
        if field not in {"notify_online", "notify_profile"}:
            return None
        t = self.get_target(user_id)
        if not t:
            return None
        new_val = 0 if t[field] else 1
        self.conn.execute(f"UPDATE targets SET {field} = ?, updated_at = ? WHERE user_id = ?", (new_val, int(time.time()), int(user_id)))
        self.conn.commit()
        return bool(new_val)

    def record_status(self, user_id: int, is_online: bool, now: int | None = None) -> tuple[bool, int]:
        ts = int(now if now is not None else time.time())
        t = self.get_target(user_id)
        if not t:
            return False, 0
        was_online = bool(t["is_online"])
        if was_online == is_online:
            return False, 0

        duration = 0
        if is_online:
            self.conn.execute(
                "UPDATE targets SET is_online=1, last_online_at=?, updated_at=? WHERE user_id=?",
                (ts, ts, int(user_id)),
            )
            self.conn.execute(
                "INSERT INTO status_sessions (user_id, started_at, ended_at, duration_sec) VALUES (?, ?, 0, 0)",
                (int(user_id), ts),
            )
        else:
            open_row = self.conn.execute(
                "SELECT id, started_at FROM status_sessions WHERE user_id=? AND ended_at=0 ORDER BY id DESC LIMIT 1",
                (int(user_id),),
            ).fetchone()
            if open_row:
                duration = max(1, ts - int(open_row["started_at"]))
                self.conn.execute(
                    "UPDATE status_sessions SET ended_at=?, duration_sec=? WHERE id=?",
                    (ts, duration, int(open_row["id"])),
                )
            elif t["last_online_at"]:
                duration = max(1, ts - int(t["last_online_at"]))
            self.conn.execute(
                "UPDATE targets SET is_online=0, last_offline_at=?, updated_at=? WHERE user_id=?",
                (ts, ts, int(user_id)),
            )
        self.conn.commit()
        return True, duration

    def apply_profile_snapshot(
        self,
        user_id: int,
        *,
        username: str = "",
        first_name: str = "",
        last_name: str = "",
        bio: str = "",
        photo_id: str = "",
        now: int | None = None,
    ) -> list[dict[str, str]]:
        ts = int(now if now is not None else time.time())
        t = self.get_target(user_id)
        if not t:
            return []
        uname = (username or "").lstrip("@").strip()
        old_full = f"{t['first_name']} {t['last_name']}".strip()
        new_full = f"{first_name or ''} {last_name or ''}".strip()
        diffs: list[dict[str, str]] = []
        checks = [
            ("username", t["username"] or "", uname),
            ("name", old_full, new_full),
            ("bio", t["bio"] or "", bio or ""),
            ("photo", t["photo_id"] or "", photo_id or ""),
        ]
        for field, old_v, new_v in checks:
            if old_v != new_v:
                diffs.append({"field": field, "old": old_v, "new": new_v})
                self.conn.execute(
                    "INSERT INTO profile_changes (user_id, field, old_value, new_value, created_at) VALUES (?, ?, ?, ?, ?)",
                    (int(user_id), field, old_v, new_v, ts),
                )
        if diffs:
            self.conn.execute(
                "UPDATE targets SET username=?, first_name=?, last_name=?, bio=?, photo_id=?, updated_at=? WHERE user_id=?",
                (uname, first_name or "", last_name or "", bio or "", photo_id or "", ts, int(user_id)),
            )
            self.conn.commit()
        return diffs

    def recent_sessions(self, user_id: int | None = None, limit: int = 40) -> list[dict[str, Any]]:
        if user_id is not None:
            rows = self.conn.execute(
                """SELECT s.*, t.first_name, t.username
                   FROM status_sessions s LEFT JOIN targets t ON t.user_id = s.user_id
                   WHERE s.user_id = ? ORDER BY s.started_at DESC LIMIT ?""",
                (int(user_id), limit),
            ).fetchall()
        else:
            rows = self.conn.execute(
                """SELECT s.*, t.first_name, t.username
                   FROM status_sessions s LEFT JOIN targets t ON t.user_id = s.user_id
                   ORDER BY s.started_at DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def recent_changes(self, user_id: int | None = None, limit: int = 40) -> list[dict[str, Any]]:
        if user_id is not None:
            rows = self.conn.execute(
                """SELECT c.*, t.first_name, t.username
                   FROM profile_changes c LEFT JOIN targets t ON t.user_id = c.user_id
                   WHERE c.user_id = ? ORDER BY c.created_at DESC LIMIT ?""",
                (int(user_id), limit),
            ).fetchall()
        else:
            rows = self.conn.execute(
                """SELECT c.*, t.first_name, t.username
                   FROM profile_changes c LEFT JOIN targets t ON t.user_id = c.user_id
                   ORDER BY c.created_at DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def today_summary(self, user_id: int, tz_offset_minutes: int = 210) -> dict[str, int]:
        now = int(time.time())
        local_day_start = ((now + tz_offset_minutes * 60) // 86400) * 86400 - tz_offset_minutes * 60
        row = self.conn.execute(
            "SELECT COUNT(*) AS cnt, COALESCE(SUM(duration_sec), 0) AS dur FROM status_sessions WHERE user_id=? AND started_at>=?",
            (int(user_id), local_day_start),
        ).fetchone()
        chg = self.conn.execute(
            "SELECT COUNT(*) AS cnt FROM profile_changes WHERE user_id=? AND created_at>=?",
            (int(user_id), local_day_start),
        ).fetchone()
        return {
            "sessions": int(row["cnt"] if row else 0),
            "duration_sec": int(row["dur"] if row else 0),
            "changes": int(chg["cnt"] if chg else 0),
        }

    # --- v2.0: Sync Correlation Analysis ---
    def sync_analysis(
        self,
        user_a: int,
        user_b: int,
        *,
        hours: int = 48,
        threshold_sec: int = 45,
        now: int | None = None,
    ) -> dict[str, Any]:
        ts = int(now if now is not None else time.time())
        since = ts - max(1, hours) * 3600
        sa = [
            dict(r) for r in self.conn.execute(
                "SELECT started_at, ended_at, duration_sec FROM status_sessions WHERE user_id=? AND started_at>=? ORDER BY started_at ASC",
                (int(user_a), since),
            ).fetchall()
        ]
        sb = [
            dict(r) for r in self.conn.execute(
                "SELECT started_at, ended_at, duration_sec FROM status_sessions WHERE user_id=? AND started_at>=? ORDER BY started_at ASC",
                (int(user_b), since),
            ).fetchall()
        ]
        sync_hits = 0
        overlap_sec = 0
        matched_times: list[int] = []
        for a in sa:
            a_start = int(a["started_at"])
            a_end = int(a["ended_at"] or ts)
            hit_here = False
            for b in sb:
                b_start = int(b["started_at"])
                b_end = int(b["ended_at"] or ts)
                ov = max(0, min(a_end, b_end) - max(a_start, b_start))
                if ov > 0:
                    overlap_sec += ov
                if abs(a_start - b_start) <= threshold_sec or abs(a_end - b_end) <= threshold_sec or ov >= 20:
                    hit_here = True
            if hit_here:
                sync_hits += 1
                matched_times.append(a_start)
        denom = max(1, min(len(sa), len(sb))) if (sa and sb) else 1
        score = min(100, round((sync_hits / denom) * 100)) if (sa and sb) else 0
        return {
            "user_a": int(user_a),
            "user_b": int(user_b),
            "sessions_a": len(sa),
            "sessions_b": len(sb),
            "sync_hits": sync_hits,
            "overlap_sec": overlap_sec,
            "score": score,
            "matched_times": matched_times[-8:],
        }

    # --- v2.0: 24-Hour Activity Heatmap ---
    def hourly_heatmap(self, user_id: int, *, days: int = 7, tz_offset_minutes: int = 210, now: int | None = None) -> dict[str, Any]:
        ts = int(now if now is not None else time.time())
        since = ts - max(1, days) * 86400
        tz = timezone(timedelta(minutes=tz_offset_minutes))
        buckets = [0] * 24
        rows = self.conn.execute(
            "SELECT started_at, duration_sec FROM status_sessions WHERE user_id=? AND started_at>=?",
            (int(user_id), since),
        ).fetchall()
        for r in rows:
            hr = datetime.fromtimestamp(int(r["started_at"]), tz=tz).hour
            mins = max(1, round(int(r["duration_sec"] or 60) / 60))
            buckets[hr] += mins
        peak_hour = max(range(24), key=lambda h: buckets[h]) if any(buckets) else -1
        # Quietest 6-hour contiguous sleep window
        quiet_start = min(range(24), key=lambda h: sum(buckets[(h + i) % 24] for i in range(6))) if any(buckets) else -1
        return {
            "hours": buckets,
            "peak_hour": peak_hour,
            "sleep_start": quiet_start,
            "sleep_end": (quiet_start + 6) % 24 if quiet_start >= 0 else -1,
        }

    # --- v2.0: Photo Archive & Seen Stories ---
    def add_archived_photo(self, user_id: int, file_name: str, photo_id: str = "") -> None:
        self.conn.execute(
            "INSERT INTO photo_archive (user_id, file_name, photo_id, created_at) VALUES (?, ?, ?, ?)",
            (int(user_id), file_name, photo_id or "", int(time.time())),
        )
        self.conn.commit()

    def list_archived_photos(self, user_id: int | None = None, limit: int = 36) -> list[dict[str, Any]]:
        if user_id is not None:
            rows = self.conn.execute(
                """SELECT p.*, t.first_name, t.username
                   FROM photo_archive p LEFT JOIN targets t ON t.user_id = p.user_id
                   WHERE p.user_id=? ORDER BY p.created_at DESC LIMIT ?""",
                (int(user_id), limit),
            ).fetchall()
        else:
            rows = self.conn.execute(
                """SELECT p.*, t.first_name, t.username
                   FROM photo_archive p LEFT JOIN targets t ON t.user_id = p.user_id
                   ORDER BY p.created_at DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def has_seen_story(self, user_id: int, story_id: int) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM seen_stories WHERE user_id=? AND story_id=?",
            (int(user_id), int(story_id)),
        ).fetchone()
        return bool(row)

    def mark_story_seen(self, user_id: int, story_id: int) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO seen_stories (user_id, story_id, created_at) VALUES (?, ?, ?)",
            (int(user_id), int(story_id), int(time.time())),
        )
        self.conn.commit()

    # --- v2.0: Instagram Targets & Diffs ---
    def upsert_ig_target(self, snap: dict[str, Any], now: int | None = None) -> tuple[dict[str, Any], list[dict[str, str]]]:
        ts = int(now if now is not None else time.time())
        uname = str(snap["username"]).lstrip("@").strip().lower()
        existing = self.get_ig_target(uname)
        diffs: list[dict[str, str]] = []
        if existing is None:
            self.conn.execute(
                """INSERT INTO ig_targets
                   (username, full_name, bio, followers, following, posts, is_private, pic_url, last_checked, added_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    uname, snap.get("full_name", ""), snap.get("bio", ""),
                    int(snap.get("followers", 0)), int(snap.get("following", 0)), int(snap.get("posts", 0)),
                    1 if snap.get("is_private") else 0, snap.get("pic_url", ""), ts, ts,
                ),
            )
        else:
            checks = [
                ("full_name", str(existing["full_name"] or ""), str(snap.get("full_name", ""))),
                ("bio", str(existing["bio"] or ""), str(snap.get("bio", ""))),
                ("followers", str(existing["followers"]), str(int(snap.get("followers", 0)))),
                ("following", str(existing["following"]), str(int(snap.get("following", 0)))),
                ("posts", str(existing["posts"]), str(int(snap.get("posts", 0)))),
                ("is_private", "خصوصی" if existing["is_private"] else "عمومی", "خصوصی" if snap.get("is_private") else "عمومی"),
            ]
            for field, old_v, new_v in checks:
                if old_v != new_v:
                    diffs.append({"field": field, "old": old_v, "new": new_v})
                    self.conn.execute(
                        "INSERT INTO ig_changes (username, field, old_value, new_value, created_at) VALUES (?, ?, ?, ?, ?)",
                        (uname, field, old_v, new_v, ts),
                    )
            self.conn.execute(
                """UPDATE ig_targets
                   SET full_name=?, bio=?, followers=?, following=?, posts=?, is_private=?, pic_url=?, last_checked=?
                   WHERE username=?""",
                (
                    snap.get("full_name", ""), snap.get("bio", ""),
                    int(snap.get("followers", 0)), int(snap.get("following", 0)), int(snap.get("posts", 0)),
                    1 if snap.get("is_private") else 0, snap.get("pic_url", ""), ts, uname,
                ),
            )
        self.conn.commit()
        return self.get_ig_target(uname) or {}, diffs

    def get_ig_target(self, username: str) -> dict[str, Any] | None:
        u = (username or "").lstrip("@").strip().lower()
        row = self.conn.execute("SELECT * FROM ig_targets WHERE username=?", (u,)).fetchone()
        return dict(row) if row else None

    def list_ig_targets(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM ig_targets ORDER BY added_at DESC").fetchall()]

    def remove_ig_target(self, username: str) -> bool:
        u = (username or "").lstrip("@").strip().lower()
        cur = self.conn.execute("DELETE FROM ig_targets WHERE username=?", (u,))
        self.conn.commit()
        return cur.rowcount > 0

    def recent_ig_changes(self, limit: int = 40) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM ig_changes ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()]
