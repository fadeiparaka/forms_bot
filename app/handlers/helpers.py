from __future__ import annotations

import logging

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
)

from .. import texts
from ..config import Config
from ..keyboards import admin_menu_kb
from ..repositories import Repository
from ..stats import build_stats

log = logging.getLogger(__name__)

NO_PREVIEW = LinkPreviewOptions(is_disabled=True)


async def admin_tournament(repo: Repository, tg_id: int) -> dict | None:
    """Опрос, открытый у администратора в панели (или активный/последний)."""
    selected_id = await repo.admin_state.get_tournament_id(tg_id)
    tournament = (
        await repo.tournaments.get(selected_id) if selected_id is not None else None
    )
    if tournament is None:
        tournament = await repo.tournaments.active() or await repo.tournaments.latest()
        if tournament is not None:
            await repo.admin_state.set_tournament_id(tg_id, int(tournament["id"]))
    return tournament


async def panel_payload(
    repo: Repository, config: Config, tg_id: int
) -> tuple[str, InlineKeyboardMarkup]:
    tournament = await admin_tournament(repo, tg_id)
    active = await repo.tournaments.active()
    stats = await build_stats(repo, tournament["id"]) if tournament else None
    summary = stats["summary"] if stats else None
    text = texts.admin_panel_text(tournament, active, stats, config.tz)
    keyboard = admin_menu_kb(
        tournament, summary, int(active["id"]) if active is not None else None
    )
    return text, keyboard


async def send_panel(message: Message, repo: Repository, config: Config) -> None:
    tg_id = message.from_user.id if message.from_user else message.chat.id
    text, keyboard = await panel_payload(repo, config, tg_id)
    await message.answer(text, reply_markup=keyboard, link_preview_options=NO_PREVIEW)


async def edit_or_send(
    call: CallbackQuery,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    if call.message is None:
        await call.bot.send_message(
            call.from_user.id, text, reply_markup=reply_markup, link_preview_options=NO_PREVIEW
        )
        return
    try:
        await call.message.edit_text(
            text, reply_markup=reply_markup, link_preview_options=NO_PREVIEW
        )
        return
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return
    except TelegramAPIError as exc:
        log.debug("Не удалось изменить сообщение: %s", exc)
    try:
        await call.message.delete()
    except TelegramAPIError:
        pass
    await call.bot.send_message(
        call.from_user.id, text, reply_markup=reply_markup, link_preview_options=NO_PREVIEW
    )


async def show_panel(call: CallbackQuery, repo: Repository, config: Config) -> None:
    text, keyboard = await panel_payload(repo, config, call.from_user.id)
    await edit_or_send(call, text, keyboard)
