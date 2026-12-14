from __future__ import annotations

import json
from typing import Any

from .database import Database
from .utils import normalize_username, utc_now_iso


class UserRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def register(self, tg_id: int, username: str | None, full_name: str) -> dict[str, Any]:
        username = normalize_username(username)
        await self.db.execute(
            """
            INSERT INTO users (tg_id, username, full_name, registered_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(tg_id) DO UPDATE SET
                username = excluded.username,
                full_name = excluded.full_name
            """,
            (tg_id, username, full_name, utc_now_iso()),
        )
        user = await self.get_by_tg(tg_id)
        assert user is not None
        return user

    async def get_by_tg(self, tg_id: int) -> dict[str, Any] | None:
        return await self.db.fetchone("SELECT * FROM users WHERE tg_id = ?", (tg_id,))

    async def get(self, user_id: int) -> dict[str, Any] | None:
        return await self.db.fetchone("SELECT * FROM users WHERE id = ?", (user_id,))

    async def get_by_username(self, username: str) -> dict[str, Any] | None:
        username = normalize_username(username) or ""
        return await self.db.fetchone(
            "SELECT * FROM users WHERE username IS NOT NULL AND LOWER(username) = LOWER(?)",
            (username,),
        )

    async def participants(self) -> list[dict[str, Any]]:
        return await self.db.fetchall(
            "SELECT * FROM users WHERE is_participant = 1 ORDER BY id"
        )

    async def participant_tg_ids(self) -> list[int]:
        rows = await self.db.fetchall(
            "SELECT tg_id FROM users WHERE is_participant = 1 ORDER BY id"
        )
        return [int(row["tg_id"]) for row in rows]

    async def count_participants(self) -> int:
        row = await self.db.fetchone(
            "SELECT COUNT(*) AS n FROM users WHERE is_participant = 1"
        )
        return int(row["n"]) if row else 0

    async def set_participant(self, user_id: int, value: bool) -> None:
        await self.db.execute(
            "UPDATE users SET is_participant = ? WHERE id = ?", (1 if value else 0, user_id)
        )


class TournamentRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def create(
        self,
        name: str,
        description: str | None = None,
        prize: str | None = None,
        prize_image_file_id: str | None = None,
        prize_image_local_path: str | None = None,
        prize_image_is_document: bool = False,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        new_id = await self.db.execute(
            """
            INSERT INTO tournaments
                (name, status, created_at, description, prize,
                 prize_image_file_id, prize_image_local_path, prize_image_is_document)
            VALUES (?, 'draft', ?, ?, ?, ?, ?, ?)
            """,
            (
                name,
                now,
                description or "",
                prize or "",
                prize_image_file_id,
                prize_image_local_path,
                1 if prize_image_is_document else 0,
            ),
        )
        tournament = await self.get(new_id)
        assert tournament is not None
        return tournament

    async def get(self, tournament_id: int) -> dict[str, Any] | None:
        return await self.db.fetchone(
            "SELECT * FROM tournaments WHERE id = ?", (tournament_id,)
        )

    async def latest(self) -> dict[str, Any] | None:
        return await self.db.fetchone(
            "SELECT * FROM tournaments ORDER BY id DESC LIMIT 1"
        )

    async def current(self) -> dict[str, Any] | None:
        """Последний незавершённый турнир, иначе последний завершённый."""
        row = await self.db.fetchone(
            """
            SELECT * FROM tournaments
            WHERE status IN ('draft', 'active', 'paused')
            ORDER BY id DESC LIMIT 1
            """
        )
        return row or await self.latest()

    async def latest_started(self) -> dict[str, Any] | None:
        """Последний турнир, который уже запускали (не черновик)."""
        return await self.db.fetchone(
            "SELECT * FROM tournaments WHERE status != 'draft' ORDER BY id DESC LIMIT 1"
        )

    async def active(self) -> dict[str, Any] | None:
        """Опрос, который сейчас проходят участники."""
        return await self.db.fetchone(
            "SELECT * FROM tournaments WHERE status = 'active' ORDER BY id DESC LIMIT 1"
        )

    async def current_survey(self) -> dict[str, Any] | None:
        """Текущий опрос для команд админа: активный, иначе последний запущенный."""
        return await self.active() or await self.latest_started()

    async def all(self, limit: int = 20) -> list[dict[str, Any]]:
        return await self.db.fetchall(
            "SELECT * FROM tournaments ORDER BY id DESC LIMIT ?", (limit,)
        )

    async def set_status(self, tournament_id: int, status: str) -> None:
        await self.db.execute(
            "UPDATE tournaments SET status = ? WHERE id = ?", (status, tournament_id)
        )

    async def mark_started(
        self, tournament_id: int, size: int, rounds: int, started_at: str
    ) -> None:
        await self.db.execute(
            """
            UPDATE tournaments
            SET status = 'active', size = ?, rounds = ?, current_round = 1, started_at = ?
            WHERE id = ?
            """,
            (size, rounds, started_at, tournament_id),
        )

    async def set_current_round(self, tournament_id: int, round_no: int) -> None:
        await self.db.execute(
            "UPDATE tournaments SET current_round = ? WHERE id = ?",
            (round_no, tournament_id),
        )

    async def mark_finished(self, tournament_id: int, finished_at: str) -> None:
        await self.db.execute(
            "UPDATE tournaments SET status = 'finished', finished_at = ? WHERE id = ?",
            (finished_at, tournament_id),
        )

    async def set_description(self, tournament_id: int, description: str) -> None:
        await self.db.execute(
            "UPDATE tournaments SET description = ? WHERE id = ?",
            (description, tournament_id),
        )

    async def set_prize(self, tournament_id: int, prize: str) -> None:
        await self.db.execute(
            "UPDATE tournaments SET prize = ? WHERE id = ?",
            (prize, tournament_id),
        )

    async def set_prize_media(
        self,
        tournament_id: int,
        file_id: str | None,
        local_path: str | None,
        is_document: bool = False,
    ) -> None:
        await self.db.execute(
            """
            UPDATE tournaments
            SET prize_image_file_id = ?, prize_image_local_path = ?,
                prize_image_is_document = ?
            WHERE id = ?
            """,
            (file_id, local_path, 1 if is_document else 0, tournament_id),
        )


class ImageRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def add(
        self,
        tournament_id: int,
        title: str,
        file_id: str,
        local_path: str,
        is_document: bool = False,
    ) -> dict[str, Any]:
        new_id = await self.db.execute(
            """
            INSERT INTO images
                (tournament_id, title, file_id, local_path, is_document, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (tournament_id, title, file_id, local_path, 1 if is_document else 0, utc_now_iso()),
        )
        image = await self.get(new_id)
        assert image is not None
        return image

    async def get(self, image_id: int) -> dict[str, Any] | None:
        return await self.db.fetchone("SELECT * FROM images WHERE id = ?", (image_id,))

    async def all(self, tournament_id: int) -> list[dict[str, Any]]:
        return await self.db.fetchall(
            "SELECT * FROM images WHERE tournament_id = ? ORDER BY id", (tournament_id,)
        )

    async def page(self, tournament_id: int, offset: int, limit: int) -> list[dict[str, Any]]:
        return await self.db.fetchall(
            "SELECT * FROM images WHERE tournament_id = ? ORDER BY id LIMIT ? OFFSET ?",
            (tournament_id, limit, offset),
        )

    async def count(self, tournament_id: int) -> int:
        row = await self.db.fetchone(
            "SELECT COUNT(*) AS n FROM images WHERE tournament_id = ?", (tournament_id,)
        )
        return int(row["n"]) if row else 0

    async def delete(self, image_id: int) -> None:
        await self.db.execute("DELETE FROM images WHERE id = ?", (image_id,))

    async def set_title(self, image_id: int, title: str) -> None:
        await self.db.execute(
            "UPDATE images SET title = ? WHERE id = ?", (title, image_id)
        )

    async def replace_source(
        self,
        image_id: int,
        file_id: str,
        local_path: str,
        is_document: bool = False,
    ) -> None:
        await self.db.execute(
            """
            UPDATE images SET file_id = ?, local_path = ?, is_document = ?
            WHERE id = ?
            """,
            (file_id, local_path, 1 if is_document else 0, image_id),
        )

    async def seeded_ids(self, tournament_id: int) -> list[int]:
        rows = await self.db.fetchall(
            """
            SELECT id FROM images
            WHERE tournament_id = ? AND seed IS NOT NULL
            ORDER BY seed
            """,
            (tournament_id,),
        )
        return [int(row["id"]) for row in rows]

    async def set_seed(self, image_id: int, seed: int) -> None:
        await self.db.execute("UPDATE images SET seed = ? WHERE id = ?", (seed, image_id))


class MatchRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def insert(
        self,
        *,
        tournament_id: int,
        round_no: int,
        slot: int,
        image1_id: int | None,
        image2_id: int | None,
        user_id: int | None = None,
        is_bye: int = 0,
        is_tiebreak: int = 0,
        parent_match_id: int | None = None,
        status: str = "pending",
        winner_id: int | None = None,
        created_at: str | None = None,
        closed_at: str | None = None,
    ) -> int:
        return await self.db.execute(
            """
            INSERT INTO matches
                (tournament_id, user_id, round, slot, image1_id, image2_id, is_bye,
                 is_tiebreak, parent_match_id, status, winner_id, created_at, closed_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                tournament_id,
                user_id,
                round_no,
                slot,
                image1_id,
                image2_id,
                is_bye,
                is_tiebreak,
                parent_match_id,
                status,
                winner_id,
                created_at or utc_now_iso(),
                closed_at,
            ),
        )

    async def get(self, match_id: int) -> dict[str, Any] | None:
        return await self.db.fetchone("SELECT * FROM matches WHERE id = ?", (match_id,))

    async def get_with_images(self, match_id: int) -> dict[str, Any] | None:
        return await self.db.fetchone(
            """
            SELECT m.*,
                   i1.title AS title1, i1.file_id AS file1, i1.local_path AS path1,
                   i1.is_document AS is_document1,
                   i2.title AS title2, i2.file_id AS file2, i2.local_path AS path2,
                   i2.is_document AS is_document2
            FROM matches m
            LEFT JOIN images i1 ON i1.id = m.image1_id
            LEFT JOIN images i2 ON i2.id = m.image2_id
            WHERE m.id = ?
            """,
            (match_id,),
        )

    async def for_round(
        self, tournament_id: int, round_no: int, include_tiebreaks: bool = False
    ) -> list[dict[str, Any]]:
        sql = (
            "SELECT * FROM matches WHERE tournament_id = ? AND round = ?"
            if include_tiebreaks
            else "SELECT * FROM matches WHERE tournament_id = ? AND round = ? AND is_tiebreak = 0"
        )
        return await self.db.fetchall(sql + " ORDER BY slot, is_tiebreak", (tournament_id, round_no))

    async def all(self, tournament_id: int) -> list[dict[str, Any]]:
        return await self.db.fetchall(
            "SELECT * FROM matches WHERE tournament_id = ? ORDER BY round, slot, is_tiebreak",
            (tournament_id,),
        )

    async def open_matches(self, tournament_id: int) -> list[dict[str, Any]]:
        return await self.db.fetchall(
            """
            SELECT * FROM matches
            WHERE tournament_id = ? AND status = 'open' AND is_bye = 0
            ORDER BY round, slot, is_tiebreak
            """,
            (tournament_id,),
        )

    async def open_round_vote_counts(
        self, tournament_id: int, round_no: int
    ) -> list[tuple[int, int]]:
        """(match_id, число голосов) для открытых пар раунда."""
        rows = await self.db.fetchall(
            """
            SELECT m.id AS match_id, COUNT(v.id) AS n
            FROM matches m
            LEFT JOIN votes v ON v.match_id = m.id
            WHERE m.tournament_id = ? AND m.round = ?
              AND m.is_tiebreak = 0 AND m.is_bye = 0 AND m.status = 'open'
            GROUP BY m.id
            """,
            (tournament_id, round_no),
        )
        return [(int(r["match_id"]), int(r["n"])) for r in rows]

    async def next_for_user(self, tournament_id: int, user_id: int) -> dict[str, Any] | None:
        return await self.db.fetchone(
            """
            SELECT m.* FROM matches m
            WHERE m.tournament_id = ?
              AND m.user_id = ?
              AND m.status = 'open'
              AND m.is_bye = 0
              AND m.image1_id IS NOT NULL
              AND m.image2_id IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM votes v WHERE v.match_id = m.id AND v.user_id = ?
              )
            ORDER BY m.round, m.slot, m.id
            LIMIT 1
            """,
            (tournament_id, user_id, user_id),
        )

    async def for_user_round(
        self, tournament_id: int, user_id: int, round_no: int
    ) -> list[dict[str, Any]]:
        return await self.db.fetchall(
            """
            SELECT * FROM matches
            WHERE tournament_id = ? AND user_id = ? AND round = ? AND is_tiebreak = 0
            ORDER BY slot, id
            """,
            (tournament_id, user_id, round_no),
        )

    async def delete_for_user(self, tournament_id: int, user_id: int) -> None:
        await self.db.execute(
            "DELETE FROM matches WHERE tournament_id = ? AND user_id = ?",
            (tournament_id, user_id),
        )

    async def count_real(self, tournament_id: int) -> int:
        row = await self.db.fetchone(
            """
            SELECT COUNT(*) AS n FROM matches
            WHERE tournament_id = ? AND is_bye = 0 AND is_tiebreak = 0
            """,
            (tournament_id,),
        )
        return int(row["n"]) if row else 0

    async def count_real_by_status(self, tournament_id: int, status: str) -> int:
        row = await self.db.fetchone(
            """
            SELECT COUNT(*) AS n FROM matches
            WHERE tournament_id = ? AND is_bye = 0 AND is_tiebreak = 0 AND status = ?
            """,
            (tournament_id, status),
        )
        return int(row["n"]) if row else 0

    async def count_byes(self, tournament_id: int) -> int:
        row = await self.db.fetchone(
            "SELECT COUNT(*) AS n FROM matches WHERE tournament_id = ? AND is_bye = 1",
            (tournament_id,),
        )
        return int(row["n"]) if row else 0

    async def unresolved_ties(self, tournament_id: int) -> list[dict[str, Any]]:
        return await self.db.fetchall(
            """
            SELECT m.*,
                   i1.title AS title1, i2.title AS title2
            FROM matches m
            LEFT JOIN images i1 ON i1.id = m.image1_id
            LEFT JOIN images i2 ON i2.id = m.image2_id
            WHERE m.tournament_id = ?
              AND m.is_tiebreak = 0
              AND m.is_tie = 1
              AND m.winner_id IS NULL
            ORDER BY m.round, m.slot
            """,
            (tournament_id,),
        )

    async def open_tiebreak_for(self, parent_match_id: int) -> dict[str, Any] | None:
        return await self.db.fetchone(
            """
            SELECT * FROM matches
            WHERE parent_match_id = ? AND is_tiebreak > 0 AND status = 'open'
            ORDER BY is_tiebreak DESC LIMIT 1
            """,
            (parent_match_id,),
        )

    async def max_tiebreak(self, tournament_id: int, round_no: int, slot: int) -> int:
        row = await self.db.fetchone(
            """
            SELECT COALESCE(MAX(is_tiebreak), 0) AS n FROM matches
            WHERE tournament_id = ? AND round = ? AND slot = ?
            """,
            (tournament_id, round_no, slot),
        )
        return int(row["n"]) if row else 0


class AdminStateRepository:
    """Какой опрос администратор открыл в панели."""

    def __init__(self, db: Database) -> None:
        self.db = db

    async def get_tournament_id(self, tg_id: int) -> int | None:
        row = await self.db.fetchone(
            "SELECT tournament_id FROM admin_state WHERE tg_id = ?", (tg_id,)
        )
        if not row or row["tournament_id"] is None:
            return None
        return int(row["tournament_id"])

    async def set_tournament_id(self, tg_id: int, tournament_id: int | None) -> None:
        await self.db.execute(
            """
            INSERT INTO admin_state (tg_id, tournament_id) VALUES (?, ?)
            ON CONFLICT(tg_id) DO UPDATE SET tournament_id = excluded.tournament_id
            """,
            (tg_id, tournament_id),
        )


class ParticipationRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def get(self, tournament_id: int, user_id: int) -> dict[str, Any] | None:
        return await self.db.fetchone(
            "SELECT * FROM participations WHERE tournament_id = ? AND user_id = ?",
            (tournament_id, user_id),
        )

    async def create(self, tournament_id: int, user_id: int) -> dict[str, Any]:
        await self.db.execute(
            """
            INSERT OR IGNORE INTO participations (tournament_id, user_id, started_at, current_round)
            VALUES (?, ?, ?, 1)
            """,
            (tournament_id, user_id, utc_now_iso()),
        )
        row = await self.get(tournament_id, user_id)
        assert row is not None
        return row

    async def set_current_round(
        self, tournament_id: int, user_id: int, round_no: int
    ) -> None:
        await self.db.execute(
            """
            UPDATE participations SET current_round = ?
            WHERE tournament_id = ? AND user_id = ?
            """,
            (round_no, tournament_id, user_id),
        )

    async def mark_completed(self, tournament_id: int, user_id: int, at: str) -> None:
        await self.db.execute(
            """
            UPDATE participations SET completed_at = ?
            WHERE tournament_id = ? AND user_id = ?
            """,
            (at, tournament_id, user_id),
        )

    async def completed_list(self, tournament_id: int) -> list[dict[str, Any]]:
        return await self.db.fetchall(
            """
            SELECT p.id AS participation_id, p.completed_at, p.started_at,
                   u.id AS user_id, u.tg_id, u.username, u.full_name
            FROM participations p
            JOIN users u ON u.id = p.user_id
            WHERE p.tournament_id = ? AND p.completed_at IS NOT NULL
            ORDER BY p.completed_at, p.id
            """,
            (tournament_id,),
        )

    async def count_started(self, tournament_id: int) -> int:
        row = await self.db.fetchone(
            "SELECT COUNT(*) AS n FROM participations WHERE tournament_id = ?",
            (tournament_id,),
        )
        return int(row["n"]) if row else 0

    async def count_completed(self, tournament_id: int) -> int:
        row = await self.db.fetchone(
            """
            SELECT COUNT(*) AS n FROM participations
            WHERE tournament_id = ? AND completed_at IS NOT NULL
            """,
            (tournament_id,),
        )
        return int(row["n"]) if row else 0

    async def get_with_user(self, participation_id: int) -> dict[str, Any] | None:
        return await self.db.fetchone(
            """
            SELECT p.*, u.tg_id, u.username, u.full_name
            FROM participations p
            JOIN users u ON u.id = p.user_id
            WHERE p.id = ?
            """,
            (participation_id,),
        )

    async def delete(self, tournament_id: int, user_id: int) -> None:
        await self.db.execute(
            "DELETE FROM participations WHERE tournament_id = ? AND user_id = ?",
            (tournament_id, user_id),
        )


class VoteRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def insert_vote(
        self,
        *,
        tournament_id: int,
        match_id: int,
        user_id: int,
        image1_id: int,
        image2_id: int,
        chosen_image_id: int,
        created_at: str,
    ) -> bool:
        """Возвращает False, если участник уже голосовал за эту пару."""
        async with self.db.write() as conn:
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
                    user_id,
                    image1_id,
                    image2_id,
                    chosen_image_id,
                    created_at,
                ),
            )
            inserted = cursor.rowcount > 0
            await cursor.close()
            return inserted

    async def has_voted(self, match_id: int, user_id: int) -> bool:
        row = await self.db.fetchone(
            "SELECT 1 AS x FROM votes WHERE match_id = ? AND user_id = ?",
            (match_id, user_id),
        )
        return row is not None

    async def delete_for_user(self, tournament_id: int, user_id: int) -> None:
        await self.db.execute(
            "DELETE FROM votes WHERE tournament_id = ? AND user_id = ?",
            (tournament_id, user_id),
        )

    async def match_counts(self, match_id: int) -> tuple[int, int, int]:
        row = await self.db.fetchone(
            """
            SELECT
                COALESCE(SUM(CASE WHEN chosen_image_id = image1_id THEN 1 ELSE 0 END), 0) AS v1,
                COALESCE(SUM(CASE WHEN chosen_image_id = image2_id THEN 1 ELSE 0 END), 0) AS v2,
                COUNT(*) AS total
            FROM votes WHERE match_id = ?
            """,
            (match_id,),
        )
        if not row:
            return 0, 0, 0
        return int(row["v1"]), int(row["v2"]), int(row["total"])

    async def counts_by_match(self, tournament_id: int) -> dict[int, tuple[int, int]]:
        rows = await self.db.fetchall(
            """
            SELECT match_id,
                   SUM(CASE WHEN chosen_image_id = image1_id THEN 1 ELSE 0 END) AS v1,
                   SUM(CASE WHEN chosen_image_id = image2_id THEN 1 ELSE 0 END) AS v2
            FROM votes WHERE tournament_id = ?
            GROUP BY match_id
            """,
            (tournament_id,),
        )
        return {int(r["match_id"]): (int(r["v1"] or 0), int(r["v2"] or 0)) for r in rows}

    async def user_regular_vote_count(self, tournament_id: int, user_id: int) -> int:
        row = await self.db.fetchone(
            """
            SELECT COUNT(*) AS n FROM votes v
            JOIN matches m ON m.id = v.match_id
            WHERE v.tournament_id = ? AND v.user_id = ?
              AND m.is_tiebreak = 0 AND m.is_bye = 0
            """,
            (tournament_id, user_id),
        )
        return int(row["n"]) if row else 0

    async def user_history(
        self, tournament_id: int, user_id: int
    ) -> list[dict[str, Any]]:
        return await self.db.fetchall(
            """
            SELECT v.*, m.round, m.slot, m.is_tiebreak,
                   i1.title AS title1, i2.title AS title2, ic.title AS chosen_title
            FROM votes v
            JOIN matches m ON m.id = v.match_id
            LEFT JOIN images i1 ON i1.id = v.image1_id
            LEFT JOIN images i2 ON i2.id = v.image2_id
            LEFT JOIN images ic ON ic.id = v.chosen_image_id
            WHERE v.tournament_id = ? AND v.user_id = ?
            ORDER BY v.id
            """,
            (tournament_id, user_id),
        )

    async def user_history_all(self, user_id: int) -> list[dict[str, Any]]:
        return await self.db.fetchall(
            """
            SELECT v.*, t.name AS tournament_name, t.id AS tournament_id,
                   t.rounds AS tournament_rounds,
                   m.round, m.slot, m.is_tiebreak,
                   i1.title AS title1, i2.title AS title2, ic.title AS chosen_title
            FROM votes v
            JOIN tournaments t ON t.id = v.tournament_id
            JOIN matches m ON m.id = v.match_id
            LEFT JOIN images i1 ON i1.id = v.image1_id
            LEFT JOIN images i2 ON i2.id = v.image2_id
            LEFT JOIN images ic ON ic.id = v.chosen_image_id
            WHERE v.user_id = ?
            ORDER BY v.id
            """,
            (user_id,),
        )

    async def all_image_votes(self, tournament_id: int) -> list[dict[str, Any]]:
        return await self.db.fetchall(
            """
            SELECT image1_id, image2_id, chosen_image_id
            FROM votes WHERE tournament_id = ?
            """,
            (tournament_id,),
        )

    async def total(self, tournament_id: int) -> int:
        row = await self.db.fetchone(
            "SELECT COUNT(*) AS n FROM votes WHERE tournament_id = ?", (tournament_id,)
        )
        return int(row["n"]) if row else 0

    async def voters_count(self, tournament_id: int) -> int:
        row = await self.db.fetchone(
            "SELECT COUNT(DISTINCT user_id) AS n FROM votes WHERE tournament_id = ?",
            (tournament_id,),
        )
        return int(row["n"]) if row else 0

    async def all_with_users(self, tournament_id: int) -> list[dict[str, Any]]:
        return await self.db.fetchall(
            """
            SELECT u.tg_id, u.username, u.full_name, u.registered_at, u.is_participant,
                   p.started_at AS started_at, p.completed_at AS completed_at,
                   v.id AS vote_id, v.match_id, v.image1_id, v.image2_id,
                   v.chosen_image_id, v.created_at AS voted_at,
                   m.round, m.is_tiebreak,
                   i1.title AS title1, i2.title AS title2, ic.title AS chosen_title
            FROM users u
            LEFT JOIN participations p ON p.user_id = u.id AND p.tournament_id = ?
            LEFT JOIN votes v ON v.user_id = u.id AND v.tournament_id = ?
            LEFT JOIN matches m ON m.id = v.match_id
            LEFT JOIN images i1 ON i1.id = v.image1_id
            LEFT JOIN images i2 ON i2.id = v.image2_id
            LEFT JOIN images ic ON ic.id = v.chosen_image_id
            ORDER BY u.id, v.id
            """,
            (tournament_id, tournament_id),
        )

    async def history_lines(self, tournament_id: int, user_id: int) -> list[dict[str, Any]]:
        return await self.user_history(tournament_id, user_id)


