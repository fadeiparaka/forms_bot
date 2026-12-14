from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from uuid import uuid4

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from ..config import Config
from ..filters import IsAdmin
from ..keyboards import (
    cancel_kb,
    delete_image_kb,
    image_detail_kb,
    images_list_kb,
    upload_menu_kb,
    upload_state_kb,
)
from ..media import send_image_item
from ..repositories import Repository
from ..states import AdminFlow
from ..stats import STATUS_LABELS
from ..utils import esc, fmt_dt, plural_ru
from .helpers import admin_tournament, edit_or_send, send_panel, show_panel

log = logging.getLogger(__name__)
router = Router(name="admin_images")
router.message.filter(F.chat.type == "private", IsAdmin())
router.callback_query.filter(IsAdmin())

PAGE_SIZE = 10
ALLOWED_EXTENSIONS = {"jpg", "jpeg", "png", "webp", "gif", "bmp"}
UPLOAD_BATCH_DELAY = 2.0

_pending: dict[int, dict] = {}
_flush_tasks: set[asyncio.Task] = set()


def _discard_pending(tg_id: int) -> None:
    _pending.pop(tg_id, None)


async def _flush_batch_prompt(
    bot: Bot, repo: Repository, tg_id: int, generation: int
) -> None:
    """После серии картинок отправляет один итоговый вопрос вместо ответа на каждую."""
    await asyncio.sleep(UPLOAD_BATCH_DELAY)
    info = _pending.get(tg_id)
    if info is None or info["generation"] != generation:
        return
    tournament = await repo.tournaments.get(int(info["tournament_id"]))
    if tournament is None or tournament["status"] != "draft":
        _discard_pending(tg_id)
        return
    total = await repo.images.count(tournament["id"])
    info = _pending.get(tg_id)
    if info is None or info["generation"] != generation:
        return
    count = int(info["count"])
    chat_id = int(info["chat_id"])
    _discard_pending(tg_id)
    try:
        await bot.send_message(
            chat_id,
            f"✅ Принято {count} {plural_ru(count, 'изображение', 'изображения', 'изображений')}.\n"
            f"Всего в турнире: {total}.\n\n"
            "Пришлите ещё изображения или нажмите «Готово».",
            reply_markup=upload_state_kb(),
        )
    except TelegramAPIError as exc:
        log.warning("Не удалось отправить ответ о загрузке: %s", exc)


def _schedule_batch_prompt(
    bot: Bot, repo: Repository, tg_id: int, generation: int
) -> None:
    task = asyncio.create_task(_flush_batch_prompt(bot, repo, tg_id, generation))
    _flush_tasks.add(task)
    task.add_done_callback(_flush_tasks.discard)


def _extract_source(message: Message) -> tuple[str, str, str | None] | None:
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


async def _save_source(
    bot: Bot,
    config: Config,
    tournament_id: int,
    message: Message,
    fallback_title: str,
) -> tuple[str, str, str, bool, bool] | None:
    source = _extract_source(message)
    if source is None:
        return None
    file_id, extension, stem = source
    is_document = message.document is not None
    caption = (message.caption or "").strip()
    title = caption or (stem or "").strip()
    auto_title = not bool(title)
    title = (title or fallback_title)[:80]

    directory = config.images_dir / f"t{tournament_id}"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{uuid4().hex}.{extension}"
    try:
        await bot.download(file_id, destination=path)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    if not path.is_file() or path.stat().st_size == 0:
        path.unlink(missing_ok=True)
        raise RuntimeError("Не удалось сохранить изображение")
    return title, file_id, str(path), auto_title, is_document


async def _draft_tournament(repo: Repository, tg_id: int):
    tournament = await admin_tournament(repo, tg_id)
    if tournament is None or tournament["status"] != "draft":
        return None
    return tournament


@router.message(AdminFlow.upload)
async def on_upload(
    message: Message,
    state: FSMContext,
    bot: Bot,
    repo: Repository,
    config: Config,
) -> None:
    data = await state.get_data()
    tournament = await repo.tournaments.get(int(data.get("tournament_id", 0)))
    if tournament is None or tournament["status"] != "draft":
        await state.clear()
        await message.answer("Загрузка доступна только до запуска турнира.")
        return
    if not (message.photo or message.document):
        await message.answer(
            "Отправьте изображение (фото или файл-картинку) либо нажмите «Готово».",
            reply_markup=upload_state_kb(),
        )
        return

    count_before = await repo.images.count(tournament["id"])
    try:
        saved = await _save_source(
            bot,
            config,
            tournament["id"],
            message,
            f"Фото {count_before + 1}",
        )
    except Exception:
        log.exception("Ошибка сохранения изображения")
        await message.answer(
            "⚠️ Не удалось скачать изображение. Попробуйте ещё раз.", reply_markup=upload_state_kb()
        )
        return
    if saved is None:
        await message.answer(
            "Это не изображение. Отправьте фото или файл с картинкой.",
            reply_markup=upload_state_kb(),
        )
        return

    title, file_id, local_path, auto_title, is_document = saved
    image = await repo.images.add(
        tournament["id"], title, file_id, local_path, is_document
    )
    if auto_title:
        title = f"Фото {image['id']}"
        await repo.images.set_title(image["id"], title)
        image["title"] = title
    count = await repo.images.count(tournament["id"])
    mode = data.get("mode", "multi")
    if mode == "one":
        await state.clear()
        await message.answer(
            f"✅ «{esc(title)}» добавлено (ID {image['id']}, всего {count})."
        )
        await send_panel(message, repo, config)
        return

    tg_id = message.from_user.id if message.from_user else message.chat.id
    info = _pending.get(tg_id)
    if info is None:
        info = {
            "count": 0,
            "generation": 0,
            "tournament_id": tournament["id"],
            "chat_id": message.chat.id,
        }
        _pending[tg_id] = info
    info["count"] = int(info["count"]) + 1
    info["generation"] = int(info["generation"]) + 1
    info["tournament_id"] = tournament["id"]
    info["chat_id"] = message.chat.id
    _schedule_batch_prompt(bot, repo, tg_id, int(info["generation"]))


