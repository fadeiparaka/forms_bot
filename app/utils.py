from __future__ import annotations

import html
from datetime import UTC, datetime
from zoneinfo import ZoneInfo


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def fmt_dt(value: str | None, tz: ZoneInfo) -> str:
    dt = parse_iso(value)
    return dt.astimezone(tz).strftime("%d.%m.%Y %H:%M") if dt else "—"


def esc(value: object) -> str:
    return html.escape(str(value), quote=False)


def pct(part: int, total: int) -> str:
    if total <= 0:
        return "—"
    return f"{part * 100 / total:.0f}%"


def plural_ru(number: int, one: str, few: str, many: str) -> str:
    n = abs(number) % 100
    if 11 <= n <= 14:
        return many
    n %= 10
    if n == 1:
        return one
    if 2 <= n <= 4:
        return few
    return many


def split_text(text: str, limit: int = 3900) -> list[str]:
    """Разбивает текст на части по границам строк."""
    if len(text) <= limit:
        return [text]
    parts: list[str] = []
    current = ""
    for line in text.split("\n"):
        while len(line) > limit:
            if current:
                parts.append(current)
                current = ""
            parts.append(line[:limit])
            line = line[limit:]
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit:
            parts.append(current)
            current = line
        else:
            current = candidate
    if current:
        parts.append(current)
    return parts


def normalize_username(value: str | None) -> str | None:
    if not value:
        return None
    value = value.strip().lstrip("@")
    return value or None
