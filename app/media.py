from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import FSInputFile, InlineKeyboardMarkup

log = logging.getLogger(__name__)


async def send_photo_safe(
    bot: Bot,
    chat_id: int,
    *,
    file_id: str | None,
    local_path: str | None,
    caption: str | None = None,
    reply_markup: InlineKeyboardMarkup | None = None,
    is_document: bool = False,
) -> bool:
    """Отправляет фото по file_id, при ошибке — из локальной копии, иначе текстом.

    file_id документа (PNG, отправленного файлом) нельзя использовать как фото,
    поэтому для таких изображений сразу берём локальную копию.
    """
    if file_id and not is_document:
        try:
            await bot.send_photo(
                chat_id, photo=file_id, caption=caption, reply_markup=reply_markup
            )
            return True
        except TelegramAPIError as exc:
            log.warning("Не удалось отправить фото по file_id: %s", exc)
    if local_path and Path(local_path).is_file():
        try:
            await bot.send_photo(
                chat_id,
                photo=FSInputFile(local_path),
                caption=caption,
                reply_markup=reply_markup,
            )
            return True
        except TelegramAPIError as exc:
            log.warning("Не удалось отправить локальное фото %s: %s", local_path, exc)
    if caption:
        await bot.send_message(chat_id, caption, reply_markup=reply_markup)
    return False


async def send_image_item(
    bot: Bot,
    chat_id: int,
    item: dict[str, Any],
    *,
    caption: str | None = None,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> bool:
    return await send_photo_safe(
        bot,
        chat_id,
        file_id=item.get("file_id"),
        local_path=item.get("local_path") or item.get("path"),
        caption=caption,
        reply_markup=reply_markup,
        is_document=bool(item.get("is_document")),
    )
