"""Интеграционная проверка пользовательского и админского сценариев через fake Telegram.

Запуск:  python tests/test_integration.py
Токен и сеть не нужны.
"""

from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import PhotoSize

try:  # встроенный fake Telegram появился не во всех версиях aiogram 3
    from aiogram.test import Blueprint, UserActor, build_environment
except ImportError:  # pragma: no cover
    Blueprint = None  # type: ignore[assignment]
    UserActor = object  # type: ignore[assignment,misc]
    build_environment = None  # type: ignore[assignment]

from app.config import Config
from app.database import Database
from app.repositories import Repository
from app.setup import build_dispatcher

ADMIN_ID = 111
VOTER1_ID = 222
VOTER2_ID = 333
VOTER3_ID = 444
IMAGES = 4
REWARD = "СПАСИБО ЗА ТВОЕ МНЕНИЕ И ВРЕМЯ"
DESCRIPTION = "Описание опроса для участников"


def find_button(user: UserActor, prefix: str) -> str | None:
    for message in reversed(user.chat.messages):
        if not message.reply_markup:
            continue
        for row in message.reply_markup.inline_keyboard:
            for button in row:
                if button.callback_data and button.callback_data.startswith(prefix):
                    return button.callback_data
    return None


def all_texts(user: UserActor) -> str:
    parts = []
    for message in user.chat.messages:
        if message.text:
            parts.append(message.text)
        if message.caption:
            parts.append(message.caption)
    return "\n".join(parts)


def photo_message_ids(user: UserActor) -> list[int]:
    return [message.message_id for message in user.chat.messages if message.photo]


def bot_texts(user: UserActor) -> str:
    """Тексты бота без пользовательских команд вроде /start."""
    lines = [line for line in all_texts(user).splitlines() if not line.strip().startswith("/")]
    return "\n".join(lines).strip()


def photo_count(user: UserActor) -> int:
    return len(photo_message_ids(user))


def photo(file_id: str) -> list[PhotoSize]:
    return [
        PhotoSize(
            file_id=file_id,
            file_unique_id=f"uniq-{file_id}",
            width=600,
            height=600,
        )
    ]


async def upload_images(admin: UserActor, start: int, count: int) -> None:
    await admin.click("adm:up")
    await admin.click("adm:up:multi")
    for index in range(start, start + count):
        await admin.send(
            None,
            fields={"photo": photo(f"file-{index}"), "caption": f"Image {index + 1}"},
        )
    await asyncio.sleep(2.3)
    await admin.click("adm:up:done")


async def start_survey(voter: UserActor) -> None:
    await voter.send("/start")
    assert "Это бот-опросник. Он будет скидывать тебе пары картинок — выбирай ту, что нравится больше." in all_texts(voter)
    assert "Начни по кнопке ниже" in all_texts(voter)
    button = find_button(voter, "u:begin")
    assert button == "u:begin"
    await voter.click("u:begin")


async def vote_all(voter: UserActor, choice: int = 1) -> int:
    voted = 0
    while True:
        data = find_button(voter, "u:v:")
        if data is None:
            return voted
        _, _, raw_match, _ = data.split(":")
        await voter.click(f"u:v:{raw_match}:{choice}")
        voted += 1
        assert voted < 50


