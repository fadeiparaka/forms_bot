from __future__ import annotations

import random
from typing import Any

from .bracket import bracket_size, build_first_round
from .repositories import Repository
from .utils import utc_now_iso


class TournamentError(Exception):
    """Ожидаемая ошибка турнирной логики (показывается администратору)."""


# ---------------------------------------------------------------- создание


async def create_tournament(
    repo: Repository,
    name: str,
    description: str = "",
    prize: str = "",
    prize_image_file_id: str | None = None,
    prize_image_local_path: str | None = None,
    prize_image_is_document: bool = False,
) -> dict[str, Any]:
    now = utc_now_iso()
    async with repo.db.write() as conn:
        cursor = await conn.execute(
            """
            INSERT INTO tournaments
                (name, status, created_at, description, prize,
                 prize_image_file_id, prize_image_local_path, prize_image_is_document)
            VALUES (?, 'draft', ?, ?, ?, ?, ?, ?)
            """,
            (
                name,
                now,
                description.strip(),
                prize.strip(),
                prize_image_file_id,
                prize_image_local_path,
                1 if prize_image_is_document else 0,
            ),
        )
        tournament_id = int(cursor.lastrowid or 0)
        await cursor.close()
    tournament = await repo.tournaments.get(tournament_id)
    if tournament is None:
        raise TournamentError("Не удалось создать турнир.")
    return tournament


async def start_tournament(repo: Repository, tournament_id: int) -> dict[str, Any]:
    """Фиксирует случайную жеребьёвку и открывает приём ответов."""
    tournament = await repo.tournaments.get(tournament_id)
    if tournament is None:
        raise TournamentError("Турнир не найден.")
    if tournament["status"] != "draft":
        raise TournamentError("Турнир уже запущен.")

    images = await repo.images.all(tournament_id)
    count = len(images)
    if count < 2:
        raise TournamentError("Для запуска нужно минимум 2 изображения.")

    image_ids = [int(image["id"]) for image in images]
    random.shuffle(image_ids)
    size = bracket_size(count)
    rounds = size.bit_length() - 1
    now = utc_now_iso()

    async with repo.db.write() as conn:
        cursor = await conn.execute(
            "SELECT status FROM tournaments WHERE id = ?", (tournament_id,)
        )
        row = await cursor.fetchone()
        await cursor.close()
        if row is None or row["status"] != "draft":
            raise TournamentError("Турнир уже запущен.")
        for seed, image_id in enumerate(image_ids, start=1):
            await conn.execute(
                "UPDATE images SET seed = ?, eliminated_round = NULL, final_place = NULL WHERE id = ?",
                (seed, image_id),
            )
        await conn.execute(
            "DELETE FROM matches WHERE tournament_id = ?",
            (tournament_id,),
        )
        # Участники всегда проходят только один опрос — текущий.
        await conn.execute(
            "UPDATE tournaments SET status = 'paused' WHERE status = 'active' AND id != ?",
            (tournament_id,),
        )
        await conn.execute(
            """
            UPDATE tournaments
            SET status = 'active', size = ?, rounds = ?, current_round = 1,
                started_at = ?, finished_at = NULL
            WHERE id = ?
            """,
            (size, rounds, now, tournament_id),
        )

    return {
        "images": count,
        "size": size,
        "rounds": rounds,
        "byes": size - count,
        "matches": count - 1,
    }


# ------------------------------------------------------- персональное прохождение


