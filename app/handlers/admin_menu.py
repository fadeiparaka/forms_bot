from __future__ import annotations

import logging
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from .. import services, texts
from ..config import Config
from ..filters import IsAdmin
from ..keyboards import (
    all_tournaments_kb,
    cancel_kb,
    create_skip_kb,
    finish_confirm_kb,
    progress_kb,
    results_list_kb,
    start_confirm_kb,
)
from ..repositories import Repository
from ..results import send_export, send_results
from ..services import TournamentError
from ..states import AdminFlow
from ..stats import build_stats
from ..utils import esc
from .helpers import (
    NO_PREVIEW,
    admin_tournament,
    edit_or_send,
    send_panel,
    show_panel,
)

log = logging.getLogger(__name__)
router = Router(name="admin_menu")
router.message.filter(F.chat.type == "private", IsAdmin())
router.callback_query.filter(IsAdmin())

MAX_DESCRIPTION = 1500
MAX_PRIZE = 500
ALLOWED_EXTENSIONS = {"jpg", "jpeg", "png", "webp", "gif", "bmp"}
EDITABLE_STATUSES = ("draft", "active", "paused")


def _auto_name(config: Config) -> str:
    return f"Опрос от {datetime.now(config.tz).strftime('%d.%m.%Y %H:%M')}"


def _clip(value: str | None, limit: int = 300) -> str:
    text = " ".join((value or "").split())
    if not text:
        return "—"
    text = esc(text)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _message_media(message: Message) -> tuple[str, str, str | None] | None:
    if message.photo:
        return message.photo[-1].file_id, "jpg", None
    document = message.document
    if document is None:
        return None
    filename = document.file_name or ""
    extension = Path(filename).suffix.lower().lstrip(".")
    mime = (document.mime_type or "").lower()
    if not (mime.startswith("image/") or extension in ALLOWED_EXTENSIONS):
        return None
    if extension not in ALLOWED_EXTENSIONS:
        extension = "jpg"
    return document.file_id, extension, Path(filename).stem or None


async def _save_prize_image(
    bot: Bot, config: Config, message: Message
) -> tuple[str, str, bool] | None:
    source = _message_media(message)
    if source is None:
        return None
    file_id, extension, _stem = source
    directory = config.images_dir / "prizes"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"prize_{uuid4().hex}.{extension}"
    try:
        await bot.download(file_id, destination=path)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    if not path.is_file() or path.stat().st_size == 0:
        path.unlink(missing_ok=True)
        raise RuntimeError("Не удалось сохранить картинку")
    return file_id, str(path), message.document is not None


async def _create_from_state(
    repo: Repository, config: Config, state: FSMContext, tg_id: int
) -> dict:
    data = await state.get_data()
    name = str(data.get("name") or _auto_name(config))
    description = str(data.get("description") or "")
    prize = str(data.get("prize") or "")
    try:
        tournament = await services.create_tournament(
            repo,
            name,
            description,
            prize,
            prize_image_file_id=data.get("prize_image_file_id"),
            prize_image_local_path=data.get("prize_image_local_path"),
            prize_image_is_document=bool(data.get("prize_image_is_document")),
        )
    except TournamentError:
        raise
    except Exception:
        local_path = data.get("prize_image_local_path")
        if local_path:
            with suppress(OSError):
                Path(local_path).unlink(missing_ok=True)
        raise
    await repo.admin_state.set_tournament_id(tg_id, int(tournament["id"]))
    await state.clear()
    return tournament


def _prize_prompt_text() -> str:
    return (
        "🎁 <b>Шаг 2 из 2</b>\n\n"
        "Что будет в конце опроса? Это сообщение или картинка, которую участник "
        "увидит после прохождения.\n\n"
        "Пришлите текст, картинку или картинку с подписью. Можно пропустить."
    )


