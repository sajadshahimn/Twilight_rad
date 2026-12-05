from __future__ import annotations

import logging
import re
from typing import Any

log = logging.getLogger("radar.instagram")

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36",
    "x-ig-app-id": "936619743392459",
    "Accept": "application/json,text/html,*/*",
}


def parse_ig_count(raw: str) -> int:
    s = (raw or "").replace(",", "").strip().upper()
    mult = 1
    if s.endswith("K"):
        mult = 1000
        s = s[:-1]
    elif s.endswith("M"):
        mult = 1_000_000
        s = s[:-1]
    try:
        return int(float(s) * mult)
    except ValueError:
        return 0


async def fetch_instagram_profile(username: str) -> dict[str, Any]:
    import aiohttp

    uname = (username or "").strip().lstrip("@").lower()
    if not uname or not re.match(r"^[a-z0-9._]{1,30}$", uname):
        raise ValueError("یوزرنیم اینستاگرام نامعتبر است")

    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(timeout=timeout, headers=_HEADERS) as sess:
        api_url = f"https://i.instagram.com/api/v1/users/web_profile_info/?username={uname}"
        try:
            async with sess.get(api_url) as resp:
                if resp.status == 200:
                    payload = await resp.json()
                    u = (payload.get("data") or {}).get("user")
                    if u:
                        return {
                            "username": uname,
                            "full_name": str(u.get("full_name") or ""),
                            "bio": str(u.get("biography") or ""),
                            "followers": int((u.get("edge_followed_by") or {}).get("count") or 0),
                            "following": int((u.get("edge_follow") or {}).get("count") or 0),
                            "posts": int((u.get("edge_owner_to_timeline_media") or {}).get("count") or 0),
                            "is_private": bool(u.get("is_private")),
                            "pic_url": str(u.get("profile_pic_url_hd") or u.get("profile_pic_url") or ""),
                        }
        except Exception as exc:
            log.debug("IG JSON API fallback for %s: %s", uname, exc)

        # Fallback: public HTML meta description
        async with sess.get(f"https://www.instagram.com/{uname}/") as resp:
            if resp.status == 404:
                raise RuntimeError("پیج اینستاگرام پیدا نشد")
            html = await resp.text()
            m_desc = re.search(r'<meta[^>]+name="description"[^>]+content="([^"]+)"', html)
            desc = m_desc.group(1) if m_desc else ""
            m_nums = re.search(r"([0-9.,KM]+)\s+Followers,\s+([0-9.,KM]+)\s+Following,\s+([0-9.,KM]+)\s+Posts", desc, re.I)
            followers = parse_ig_count(m_nums.group(1)) if m_nums else 0
            following = parse_ig_count(m_nums.group(2)) if m_nums else 0
            posts = parse_ig_count(m_nums.group(3)) if m_nums else 0
            return {
                "username": uname,
                "full_name": uname,
                "bio": desc[:220],
                "followers": followers,
                "following": following,
                "posts": posts,
                "is_private": '"is_private":true' in html,
                "pic_url": "",
            }
