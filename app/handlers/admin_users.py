from __future__ import annotations

import logging
from typing import Any

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from .. import services
from ..bracket import round_title
from ..config import Config
from ..filters import IsAdmin
from ..keyboards import cancel_kb, delete_participant_confirm_kb, user_view_kb
from ..media import send_image_item
from ..repositories import Repository
from ..states import AdminFlow
from ..stats import STATUS_LABELS
from ..utils import esc, fmt_dt, pct
from .helpers import NO_PREVIEW, edit_or_send

log = logging.getLogger(__name__)
router = Router(name="admin_users")
router.message.filter(F.chat.type == "private", IsAdmin())
router.callback_query.filter(IsAdmin())

PLACE_LABELS = {1: "🥇 1 место", 2: "🥈 2 место", 3: "🥉 3–4 место"}


def _participant_line(item: dict[str, Any]) -> str:
    username = f"@{item['username']}" if item["username"] else "без username"
    return (
        f"ID <code>{item['tg_id']}</code> · {username} · "
        f"{esc(item['full_name'])}"
    )


def _top_caption(entry: dict[str, Any]) -> str:
    image = entry["image"]
    label = PLACE_LABELS.get(int(entry["place"]), "🏅 Топ")
    return f"{label} · «{esc(image['title'])}» (ID {image['id']})"


async def _find_user(repo: Repository, raw: str) -> dict[str, Any] | None:
    raw = raw.strip()
    if not raw:
        return None
    if raw.startswith("@"):
        return await repo.users.get_by_username(raw[1:])
    if raw.isdigit():
        return await repo.users.get_by_tg(int(raw))
    return await repo.users.get_by_username(raw)


async def _top_entries(
    repo: Repository, tournament_id: int, user_id: int
) -> list[dict[str, Any]]:
    participation = await repo.participations.get(tournament_id, user_id)
    if participation is None or not participation["completed_at"]:
        return []
    return await services.user_top_places(repo, tournament_id, user_id)


async def _user_view_text(
    repo: Repository, config: Config, user: dict[str, Any]
) -> str:
    username = f"@{esc(user['username'])}" if user["username"] else "без username"
    status = "✅ участвует" if user["is_participant"] else "🚫 участие запрещено"
    lines = [
        "👤 <b>Участник</b>",
        "",
        f"Имя: {esc(user['full_name'])}",
        f"Username: {username}",
        f"Telegram ID: <code>{user['tg_id']}</code>",
        f"Зарегистрирован: {fmt_dt(user['registered_at'], config.tz)}",
        f"Статус: {status}",
    ]

    tournament = await repo.tournaments.current_survey()
    if tournament is None:
        lines.extend(["", "Опросов ещё не было."])
        return "\n".join(lines)

    done, total = await services.user_progress(repo, tournament["id"], user["id"])
    participation = await repo.participations.get(tournament["id"], user["id"])
    if participation is None:
        passed = "не начинал"
    elif participation["completed_at"]:
        passed = f"да ({fmt_dt(participation['completed_at'], config.tz)})"
    else:
        passed = "нет (в процессе)"
    lines.extend(
        [
            "",
            (
                f"🏆 Опрос #{tournament['id']} «{esc(tournament['name'])}» · "
                f"{STATUS_LABELS.get(tournament['status'], tournament['status'])}"
            ),
            f"Прошёл опрос: {passed}",
            f"Прогресс: {done} из {total} ({pct(done, total)})",
        ]
    )
    top = await _top_entries(repo, tournament["id"], user["id"])
    if top:
        lines.extend(["", "🏅 <b>Топ-4 участника</b>"])
        for entry in top:
            image = entry["image"]
            lines.append(
                f"{PLACE_LABELS.get(int(entry['place']), '🏅 Топ')} · "
                f"«{esc(image['title'])}» (ID {image['id']})"
            )
    elif participation is not None and not participation["completed_at"]:
        lines.append("Топ-4 появится после прохождения опроса.")
    return "\n".join(lines)


async def _reply_user(
    message: Message, repo: Repository, config: Config, user: dict[str, Any]
) -> None:
    tournament = await repo.tournaments.current_survey()
    if tournament is not None:
        for entry in await _top_entries(repo, tournament["id"], user["id"]):
            image = entry["image"]
            ok = await send_image_item(
                message.bot,
                message.chat.id,
                {
                    "file_id": image["file_id"],
                    "local_path": image["local_path"],
                    "is_document": image.get("is_document", 0),
                },
                caption=_top_caption(entry),
            )
            if not ok:
                await message.answer(_top_caption(entry))
    await message.answer(
        await _user_view_text(repo, config, user),
        reply_markup=user_view_kb(user),
        link_preview_options=NO_PREVIEW,
    )