class UiRepository:
    """Помнит id сообщений бота в чате, чтобы удалять предыдущие перед новыми."""

    def __init__(self, db: Database) -> None:
        self.db = db

    async def get_ids(self, chat_id: int) -> list[int]:
        row = await self.db.fetchone(
            "SELECT message_ids FROM ui_messages WHERE chat_id = ?", (chat_id,)
        )
        if not row:
            return []
        try:
            values = json.loads(row["message_ids"])
        except (TypeError, ValueError):
            return []
        return [int(value) for value in values if isinstance(value, int)]

    async def set_ids(self, chat_id: int, message_ids: list[int]) -> None:
        payload = json.dumps([int(value) for value in message_ids])
        await self.db.execute(
            """
            INSERT INTO ui_messages (chat_id, message_ids) VALUES (?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET message_ids = excluded.message_ids
            """,
            (chat_id, payload),
        )

    async def add_ids(self, chat_id: int, message_ids: list[int]) -> None:
        current = await self.get_ids(chat_id)
        merged = list(dict.fromkeys([*current, *[int(v) for v in message_ids]]))[-30:]
        await self.set_ids(chat_id, merged)

    async def clear(self, chat_id: int) -> None:
        await self.db.execute("DELETE FROM ui_messages WHERE chat_id = ?", (chat_id,))


class Repository:
    """Контейнер репозиториев — один объект передаётся в хендлеры."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self.users = UserRepository(db)
        self.tournaments = TournamentRepository(db)
        self.images = ImageRepository(db)
        self.matches = MatchRepository(db)
        self.votes = VoteRepository(db)
        self.ui = UiRepository(db)
        self.participations = ParticipationRepository(db)
        self.admin_state = AdminStateRepository(db)
