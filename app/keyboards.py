from __future__ import annotations

from typing import Any

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder


def _kb(*rows: list[tuple[str, str]], width: int | None = None) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for row in rows:
        for text, data in row:
            builder.button(text=text, callback_data=data)
    if width:
        builder.adjust(width)
    return builder.as_markup()


def _rows_kb(rows: list[list[tuple[str, str]]]) -> InlineKeyboardMarkup:
    """Собирает клавиатуру, сохраняя границы переданных строк."""
    builder = InlineKeyboardBuilder()
    for row in rows:
        builder.row(
            *[InlineKeyboardButton(text=text, callback_data=data) for text, data in row]
        )
    return builder.as_markup()


def begin_kb() -> InlineKeyboardMarkup:
    return _rows_kb([[("Начать", "u:begin")]])


def vote_kb(match_id: int) -> InlineKeyboardMarkup:
    return _kb(
        [("1️⃣", f"u:v:{match_id}:1"), ("2️⃣", f"u:v:{match_id}:2")],
        width=2,
    )


def progress_kb() -> InlineKeyboardMarkup:
    return _kb(
        [("🔄 Обновить", "adm:progress")],
        [("⬅️ В панель", "adm:menu")],
        width=1,
    )


def admin_menu_kb(
    tournament: dict[str, Any] | None,
    summary: dict[str, Any] | None,
    active_id: int | None = None,
) -> InlineKeyboardMarkup:
    if tournament is None:
        return _rows_kb(
            [
                [("🆕 Создать опрос", "adm:new")],
                [("📋 Все опросы", "adm:list")],
            ]
        )

    status = tournament["status"]
    rows: list[list[tuple[str, str]]] = []

    if status == "draft":
        rows.append([("🖼 Изображения", "adm:imgs:0"), ("➕ Загрузить", "adm:up")])
        rows.append([("✏️ Описание", "adm:desc"), ("🎁 Награда", "adm:prize")])
        rows.append([("▶️ Запустить (сделать текущим)", "adm:start")])
        rows.append([("📋 Все опросы", "adm:list"), ("🆕 Создать опрос", "adm:new")])
        rows.append([("🔍 Найти участника", "adm:userfind")])
        return _rows_kb(rows)

    rows.append([("🖼 Изображения", "adm:imgs:0"), ("📊 Прогресс", "adm:progress")])
    if status == "active":
        rows.append([("⏸ Пауза", "adm:pause"), ("🏁 Завершить", "adm:finish")])
    elif status == "paused":
        rows.append([("▶️ Продолжить", "adm:resume"), ("🏁 Завершить", "adm:finish")])
    elif status == "finished":
        rows.append([("🎯 Сделать текущим для участников", "adm:use_current")])
    if status in ("active", "paused"):
        rows.append([("✏️ Описание", "adm:desc"), ("🎁 Награда", "adm:prize")])
    rows.append([("📈 Результаты", "adm:results"), ("📤 Экспорт", "adm:export")])
    rows.append([("📋 Все опросы", "adm:list"), ("🆕 Создать опрос", "adm:new")])
    rows.append([("🔍 Найти участника", "adm:userfind")])
    return _rows_kb(rows)


def all_tournaments_kb(
    tournaments: list[dict[str, Any]], active_id: int | None
) -> InlineKeyboardMarkup:
    rows: list[list[tuple[str, str]]] = []
    for tournament in tournaments[:8]:
        tid = int(tournament["id"])
        title = str(tournament["name"])
        if len(title) > 22:
            title = title[:21] + "…"
        rows.append([(f"⚙️ Открыть: {title} (#{tid})", f"adm:open:{tid}")])
        if tid != active_id:
            rows.append([(f"🎯 Сделать текущим: #{tid}", f"adm:use:{tid}")])
    rows.append([("⬅️ В панель", "adm:menu")])
    return _rows_kb(rows)


def upload_menu_kb() -> InlineKeyboardMarkup:
    return _kb(
        [("📸 Одно изображение", "adm:up:one")],
        [("🖼 Массовая загрузка", "adm:up:multi")],
        [("⬅️ Назад", "adm:menu")],
        width=1,
    )


