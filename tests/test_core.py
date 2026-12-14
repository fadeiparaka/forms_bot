"""Проверка логики опроса без Telegram.

Запуск:  python tests/test_core.py
"""

from __future__ import annotations

import asyncio
import sqlite3
import sys
import tempfile
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import services
from app.bracket import bracket_size, build_first_round, seed_order
from app.database import Database
from app.export import build_csv
from app.repositories import Repository
from app.results import select_result_images
from app.stats import build_stats

TZ = ZoneInfo("Europe/Moscow")
_OPEN_DBS: list[Database] = []


async def make_repo(voters: int = 2) -> tuple[Database, Repository, list[dict]]:
    tmp = Path(tempfile.mkdtemp(prefix="forms_bot_test_"))
    db = Database(tmp / "test.sqlite3")
    await db.connect()
    _OPEN_DBS.append(db)
    repo = Repository(db)
    users = []
    for index in range(voters):
        users.append(
            await repo.users.register(
                900000 + index, f"voter{index}", f"Voter {index}"
            )
        )
    return db, repo, users


async def new_tournament(
    repo: Repository,
    name: str,
    images: int,
    *,
    description: str = "",
    prize: str = "",
) -> dict:
    tournament = await services.create_tournament(repo, name, description, prize)
    for index in range(images):
        await repo.images.add(
            tournament["id"],
            f"Image {index + 1}",
            f"file-{index}",
            f"/tmp/nonexistent-{index}.jpg",
        )
    return tournament


async def play_user(
    repo: Repository, tournament_id: int, user: dict, mode: str = "first"
) -> int:
    await services.ensure_participation(repo, tournament_id, user["id"])
    votes = 0
    while True:
        match = await repo.matches.next_for_user(tournament_id, user["id"])
        if match is None:
            break
        if mode == "first":
            choice = 1
        elif mode == "second":
            choice = 2
        else:
            choice = 1 + ((match["id"] + user["id"]) % 2)
        result = await services.cast_vote(
            repo,
            tournament_id=tournament_id,
            match_id=match["id"],
            tg_id=user["tg_id"],
            choice=choice,
        )
        assert result["status"] == "ok", result
        votes += 1
        await services.advance_user_round(repo, tournament_id, user["id"])
        assert votes <= 200
    participation = await repo.participations.get(tournament_id, user["id"])
    assert participation is not None and participation["completed_at"]
    return votes


def check_bracket_structure() -> None:
    assert seed_order(8) == [1, 8, 4, 5, 2, 7, 3, 6]
    for count in range(2, 130):
        size = bracket_size(count)
        assert size >= count and size & (size - 1) == 0
        pairs = build_first_round(list(range(1, count + 1)), size)
        assert len(pairs) == size // 2
        byes = [p for p in pairs if p["is_bye"]]
        assert len(byes) == size - count
        assert all(not (p["image1_id"] is None and p["image2_id"] is None) for p in pairs)
        assert all(
            p["image1_id"] is None
            or p["image2_id"] is None
            or p["image1_id"] != p["image2_id"]
            for p in pairs
        )
        real = [p for p in pairs if not p["is_bye"]]
        assert len(real) == count - size // 2
    print("OK: сетка и bye для N=2..129")


async def test_full_tournaments() -> None:
    for images in (2, 3, 4, 5, 6, 7, 8, 9, 14, 15, 16, 17, 27, 32, 33, 64, 100):
        db, repo, users = await make_repo(voters=1)
        tournament = await new_tournament(repo, f"T{images}", images)
        info = await services.start_tournament(repo, tournament["id"])
        assert info["matches"] == images - 1
        assert info["size"] == bracket_size(images)
        assert info["byes"] == bracket_size(images) - images

        done = await play_user(repo, tournament["id"], users[0])
        assert done == images - 1, (images, done)

        matches = await repo.matches.all(tournament["id"])
        real = [m for m in matches if not m["is_bye"] and m["is_tiebreak"] == 0]
        assert len(real) == images - 1
        assert all(m["status"] == "closed" for m in matches)
        assert all(m["user_id"] == users[0]["id"] for m in matches)
        assert await repo.matches.next_for_user(tournament["id"], users[0]["id"]) is None

        # Глобальный статус не меняется после прохождения одним человеком —
        # новые участники могут начинать.
        current = await repo.tournaments.get(tournament["id"])
        assert current is not None and current["status"] == "active"
        await db.close()
    print("OK: полные персональные турниры для разных N")


