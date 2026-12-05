from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv(path: Path = Path(".env")) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        os.environ.setdefault(k, v)


@dataclass(frozen=True, slots=True)
class RadarConfig:
    api_id: int
    api_hash: str
    watcher_session: str
    bot_token: str
    owner_ids: tuple[int, ...]
    panel_token: str
    panel_host: str = "0.0.0.0"
    panel_port: int = 8090
    panel_public_url: str = ""
    db_path: str = "data/radar.db"
    profile_poll_seconds: int = 300
    tz_offset_minutes: int = 210  # Tehran UTC+3:30
    ig_poll_seconds: int = 600

    def is_owner(self, user_id: int | None) -> bool:
        return bool(user_id and int(user_id) in self.owner_ids)

    @classmethod
    def load(cls, *, require_credentials: bool = True) -> "RadarConfig":
        _load_dotenv()
        owners = tuple(
            int(x.strip())
            for x in os.getenv("OWNER_IDS", "").split(",")
            if x.strip().lstrip("-").isdigit()
        )
        cfg = cls(
            api_id=int(os.getenv("API_ID", "0") or "0"),
            api_hash=os.getenv("API_HASH", "").strip(),
            watcher_session=os.getenv("WATCHER_SESSION", "").strip() or os.getenv("ASSISTANT_SESSION", "").strip(),
            bot_token=os.getenv("BOT_TOKEN", "").strip(),
            owner_ids=owners,
            panel_token=os.getenv("PANEL_TOKEN", "").strip(),
            panel_host=os.getenv("PANEL_HOST", "0.0.0.0").strip(),
            panel_port=int(os.getenv("PORT") or os.getenv("PANEL_PORT") or "8090"),
            panel_public_url=os.getenv("PANEL_PUBLIC_URL", "").strip(),
            db_path=os.getenv("DB_PATH", "data/radar.db").strip(),
            profile_poll_seconds=max(60, int(os.getenv("PROFILE_POLL_SECONDS", "300") or "300")),
            tz_offset_minutes=int(os.getenv("TZ_OFFSET_MINUTES", "210") or "210"),
            ig_poll_seconds=max(180, int(os.getenv("IG_POLL_SECONDS", "600") or "600")),
        )
        if require_credentials:
            missing = [
                k for k, v in [
                    ("API_ID", cfg.api_id),
                    ("API_HASH", cfg.api_hash),
                    ("WATCHER_SESSION", cfg.watcher_session),
                    ("BOT_TOKEN", cfg.bot_token),
                    ("OWNER_IDS", cfg.owner_ids),
                ] if not v
            ]
            if missing:
                raise RuntimeError(f"Missing required .env keys: {', '.join(missing)}")
        return cfg
