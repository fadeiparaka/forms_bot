from __future__ import annotations

from typing import Any

from .utils import esc, fmt_dt, plural_ru, split_text

HELP_ADMIN = (
    "ℹ️ <b>Справка администратора</b>\n\n"
    "/admin — панель управления и выбор опроса для участников\n"
    "/results — картинки лидеров и результаты по запросу\n"
    "/export — выгрузка CSV\n"
    "/user — список прошедших и карточка участника (топ-4, краткая сводка)\n"
    "/delete — удалить прошедшего участника (можно пройти заново)\n"
    "/cancel — отменить текущее действие\n\n"
    "Участникам доступна только команда /start."
)


def welcome_text(name: str) -> str:
    return (
        f"👋 Привет, {esc(name)}!\n\n"
        "Это бот-опросник. Он будет скидывать тебе пары картинок — выбирай ту, что нравится больше.\n\n"
        "Начни по кнопке ниже"
    )


def description_text(description: str) -> str:
    return esc(description.strip())


def pair_text(remaining: int) -> str:
    """Подпись под парой картинок: сколько пар осталось."""
    if remaining <= 1:
        return "Последняя пара"
    if remaining == 2:
        return "Предпоследняя пара"
    return f"Осталось ещё {remaining} {plural_ru(remaining, 'пара', 'пары', 'пар')}"


def survey_unavailable_text(status: str | None) -> str:
    if status is None or status == "draft":
        return "Опрос ещё не начался."
    if status == "paused":
        return "Опрос приостановлен. Загляните позже."
    if status == "finished":
        return "Опрос завершён."
    return "Опрос сейчас недоступен."


def not_participant_text() -> str:
    return "Вы не участвуете в опросе."


def _preview(value: str | None, limit: int) -> str:
    text = " ".join((value or "").split())
    if not text:
        return ""
    text = esc(text)
    return text if len(text) <= limit else text[: limit - 1] + "…"


# ------------------------------------------------------------- админ-панель


def admin_panel_text(
    tournament: dict[str, Any] | None,
    active_tournament: dict[str, Any] | None,
    stats: dict[str, Any] | None,
    tz: Any,
) -> str:
    lines = ["🛠 <b>Админ-панель</b>", ""]
    if active_tournament is None:
        lines.append("🎯 Сейчас участники ничего не проходят.")
    else:
        lines.append(
            "🎯 Сейчас участники проходят: "
            f"<b>«{esc(active_tournament['name'])}»</b> (#{active_tournament['id']})"
        )

    if tournament is None:
        lines.extend(["", "Опросов пока нет. Нажмите «Создать опрос»."])
        return "\n".join(lines)

    summary = stats["summary"] if stats else None
    status = tournament["status"]
    lines.extend(
        [
            "",
            f"Вы редактируете: <b>«{esc(tournament['name'])}»</b> (#{tournament['id']})",
        ]
    )
    if status == "draft":
        count = summary["images"] if summary else 0
        description = _preview(tournament.get("description"), 300)
        prize = _preview(tournament.get("prize"), 160)
        lines.append("Статус: <b>черновик</b>")
        lines.append(f"Изображений: {count} (нужно минимум 2)")
        if description:
            lines.append(f"📝 {description}")
        if prize:
            lines.append(f"🎁 {prize}")
        if tournament.get("prize_image_file_id") or tournament.get("prize_image_local_path"):
            lines.append("🖼 Награда с картинкой")
        if count >= 2:
            lines.append(
                "Всё готово: нажмите «Запустить» — опрос станет текущим для участников."
            )
        else:
            lines.append("Загрузите изображения, чтобы запустить опрос.")
        return "\n".join(lines)

    lines.append(
        f"Статус: <b>{summary['status_label']}</b>"
        + (" · этот опрос сейчас проходят участники" if status == "active" else "")
    )
    lines.append(f"Изображений: {summary['images']} · пар в сетке: {summary['matches_planned']}")
    lines.append(
        f"Участников: {summary['participants']} · начали: {summary['started']} · "
        f"прошли: {summary['completed']}"
    )
    lines.append(f"Голосов: {summary['votes']} · ответивших: {summary['voters']}")
    if status == "paused":
        lines.append(
            "Опрос на паузе. Нажмите «Продолжить», чтобы участники снова его проходили."
        )
    elif status == "finished":
        lines.append(
            "Опрос завершён. Нажмите «Сделать текущим для участников», чтобы открыть его снова."
        )
    if status == "finished" and tournament.get("finished_at"):
        lines.append(f"Завершён: {fmt_dt(tournament['finished_at'], tz)}")
    return "\n".join(lines)