async def test_independent_participants_and_resume() -> None:
    db, repo, users = await make_repo(voters=2)
    tournament = await new_tournament(repo, "Independent", 8)
    await services.start_tournament(repo, tournament["id"])
    tid = tournament["id"]

    # Первый участник прошёл целиком — второй и новый может начать.
    assert await play_user(repo, tid, users[0], mode="first") == 7
    await services.ensure_participation(repo, tid, users[1]["id"])
    first_match = await repo.matches.next_for_user(tid, users[1]["id"])
    assert first_match is not None
    res = await services.cast_vote(
        repo, tournament_id=tid, match_id=first_match["id"], tg_id=users[1]["tg_id"], choice=2
    )
    assert res["status"] == "ok"
    await services.advance_user_round(repo, tid, users[1]["id"])

    # Второй голос в ту же пару отклоняется (пара уже закрыта).
    again = await services.cast_vote(
        repo, tournament_id=tid, match_id=first_match["id"], tg_id=users[1]["tg_id"], choice=1
    )
    assert again["status"] == "closed"

    # «Перезапуск»: переподключаемся к той же базе и продолжаем.
    db2 = Database(db.path)
    await db2.connect()
    repo2 = Repository(db2)
    next_match = await repo2.matches.next_for_user(tid, users[1]["id"])
    assert next_match is not None and next_match["id"] != first_match["id"]
    left = await play_user(repo2, tid, users[1], mode="second")
    assert left == 6

    part1 = await repo2.participations.get(tid, users[0]["id"])
    part2 = await repo2.participations.get(tid, users[1]["id"])
    assert part1 and part1["completed_at"] and part2 and part2["completed_at"]
    assert await repo2.votes.voters_count(tid) == 2
    assert await repo2.votes.total(tid) == 14

    # Чужую пару нельзя проголосовать.
    fresh = await repo2.users.register(900099, "fresh", "Fresh")
    await services.ensure_participation(repo2, tid, fresh["id"])
    fresh_match = await repo2.matches.next_for_user(tid, fresh["id"])
    assert fresh_match is not None
    foreign = await services.cast_vote(
        repo2, tournament_id=tid, match_id=fresh_match["id"], tg_id=users[0]["tg_id"], choice=1
    )
    assert foreign["status"] == "closed"

    await db2.close()
    await db.close()
    print("OK: независимые участники, продолжение после перезапуска, защита пар")


async def test_stats_export_delete() -> None:
    db, repo, users = await make_repo(voters=2)
    tournament = await new_tournament(
        repo, "Stats", 5, description="Описание", prize="СПАСИБО ЗА ТВОЁ МНЕНИЕ И ВРЕМЯ"
    )
    tid = tournament["id"]
    await services.start_tournament(repo, tid)
    await play_user(repo, tid, users[0], mode="first")
    await play_user(repo, tid, users[1], mode="second")

    stats = await build_stats(repo, tid)
    assert stats is not None
    summary = stats["summary"]
    assert summary["images"] == 5
    assert summary["votes"] == 8
    assert summary["voters"] == 2
    assert summary["completed"] == 2
    assert summary["started"] == 2
    assert summary["matches_planned"] == 4
    assert sum(item["wins"] for item in stats["images"]) == 8
    assert sum(item["total"] for item in stats["images"]) == 16
    assert sum(item["first"] for item in stats["images"]) == 2
    assert sum(item["second"] for item in stats["images"]) == 2
    assert sum(item["third"] for item in stats["images"]) == 4
    # Рейтинг отсортирован по местам: сначала победители, потом вторые, потом 3–4.
    firsts = [item["first"] for item in stats["ranking"]]
    assert firsts == sorted(firsts, reverse=True)

    result = await build_csv(repo, tid, TZ)
    assert result is not None
    data, filename = result
    assert data.startswith(b"\xef\xbb\xbf")
    assert filename.startswith(f"tournament_{tid}_")
    text = data.decode("utf-8-sig")
    assert "РАЗДЕЛ 1. УЧАСТНИКИ И ИСТОРИЯ ОТВЕТОВ" in text
    assert "РАЗДЕЛ 2. СТАТИСТИКА ИЗОБРАЖЕНИЙ" in text
    assert "РАЗДЕЛ 3. ОБЩАЯ СТАТИСТИКА ОПРОСА" in text
    assert "Прошёл опрос" in text
    assert "СПАСИБО ЗА ТВОЁ МНЕНИЕ И ВРЕМЯ" in text
    assert text.count("Раунд ") >= 8

    # Удаление прошедшего участника: он может пройти заново, данные первого прохода стёрты.
    assert await services.delete_participant(repo, tid, users[0]["id"])
    assert not await services.delete_participant(repo, tid, users[0]["id"])
    assert await repo.participations.get(tid, users[0]["id"]) is None
    assert await repo.votes.user_regular_vote_count(tid, users[0]["id"]) == 0
    stats_after = await build_stats(repo, tid)
    assert stats_after is not None
    assert stats_after["summary"]["votes"] == 4
    assert stats_after["summary"]["completed"] == 1
    assert await play_user(repo, tid, users[0], mode="alternate") == 4
    stats_again = await build_stats(repo, tid)
    assert stats_again is not None
    assert stats_again["summary"]["votes"] == 8
    assert stats_again["summary"]["completed"] == 2
    await db.close()
    print("OK: статистика, CSV, удаление и повторное прохождение")


