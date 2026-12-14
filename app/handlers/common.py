from __future__ import annotations

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import CommandStart
from aiogram.types import CallbackQuery, Message

from .. import texts
from ..config import Config
from ..keyboards import begin_kb
from ..repositories import Repository
from .helpers import NO_PREVIEW
from .voting import clear_chat_messages

router = Router(name="common")
router.message.filter(F.chat.type == "private")

fallback_router = Router(name="fallback")


@router.message(CommandStart())
async def cmd_start(message: Message, repo: Repository, config: Config) -> None:
    from_user = message.from_user
    if from_user is None:
        return
    user = await repo.users.register(
        from_user.id, from_user.username, from_user.full_name or str(from_user.id)
    )
    await clear_chat_messages(message.bot, repo, message.chat.id)
    sent = await message.answer(
        texts.welcome_text(user["full_name"]),
        reply_markup=begin_kb(),
        link_preview_options=NO_PREVIEW,
    )
    await repo.ui.set_ids(message.chat.id, [sent.message_id])


@fallback_router.callback_query()
async def stale_callback(call: CallbackQuery) -> None:
    try:
        await call.answer("Кнопка недоступна. Отправьте /start.", show_alert=False)
    except TelegramAPIError:
        pass