async def _lookup_prompt(
    repo: Repository, config: Config
) -> tuple[str, list[dict[str, Any]]]:
    tournament = await repo.tournaments.current_survey()
    if tournament is None:
        return (
            (
                "Опросов ещё не было.\n"
                "Введите Telegram ID или @username участника.\n"
                "Например: <code>123456789</code> или <code>@username</code>."
            ),
            [],
        )
    passed = await repo.participations.completed_list(tournament["id"])
    if not passed:
        return (
            (
                f"В опросе «{esc(tournament['name'])}» (#{tournament['id']}) пока никто не прошёл опрос.\n\n"
                "Введите Telegram ID или @username участника.\n"
                "Например: <code>123456789</code> или <code>@username</code>."
            ),
            [],
        )
    lines = [
        f"👥 <b>Прошедшие опрос</b> · «{esc(tournament['name'])}» (#{tournament['id']})",
        "",
    ]
    items: list[dict[str, Any]] = []
    for index, item in enumerate(passed, start=1):
        lines.append(f"{index}. {_participant_line(item)}")
        items.append(
            {
                "user_id": int(item["user_id"]),
                "tg_id": int(item["tg_id"]),
                "username": item["username"],
                "full_name": item["full_name"],
            }
        )
    lines.extend(
        [
            "",
            "Напишите номер участника из списка или его Telegram ID / @username.",
        ]
    )
    return "\n".join(lines), items


@router.message(Command("user"))
async def cmd_user(message: Message, state: FSMContext, repo: Repository, config: Config) -> None:
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) > 1 and parts[1].strip():
        await state.clear()
        user = await _find_user(repo, parts[1])
        if user is None:
            await message.answer(
                "Участник не найден. Проверьте Telegram ID или @username."
            )
            return
        await _reply_user(message, repo, config, user)
        return
    text, items = await _lookup_prompt(repo, config)
    await state.set_state(AdminFlow.user_lookup)
    await state.update_data(lookup_items=items)
    await message.answer(
        text,
        reply_markup=cancel_kb(),
        link_preview_options=NO_PREVIEW,
    )


@router.callback_query(F.data == "adm:userfind")
async def cb_userfind(
    call: CallbackQuery, state: FSMContext, repo: Repository, config: Config
) -> None:
    text, items = await _lookup_prompt(repo, config)
    await state.set_state(AdminFlow.user_lookup)
    await state.update_data(lookup_items=items)
    await call.answer()
    await edit_or_send(call, text, cancel_kb())


@router.message(AdminFlow.user_lookup)
async def on_user_lookup(
    message: Message, state: FSMContext, repo: Repository, config: Config
) -> None:
    query = (message.text or "").strip()
    if not query:
        await message.answer("Введите номер из списка, Telegram ID или @username.")
        return
    data = await state.get_data()
    items = data.get("lookup_items") or []
    user: dict[str, Any] | None = None
    if query.isdigit() and items and 1 <= int(query) <= len(items):
        user = await repo.users.get_by_tg(int(items[int(query) - 1]["tg_id"]))
    if user is None:
        user = await _find_user(repo, query)
    if user is None:
        await message.answer(
            "Участник не найден. Введите номер из списка, другой ID/@username "
            "или нажмите «Отмена»."
        )
        return
    await state.clear()
    await _reply_user(message, repo, config, user)


@router.callback_query(F.data.startswith("adm:uhist:"))
async def cb_user_history(
    call: CallbackQuery, repo: Repository, config: Config
) -> None:
    try:
        user_id = int((call.data or "").split(":")[2])
    except (IndexError, ValueError):
        return
    user = await repo.users.get(user_id)
    if user is None:
        await call.answer("Участник не найден.", show_alert=True)
        return
    history = await repo.votes.user_history_all(user["id"])
    if not history:
        await call.answer("У этого участника пока нет ответов.", show_alert=True)
        return
    await call.answer("Отправляю полную историю…")

    lines = [
        "ПОЛНАЯ ИСТОРИЯ ОТВЕТОВ",
        "",
        f"Имя: {user['full_name']}",
        f"Username: @{user['username']}" if user["username"] else "Username: —",
        f"Telegram ID: {user['tg_id']}",
        f"Зарегистрирован: {fmt_dt(user['registered_at'], config.tz)}",
        f"Статус участия: {'участник' if user['is_participant'] else 'не участвует'}",
        f"Всего ответов: {len(history)}",
        "",
    ]
    for index, vote in enumerate(history, start=1):
        lines.append(
            f"[{index}] Турнир #{vote['tournament_id']} «{vote['tournament_name']}» · "
            f"Раунд {vote['round']} ({round_title(int(vote['round']), int(vote['tournament_rounds'] or 0))}) · "
            f"пара {vote['slot'] + 1} · {fmt_dt(vote['created_at'], config.tz)}"
        )
        lines.append(
            f"    «{vote['title1']}» (ID {vote['image1_id']}) vs "
            f"«{vote['title2']}» (ID {vote['image2_id']})"
        )
        lines.append(
            f"    Выбрано: «{vote['chosen_title']}» (ID {vote['chosen_image_id']})"
        )
        lines.append("")
    data = "\n".join(lines).encode("utf-8-sig")
    filename = f"user_{user['tg_id']}_answers.txt"
    await call.bot.send_document(
        call.from_user.id,
        document=BufferedInputFile(data, filename=filename),
        caption=f"📄 Полная история ответов {esc(user['full_name'])}",
    )


