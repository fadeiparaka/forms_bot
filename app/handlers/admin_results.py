from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from ..config import Config
from ..filters import IsAdmin
from ..repositories import Repository
from ..results import send_export, send_results

router = Router(name="admin_results")
router.message.filter(F.chat.type == "private", IsAdmin())
router.callback_query.filter(IsAdmin())


@router.message(Command("results"))
async def cmd_results(message: Message, repo: Repository, config: Config) -> None:
    tournament = await repo.tournaments.current_survey()
    if tournament is None:
        await message.answer("Турниров ещё не было — результатов пока нет.")
        return
    await send_results(message.bot, message.chat.id, repo, config, tournament["id"])


@router.message(Command("export"))
async def cmd_export(message: Message, repo: Repository, config: Config) -> None:
    tournament = await repo.tournaments.current_survey()
    if tournament is None:
        await message.answer("Турниров ещё не было — экспортировать нечего.")
        return
    await send_export(message.bot, message.chat.id, repo, config, tournament["id"])


@router.callback_query(F.data.startswith("adm:res:"))
async def cb_results(call: CallbackQuery, repo: Repository, config: Config) -> None:
    try:
        tournament_id = int((call.data or "").split(":")[2])
    except (IndexError, ValueError):
        return
    tournament = await repo.tournaments.get(tournament_id)
    if tournament is None or tournament["status"] == "draft":
        await call.answer("У турнира пока нет результатов.", show_alert=True)
        return
    await call.answer("Отправляю результаты…")
    await send_results(call.bot, call.from_user.id, repo, config, tournament_id)


@router.callback_query(F.data.startswith("adm:exp:"))
async def cb_export(call: CallbackQuery, repo: Repository, config: Config) -> None:
    try:
        tournament_id = int((call.data or "").split(":")[2])
    except (IndexError, ValueError):
        return
    tournament = await repo.tournaments.get(tournament_id)
    if tournament is None or tournament["status"] == "draft":
        await call.answer("Экспортировать пока нечего.", show_alert=True)
        return
    await call.answer("Формирую CSV…")
    await send_export(call.bot, call.from_user.id, repo, config, tournament_id)