async def ensure_participation(
    repo: Repository, tournament_id: int, user_id: int
) -> dict[str, Any]:
    """Создаёт участнику личную сетку первого раунда, если её ещё нет."""
    async with repo.db.write() as conn:
        cursor = await conn.execute(
            "SELECT * FROM tournaments WHERE id = ?", (tournament_id,)
        )
        tournament = await cursor.fetchone()
        await cursor.close()
        if tournament is None:
            raise TournamentError("Турнир не найден.")
        if tournament["status"] != "active":
            raise TournamentError("Приём ответов сейчас недоступен.")

        cursor = await conn.execute(
            "SELECT * FROM participations WHERE tournament_id = ? AND user_id = ?",
            (tournament_id, user_id),
        )
        existing = await cursor.fetchone()
        await cursor.close()
        if existing is not None:
            return {"participation": dict(existing), "created": False}

        cursor = await conn.execute(
            """
            SELECT id FROM images
            WHERE tournament_id = ? AND seed IS NOT NULL
            ORDER BY seed
            """,
            (tournament_id,),
        )
        image_ids = [int(row["id"]) for row in await cursor.fetchall()]
        await cursor.close()
        if len(image_ids) < 2:
            raise TournamentError("В турнире недостаточно изображений.")
        size = int(tournament["size"] or bracket_size(len(image_ids)))
        pairs = build_first_round(image_ids, size)
        now = utc_now_iso()

        cursor = await conn.execute(
            """
            INSERT INTO participations (tournament_id, user_id, started_at, current_round)
            VALUES (?, ?, ?, 1)
            """,
            (tournament_id, user_id, now),
        )
        participation_id = int(cursor.lastrowid or 0)
        await cursor.close()
        for pair in pairs:
            status = "closed" if pair["is_bye"] else "open"
            await conn.execute(
                """
                INSERT INTO matches
                    (tournament_id, user_id, round, slot, image1_id, image2_id, is_bye,
                     is_tiebreak, parent_match_id, status, winner_id, created_at, closed_at)
                VALUES (?, ?, 1, ?, ?, ?, ?, 0, NULL, ?, ?, ?, ?)
                """,
                (
                    tournament_id,
                    user_id,
                    pair["slot"],
                    pair["image1_id"],
                    pair["image2_id"],
                    pair["is_bye"],
                    status,
                    pair["winner_id"],
                    now,
                    now if pair["is_bye"] else None,
                ),
            )

    participation = await repo.participations.get(tournament_id, user_id)
    assert participation is not None
    return {"participation": participation, "created": True, "participation_id": participation_id}


async def make_current(repo: Repository, tournament_id: int) -> dict[str, Any]:
    """Делает опрос текущим для участников; прежний активный ставится на паузу."""
    tournament = await repo.tournaments.get(tournament_id)
    if tournament is None:
        raise TournamentError("Опрос не найден.")
    if tournament["status"] == "draft":
        await start_tournament(repo, tournament_id)
    elif tournament["status"] != "active":
        async with repo.db.write() as conn:
            await conn.execute(
                "UPDATE tournaments SET status = 'paused' WHERE status = 'active' AND id != ?",
                (tournament_id,),
            )
            await conn.execute(
                """
                UPDATE tournaments
                SET status = 'active', finished_at = NULL
                WHERE id = ?
                """,
                (tournament_id,),
            )
    updated = await repo.tournaments.get(tournament_id)
    assert updated is not None
    return updated


