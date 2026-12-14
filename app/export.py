from __future__ import annotations

import csv
import io
from datetime import datetime
from zoneinfo import ZoneInfo

from .repositories import Repository
from .stats import build_stats, fmt_percent


async def build_csv(
    repo: Repository, tournament_id: int, tz: ZoneInfo
) -> tuple[bytes, str] | None:
    """Собирает CSV (UTF-8 BOM) с участниками, голосами и статистикой изображений."""
    stats = await build_stats(repo, tournament_id)
    if stats is None:
        return None
    tournament = stats["tournament"]
    summary = stats["summary"]
    votes_rows = await repo.votes.all_with_users(tournament_id)

    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)

    writer.writerow(["РАЗДЕЛ 1. УЧАСТНИКИ И ИСТОРИЯ ОТВЕТОВ"])
    writer.writerow(
        [
            "Telegram ID",
            "Username",
            "Имя",
            "Дата регистрации",
            "Участие разрешено",
            "Начал опрос",
            "Прошёл опрос",
            "Дата прохождения",
            "ID голоса",
            "ID пары",
            "Раунд",
            "ID картинки 1",
            "Картинка 1",
            "ID картинки 2",
            "Картинка 2",
            "ID выбранной картинки",
            "Выбранная картинка",
            "Дата и время голоса",
        ]
    )
    for row in votes_rows:
        has_vote = row["vote_id"] is not None
        round_no = row["round"]
        writer.writerow(
            [
                row["tg_id"],
                f"@{row['username']}" if row["username"] else "",
                row["full_name"],
                _fmt(row["registered_at"], tz),
                "да" if row["is_participant"] else "нет",
                _fmt(row["started_at"], tz) if row["started_at"] else "",
                "да" if row["completed_at"] else "нет",
                _fmt(row["completed_at"], tz) if row["completed_at"] else "",
                row["vote_id"] if has_vote else "",
                row["match_id"] if has_vote else "",
                f"Раунд {round_no}" if has_vote and round_no else "",
                row["image1_id"] if has_vote else "",
                row["title1"] if has_vote else "",
                row["image2_id"] if has_vote else "",
                row["title2"] if has_vote else "",
                row["chosen_image_id"] if has_vote else "",
                row["chosen_title"] if has_vote else "",
                _fmt(row["voted_at"], tz) if has_vote else "",
            ]
        )

    writer.writerow([])
    writer.writerow(["РАЗДЕЛ 2. СТАТИСТИКА ИЗОБРАЖЕНИЙ"])
    writer.writerow(
        [
            "ID",
            "Название",
            "1 место",
            "2 место",
            "3–4 место",
            "Побед в парах",
            "Поражений в парах",
            "Всего показов",
            "Процент побед в парах",
        ]
    )
    for item in stats["ranking"]:
        writer.writerow(
            [
                item["id"],
                item["title"],
                item.get("first", 0),
                item.get("second", 0),
                item.get("third", 0),
                item["wins"],
                item["losses"],
                item["total"],
                fmt_percent(item["percent"]) if item["percent"] is not None else "",
            ]
        )

    writer.writerow([])
    writer.writerow(["РАЗДЕЛ 3. ОБЩАЯ СТАТИСТИКА ОПРОСА"])
    summary_rows = [
        ("Турнир", f"#{tournament['id']} {tournament['name']}"),
        ("Статус", summary["status_label"]),
        ("Описание", tournament.get("description") or ""),
        ("Награда", tournament.get("prize") or ""),
        ("Изображений", summary["images"]),
        ("Участников", summary["participants"]),
        ("Начали опрос", summary["started"]),
        ("Прошли опрос", summary["completed"]),
        ("Проголосовало участников", summary["voters"]),
        ("Голосов", summary["votes"]),
        ("Пар в сетке одного участника (N-1)", summary["matches_planned"]),
        ("Раундов", summary["rounds"]),
        ("Дата экспорта", datetime.now(tz).strftime("%d.%m.%Y %H:%M:%S")),
    ]
    for key, value in summary_rows:
        writer.writerow([key, value])

    filename = f"tournament_{tournament_id}_{datetime.now(tz).strftime('%Y%m%d-%H%M%S')}.csv"
    return buffer.getvalue().encode("utf-8-sig"), filename


def _fmt(value: str | None, tz: ZoneInfo) -> str:
    from .utils import fmt_dt

    return fmt_dt(value, tz)