async def test_pause_finish_and_legacy_migration() -> None:
    db, repo, users = await make_repo(voters=1)
    tournament = await new_tournament(repo, "Pause", 4)
    tid = tournament["id"]
    await services.start_tournament(repo, tid)
    await services.ensure_participation(repo, tid, users[0]["id"])
    await services.set_paused(repo, tid, True)
    match = await repo.matches.next_for_user(tid, users[0]["id"])
    assert match is not None
    paused = await services.cast_vote(
        repo, tournament_id=tid, match_id=match["id"], tg_id=users[0]["tg_id"], choice=1
    )
    assert paused["status"] == "paused"
    await services.set_paused(repo, tid, False)
    ok = await services.cast_vote(
        repo, tournament_id=tid, match_id=match["id"], tg_id=users[0]["tg_id"], choice=1
    )
    assert ok["status"] == "ok"
    await services.finish_tournament(repo, tid)
    current = await repo.tournaments.get(tid)
    assert current is not None and current["status"] == "finished"
    await db.close()

    # Старая база с общей сеткой без user_id должна мигрировать без ошибок.
    tmp = Path(tempfile.mkdtemp(prefix="forms_bot_legacy_"))
    path = tmp / "old.sqlite3"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, tg_id INTEGER UNIQUE,
            username TEXT, full_name TEXT NOT NULL, registered_at TEXT NOT NULL,
            is_participant INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE tournaments (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft', size INTEGER NOT NULL DEFAULT 0,
            rounds INTEGER NOT NULL DEFAULT 0, current_round INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT);
        CREATE TABLE images (id INTEGER PRIMARY KEY AUTOINCREMENT, tournament_id INTEGER NOT NULL,
            title TEXT NOT NULL, file_id TEXT NOT NULL, local_path TEXT NOT NULL,
            seed INTEGER, eliminated_round INTEGER, final_place INTEGER, created_at TEXT NOT NULL);
        CREATE TABLE matches (id INTEGER PRIMARY KEY AUTOINCREMENT, tournament_id INTEGER NOT NULL,
            round INTEGER NOT NULL, slot INTEGER NOT NULL, image1_id INTEGER, image2_id INTEGER,
            is_bye INTEGER NOT NULL DEFAULT 0, is_tiebreak INTEGER NOT NULL DEFAULT 0,
            parent_match_id INTEGER, status TEXT NOT NULL DEFAULT 'pending', winner_id INTEGER,
            is_tie INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, closed_at TEXT,
            UNIQUE (tournament_id, round, slot, is_tiebreak));
        CREATE TABLE votes (id INTEGER PRIMARY KEY AUTOINCREMENT, tournament_id INTEGER NOT NULL,
            match_id INTEGER NOT NULL, user_id INTEGER NOT NULL, image1_id INTEGER NOT NULL,
            image2_id INTEGER NOT NULL, chosen_image_id INTEGER NOT NULL, created_at TEXT NOT NULL,
            UNIQUE (user_id, match_id));
        INSERT INTO tournaments (name, status, size, rounds, current_round, created_at)
            VALUES ('Legacy', 'active', 2, 1, 1, '2026-01-01T00:00:00+00:00');
        INSERT INTO images (tournament_id, title, file_id, local_path, seed, created_at)
            VALUES (1, 'A', 'f1', '/tmp/a.jpg', 1, '2026-01-01'),
                   (1, 'B', 'f2', '/tmp/b.jpg', 2, '2026-01-01');
        """
    )
    conn.commit()
    conn.close()
    legacy = Database(path)
    await legacy.connect()
    repo_legacy = Repository(legacy)
    columns = {row["name"] for row in await legacy.fetchall("PRAGMA table_info(matches)")}
    assert "user_id" in columns
    tournament_columns = {
        row["name"] for row in await legacy.fetchall("PRAGMA table_info(tournaments)")
    }
    assert "prize_image_file_id" in tournament_columns
    assert await repo_legacy.matches.all(1) == []
    user = await repo_legacy.users.register(1, "u", "User")
    await services.ensure_participation(repo_legacy, 1, user["id"])
    assert await play_user(repo_legacy, 1, user) == 1
    await legacy.close()
    print("OK: пауза, завершение и миграция старой базы")


async def test_top_places_and_selection() -> None:
    db, repo, users = await make_repo(voters=1)
    cases = (
        (2, [1, 2]),
        (3, [1, 2, 3]),
        (4, [1, 2, 3, 3]),
        (8, [1, 2, 3, 3]),
    )
    for images, expected_places in cases:
        tournament = await new_tournament(repo, f"Top{images}", images)
        await services.start_tournament(repo, tournament["id"])
        await play_user(repo, tournament["id"], users[0], mode="first")
        top = await services.user_top_places(
            repo, tournament["id"], users[0]["id"]
        )
        assert [entry["place"] for entry in top] == expected_places, images
        ids = [entry["image"]["id"] for entry in top]
        assert len(set(ids)) == len(ids)
    await db.close()

    def item(
        image_id: int,
        first: int = 0,
        second: int = 0,
        third: int = 0,
        wins: int = 0,
    ) -> dict:
        return {
            "id": image_id,
            "title": f"I{image_id}",
            "first": first,
            "second": second,
            "third": third,
            "wins": wins,
            "losses": 0,
            "total": 1,
            "percent": 50.0,
        }

    clear = [
        item(1, 2, 0, 0, 5),
        item(2, 0, 2, 0, 4),
        item(3, 0, 0, 2, 3),
        item(4, 0, 0, 1, 2),
    ]
    images, mode = select_result_images(clear)
    assert mode == "places" and [i["id"] for i in images] == [1, 2, 3]

    close = [
        item(1, 2, 0, 0, 5),
        item(2, 2, 0, 0, 5),
        item(3, 1, 0, 0, 3),
        item(4, 1, 0, 0, 2),
        item(5, 0, 1, 0, 1),
        item(6, 0, 0, 0, 0),
    ]
    images, mode = select_result_images(close)
    assert mode == "top" and len(images) == 5

    tie_third = [
        item(1, 2, 0, 0, 5),
        item(2, 1, 1, 0, 4),
        item(3, 0, 1, 0, 2),
        item(4, 0, 1, 0, 2),
        item(5, 0, 0, 1, 1),
    ]
    images, mode = select_result_images(tie_third)
    assert mode == "top" and len(images) == 5
    assert select_result_images([]) == ([], "places")

    two = [item(1, 1, 0, 0, 1), item(2, 0, 1, 0, 0)]
    images, mode = select_result_images(two)
    assert mode == "places" and len(images) == 2
    print("OK: личный топ-4 и выбор картинок для /results")


async def test_multiple_tournaments_selection() -> None:
    db, repo, _users = await make_repo(voters=1)
    first = await new_tournament(repo, "First", 2)
    second = await new_tournament(repo, "Second", 2)
    await services.start_tournament(repo, first["id"])
    active = await repo.tournaments.active()
    assert active is not None and active["id"] == first["id"]
    assert (await repo.tournaments.get(second["id"]))["status"] == "draft"

    # Запуск второго делает его текущим, первый уходит на паузу.
    await services.start_tournament(repo, second["id"])
    assert (await repo.tournaments.get(first["id"]))["status"] == "paused"
    active = await repo.tournaments.active()
    assert active is not None and active["id"] == second["id"]

    # Продолжить первый — снова сделать текущим.
    await services.set_paused(repo, first["id"], False)
    active = await repo.tournaments.active()
    assert active is not None and active["id"] == first["id"]
    assert (await repo.tournaments.get(second["id"]))["status"] == "paused"

    await services.finish_tournament(repo, first["id"])
    assert await repo.tournaments.active() is None
    reopened = await services.make_current(repo, second["id"])
    assert reopened["status"] == "active"
    active = await repo.tournaments.active()
    assert active is not None and active["id"] == second["id"]

    # Новый черновик можно готовить, пока другой опрос идёт у участников.
    third = await new_tournament(repo, "Third", 2)
    assert third["status"] == "draft"
    await db.close()
    print("OK: выбор текущего опроса и несколько турниров одновременно")


async def main() -> None:
    check_bracket_structure()
    await test_full_tournaments()
    await test_independent_participants_and_resume()
    await test_stats_export_delete()
    await test_pause_finish_and_legacy_migration()
    await test_top_places_and_selection()
    await test_multiple_tournaments_selection()
    for db in _OPEN_DBS:
        if db.path.exists():
            await db.close()
    print("ВСЕ ТЕСТЫ ПРОЙДЕНЫ")


if __name__ == "__main__":
    asyncio.run(main())
