import asyncio
import unittest
from pathlib import Path

from app import __version__
from app.config import RadarConfig
from app.db import RadarDB
from app.formatters import HELP_TEXT, fmt_duration, parse_radar_command
from app.instagram import parse_ig_count
from app.watcher import RadarWatcher


class TestTwilightRadarV2(unittest.TestCase):
    def test_version_and_commands(self) -> None:
        self.assertEqual(__version__, "2.2.0")
        self.assertEqual(parse_radar_command("افزودن @ali"), ("add", "@ali"))
        self.assertEqual(parse_radar_command("مقایسه @a @b"), ("sync", "@a @b"))
        self.assertEqual(parse_radar_command("اینستا افزودن nasa"), ("ig", "افزودن nasa"))
        self.assertEqual(parse_radar_command("خلاصه شبانه"), ("digest", ""))
        self.assertIn("`مقایسه @u1 @u2`", HELP_TEXT)

    def test_sync_correlation_and_heatmap(self) -> None:
        db = RadarDB(":memory:")
        db.upsert_target(101, username="u1", first_name="A")
        db.upsert_target(202, username="u2", first_name="B")
        db.record_status(101, True, now=10_000)
        db.record_status(202, True, now=10_012)
        db.record_status(101, False, now=10_300)
        db.record_status(202, False, now=10_310)
        res = db.sync_analysis(101, 202, hours=24, threshold_sec=30, now=11_000)
        self.assertEqual(res["sync_hits"], 1)
        self.assertEqual(res["score"], 100)
        self.assertGreaterEqual(res["overlap_sec"], 280)

        hm = db.hourly_heatmap(101, days=7, now=11_000)
        self.assertEqual(len(hm["hours"]), 24)
        self.assertGreaterEqual(hm["peak_hour"], 0)
        db.close()

    def test_photo_archive_stories_and_instagram(self) -> None:
        db = RadarDB(":memory:")
        db.upsert_target(303, username="c", first_name="C")
        db.add_archived_photo(303, "303_1.jpg", "pid1")
        self.assertEqual(len(db.list_archived_photos(303)), 1)
        self.assertFalse(db.has_seen_story(303, 99))
        db.mark_story_seen(303, 99)
        self.assertTrue(db.has_seen_story(303, 99))

        self.assertEqual(parse_ig_count("12.5K"), 12500)
        rec, diffs1 = db.upsert_ig_target({"username": "nasa", "followers": 100, "following": 10, "posts": 5, "bio": "v1"})
        self.assertEqual(diffs1, [])
        _, diffs2 = db.upsert_ig_target({"username": "nasa", "followers": 105, "following": 10, "posts": 6, "bio": "v2"})
        self.assertEqual({d["field"] for d in diffs2}, {"followers", "posts", "bio"})
        db.close()

    def test_nightly_digest_and_web_panel(self) -> None:
        cfg = RadarConfig(api_id=1, api_hash="x", watcher_session="s", bot_token="t", owner_ids=(8661318812,), panel_token="p", db_path=":memory:")
        db = RadarDB(":memory:")
        db.upsert_target(404, username="d", first_name="D")
        w = RadarWatcher(cfg, db)
        self.assertIn("گزارش شبانه فعالیت اهداف", w.build_nightly_digest())
        html = Path("app/static/index.html").read_text(encoding="utf-8")
        self.assertIn("هم‌زمانی دو نفر", html)
        self.assertIn("اینستاگرام", html)
        self.assertIn("photo-gallery", html)
        db.close()



    def test_inline_glass_keyboards(self) -> None:
        from app.keyboards import main_panel_kb, target_detail_kb, targets_list_kb, sync_pairs_kb, ig_list_kb
        mk = main_panel_kb("https://radar.example/panel")
        self.assertTrue(mk["inline_keyboard"])
        tk = targets_list_kb([{"user_id": 1, "first_name": "Ali", "is_online": 1}])
        self.assertIn("r:view:1", str(tk))
        dk = target_detail_kb({"user_id": 1, "notify_online": 1})
        self.assertIn("r:chk:1", str(dk))
        sk = sync_pairs_kb([{"user_id": 1, "first_name": "A"}, {"user_id": 2, "first_name": "B"}])
        self.assertIn("r:syn:1:2", str(sk))
        ik = ig_list_kb([{"username": "nasa", "followers": 99}])
        self.assertIn("r:igc:nasa", str(ik))



    def test_v22_merged_tools(self) -> None:
        import io
        from PIL import Image
        from app.exif_tool import inspect_and_strip_exif
        from app.domain_tool import normalize_domain
        from app.channels_tool import parse_public_channel_html
        im = Image.new("RGB", (32, 32), color=(200, 140, 120))
        ex = im.getexif(); ex[271] = "CamBrand"
        buf = io.BytesIO(); im.save(buf, format="JPEG", exif=ex.tobytes())
        info, clean = inspect_and_strip_exif(buf.getvalue())
        self.assertEqual(info["make"], "CamBrand")
        info2, _ = inspect_and_strip_exif(clean)
        self.assertEqual(info2["exif_count"], 0)
        self.assertEqual(normalize_domain("https://Example.com/a"), "example.com")
        posts = parse_public_channel_html("chan", '<div data-post="chan/7"><div class="tgme_widget_message_text">Hi</div></div>')
        self.assertEqual(posts[0]["post_id"], 7)


if __name__ == "__main__":
    unittest.main()
