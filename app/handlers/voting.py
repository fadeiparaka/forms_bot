from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, FSInputFile, InputMediaPhoto, Message

from .. import services, texts
from ..config import Config
from ..keyboards import vote_kb
from ..repositories import Repository
from ..services import TournamentError
from ..utils import esc

log = logging.getLogger(__name__)
router = Router(name="voting")

_user_locks: dict[int, asyncio.Lock] = {}


def _lock_for(tg_id: int) -> asyncio.Lock:
    lock = _user_locks.get(tg_id)
    if lock is None:
        lock = asyncio.Lock()
        _user_locks[tg_id] = lock
    return lock


async def clear_chat_messages(bot: Bot, repo: Repository, chat_id: int) -> None:
    """Удаляет предыдущие сообщения бота в этом чате."""
    ids = await repo.ui.get_ids(chat_id)
    for message_id in ids:
        try:
            await bot.delete_message(chat_id, message_id)
        except TelegramAPIError:
            pass
    if ids:
        await repo.ui.clear(chat_id)


async def _track_last(repo: Repository, chat_id: int, message_ids: list[int]) -> None:
    await repo.ui.set_ids(chat_id, message_ids)


async def _delete_message(message: Message | None) -> None:
    if message is None:
        return
    try:
        await message.delete()
    except TelegramAPIError:
        pass


async def _send_message(bot: Bot, chat_id: int, text: str) -> int:
    sent = await bot.send_message(chat_id, text)
    return int(sent.message_id)


async def _send_pair_images(bot: Bot, chat_id: int, match: dict) -> list[int]:
    primary = []
    if match.get("file1") and not match.get("is_document1"):
        primary.append(InputMediaPhoto(media=match["file1"]))
    if match.get("file2") and not match.get("is_document2"):
        primary.append(InputMediaPhoto(media=match["file2"]))
    if len(primary) == 2:
        try:
            sent = await bot.send_media_group(chat_id=chat_id, media=primary)
            return [item.message_id for item in sent]
        except TelegramAPIError as exc:
            log.warning("Не удалось отправить пару по file_id: %s", exc)

    local = []
    for key in ("path1", "path2"):
        path = match.get(key)
        if path and Path(path).is_file():
            local.append(InputMediaPhoto(media=FSInputFile(path)))
    if len(local) == 2:
        try:
            sent = await bot.send_media_group(chat_id=chat_id, media=local)
            return [item.message_id for item in sent]
        except TelegramAPIError as exc:
            log.warning("Не удалось отправить пару из локальных файлов: %s", exc)

    # Последний вариант — два отдельных сообщения.
    message_ids: list[int] = []
    for file_key, path_key, doc_key in (
        ("file1", "path1", "is_document1"),
        ("file2", "path2", "is_document2"),
    ):
        path = match.get(path_key)
        if path and Path(path).is_file():
            sent = await bot.send_photo(chat_id=chat_id, photo=FSInputFile(path))
            message_ids.append(sent.message_id)
            continue
        file_id = match.get(file_key)
        if not file_id:
            continue
        if match.get(doc_key):
            sent = await bot.send_document(chat_id=chat_id, document=file_id)
        else:
            sent = await bot.send_photo(chat_id=chat_id, photo=file_id)
        message_ids.append(sent.message_id)
    if len(message_ids) != 2:
        raise RuntimeError("Не удалось отправить изображения пары")
    return message_ids


async def _send_prize_image(
    bot: Bot,
    chat_id: int,
    *,
    file_id: str | None,
    local_path: str | None,
    is_document: bool,
    caption: str | None,
) -> int | None:
    has_local = bool(local_path and Path(local_path).is_file())
    if file_id and not is_document:
        try:
            sent = await bot.send_photo(chat_id=chat_id, photo=file_id, caption=caption)
            return int(sent.message_id)
        except TelegramAPIError as exc:
            log.warning("Не удалось отправить награду по file_id: %s", exc)
    if has_local:
        try:
            sent = await bot.send_photo(
                chat_id=chat_id, photo=FSInputFile(local_path), caption=caption
            )
            return int(sent.message_id)
        except TelegramAPIError as exc:
            log.warning("Не удалось отправить награду из файла: %s", exc)
    if file_id and is_document:
        try:
            sent = await bot.send_document(
                chat_id=chat_id, document=file_id, caption=caption
            )
            return int(sent.message_id)
        except TelegramAPIError as exc:
            log.warning("Не удалось отправить награду документом: %s", exc)
    return None