async def main() -> None:
    if build_environment is None:
        print(
            "SKIP: установленная версия aiogram не содержит aiogram.test. "
            "Интеграционный тест требует свежую aiogram 3 (например, 3.34)."
        )
        return
    tmp = Path(tempfile.mkdtemp(prefix="forms_bot_integration_"))
    config = Config(
        bot_token="42:TEST",
        admin_ids=frozenset({ADMIN_ID}),
        db_path=tmp / "db.sqlite3",
        images_dir=tmp / "images",
        backups_dir=tmp / "backups",
        backup_interval_minutes=30,
        backup_keep=10,
        timezone="Europe/Moscow",
        log_level="INFO",
    )
    db = Database(config.db_path)
    await db.connect()
    repo = Repository(db)

    blueprint = Blueprint(
        default=DefaultBotProperties(
            parse_mode=ParseMode.HTML, link_preview_is_disabled=True
        )
    )
    for index in range(12):
        blueprint.add_file(f"file-{index}", b"fake-jpeg-content-" + bytes([index]))
    blueprint.add_file("prize-0", b"fake-prize-content")
    env = build_environment(
        blueprint=blueprint, dispatcher=build_dispatcher(config, repo)
    )
    env.world.default_wait_timeout = 5

    try:
        admin = env.add_user(first_name="Admin", last_name="Root", username="admin", id=ADMIN_ID)
        voter1 = env.add_user(first_name="VoterOne", username="voter1", id=VOTER1_ID)
        voter2 = env.add_user(first_name="VoterTwo", username="voter2", id=VOTER2_ID)
        voter3 = env.add_user(first_name="VoterThree", username="voter3", id=VOTER3_ID)

        # У участника нет доступа к админским командам.
        await voter2.send("/admin")
        await voter2.send("/help")
        assert "Админ-панель" not in all_texts(voter2)
        assert "Справка администратора" not in all_texts(voter2)
        assert find_button(voter2, "adm:") is None

        await admin.send("/help")
        assert "Справка администратора" in all_texts(admin)
        assert "/delete" in all_texts(admin)
        await admin.send("/results")
        assert "Турниров ещё не было" in all_texts(admin)

        # Создание опроса: описание + текст награды.
        await admin.send("/admin")
        assert "Админ-панель" in all_texts(admin)
        await admin.click("adm:new")
        assert "Шаг 1 из 2" in all_texts(admin)
        await admin.send(DESCRIPTION)
        assert "Шаг 2 из 2" in all_texts(admin)
        await admin.send(REWARD)
        assert "Создан опрос" in all_texts(admin)
        tournament = await repo.tournaments.current()
        assert tournament is not None
        tid = tournament["id"]
        assert tournament["description"] == DESCRIPTION
        assert tournament["prize"] == REWARD

        await upload_images(admin, 0, IMAGES)
        assert await repo.images.count(tid) == IMAGES

        # Запуск: никаких лишних рассылок участникам.
        await admin.click("adm:start")
        assert "Запустить опрос" in all_texts(admin)
        await admin.click("adm:startok")
        await env.wait_for_background_tasks()
        tournament = await repo.tournaments.get(tid)
        assert tournament is not None and tournament["status"] == "active"
        assert "Турнир начался" not in all_texts(admin)
        assert "Опрос" in all_texts(admin)

        # --- Первый участник проходит весь опрос бесшовно ---
        await start_survey(voter1)
        texts1 = all_texts(voter1)
        assert DESCRIPTION in texts1
        assert "Осталось ещё 3 пары" in texts1
        assert "Начни по кнопке ниже" not in texts1  # приветствие удалено
        assert photo_count(voter1) == 2
        assert find_button(voter1, "u:v:")

        # Голос 1 -> предпоследняя пара; описание и старая пара удалены.
        await vote_all(voter1, choice=1)
        # vote_all прошёл все пары, поэтому проверим промежуточные подписи отдельно ниже.
        assert "СПАСИБО ЗА ТВОЕ МНЕНИЕ И ВРЕМЯ" in all_texts(voter1)
        assert photo_count(voter1) == 0
        assert find_button(voter1, "u:v:") is None
        part1 = await repo.participations.get(tid, (await repo.users.get_by_tg(VOTER1_ID))["id"])
        assert part1 is not None and part1["completed_at"]
        assert await repo.votes.total(tid) == IMAGES - 1
        tournament = await repo.tournaments.get(tid)
        assert tournament is not None and tournament["status"] == "active"
        # Никаких авто-результатов администратору.
        assert "Результаты опроса" not in all_texts(admin)
        assert "Турнир завершён" not in all_texts(admin)

        # Прошедший участник по кнопке «Начать» снова видит только награду.
        await voter1.send("/start")
        await voter1.click("u:begin")
        assert bot_texts(voter1) == REWARD, repr(bot_texts(voter1))

        # --- Второй участник начинает с нуля и видит промежуточные подписи ---
        await start_survey(voter2)
        assert REWARD not in all_texts(voter2)
        assert DESCRIPTION in all_texts(voter2)
        assert "Осталось ещё 3 пары" in all_texts(voter2)
        assert photo_count(voter2) == 2

        first_photos = photo_message_ids(voter2)
        await vote_all_once(voter2)
        assert "Предпоследняя пара" in all_texts(voter2)
        assert "Осталось ещё 3 пары" not in all_texts(voter2)
        assert DESCRIPTION not in all_texts(voter2)  # описание удалено после первого ответа
        assert photo_count(voter2) == 2
        assert not set(first_photos) & set(photo_message_ids(voter2))

        await vote_all_once(voter2)
        assert "Последняя пара" in all_texts(voter2)

        await vote_all_once(voter2)
        assert bot_texts(voter2) == REWARD, repr(bot_texts(voter2))
        assert photo_count(voter2) == 0
        assert find_button(voter2, "u:v:") is None
        assert await repo.participations.count_completed(tid) == 2
        assert await repo.votes.total(tid) == 2 * (IMAGES - 1)

        # --- /results: сначала картинки, затем текст ---
        marker = len(admin.chat.messages)
        await admin.send("/results")
        new_msgs = admin.chat.messages[marker:]
        photo_pos = [i for i, m in enumerate(new_msgs) if m.photo]
        text_pos = [
            i
            for i, m in enumerate(new_msgs)
            if m.text and "Результаты опроса" in m.text
        ]
        assert photo_pos, "картинки результатов не отправлены"
        assert text_pos, "текст результатов не отправлен"
        assert photo_pos[0] < text_pos[0], "картинки должны идти до текста"
        captions = "\n".join(m.caption or "" for m in new_msgs if m.photo)
        assert ("🏅 Топ-1" in captions) or ("🥇 Победитель" in captions)
        results_text = all_texts(admin)
        assert "Рейтинг изображений" in results_text
        assert "прошли: 2" in results_text

        await admin.send("/export")
        exported = [m for m in admin.chat.messages if m.document is not None]
        assert exported and "CSV" in (exported[-1].caption or "")

        # --- /user: список прошедших, топ-4 картинками, затем кратко ---
        await admin.send("/user")
        lookup_text = admin.chat.messages[-1].text or ""
        assert "Прошедшие опрос" in lookup_text
        assert "1." in lookup_text and "2." in lookup_text
        assert "@voter1" in lookup_text and "VoterOne" in lookup_text
        assert "@voter2" in lookup_text and "VoterTwo" in lookup_text
        assert str(VOTER1_ID) in lookup_text and str(VOTER2_ID) in lookup_text

        marker = len(admin.chat.messages)
        await admin.send("1")
        new_msgs = admin.chat.messages[marker:]
        top_photos = [m for m in new_msgs if m.photo]
        summary_pos = [
            i for i, m in enumerate(new_msgs) if m.text and "Топ-4 участника" in m.text
        ]
        photo_pos = [i for i, m in enumerate(new_msgs) if m.photo]
        assert top_photos and summary_pos and photo_pos[0] < summary_pos[0]
        top_captions = "\n".join(m.caption or "" for m in top_photos)
        assert "🥇 1 место" in top_captions and "🥈 2 место" in top_captions
        assert len([m for m in top_photos if "🥉 3–4 место" in (m.caption or "")]) == 2
        summary = new_msgs[summary_pos[0]].text or ""
        assert "Прошёл опрос: да" in summary
        assert "Прогресс: 3 из 3" in summary
        assert "Последние ответы" not in summary
        assert "@voter1" in summary and str(VOTER1_ID) in summary and "VoterOne" in summary
        history_button = find_button(admin, "adm:uhist:")
        assert history_button

        # Полная история — только по кнопке.
        marker = len(admin.chat.messages)
        await admin.click(history_button)
        await env.wait_for_background_tasks()
        history_docs = [
            m for m in admin.chat.messages[marker:] if m.document is not None
        ]
        assert history_docs
        assert "Полная история ответов" in (history_docs[-1].caption or "")

        # --- /delete: список, подтверждение, удаление ---
        await admin.send("/delete")
        delete_list = admin.chat.messages[-1]
        delete_text = delete_list.text or ""
        assert "Прошедшие опрос" in delete_text
        assert "1." in delete_text and "2." in delete_text
        assert str(VOTER1_ID) in delete_text and str(VOTER2_ID) in delete_text
        assert "@voter1" in delete_text and "VoterOne" in delete_text
        await admin.send("1")
        confirm = admin.chat.messages[-1]
        confirm_text = confirm.text or ""
        assert "Удалить участника из прошедших" in confirm_text
        confirm_button = find_button(admin, "adm:delok:")
        assert confirm_button

        # Передумали — отмена не удаляет.
        if find_button(admin, "adm:delno"):
            await admin.click("adm:delno")
        else:
            await admin.click(confirm_button)
        # После отмены повторим выбор и подтвердим.
        await admin.send("/delete")
        await admin.send("1")
        confirm_button = find_button(admin, "adm:delok:")
        assert confirm_button
        await admin.click(confirm_button)
        assert "Участник удалён из прошедших" in all_texts(admin)

        user1 = await repo.users.get_by_tg(VOTER1_ID)
        assert user1 is not None
        assert await repo.participations.get(tid, user1["id"]) is None
        assert await repo.votes.user_regular_vote_count(tid, user1["id"]) == 0
        assert await repo.participations.count_completed(tid) == 1

        # Удалённый участник снова проходит опрос с самого начала.
        await voter1.send("/start")
        await voter1.click("u:begin")
        assert "Осталось ещё 3 пары" in all_texts(voter1)
        assert REWARD not in all_texts(voter1)
        assert await vote_all(voter1, choice=2) == IMAGES - 1
        assert bot_texts(voter1) == REWARD, repr(bot_texts(voter1))
        assert await repo.participations.count_completed(tid) == 2

        # --- Второй опрос готовим, пока первый ещё идёт у участников ---
        await admin.send("/admin")
        await admin.click("adm:new")
        await admin.click("adm:create:skipdesc")
        assert "Шаг 2 из 2" in all_texts(admin)
        await admin.send(
            None,
            fields={"photo": photo("prize-0"), "caption": "ПОДАРОК С КАРТИНКОЙ"},
        )
        assert "Создан опрос" in all_texts(admin)
        second = await repo.tournaments.latest()
        assert second is not None and second["id"] != tid
        second_id = second["id"]
        assert second["status"] == "draft"
        assert second["prize"] == "ПОДАРОК С КАРТИНКОЙ"
        assert second["prize_image_file_id"] == "prize-0"
        panel_text = all_texts(admin)
        assert "Сейчас участники проходят" in panel_text
        assert f"(#{tid})" in panel_text and f"(#{second_id})" in panel_text

        await upload_images(admin, 4, 2)
        assert await repo.images.count(second_id) == 2
        active = await repo.tournaments.active()
        assert active is not None and active["id"] == tid  # первый всё ещё активен

        # Новый участник до переключения попадает на первый опрос.
        await start_survey(voter3)
        assert DESCRIPTION in all_texts(voter3)
        assert "Осталось ещё 3 пары" in all_texts(voter3)
        old_pair_button = find_button(voter3, "u:v:")
        assert old_pair_button

        # Запускаем второй из панели — он становится текущим для участников.
        await admin.click("adm:start")
        assert f"Запустить опрос #{second_id}" in all_texts(admin)
        await admin.click("adm:startok")
        active = await repo.tournaments.active()
        assert active is not None and active["id"] == second_id
        assert (await repo.tournaments.get(tid))["status"] == "paused"
        assert "Сейчас участники проходят" in all_texts(admin)

        # Голос в старой паре приостановленного опроса не принимается.
        user3 = await repo.users.get_by_tg(VOTER3_ID)
        assert user3 is not None
        await voter3.click(old_pair_button)
        assert await repo.votes.user_regular_vote_count(tid, user3["id"]) == 0

        # Второй участник начинает новый опрос с нуля.
        await start_survey(voter2)
        assert "Последняя пара" in all_texts(voter2)
        assert find_button(voter2, "u:v:")
        assert await vote_all(voter2, choice=1) == 1
        reward_photos = [m for m in voter2.chat.messages if m.photo]
        assert reward_photos, "награда-картинка не отправлена"
        assert reward_photos[-1].caption == "ПОДАРОК С КАРТИНКОЙ"

        # /results второго опроса: 2 картинки с явными местами, затем текст.
        marker = len(admin.chat.messages)
        await admin.send("/results")
        new_msgs = admin.chat.messages[marker:]
        photo_pos = [i for i, m in enumerate(new_msgs) if m.photo]
        text_pos = [
            i
            for i, m in enumerate(new_msgs)
            if m.text and "Результаты опроса" in m.text
        ]
        assert photo_pos and text_pos and photo_pos[0] < text_pos[0]
        captions2 = "\n".join(m.caption or "" for m in new_msgs if m.photo)
        assert "🥇 Победитель" in captions2 and "🥈 2 место" in captions2
        assert f"#{second_id}" in all_texts(admin)

        # «Все опросы»: переключаем текущий опрос для участников.
        await admin.click("adm:list")
        assert "Все опросы" in all_texts(admin)
        assert find_button(admin, f"adm:open:{tid}")
        assert find_button(admin, f"adm:open:{second_id}")
        assert find_button(admin, f"adm:use:{tid}")
        await admin.click(f"adm:use:{tid}")
        active = await repo.tournaments.active()
        assert active is not None and active["id"] == tid
        assert (await repo.tournaments.get(second_id))["status"] == "paused"

        # Открываем второй и возвращаем его участникам кнопкой «Продолжить».
        await admin.click("adm:list")
        await admin.click(f"adm:open:{second_id}")
        assert find_button(admin, "adm:resume")
        await admin.click("adm:resume")
        active = await repo.tournaments.active()
        assert active is not None and active["id"] == second_id
        assert (await repo.tournaments.get(tid))["status"] == "paused"

        print(
            "OK: полный сценарий — опрос, награда, /delete, /results с картинками, "
            "/user с топ-4 и списком, выбор текущего опроса"
        )
    finally:
        await env.dispose()
        await db.close()


async def vote_all_once(voter: UserActor) -> None:
    data = find_button(voter, "u:v:")
    assert data is not None, "нет кнопок пары"
    _, _, raw_match, _ = data.split(":")
    await voter.click(f"u:v:{raw_match}:1")


if __name__ == "__main__":
    asyncio.run(main())