@router.message(AdminFlow.replace)
async def on_replace(
    message: Message,
    state: FSMContext,
    bot: Bot,
    repo: Repository,
    config: Config,
) -> None:
    data = await state.get_data()
    image_id = int(data.get("image_id", 0))
    image = await repo.images.get(image_id)
    tournament = await repo.tournaments.get(int(data.get("tournament_id", 0)))
    if image is None or tournament is None or tournament["status"] != "draft":
        await state.clear()
        await message.answer("Замена доступна только до запуска турнира.")
        return
    if not (message.photo or message.document):
        await message.answer(
            "Отправьте новое изображение (фото или файл) либо нажмите «Отмена».",
            reply_markup=cancel_kb(),
        )
        return

    try:
        saved = await _save_source(
            bot, config, tournament["id"], message, image["title"]
        )
    except Exception:
        log.exception("Ошибка замены изображения")
        await message.answer("⚠️ Не удалось скачать изображение. Попробуйте ещё раз.")
        return
    if saved is None:
        await message.answer("Это не изображение. Отправьте фото или файл с картинкой.")
        return

    _title, file_id, local_path, _auto, is_document = saved
    old_path = image["local_path"]
    await repo.images.replace_source(image_id, file_id, local_path, is_document)
    if old_path and old_path != local_path:
        try:
            Path(old_path).unlink(missing_ok=True)
        except OSError:
            log.warning("Не удалось удалить старый файл %s", old_path)
    await state.clear()
    await message.answer(f"✅ Изображение #{image_id} заменено.")
    await send_panel(message, repo, config)