async def send_reward(
    bot: Bot, repo: Repository, tournament: dict, chat_id: int
) -> None:
    """Финальное сообщение участника: только его награда (текст и/или картинка)."""
    await clear_chat_messages(bot, repo, chat_id)
    text = (tournament.get("prize") or "").strip()
    file_id = tournament.get("prize_image_file_id")
    local_path = tournament.get("prize_image_local_path")
    is_document = bool(tournament.get("prize_image_is_document"))
    caption = esc(text) if text else None
    message_id: int | None = None
    if file_id or (local_path and Path(local_path).is_file()):
        message_id = await _send_prize_image(
            bot,
            chat_id,
            file_id=file_id,
            local_path=local_path,
            is_document=is_document,
            caption=caption,
        )
    if message_id is None:
        message_id = await _send_message(bot, chat_id, caption or "Спасибо!")
    await _track_last(repo, chat_id, [message_id])


async def deliver_survey(
    bot: Bot,
    repo: Repository,
    tournament: dict,
    user: dict,
    chat_id: int,
    *,
    include_description: bool,
) -> None:
    """Показывает описание (если нужно) и следующую пару либо награду."""
    await clear_chat_messages(bot, repo, chat_id)
    tracked: list[int] = []
    if include_description:
        description = (tournament.get("description") or "").strip()
        if description:
            tracked.append(
                await _send_message(bot, chat_id, texts.description_text(description))
            )

    match = await repo.matches.next_for_user(tournament["id"], user["id"])
    if match is None:
        try:
            advanced = await services.advance_user_round(repo, tournament["id"], user["id"])
        except TournamentError:
            advanced = {"completed": False}
        if advanced.get("completed"):
            await send_reward(bot, repo, tournament, chat_id)
            return
        match = await repo.matches.next_for_user(tournament["id"], user["id"])

    if match is None:
        tracked.append(
            await _send_message(
                bot, chat_id, texts.survey_unavailable_text(tournament["status"])
            )
        )
        await _track_last(repo, chat_id, tracked)
        return

    details = await repo.matches.get_with_images(match["id"])
    if details is None:
        tracked.append(
            await _send_message(
                bot, chat_id, "Не удалось загрузить пару. Попробуйте позже."
            )
        )
        await _track_last(repo, chat_id, tracked)
        return

    try:
        message_ids = await _send_pair_images(bot, chat_id, details)
    except (TelegramAPIError, RuntimeError):
        log.exception("Не удалось отправить изображения пары %s", match["id"])
        message_ids = []
    if not message_ids:
        tracked.append(
            await _send_message(
                bot, chat_id, texts.survey_unavailable_text(tournament["status"])
            )
        )
        await _track_last(repo, chat_id, tracked)
        return

    done, total = await services.user_progress(repo, tournament["id"], user["id"])
    remaining = max(total - done, 1)
    prompt = await bot.send_message(
        chat_id,
        texts.pair_text(remaining),
        reply_markup=vote_kb(match["id"]),
    )
    message_ids.append(int(prompt.message_id))
    await _track_last(repo, chat_id, tracked + message_ids)


async def _clear_and_delete(bot: Bot, repo: Repository, chat_id: int, message: Message | None) -> None:
    await clear_chat_messages(bot, repo, chat_id)
    await _delete_message(message)