def all_tournaments_text(
    tournaments: list[dict[str, Any]],
    active_id: int | None,
    selected_id: int | None,
    tz: Any,
) -> str:
    lines = [
        "📋 <b>Все опросы</b>",
        "",
        "🎯 — этот опрос сейчас проходят участники.",
        (
            "Нажмите «Открыть», чтобы редактировать, или «Сделать текущим», "
            "чтобы участники проходили именно его."
        ),
        "",
    ]
    if not tournaments:
        lines.append("Опросов пока нет.")
        return "\n".join(lines)
    status_names = {
        "draft": "черновик",
        "active": "идёт у участников",
        "paused": "на паузе",
        "finished": "завершён",
    }
    for index, t in enumerate(tournaments, start=1):
        marker = "🎯 " if int(t["id"]) == active_id else ""
        opened = " · открыт в панели" if int(t["id"]) == selected_id else ""
        created = fmt_dt(t["created_at"], tz)[:5]
        lines.append(
            f"{index}. {marker}<b>«{esc(t['name'])}»</b> (#{t['id']}) · "
            f"{status_names.get(t['status'], t['status'])} · создан {created}{opened}"
        )
    return "\n".join(lines)


def admin_progress_text(stats: dict[str, Any]) -> list[str]:
    tournament = stats["tournament"]
    summary = stats["summary"]
    lines = [
        f"📊 <b>Прогресс опроса #{tournament['id']}</b>",
        f"«{esc(tournament['name'])}» · {summary['status_label']}",
        "",
        f"Изображений: {summary['images']} · пар в сетке одного участника: {summary['matches_planned']}",
        f"Участников: {summary['participants']} · начали: {summary['started']} · прошли: {summary['completed']}",
        f"Голосов: {summary['votes']} · ответивших: {summary['voters']}",
    ]
    return split_text("\n".join(lines))


def tournament_list_text(
    tournaments: list[dict[str, Any]], active_id: int | None, tz: Any
) -> str:
    status_names = {
        "active": "идёт у участников",
        "paused": "на паузе",
        "finished": "завершён",
    }
    lines = [
        "📈 <b>Результаты и экспорт</b>",
        "",
        "🎯 — опрос, который сейчас проходят участники.",
        "Выберите опрос:",
    ]
    for t in tournaments:
        marker = "🎯 " if active_id is not None and int(t["id"]) == active_id else ""
        created = fmt_dt(t["created_at"], tz)
        lines.append(
            f"{marker}#{t['id']} · «{esc(t['name'])}» · "
            f"{status_names.get(t['status'], t['status'])} · создан {created}"
        )
    return "\n".join(lines)


# ------------------------------------------------------------------ результаты


def build_results_messages(stats: dict[str, Any]) -> list[str]:
    tournament = stats["tournament"]
    ranking = stats["ranking"]
    summary = stats["summary"]

    lines: list[str] = [
        f"📊 <b>Результаты опроса #{tournament['id']} «{esc(tournament['name'])}»</b>",
        f"Статус: {summary['status_label']}",
    ]
    prize = (tournament.get("prize") or "").strip()
    if prize:
        lines.append(f"🎁 Награда: {esc(prize)}")
    lines.extend(
        [
            (
                f"Участников: {summary['participants']} · начали: {summary['started']} · "
                f"прошли: {summary['completed']}"
            ),
            (
                f"Голосов: {summary['votes']} · ответивших: {summary['voters']} · "
                f"изображений: {summary['images']}"
            ),
            "",
            "<b>Рейтинг изображений</b>",
            (
                "<i>По местам в личных сетках участников: сколько раз изображение "
                "заняло 1 место, 2 место или 3–4 место.</i>"
            ),
        ]
    )
    if not ranking:
        lines.append("Изображений пока нет.")
    for index, item in enumerate(ranking, start=1):
        lines.append(
            f"{index}. «{esc(item['title'])}» (ID {item['id']}) — "
            f"1 место: {item.get('first', 0)} · 2 место: {item.get('second', 0)} · "
            f"3–4 место: {item.get('third', 0)}"
        )
    return split_text("\n".join(lines))
