from __future__ import annotations

import secrets
from pathlib import Path
from typing import Any

from aiohttp import web

import base64
from . import __version__
from .channels_tool import ToolkitDB, fetch_public_channel_posts
from .domain_tool import inspect_domain
from .exif_tool import inspect_and_strip_exif
from .config import RadarConfig
from .db import RadarDB
from .formatters import fmt_datetime, fmt_duration
from .watcher import PHOTOS_DIR, RadarWatcher

STATIC_DIR = Path(__file__).parent / "static"


def build_web_app(config: RadarConfig, db: RadarDB, watcher: RadarWatcher) -> web.Application:
    app = web.Application(client_max_size=15 * 1024 * 1024)
    tk_db = ToolkitDB(config.db_path)
    cookie_name = "tw_radar_auth"

    def is_authed(req: web.Request) -> bool:
        if not config.panel_token:
            return True
        tok = req.cookies.get(cookie_name) or req.headers.get("X-Panel-Token") or req.query.get("token") or ""
        return bool(tok) and secrets.compare_digest(tok, config.panel_token)

    async def health(_req: web.Request) -> web.Response:
        return web.json_response({
            "ok": True, "service": "twilight-radar", "version": __version__,
            "targets": len(db.list_targets()), "ig_targets": len(db.list_ig_targets()),
        })

    async def index(_req: web.Request) -> web.StreamResponse:
        return web.FileResponse(STATIC_DIR / "index.html")

    async def login(req: web.Request) -> web.Response:
        body = await req.json()
        tok = str(body.get("token") or "").strip()
        if config.panel_token and not secrets.compare_digest(tok, config.panel_token):
            return web.json_response({"ok": False, "error": "invalid_token"}, status=401)
        res = web.json_response({"ok": True})
        res.set_cookie(cookie_name, tok, httponly=True, samesite="Lax", max_age=86400 * 30)
        return res

    async def overview(req: web.Request) -> web.Response:
        if not is_authed(req):
            return web.json_response({"ok": False, "error": "unauthorized"}, status=401)
        targets = db.list_targets()
        enriched: list[dict[str, Any]] = []
        online_count = 0
        for t in targets:
            if t["is_online"]:
                online_count += 1
            today = db.today_summary(int(t["user_id"]), config.tz_offset_minutes)
            hm = db.hourly_heatmap(int(t["user_id"]), tz_offset_minutes=config.tz_offset_minutes)
            enriched.append({
                **t,
                "today_sessions": today["sessions"],
                "today_duration": fmt_duration(today["duration_sec"]),
                "today_changes": today["changes"],
                "heatmap": hm,
                "last_seen_fmt": fmt_datetime(t["last_offline_at"] or t["last_online_at"], config.tz_offset_minutes),
            })
        sessions = [
            {
                **s,
                "started_fmt": fmt_datetime(s["started_at"], config.tz_offset_minutes),
                "duration_fmt": fmt_duration(s["duration_sec"]) if s["ended_at"] else "در حال آنلاین",
            }
            for s in db.recent_sessions(limit=50)
        ]
        changes = [
            {**c, "created_fmt": fmt_datetime(c["created_at"], config.tz_offset_minutes)}
            for c in db.recent_changes(limit=50)
        ]
        photos = [
            {**p, "created_fmt": fmt_datetime(p["created_at"], config.tz_offset_minutes), "url": f"/api/radar/photo/{p['file_name']}"}
            for p in db.list_archived_photos(limit=30)
        ]
        ig_targets = [
            {**g, "last_checked_fmt": fmt_datetime(g["last_checked"], config.tz_offset_minutes)}
            for g in db.list_ig_targets()
        ]
        ig_changes = [
            {**c, "created_fmt": fmt_datetime(c["created_at"], config.tz_offset_minutes)}
            for c in db.recent_ig_changes(limit=40)
        ]
        return web.json_response({
            "ok": True,
            "version": __version__,
            "stats": {
                "total": len(targets),
                "online": online_count,
                "sessions": len(sessions),
                "changes": len(changes),
                "ig_total": len(ig_targets),
            },
            "targets": enriched,
            "sessions": sessions,
            "changes": changes,
            "photos": photos,
            "ig_targets": ig_targets,
            "ig_changes": ig_changes,
            "public_channels": tk_db.list_channels(),
            "channel_posts": tk_db.recent_posts(limit=20),
        })

    async def serve_photo(req: web.Request) -> web.StreamResponse:
        if not is_authed(req):
            return web.json_response({"ok": False}, status=401)
        fname = Path(req.match_info.get("name", "")).name
        fp = PHOTOS_DIR / fname
        if not fname or not fp.exists():
            return web.Response(status=404, text="not found")
        return web.FileResponse(fp)

    async def add_target(req: web.Request) -> web.Response:
        if not is_authed(req):
            return web.json_response({"ok": False}, status=401)
        body = await req.json()
        q = str(body.get("query") or "").strip()
        if not q:
            return web.json_response({"ok": False, "error": "empty"}, status=400)
        try:
            t = await watcher.add_target_by_query(q)
            return web.json_response({"ok": True, "target": t})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def remove_target(req: web.Request) -> web.Response:
        if not is_authed(req):
            return web.json_response({"ok": False}, status=401)
        body = await req.json()
        return web.json_response({"ok": db.remove_target(int(body.get("user_id") or 0))})

    async def toggle_target(req: web.Request) -> web.Response:
        if not is_authed(req):
            return web.json_response({"ok": False}, status=401)
        body = await req.json()
        val = db.toggle_notify(int(body.get("user_id") or 0), str(body.get("field") or "notify_online"))
        return web.json_response({"ok": val is not None, "value": val})

    async def check_target(req: web.Request) -> web.Response:
        if not is_authed(req):
            return web.json_response({"ok": False}, status=401)
        body = await req.json()
        diffs = await watcher.check_profile_once(int(body.get("user_id") or 0))
        return web.json_response({"ok": True, "diffs": diffs})

    async def sync_users(req: web.Request) -> web.Response:
        if not is_authed(req):
            return web.json_response({"ok": False}, status=401)
        body = await req.json()
        ua = int(body.get("user_a") or 0)
        ub = int(body.get("user_b") or 0)
        hours = int(body.get("hours") or 48)
        res = db.sync_analysis(ua, ub, hours=hours)
        res["overlap_fmt"] = fmt_duration(res["overlap_sec"])
        res["matched_fmt"] = [fmt_datetime(ts, config.tz_offset_minutes) for ts in res["matched_times"]]
        return web.json_response({"ok": True, "result": res})

    async def ig_add(req: web.Request) -> web.Response:
        if not is_authed(req):
            return web.json_response({"ok": False}, status=401)
        body = await req.json()
        uname = str(body.get("username") or "").strip()
        try:
            rec, diffs = await watcher.check_instagram_once(uname, notify=False)
            return web.json_response({"ok": True, "target": rec, "diffs": diffs})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def ig_remove(req: web.Request) -> web.Response:
        if not is_authed(req):
            return web.json_response({"ok": False}, status=401)
        body = await req.json()
        return web.json_response({"ok": db.remove_ig_target(str(body.get("username") or ""))})

    app.router.add_get("/health", health)
    app.router.add_get("/", index)
    app.router.add_get("/panel", index)
    app.router.add_get("/panel/", index)
    app.router.add_static("/panel/static", STATIC_DIR)
    app.router.add_get("/api/radar/photo/{name}", serve_photo)
    app.router.add_post("/api/radar/login", login)
    app.router.add_get("/api/radar/overview", overview)
    app.router.add_post("/api/radar/add", add_target)
    app.router.add_post("/api/radar/remove", remove_target)
    app.router.add_post("/api/radar/toggle", toggle_target)
    app.router.add_post("/api/radar/check", check_target)
    app.router.add_post("/api/radar/sync", sync_users)
    app.router.add_post("/api/radar/ig/add", ig_add)
    app.router.add_post("/api/radar/ig/remove", ig_remove)

    async def api_domain(req: web.Request) -> web.Response:
        if not is_authed(req):
            return web.json_response({"ok": False}, status=401)
        body = await req.json()
        try:
            res = await inspect_domain(str(body.get("domain") or ""))
            return web.json_response({"ok": True, "result": res})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def api_exif(req: web.Request) -> web.Response:
        if not is_authed(req):
            return web.json_response({"ok": False}, status=401)
        data = await req.post()
        field = data.get("file")
        if field is None:
            return web.json_response({"ok": False, "error": "no file"}, status=400)
        info, clean = inspect_and_strip_exif(field.file.read())
        mime = "image/jpeg" if info["format"] == "JPEG" else "image/png"
        return web.json_response({"ok": True, "info": info, "clean_data_url": f"data:{mime};base64,{base64.b64encode(clean).decode('ascii')}"})

    async def api_pubch_add(req: web.Request) -> web.Response:
        if not is_authed(req):
            return web.json_response({"ok": False}, status=401)
        body = await req.json()
        u = str(body.get("username") or "").strip().lstrip("@")
        tr_fa = bool(body.get("translate_fa"))
        try:
            posts = await fetch_public_channel_posts(u)
            ch = tk_db.add_channel(u, translate_fa=tr_fa)
            tk_db.record_posts(u, posts)
            return web.json_response({"ok": True, "channel": ch, "fetched": len(posts)})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def api_pubch_del(req: web.Request) -> web.Response:
        if not is_authed(req):
            return web.json_response({"ok": False}, status=401)
        body = await req.json()
        return web.json_response({"ok": tk_db.remove_channel(str(body.get("username") or ""))})

    app.router.add_post("/api/radar/domain", api_domain)
    app.router.add_post("/api/radar/exif", api_exif)
    app.router.add_post("/api/radar/channel/add", api_pubch_add)
    app.router.add_post("/api/radar/channel/remove", api_pubch_del)
    return app