def upload_state_kb() -> InlineKeyboardMarkup:
    return _kb(
        [("✅ Готово", "adm:up:done"), ("❌ Отмена", "adm:cancel")],
        width=2,
    )


def cancel_kb() -> InlineKeyboardMarkup:
    return _kb([("❌ Отмена", "adm:cancel")], width=1)


def create_skip_kb(skip_data: str) -> InlineKeyboardMarkup:
    return _rows_kb(
        [
            [("⏭ Пропустить", skip_data)],
            [("❌ Отмена", "adm:cancel")],
        ]
    )


def images_list_kb(
    images: list[dict[str, Any]],
    page: int,
    total_pages: int,
    can_edit: bool,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for image in images:
        title = str(image["title"])
        if len(title) > 30:
            title = title[:29] + "…"
        builder.button(text=f"{image['id']} · {title}", callback_data=f"adm:img:{image['id']}")
    builder.adjust(2)
    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="⬅️", callback_data=f"adm:imgs:{page - 1}"))
        nav.append(
            InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="adm:noop")
        )
        if page + 1 < total_pages:
            nav.append(InlineKeyboardButton(text="➡️", callback_data=f"adm:imgs:{page + 1}"))
        builder.row(*nav)
    if can_edit:
        builder.row(InlineKeyboardButton(text="➕ Загрузить", callback_data="adm:up"))
    builder.row(InlineKeyboardButton(text="⬅️ В панель", callback_data="adm:menu"))
    return builder.as_markup()


def image_detail_kb(
    image_id: int, can_edit: bool, back_page: int = 0
) -> InlineKeyboardMarkup:
    rows: list[list[tuple[str, str]]] = []
    if can_edit:
        rows.append(
            [
                ("🗑 Удалить", f"adm:imgdel:{image_id}"),
                ("🔁 Заменить", f"adm:imgrep:{image_id}"),
            ]
        )
    rows.append([("⬅️ К списку", f"adm:imgs:{back_page}")])
    return _kb(*rows, width=2)


def delete_image_kb(image_id: int) -> InlineKeyboardMarkup:
    return _kb(
        [("✅ Удалить", f"adm:imgdelok:{image_id}")],
        [("⬅️ Отмена", f"adm:img:{image_id}")],
        width=1,
    )


def start_confirm_kb() -> InlineKeyboardMarkup:
    return _kb(
        [("✅ Запустить", "adm:startok")],
        [("⬅️ Отмена", "adm:menu")],
        width=1,
    )


def finish_confirm_kb() -> InlineKeyboardMarkup:
    return _kb(
        [("✅ Завершить опрос", "adm:finishok")],
        [("⬅️ Отмена", "adm:menu")],
        width=1,
    )


def delete_participant_confirm_kb(participation_id: int) -> InlineKeyboardMarkup:
    return _rows_kb(
        [
            [("✅ Удалить", f"adm:delok:{participation_id}")],
            [("⬅️ Отмена", "adm:delno")],
        ]
    )


def results_list_kb(tournaments: list[dict[str, Any]], tz: Any) -> InlineKeyboardMarkup:
    from .utils import fmt_dt

    rows: list[list[tuple[str, str]]] = []
    for tournament in tournaments[:10]:
        created = fmt_dt(tournament["created_at"], tz)[:5]
        rows.append(
            [
                (
                    f"📊 Результаты #{tournament['id']} · {created}",
                    f"adm:res:{tournament['id']}",
                )
            ]
        )
        rows.append([(f"📤 Экспорт CSV #{tournament['id']}", f"adm:exp:{tournament['id']}")])
    rows.append([("⬅️ В панель", "adm:menu")])
    return _rows_kb(rows)


def user_view_kb(user: dict[str, Any]) -> InlineKeyboardMarkup:
    toggle_text = "✅ Разрешить участие" if not user["is_participant"] else "🚫 Запретить участие"
    rows: list[list[tuple[str, str]]] = [
        [("📄 Полная история ответов", f"adm:uhist:{user['id']}")],
        [(toggle_text, f"adm:utoggle:{user['id']}")],
        [("⬅️ В панель", "adm:menu")],
    ]
    return _kb(*rows, width=1)