async def cast_vote(
    repo: Repository,
    *,
    match_id: int,
    tg_id: int,
    choice: int,
    tournament_id: int | None = None,
) -> dict[str, Any]:
    """Сохраняет ответ участника в его личной паре."""
    user = await repo.users.get_by_tg(tg_id)
    if user is None:
        return {"status": "not_registered"}
    if not user["is_participant"]:
        return {"status": "not_participant"}
    if choice not in (1, 2):
        return {"status": "invalid"}

    async with repo.db.write() as conn:
        cursor = await conn.execute(
            "SELECT * FROM matches WHERE id = ?",
            (match_id,),
        )
        row = await cursor.fetchone()
        await cursor.close()
        if row is None:
            return {"status": "closed"}
        match = dict(row)
        if tournament_id is not None and match["tournament_id"] != tournament_id:
            return {"status": "closed"}
        tournament_id = int(match["tournament_id"])

        cursor = await conn.execute(
            "SELECT status FROM tournaments WHERE id = ?", (tournament_id,)
        )
        trow = await cursor.fetchone()
        await cursor.close()
        if trow is None:
            return {"status": "closed"}
        if trow["status"] != "active":
            return {
                "status": "paused" if trow["status"] == "paused" else "closed",
                "tournament_id": tournament_id,
            }

        if match["user_id"] != user["id"]:
            return {"status": "closed"}
        if match["status"] != "open" or match["is_bye"]:
            return {"status": "closed"}
        if match["image1_id"] is None or match["image2_id"] is None:
            return {"status": "closed"}

        chosen_id = match["image1_id"] if choice == 1 else match["image2_id"]
        created_at = utc_now_iso()
        cursor = await conn.execute(
            """
            INSERT OR IGNORE INTO votes
                (tournament_id, match_id, user_id, image1_id, image2_id,
                 chosen_image_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                tournament_id,
                match_id,
                user["id"],
                match["image1_id"],
                match["image2_id"],
                chosen_id,
                created_at,
            ),
        )
        inserted = cursor.rowcount > 0
        await cursor.close()
        if not inserted:
            return {"status": "duplicate"}

        # В личной сетке один голос сразу определяет победителя пары.
        await conn.execute(
            """
            UPDATE matches
            SET status = 'closed', winner_id = ?, is_tie = 0, closed_at = ?
            WHERE id = ?
            """,
            (chosen_id, created_at, match_id),
        )

        return {
            "status": "ok",
            "match": match,
            "chosen_id": chosen_id,
            "tournament_id": tournament_id,
        }


async def advance_user_round(
    repo: Repository, tournament_id: int, user_id: int
) -> dict[str, Any]:
    """Закрывает раунд личной сетки и открывает следующий (или завершает опрос)."""
    async with repo.db.write() as conn:
        cursor = await conn.execute(
            "SELECT rounds, status FROM tournaments WHERE id = ?", (tournament_id,)
        )
        tournament = await cursor.fetchone()
        await cursor.close()
        if tournament is None:
            raise TournamentError("Турнир не найден.")

        cursor = await conn.execute(
            "SELECT * FROM participations WHERE tournament_id = ? AND user_id = ?",
            (tournament_id, user_id),
        )
        participation = await cursor.fetchone()
        await cursor.close()
        if participation is None:
            return {"advanced": False, "completed": False}
        participation = dict(participation)
        if participation["completed_at"]:
            return {"advanced": False, "completed": True}

        round_no = int(participation["current_round"] or 1)
        cursor = await conn.execute(
            """
            SELECT * FROM matches
            WHERE tournament_id = ? AND user_id = ? AND round = ? AND is_tiebreak = 0
            ORDER BY slot, id
            """,
            (tournament_id, user_id, round_no),
        )
        matches = [dict(row) for row in await cursor.fetchall()]
        await cursor.close()
        if not matches:
            return {"advanced": False, "completed": False}
        if any(match["status"] == "open" for match in matches):
            return {"advanced": False, "completed": False}

        if round_no >= int(tournament["rounds"] or 0):
            now = utc_now_iso()
            await conn.execute(
                """
                UPDATE participations SET completed_at = ?
                WHERE tournament_id = ? AND user_id = ?
                """,
                (now, tournament_id, user_id),
            )
            return {"advanced": True, "completed": True, "round": round_no}

        winners = [match["winner_id"] for match in matches]
        if any(winner is None for winner in winners) or len(winners) % 2:
            raise TournamentError("Не удалось определить всех победителей раунда.")
        next_round = round_no + 1
        now = utc_now_iso()
        for slot in range(len(winners) // 2):
            await conn.execute(
                """
                INSERT INTO matches
                    (tournament_id, user_id, round, slot, image1_id, image2_id, is_bye,
                     is_tiebreak, parent_match_id, status, winner_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 0, 0, NULL, 'open', NULL, ?)
                """,
                (
                    tournament_id,
                    user_id,
                    next_round,
                    slot,
                    winners[slot * 2],
                    winners[slot * 2 + 1],
                    now,
                ),
            )
        await conn.execute(
            """
            UPDATE participations SET current_round = ?
            WHERE tournament_id = ? AND user_id = ?
            """,
            (next_round, tournament_id, user_id),
        )
        return {"advanced": True, "completed": False, "round": next_round}


async def delete_participant(
    repo: Repository, tournament_id: int, user_id: int
) -> bool:
    """Удаляет прохождение участника, чтобы он мог пройти опрос заново."""
    async with repo.db.write() as conn:
        cursor = await conn.execute(
            """
            SELECT 1 FROM participations
            WHERE tournament_id = ? AND user_id = ?
            """,
            (tournament_id, user_id),
        )
        exists = await cursor.fetchone()
        await cursor.close()
        if exists is None:
            return False
        await conn.execute(
            "DELETE FROM votes WHERE tournament_id = ? AND user_id = ?",
            (tournament_id, user_id),
        )
        await conn.execute(
            "DELETE FROM matches WHERE tournament_id = ? AND user_id = ?",
            (tournament_id, user_id),
        )
        await conn.execute(
            "DELETE FROM participations WHERE tournament_id = ? AND user_id = ?",
            (tournament_id, user_id),
        )
    return True


# --------------------------------------------------------------- пауза/финиш


async def set_paused(repo: Repository, tournament_id: int, paused: bool) -> None:
    tournament = await repo.tournaments.get(tournament_id)
    if tournament is None:
        raise TournamentError("Турнир не найден.")
    if tournament["status"] not in ("active", "paused"):
        raise TournamentError("Опрос ещё не запущен или уже завершён.")
    if paused:
        await repo.tournaments.set_status(tournament_id, "paused")
        return
    # Продолжить = снова сделать текущим для участников.
    async with repo.db.write() as conn:
        await conn.execute(
            "UPDATE tournaments SET status = 'paused' WHERE status = 'active' AND id != ?",
            (tournament_id,),
        )
        await conn.execute(
            "UPDATE tournaments SET status = 'active' WHERE id = ?",
            (tournament_id,),
        )


async def user_top_places(
    repo: Repository, tournament_id: int, user_id: int
) -> list[dict[str, Any]]:
    """Личный топ участника: 1 место, 2 место и полуфиналисты (3–4 место)."""
    tournament = await repo.tournaments.get(tournament_id)
    if tournament is None:
        return []
    rounds = int(tournament["rounds"] or 0)
    if rounds < 1:
        return []
    final_matches = await repo.matches.for_user_round(tournament_id, user_id, rounds)
    final = next((m for m in final_matches if m["winner_id"] is not None), None)
    if final is None:
        return []
    winner_id = final["winner_id"]
    runner_id = (
        final["image2_id"] if winner_id == final["image1_id"] else final["image1_id"]
    )
    places: list[tuple[int, int | None]] = [(1, winner_id), (2, runner_id)]
    if rounds >= 2:
        semifinals = await repo.matches.for_user_round(tournament_id, user_id, rounds - 1)
        for match in semifinals:
            if match["is_bye"] or match["winner_id"] is None:
                continue
            loser_id = (
                match["image2_id"]
                if match["winner_id"] == match["image1_id"]
                else match["image1_id"]
            )
            places.append((3, loser_id))
    result: list[dict[str, Any]] = []
    for place, image_id in places:
        if image_id is None:
            continue
        image = await repo.images.get(image_id)
        if image is not None:
            result.append({"place": place, "image": image})
    return result


async def finish_tournament(repo: Repository, tournament_id: int) -> None:
    tournament = await repo.tournaments.get(tournament_id)
    if tournament is None:
        raise TournamentError("Турнир не найден.")
    if tournament["status"] == "finished":
        return
    if tournament["status"] == "draft":
        raise TournamentError("Турнир ещё не запущен.")
    await repo.tournaments.mark_finished(tournament_id, utc_now_iso())


# -------------------------------------------------------------------- прогресс


async def user_progress(
    repo: Repository, tournament_id: int, user_id: int
) -> tuple[int, int]:
    """Личный прогресс: (сделано выборов, всего сравнений N-1)."""
    total = max(await repo.images.count(tournament_id) - 1, 0)
    done = await repo.votes.user_regular_vote_count(tournament_id, user_id)
    return done, total
