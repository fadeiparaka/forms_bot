from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _resolve_path(raw: str, default: Path) -> Path:
    value = (raw or "").strip()
    path = Path(value).expanduser() if value else default
    if not path.is_absolute():
        path = BASE_DIR / path
    return path


def _parse_admin_ids(raw: str) -> frozenset[int]:
    result: set[int] = set()
    for chunk in raw.replace(";", ",").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            result.add(int(chunk))
        except ValueError as exc:
            raise SystemExit(f"ADMIN_IDS: «{chunk}» не является числом.") from exc
    return frozenset(result)


@dataclass(frozen=True)
class Config:
    bot_token: str
    admin_ids: frozenset[int]
    db_path: Path
    images_dir: Path
    backups_dir: Path
    backup_interval_minutes: int
    backup_keep: int
    timezone: str
    log_level: str

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


def load_config() -> Config:
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit(
            "Не задан BOT_TOKEN. Скопируйте .env.example в .env и укажите токен от @BotFather."
        )

    admin_ids = _parse_admin_ids(os.getenv("ADMIN_IDS", ""))
    if not admin_ids:
        raise SystemExit(
            "Не задан ADMIN_IDS. Укажите хотя бы один Telegram ID в .env (например, ADMIN_IDS=123456789)."
        )

    try:
        interval = max(1, int(os.getenv("BACKUP_INTERVAL_MINUTES", "30")))
        keep = max(1, int(os.getenv("BACKUP_KEEP", "10")))
    except ValueError as exc:
        raise SystemExit("BACKUP_INTERVAL_MINUTES и BACKUP_KEEP должны быть целыми числами.") from exc

    timezone = os.getenv("TIMEZONE", "Europe/Moscow").strip() or "Europe/Moscow"
    try:
        ZoneInfo(timezone)
    except ZoneInfoNotFoundError as exc:
        raise SystemExit(f"Неизвестный часовой пояс: {timezone}") from exc

    log_level = os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO"

    return Config(
        bot_token=token,
        admin_ids=admin_ids,
        db_path=_resolve_path(os.getenv("DB_PATH", ""), BASE_DIR / "data" / "tournament.sqlite3"),
        images_dir=_resolve_path(os.getenv("IMAGES_DIR", ""), BASE_DIR / "data" / "images"),
        backups_dir=_resolve_path(os.getenv("BACKUPS_DIR", ""), BASE_DIR / "data" / "backups"),
        backup_interval_minutes=interval,
        backup_keep=keep,
        timezone=timezone,
        log_level=log_level,
    )