async def _prompt_prize(target: Message | CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminFlow.create_prize)
    markup = create_skip_kb("adm:create:skipprize")
    if isinstance(target, CallbackQuery):
        await edit_or_send(target, _prize_prompt_text(), markup)
    else:
        await target.answer(_prize_prompt_text(), reply_markup=markup)


@router.message(Command("admin"))
async def cmd_admin(message: Message, repo: Repository, config: Config) -> None:
    await send_panel(message, repo, config)


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(texts.HELP_ADMIN, link_preview_options=NO_PREVIEW)


@router.message(Command("cancel"), StateFilter("*"))
async def cmd_cancel(
    message: Message, state: FSMContext, repo: Repository, config: Config
) -> None:
    await state.clear()
    await send_panel(message, repo, config)


@router.callback_query(F.data == "adm:noop")
async def cb_noop(call: CallbackQuery) -> None:
    with suppress(TelegramAPIError):
        await call.answer()


@router.callback_query(F.data == "adm:menu")
async def cb_menu(call: CallbackQuery, repo: Repository, config: Config) -> None:
    with suppress(TelegramAPIError):
        await call.answer()
    await show_panel(call, repo, config)


@router.callback_query(F.data == "adm:cancel")
async def cb_cancel(
    call: CallbackQuery, state: FSMContext, repo: Repository, config: Config
) -> None:
    await state.clear()
    await call.answer("Отменено")
    await show_panel(call, repo, config)


@router.callback_query(F.data == "adm:new")
async def cb_new(
    call: CallbackQuery, state: FSMContext, repo: Repository, config: Config
) -> None:
    await state.clear()
    await state.set_state(AdminFlow.create_desc)
    await state.update_data(name=_auto_name(config))
    await call.answer()
    await edit_or_send(
        call,
        "🆕 <b>Новый опрос</b>\n\n"
        "<b>Шаг 1 из 2.</b> Отправьте описание, которое участники увидят после "
        "кнопки «Начать».\n\n"
        "Можно пропустить.",
        create_skip_kb("adm:create:skipdesc"),
    )


