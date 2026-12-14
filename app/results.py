from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BufferedInputFile, FSInputFile, InputMediaPhoto

from . import texts
from .config import Config
from .export import build_csv
from .media import send_image_item
from .repositories import Repository
from .stats import build_stats
from .utils import esc

log = logging.getLogger(__name__)


def _placement_key(item: dict[str, Any]) -> tuple[int, int, int]:
    return (
        int(item.get("first", 0)),
        int(item.get("second", 0)),
        int(item.get("third", 0)),
    )


def select_result_images(
    ranking: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], str]:
    """Возвращает картинки для показа перед текстом и режим подписей.

    Режим "places" — явные победитель, 2 место и 3 место (до 3 картинок).
    Режим "top" — явных мест нет (есть равенство по медалям), показываем до 5 лидеров.
    """
    eligible = [item for item in ranking if int(item["total"]) > 0]
    if not eligible:
        return [], "places"
    keys = [_placement_key(item) for item in eligible[:4]]
    limit = 3 if len(eligible) <= 3 else 4
    clear = all(keys[i] > keys[i + 1] for i in range(len(keys[:limit]) - 1))
    if clear:
        return eligible[:3], "places"
    return eligible[:5], "top"


def _image_caption(item: dict[str, Any], title: str) -> str:
    return (
        f"{title}\n"
        f"«{esc(item['title'])}» · ID {item['id']}\n"
        f"1 место: {item.get('first', 0)} · 2 место: {item.get('second', 0)} · "
        f"3–4 место: {item.get('third', 0)}"
    )


def _result_image_entries(
    images: list[dict[str, Any]], mode: str
) -> list[tuple[dict[str, Any], str]]:
    place_titles = {
        0: "🥇 Победитель",
        1: "🥈 2 место",
        2: "🥉 3 место",
    }
    entries: list[tuple[dict[str, Any], str]] = []
    for index, item in enumerate(images):
        if mode == "top":
            title = f"🏅 Топ-{index + 1}"
        else:
            title = place_titles.get(index, f"🏅 Топ-{index + 1}")
        entries.append((item, _image_caption(item, title)))
    return entries


async def _send_image_group(
    bot: Bot, chat_id: int, entries: list[tuple[dict[str, Any], str]]
) -> bool:
    media: list[InputMediaPhoto] = []
    for item, caption in entries:
        path = item.get("local_path")
        if path and Path(path).is_file():
            media.append(
                InputMediaPhoto(
                    media=FSInputFile(path), caption=caption, parse_mode="HTML"
                )
            )
        elif item.get("file_id") and not item.get("is_document"):
            media.append(
                InputMediaPhoto(
                    media=item["file_id"], caption=caption, parse_mode="HTML"
                )
            )
        else:
            return False
    if not media:
        return True
    try:
        await bot.send_media_group(chat_id=chat_id, media=media)
        return True
    except TelegramAPIError as exc:
        log.warning("Не удалось отправить группу картинок результатов: %s", exc)
        return False


async def send_result_images(
    bot: Bot, chat_id: int, stats: dict[str, Any]
) -> None:
    images, mode = select_result_images(stats["ranking"])
    if not images:
        return
    entries = _result_image_entries(images, mode)
    if await _send_image_group(bot, chat_id, entries):
        return
    for item, caption in entries:
        ok = await send_image_item(bot, chat_id, item, caption=caption)
        if not ok:
            await bot.send_message(chat_id, caption)


async def send_results(
    bot: Bot, chat_id: int, repo: Repository, config: Config, tournament_id: int
) -> bool:
    stats = await build_stats(repo, tournament_id)
    if stats is None:
        await bot.send_message(chat_id, "Турнир не найден.")
        return False
    tournament = stats["tournament"]
    if tournament["status"] == "draft":
        await bot.send_message(
            chat_id,
            f"Опрос #{tournament_id} ещё не запускался — результатов пока нет.",
        )
        return False

    # Сначала картинки лидеров, затем текстовые результаты.
    await send_result_images(bot, chat_id, stats)
    for chunk in texts.build_results_messages(stats):
        await bot.send_message(chat_id, chunk)

    return True


async def send_export(
    bot: Bot, chat_id: int, repo: Repository, config: Config, tournament_id: int
) -> bool:
    tournament = await repo.tournaments.get(tournament_id)
    if tournament is None:
        await bot.send_message(chat_id, "Турнир не найден.")
        return False
    if tournament["status"] == "draft":
        await bot.send_message(
            chat_id, f"Опрос #{tournament_id} ещё не запускался — экспортировать нечего."
        )
        return False
    result = await build_csv(repo, tournament_id, config.tz)
    if result is None:
        await bot.send_message(chat_id, "Турнир не найден.")
        return False
    data, filename = result
    await bot.send_document(
        chat_id,
        document=BufferedInputFile(data, filename=filename),
        caption=(
            f"📤 Экспорт опроса #{tournament_id} «{esc(tournament['name'])}»\n"
            "CSV, кодировка UTF-8 BOM (Excel / Google Sheets)."
        ),
    )
    return True