@router.callback_query(F.data == "u:begin")
async def cb_begin(call: CallbackQuery, repo: Repository, config: Config) -> None:
    if call.from_user is None:
        return
    tg_id = call.from_user.id
    async with _lock_for(tg_id):
        user = await repo.users.get_by_tg(tg_id)
        if user is None:
            await call.answer("Сначала отправьте /start.", show_alert=True)
            return
        with suppress(TelegramAPIError):
            await call.answer()

        await _clear_and_delete(call.bot, repo, tg_id, call.message)

        if not user["is_participant"]:
            message_id = await _send_message(call.bot, tg_id, texts.not_participant_text())
            await _track_last(repo, tg_id, [message_id])
            return

        # Участники всегда проходят только тот опрос, который сейчас активен.
        tournament = await repo.tournaments.active()
        if tournament is None:
            latest = await repo.tournaments.latest()
            if latest is not None and latest["status"] == "finished":
                participation = await repo.participations.get(latest["id"], user["id"])
                if participation is not None and participation["completed_at"]:
                    await send_reward(call.bot, repo, latest, tg_id)
                    return
            status = latest["status"] if latest is not None else None
            message_id = await _send_message(
                call.bot, tg_id, texts.survey_unavailable_text(status)
            )
            await _track_last(repo, tg_id, [message_id])
            return

        participation = await repo.participations.get(tournament["id"], user["id"])
        if participation is not None and participation["completed_at"]:
            await send_reward(call.bot, repo, tournament, tg_id)
            return

        try:
            info = await services.ensure_participation(repo, tournament["id"], user["id"])
        except TournamentError as exc:
            message_id = await _send_message(call.bot, tg_id, esc(str(exc)))
            await _track_last(repo, tg_id, [message_id])
            return

        participation = info["participation"]
        if participation["completed_at"]:
            await send_reward(call.bot, repo, tournament, tg_id)
            return

        await deliver_survey(
            call.bot,
            repo,
            tournament,
            user,
            tg_id,
            include_description=bool(info["created"]),
        )


@router.callback_query(F.data.startswith("u:v:"))
async def cb_vote(call: CallbackQuery, repo: Repository, config: Config) -> None:
    if call.from_user is None:
        return
    try:
        _, _, raw_match, raw_choice = (call.data or "").split(":")
        match_id, choice = int(raw_match), int(raw_choice)
    except (ValueError, TypeError):
        await call.answer("Некорректная кнопка.")
        return

    tg_id = call.from_user.id
    async with _lock_for(tg_id):
        user = await repo.users.get_by_tg(tg_id)
        if user is None:
            await call.answer("Сначала отправьте /start.", show_alert=True)
            return

        result = await services.cast_vote(
            repo,
            match_id=match_id,
            tg_id=tg_id,
            choice=choice,
        )
        status = result["status"]

        if status == "ok":
            with suppress(TelegramAPIError):
                await call.answer("✅")
            await _clear_and_delete(call.bot, repo, tg_id, call.message)
            tournament_id = int(result["tournament_id"])
            try:
                advanced = await services.advance_user_round(
                    repo, tournament_id, user["id"]
                )
            except TournamentError:
                advanced = {"completed": False}
            tournament = await repo.tournaments.get(tournament_id)
            if tournament is None:
                return
            if advanced.get("completed"):
                await send_reward(call.bot, repo, tournament, tg_id)
                return
            if tournament["status"] != "active":
                message_id = await _send_message(
                    call.bot, tg_id, texts.survey_unavailable_text(tournament["status"])
                )
                await _track_last(repo, tg_id, [message_id])
                return
            await deliver_survey(
                call.bot,
                repo,
                tournament,
                user,
                tg_id,
                include_description=False,
            )
            return

        if status == "duplicate":
            with suppress(TelegramAPIError):
                await call.answer("Вы уже ответили на эту пару.")
            await _delete_message(call.message)
            return

        if status == "not_participant":
            with suppress(TelegramAPIError):
                await call.answer("Вы не участвуете в опросе.", show_alert=True)
            return

        if status == "paused":
            with suppress(TelegramAPIError):
                await call.answer("Опрос приостановлен администратором.", show_alert=True)
            return

        if status == "not_registered":
            with suppress(TelegramAPIError):
                await call.answer("Сначала отправьте /start.", show_alert=True)
            return

        with suppress(TelegramAPIError):
            await call.answer("Эта пара уже недоступна.", show_alert=True)
        await _delete_message(call.message)