@router.message(AdminFlow.create_desc)
async def on_create_description(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    if not text:
        await message.answer(
            "Отправьте текст описания или нажмите «Пропустить».",
            reply_markup=create_skip_kb("adm:create:skipdesc"),
        )
        return
    if len(text) > MAX_DESCRIPTION:
        await message.answer(
            f"Слишком длинно: {len(text)} символов. Максимум {MAX_DESCRIPTION}.",
            reply_markup=create_skip_kb("adm:create:skipdesc"),
        )
        return
    await state.update_data(description=text)
    await _prompt_prize(message, state)


@router.callback_query(F.data == "adm:create:skipdesc")
async def cb_skip_description(call: CallbackQuery, state: FSMContext) -> None:
    await call.answer()
    await state.update_data(description="")
    await _prompt_prize(call, state)


@router.message(AdminFlow.create_prize)
async def on_create_prize(
    message: Message,
    state: FSMContext,
    bot: Bot,
    repo: Repository,
    config: Config,
) -> None:
    if message.photo or message.document:
        try:
            saved = await _save_prize_image(bot, config, message)
        except Exception:
            log.exception("Ошибка сохранения картинки награды")
            saved = None
        if saved is None:
            await message.answer(
                "Это не картинка. Пришлите текст, картинку или нажмите «Пропустить».",
                reply_markup=create_skip_kb("adm:create:skipprize"),
            )
            return
        caption = (message.caption or "").strip()
        if len(caption) > MAX_PRIZE:
            Path(saved[1]).unlink(missing_ok=True)
            await message.answer(
                f"Слишком длинно: {len(caption)} символов. Максимум {MAX_PRIZE}.",
                reply_markup=create_skip_kb("adm:create:skipprize"),
            )
            return
        file_id, local_path, is_document = saved
        await state.update_data(
            prize=caption,
            prize_image_file_id=file_id,
            prize_image_local_path=local_path,
            prize_image_is_document=is_document,
        )
    else:
        text = (message.text or "").strip()
        if not text:
            await message.answer(
                "Пришлите текст награды, картинку или нажмите «Пропустить».",
                reply_markup=create_skip_kb("adm:create:skipprize"),
            )
            return
        if len(text) > MAX_PRIZE:
            await message.answer(
                f"Слишком длинно: {len(text)} символов. Максимум {MAX_PRIZE}.",
                reply_markup=create_skip_kb("adm:create:skipprize"),
            )
            return
        await state.update_data(prize=text)

    try:
        tg_id = message.from_user.id if message.from_user else message.chat.id
        tournament = await _create_from_state(repo, config, state, tg_id)
    except TournamentError as exc:
        await message.answer(str(exc))
        await send_panel(message, repo, config)
        return
    await message.answer(
        f"🆕 Создан опрос #{tournament['id']} (черновик).\n"
        "Загрузите изображения кнопкой «Загрузить», заполните описание и награду, "
        "затем нажмите «Запустить» — он станет текущим для участников."
    )
    await send_panel(message, repo, config)


@router.callback_query(F.data == "adm:create:skipprize")
async def cb_skip_prize(
    call: CallbackQuery, state: FSMContext, repo: Repository, config: Config
) -> None:
    await state.update_data(prize="")
    try:
        tournament = await _create_from_state(repo, config, state, call.from_user.id)
    except TournamentError as exc:
        await call.answer(str(exc), show_alert=True)
        await show_panel(call, repo, config)
        return
    await call.answer("Опрос создан (черновик)")
    await show_panel(call, repo, config)
    await call.bot.send_message(
        call.from_user.id,
        f"🆕 Создан опрос #{tournament['id']} (черновик).\n"
        "Загрузите изображения кнопкой «Загрузить», заполните описание и награду, "
        "затем нажмите «Запустить» — он станет текущим для участников.",
    )


@router.callback_query(F.data == "adm:desc")
async def cb_description(
    call: CallbackQuery, state: FSMContext, repo: Repository, config: Config
) -> None:
    tournament = await admin_tournament(repo, call.from_user.id)
    if tournament is None or tournament["status"] not in EDITABLE_STATUSES:
        await call.answer("Описание недоступно.", show_alert=True)
        return
    await state.clear()
    await state.set_state(AdminFlow.edit_desc)
    await state.update_data(tournament_id=tournament["id"])
    await call.answer()
    await edit_or_send(
        call,
        "✏️ <b>Описание опроса</b>\n\n"
        f"Сейчас: {_clip(tournament.get('description'))}\n\n"
        "Отправьте новый текст. Чтобы очистить описание, отправьте «-».",
        cancel_kb(),
    )


@router.message(AdminFlow.edit_desc)
async def on_edit_description(
    message: Message, state: FSMContext, repo: Repository, config: Config
) -> None:
    data = await state.get_data()
    tournament = await repo.tournaments.get(int(data.get("tournament_id", 0)))
    if tournament is None or tournament["status"] not in EDITABLE_STATUSES:
        await state.clear()
        await message.answer("Описание сейчас недоступно.")
        return
    text = (message.text or "").strip()
    if not text:
        await message.answer("Отправьте текст или «-», чтобы очистить.", reply_markup=cancel_kb())
        return
    if text == "-":
        text = ""
    if len(text) > MAX_DESCRIPTION:
        await message.answer(
            f"Слишком длинно: {len(text)} символов. Максимум {MAX_DESCRIPTION}.",
            reply_markup=cancel_kb(),
        )
        return
    await repo.tournaments.set_description(tournament["id"], text)
    await state.clear()
    await message.answer("✅ Описание обновлено.")
    await send_panel(message, repo, config)


@router.callback_query(F.data == "adm:prize")
async def cb_prize(
    call: CallbackQuery, state: FSMContext, repo: Repository, config: Config
) -> None:
    tournament = await admin_tournament(repo, call.from_user.id)
    if tournament is None or tournament["status"] not in EDITABLE_STATUSES:
        await call.answer("Награда сейчас недоступна.", show_alert=True)
        return
    await state.clear()
    await state.set_state(AdminFlow.edit_prize)
    await state.update_data(tournament_id=tournament["id"])
    await call.answer()
    has_image = bool(
        tournament.get("prize_image_file_id") or tournament.get("prize_image_local_path")
    )
    await edit_or_send(
        call,
        "🎁 <b>Награда в конце опроса</b>\n\n"
        f"Сейчас: {_clip(tournament.get('prize'), 160)}"
        f"{' · 🖼 картинка' if has_image else ''}\n\n"
        "Отправьте новый текст, картинку или картинку с подписью. "
        "Чтобы убрать награду полностью, отправьте «-».",
        cancel_kb(),
    )


@router.message(AdminFlow.edit_prize)
async def on_edit_prize(
    message: Message,
    state: FSMContext,
    bot: Bot,
    repo: Repository,
    config: Config,
) -> None:
    data = await state.get_data()
    tournament = await repo.tournaments.get(int(data.get("tournament_id", 0)))
    if tournament is None or tournament["status"] not in EDITABLE_STATUSES:
        await state.clear()
        await message.answer("Награда сейчас недоступна.")
        return
    if message.photo or message.document:
        try:
            saved = await _save_prize_image(bot, config, message)
        except Exception:
            log.exception("Ошибка сохранения картинки награды")
            saved = None
        if saved is None:
            await message.answer(
                "Это не картинка. Пришлите текст, картинку или «-».",
                reply_markup=cancel_kb(),
            )
            return
        caption = (message.caption or "").strip()
        if len(caption) > MAX_PRIZE:
            Path(saved[1]).unlink(missing_ok=True)
            await message.answer(
                f"Слишком длинно: {len(caption)} символов. Максимум {MAX_PRIZE}.",
                reply_markup=cancel_kb(),
            )
            return
        old_path = tournament.get("prize_image_local_path")
        file_id, local_path, is_document = saved
        if caption:
            await repo.tournaments.set_prize(tournament["id"], caption)
        await repo.tournaments.set_prize_media(
            tournament["id"], file_id, local_path, is_document
        )
        if old_path and old_path != local_path:
            with suppress(OSError):
                Path(old_path).unlink(missing_ok=True)
    else:
        text = (message.text or "").strip()
        if not text:
            await message.answer(
                "Пришлите текст, картинку или «-», чтобы убрать награду.",
                reply_markup=cancel_kb(),
            )
            return
        if text == "-":
            old_path = tournament.get("prize_image_local_path")
            await repo.tournaments.set_prize(tournament["id"], "")
            await repo.tournaments.set_prize_media(tournament["id"], None, None, False)
            if old_path:
                with suppress(OSError):
                    Path(old_path).unlink(missing_ok=True)
        else:
            if len(text) > MAX_PRIZE:
                await message.answer(
                    f"Слишком длинно: {len(text)} символов. Максимум {MAX_PRIZE}.",
                    reply_markup=cancel_kb(),
                )
                return
            await repo.tournaments.set_prize(tournament["id"], text)
    await state.clear()
    await message.answer("✅ Награда обновлена.")
    await send_panel(message, repo, config)


@router.callback_query(F.data == "adm:start")
async def cb_start(call: CallbackQuery, repo: Repository, config: Config) -> None:
    tournament = await admin_tournament(repo, call.from_user.id)
    if tournament is None or tournament["status"] != "draft":
        await call.answer("Нет черновика опроса.", show_alert=True)
        return
    count = await repo.images.count(tournament["id"])
    if count < 2:
        await call.answer("Нужно минимум 2 изображения.", show_alert=True)
        return
    await call.answer()
    active = await repo.tournaments.active()
    warning = ""
    if active is not None and int(active["id"]) != int(tournament["id"]):
        warning = (
            f"\nСейчас участники проходят «{active['name']}» (#{active['id']}). "
            "Он будет поставлен на паузу, а участники начнут проходить этот опрос.\n"
        )
    text = (
        f"▶️ <b>Запустить опрос #{tournament['id']}?</b>\n\n"
        f"Изображений: {count}\n"
        "После запуска изображения будут случайно перемешаны, а загрузка, удаление "
        f"и замена изображений станут недоступны.{warning}\n"
        "Продолжить?"
    )
    await edit_or_send(call, text, start_confirm_kb())


@router.callback_query(F.data == "adm:startok")
async def cb_start_ok(call: CallbackQuery, repo: Repository, config: Config) -> None:
    tournament = await admin_tournament(repo, call.from_user.id)
    if tournament is None or tournament["status"] != "draft":
        await call.answer("Опрос уже запущен.", show_alert=True)
        return
    try:
        result = await services.start_tournament(repo, tournament["id"])
    except (TournamentError, ValueError) as exc:
        await call.answer(str(exc), show_alert=True)
        return
    await call.answer("Опрос запущен и теперь текущий для участников")
    await show_panel(call, repo, config)
    log.info("Опрос #%s запущен: %s", tournament["id"], result)


@router.callback_query(F.data == "adm:pause")
async def cb_pause(call: CallbackQuery, repo: Repository, config: Config) -> None:
    tournament = await admin_tournament(repo, call.from_user.id)
    if tournament is None:
        await call.answer("Турнир не найден.", show_alert=True)
        return
    try:
        await services.set_paused(repo, tournament["id"], True)
    except TournamentError as exc:
        await call.answer(str(exc), show_alert=True)
        return
    await call.answer("Приём ответов приостановлен")
    await show_panel(call, repo, config)


@router.callback_query(F.data == "adm:resume")
async def cb_resume(call: CallbackQuery, repo: Repository, config: Config) -> None:
    tournament = await admin_tournament(repo, call.from_user.id)
    if tournament is None:
        await call.answer("Турнир не найден.", show_alert=True)
        return
    try:
        await services.set_paused(repo, tournament["id"], False)
    except TournamentError as exc:
        await call.answer(str(exc), show_alert=True)
        return
    await call.answer("Опрос снова текущий для участников")
    await show_panel(call, repo, config)


@router.callback_query(F.data == "adm:finish")
async def cb_finish(call: CallbackQuery, repo: Repository, config: Config) -> None:
    tournament = await admin_tournament(repo, call.from_user.id)
    if tournament is None or tournament["status"] not in ("active", "paused"):
        await call.answer("Опрос не идёт.", show_alert=True)
        return
    await call.answer()
    text = (
        f"🏁 <b>Завершить опрос #{tournament['id']}?</b>\n\n"
        "Новые участники больше не смогут начать, а текущие — продолжить. "
        "Все сохранённые ответы останутся доступны в /results и /export."
    )
    await edit_or_send(call, text, finish_confirm_kb())


@router.callback_query(F.data == "adm:finishok")
async def cb_finish_ok(call: CallbackQuery, repo: Repository, config: Config) -> None:
    tournament = await admin_tournament(repo, call.from_user.id)
    if tournament is None:
        await call.answer("Турнир не найден.", show_alert=True)
        return
    try:
        await services.finish_tournament(repo, tournament["id"])
    except TournamentError as exc:
        await call.answer(str(exc), show_alert=True)
        return
    await call.answer("Опрос завершён")
    await show_panel(call, repo, config)


@router.callback_query(F.data == "adm:progress")
async def cb_progress(call: CallbackQuery, repo: Repository, config: Config) -> None:
    tournament = await admin_tournament(repo, call.from_user.id)
    if tournament is None:
        await call.answer("Турнир не найден.", show_alert=True)
        return
    stats = await build_stats(repo, tournament["id"])
    if stats is None:
        await call.answer("Турнир не найден.", show_alert=True)
        return
    await call.answer()
    chunks = texts.admin_progress_text(stats)
    await edit_or_send(call, chunks[0], progress_kb())
    for chunk in chunks[1:]:
        await call.bot.send_message(call.from_user.id, chunk)


@router.callback_query(F.data == "adm:results")
async def cb_results_list(call: CallbackQuery, repo: Repository, config: Config) -> None:
    selected = await admin_tournament(repo, call.from_user.id)
    if selected is not None and selected["status"] != "draft":
        await call.answer("Отправляю результаты…")
        await send_results(call.bot, call.from_user.id, repo, config, selected["id"])
        return
    tournaments = [t for t in await repo.tournaments.all(20) if t["status"] != "draft"]
    if not tournaments:
        await call.answer("Турниров ещё не было.", show_alert=True)
        return
    await call.answer()
    active = await repo.tournaments.active()
    await edit_or_send(
        call,
        texts.tournament_list_text(
            tournaments,
            int(active["id"]) if active is not None else None,
            config.tz,
        ),
        results_list_kb(tournaments, config.tz),
    )


@router.callback_query(F.data == "adm:export")
async def cb_export_current(
    call: CallbackQuery, repo: Repository, config: Config
) -> None:
    tournament = await admin_tournament(repo, call.from_user.id)
    if tournament is None or tournament["status"] == "draft":
        await call.answer("Экспортировать пока нечего.", show_alert=True)
        return
    await call.answer("Формирую CSV…")
    await send_export(call.bot, call.from_user.id, repo, config, tournament["id"])


@router.callback_query(F.data == "adm:list")
async def cb_list(call: CallbackQuery, repo: Repository, config: Config) -> None:
    await call.answer()
    tournaments = await repo.tournaments.all(20)
    active = await repo.tournaments.active()
    selected = await admin_tournament(repo, call.from_user.id)
    await edit_or_send(
        call,
        texts.all_tournaments_text(
            tournaments,
            int(active["id"]) if active is not None else None,
            int(selected["id"]) if selected is not None else None,
            config.tz,
        ),
        all_tournaments_kb(
            tournaments, int(active["id"]) if active is not None else None
        ),
    )


@router.callback_query(F.data.startswith("adm:open:"))
async def cb_open(call: CallbackQuery, repo: Repository, config: Config) -> None:
    try:
        tournament_id = int((call.data or "").split(":")[2])
    except (IndexError, ValueError):
        return
    tournament = await repo.tournaments.get(tournament_id)
    if tournament is None:
        await call.answer("Опрос не найден.", show_alert=True)
        return
    await repo.admin_state.set_tournament_id(call.from_user.id, tournament_id)
    await call.answer(f"Открыт опрос #{tournament_id}")
    await show_panel(call, repo, config)


async def _use_tournament(
    call: CallbackQuery, repo: Repository, config: Config, tournament_id: int
) -> None:
    tournament = await repo.tournaments.get(tournament_id)
    if tournament is None:
        await call.answer("Опрос не найден.", show_alert=True)
        return
    try:
        updated = await services.make_current(repo, tournament_id)
    except (TournamentError, ValueError) as exc:
        await call.answer(str(exc), show_alert=True)
        return
    await repo.admin_state.set_tournament_id(call.from_user.id, tournament_id)
    await call.answer(f"Теперь участники проходят: «{updated['name']}»")
    await show_panel(call, repo, config)


@router.callback_query(F.data.startswith("adm:use:"))
async def cb_use(call: CallbackQuery, repo: Repository, config: Config) -> None:
    try:
        tournament_id = int((call.data or "").split(":")[2])
    except (IndexError, ValueError):
        return
    await _use_tournament(call, repo, config, tournament_id)


@router.callback_query(F.data == "adm:use_current")
async def cb_use_current(
    call: CallbackQuery, repo: Repository, config: Config
) -> None:
    tournament = await admin_tournament(repo, call.from_user.id)
    if tournament is None:
        await call.answer("Опрос не найден.", show_alert=True)
        return
    await _use_tournament(call, repo, config, int(tournament["id"]))