@router.callback_query(F.data.startswith("adm:imgs:"))
async def cb_images(
    call: CallbackQuery, repo: Repository, config: Config
) -> None:
    await call.answer()
    tournament = await admin_tournament(repo, call.from_user.id)
    if tournament is None:
        await show_panel(call, repo, config)
        return
    try:
        page = int((call.data or "").split(":")[2])
    except (IndexError, ValueError):
        page = 0
    total = await repo.images.count(tournament["id"])
    total_pages = max((total + PAGE_SIZE - 1) // PAGE_SIZE, 1)
    page = max(0, min(page, total_pages - 1))
    images = await repo.images.page(
        tournament["id"], page * PAGE_SIZE, PAGE_SIZE
    )
    lines = [
        f"🖼 <b>Изображения турнира #{tournament['id']}</b>",
        f"Всего: {total} · страница {page + 1} из {total_pages}",
        "",
    ]
    if images:
        lines.append("Нажмите на изображение, чтобы открыть его.")
    else:
        lines.append("Изображений пока нет.")
    if tournament["status"] != "draft":
        lines.append("\n<i>После запуска турнира изменение изображений недоступно.</i>")
    await edit_or_send(
        call,
        "\n".join(lines),
        images_list_kb(
            images, page, total_pages, tournament["status"] == "draft"
        ),
    )


@router.callback_query(F.data.startswith("adm:img:"))
async def cb_image_detail(
    call: CallbackQuery, repo: Repository, config: Config
) -> None:
    try:
        image_id = int((call.data or "").split(":")[2])
    except (IndexError, ValueError):
        return
    image = await repo.images.get(image_id)
    if image is None:
        await call.answer("Изображение не найдено.", show_alert=True)
        return
    await call.answer()
    tournament = await repo.tournaments.get(image["tournament_id"])
    can_edit = bool(tournament and tournament["status"] == "draft")
    caption = (
        f"🖼 <b>Изображение #{image['id']}</b>\n"
        f"Название: «{esc(image['title'])}»\n"
        f"Добавлено: {fmt_dt(image['created_at'], config.tz)}\n"
        f"Турнир: #{image['tournament_id']} · "
        f"{STATUS_LABELS.get(tournament['status'], '—') if tournament else '—'}"
    )
    if not can_edit:
        caption += "\n\n<i>Изменение недоступно после запуска турнира.</i>"
    if call.message is not None:
        try:
            await call.message.delete()
        except TelegramAPIError:
            pass
    await send_image_item(
        call.bot,
        call.from_user.id,
        {
            "file_id": image["file_id"],
            "local_path": image["local_path"],
            "is_document": image.get("is_document", 0),
        },
        caption=caption,
        reply_markup=image_detail_kb(image["id"], can_edit),
    )


@router.callback_query(F.data.startswith("adm:imgdel:"))
async def cb_image_delete(
    call: CallbackQuery, repo: Repository, config: Config
) -> None:
    try:
        image_id = int((call.data or "").split(":")[2])
    except (IndexError, ValueError):
        return
    image = await repo.images.get(image_id)
    tournament = await repo.tournaments.get(image["tournament_id"]) if image else None
    if image is None or tournament is None or tournament["status"] != "draft":
        await call.answer("Удаление доступно только до запуска.", show_alert=True)
        return
    await call.answer()
    await edit_or_send(
        call,
        f"🗑 Удалить изображение #{image_id} «{esc(image['title'])}»?\n"
        "Действие нельзя отменить.",
        delete_image_kb(image_id),
    )


@router.callback_query(F.data.startswith("adm:imgdelok:"))
async def cb_image_delete_ok(
    call: CallbackQuery, repo: Repository, config: Config
) -> None:
    try:
        image_id = int((call.data or "").split(":")[2])
    except (IndexError, ValueError):
        return
    image = await repo.images.get(image_id)
    tournament = await repo.tournaments.get(image["tournament_id"]) if image else None
    if image is None or tournament is None or tournament["status"] != "draft":
        await call.answer("Удаление доступно только до запуска.", show_alert=True)
        return
    await repo.images.delete(image_id)
    if image["local_path"]:
        try:
            Path(image["local_path"]).unlink(missing_ok=True)
        except OSError:
            log.warning("Не удалось удалить файл %s", image["local_path"])
    await call.answer("Изображение удалено")
    await show_panel(call, repo, config)


@router.callback_query(F.data.startswith("adm:imgrep:"))
async def cb_image_replace(
    call: CallbackQuery, state: FSMContext, repo: Repository, config: Config
) -> None:
    try:
        image_id = int((call.data or "").split(":")[2])
    except (IndexError, ValueError):
        return
    image = await repo.images.get(image_id)
    tournament = await repo.tournaments.get(image["tournament_id"]) if image else None
    if image is None or tournament is None or tournament["status"] != "draft":
        await call.answer("Замена доступна только до запуска.", show_alert=True)
        return
    await state.set_state(AdminFlow.replace)
    await state.update_data(image_id=image_id, tournament_id=tournament["id"])
    await call.answer()
    await edit_or_send(
        call,
        f"🔁 Отправьте новое изображение для «{esc(image['title'])}».\n"
        "Старое изображение будет заменено, название сохранится.",
        cancel_kb(),
    )


@router.callback_query(F.data == "adm:up")
async def cb_upload(call: CallbackQuery, repo: Repository, config: Config) -> None:
    tournament = await _draft_tournament(repo, call.from_user.id)
    if tournament is None:
        await call.answer(
            "Загрузка доступна только в черновике. Сначала создайте турнир.",
            show_alert=True,
        )
        return
    await call.answer()
    await edit_or_send(
        call,
        f"➕ <b>Загрузка изображений в турнир #{tournament['id']}</b>\n\n"
        "Выберите режим. Можно отправлять фото или файлы-картинки.",
        upload_menu_kb(),
    )


@router.callback_query(F.data.in_({"adm:up:one", "adm:up:multi"}))
async def cb_upload_mode(
    call: CallbackQuery,
    state: FSMContext,
    repo: Repository,
    config: Config,
) -> None:
    tournament = await _draft_tournament(repo, call.from_user.id)
    if tournament is None:
        await call.answer("Загрузка доступна только до запуска.", show_alert=True)
        return
    mode = "one" if (call.data or "").endswith("one") else "multi"
    _discard_pending(call.from_user.id)
    await state.clear()
    await state.set_state(AdminFlow.upload)
    await state.update_data(tournament_id=tournament["id"], mode=mode)
    await call.answer()
    if mode == "one":
        text = (
            "📸 Отправьте одно изображение (фото или файл-картинку).\n"
            "Подпись к фото станет названием изображения."
        )
    else:
        text = (
            "🖼 <b>Массовая загрузка</b>\n\n"
            "Можно отправить сразу несколько фото или файлов-картинок — "
            "бот примет всю серию и спросит, продолжать или уже готово.\n\n"
            "Подпись станет названием. Когда закончите — нажмите «Готово»."
        )
    await edit_or_send(call, text, upload_state_kb())


@router.callback_query(F.data == "adm:up:done")
async def cb_upload_done(
    call: CallbackQuery, state: FSMContext, repo: Repository, config: Config
) -> None:
    pending = _pending.pop(call.from_user.id, None)
    await state.clear()
    if pending:
        total = await repo.images.count(int(pending["tournament_id"]))
        await call.answer(f"Готово. Изображений: {total}")
    else:
        await call.answer("Загрузка завершена")
    await show_panel(call, repo, config)