@router.callback_query(F.data.startswith("adm:utoggle:"))
async def cb_user_toggle(
    call: CallbackQuery, repo: Repository, config: Config
) -> None:
    try:
        user_id = int((call.data or "").split(":")[2])
    except (IndexError, ValueError):
        return
    user = await repo.users.get(user_id)
    if user is None:
        await call.answer("Участник не найден.", show_alert=True)
        return
    await repo.users.set_participant(user_id, not bool(user["is_participant"]))
    user = await repo.users.get(user_id)
    assert user is not None
    await call.answer(
        "Участие разрешено" if user["is_participant"] else "Участие запрещено"
    )
    await edit_or_send(
        call,
        await _user_view_text(repo, config, user),
        user_view_kb(user),
    )


# ------------------------------------------------------------------ /delete


@router.message(Command("delete"))
async def cmd_delete(
    message: Message, state: FSMContext, repo: Repository, config: Config
) -> None:
    await state.clear()
    tournament = await repo.tournaments.current_survey()
    if tournament is None:
        await message.answer("Опрос ещё не запускался — удалять некого.")
        return
    participants = await repo.participations.completed_list(tournament["id"])
    if not participants:
        await message.answer("Пока никто не прошёл опрос.")
        return
    lines = [
        f"🗑 <b>Прошедшие опрос</b> · «{esc(tournament['name'])}» (#{tournament['id']})",
        "",
    ]
    items: list[dict[str, Any]] = []
    for index, item in enumerate(participants, start=1):
        lines.append(f"{index}. {_participant_line(item)}")
        items.append(
            {
                "participation_id": int(item["participation_id"]),
                "user_id": int(item["user_id"]),
                "tg_id": int(item["tg_id"]),
                "username": item["username"],
                "full_name": item["full_name"],
            }
        )
    lines.extend(
        [
            "",
            (
                "Напишите номер участника, которого нужно удалить из прошедших. "
                "Он сможет пройти опрос заново."
            ),
        ]
    )
    await state.set_state(AdminFlow.delete_pick)
    await state.update_data(tournament_id=int(tournament["id"]), items=items)
    await message.answer(
        "\n".join(lines),
        reply_markup=cancel_kb(),
        link_preview_options=NO_PREVIEW,
    )


@router.message(AdminFlow.delete_pick)
async def on_delete_pick(
    message: Message, state: FSMContext, repo: Repository, config: Config
) -> None:
    data = await state.get_data()
    items = data.get("items") or []
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer(
            f"Введите номер от 1 до {len(items)} или нажмите «Отмена».",
            reply_markup=cancel_kb(),
        )
        return
    number = int(raw)
    if number < 1 or number > len(items):
        await message.answer(
            f"Нет такого номера. Введите от 1 до {len(items)}.",
            reply_markup=cancel_kb(),
        )
        return
    item = items[number - 1]
    tournament_id = int(data.get("tournament_id", 0))
    participation = await repo.participations.get_with_user(
        int(item["participation_id"])
    )
    if (
        participation is None
        or not participation["completed_at"]
        or int(participation["tournament_id"]) != tournament_id
    ):
        await state.clear()
        await message.answer("Этот участник уже не в списке прошедших.")
        return
    await state.clear()
    username = f"@{item['username']}" if item["username"] else "без username"
    await message.answer(
        "Удалить участника из прошедших?\n\n"
        f"<b>{esc(item['full_name'])}</b>\n"
        f"ID <code>{item['tg_id']}</code> · {username}\n\n"
        "Он сможет пройти опрос заново.",
        reply_markup=delete_participant_confirm_kb(int(item["participation_id"])),
        link_preview_options=NO_PREVIEW,
    )


@router.callback_query(F.data.startswith("adm:delok:"))
async def cb_delete_ok(
    call: CallbackQuery, repo: Repository, config: Config
) -> None:
    try:
        participation_id = int((call.data or "").split(":")[2])
    except (IndexError, ValueError):
        return
    participation = await repo.participations.get_with_user(participation_id)
    if participation is None or not participation["completed_at"]:
        await call.answer("Участник уже удалён.", show_alert=True)
        return
    removed = await services.delete_participant(
        repo, int(participation["tournament_id"]), int(participation["user_id"])
    )
    if not removed:
        await call.answer("Участник уже удалён.", show_alert=True)
        return
    await call.answer("Удалён")
    username = f"@{participation['username']}" if participation["username"] else "без username"
    await edit_or_send(
        call,
        "✅ Участник удалён из прошедших.\n\n"
        f"<b>{esc(participation['full_name'])}</b>\n"
        f"ID <code>{participation['tg_id']}</code> · {username}\n\n"
        "Он сможет пройти опрос заново.",
    )


@router.callback_query(F.data == "adm:delno")
async def cb_delete_no(call: CallbackQuery) -> None:
    await call.answer("Отменено")
    await edit_or_send(call, "Удаление отменено.")
