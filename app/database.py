from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

import aiosqlite

log = logging.getLogger(__name__)

SCHEMA_PATH = Path(__file__).with_name("schema.sql")

try:  # aiosqlite.Row существует во всех поддерживаемых версиях
    Row = aiosqlite.Row
except AttributeError:  # pragma: no cover
    Row = sqlite3.Row


class Database:
    """Небольшая обёртка над SQLite.

    Все запросы используют параметры и обычный SQL, поэтому слой легко
    переносится на PostgreSQL (меняются только драйвер и placeholders).
    Запись сериализуется блокировкой, чтение идёт напрямую.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._conn: aiosqlite.Connection | None = None
        self._write_lock = asyncio.Lock()

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("База данных не подключена")
        return self._conn

    async def connect(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = Row
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA foreign_keys=ON")
        await self._conn.execute("PRAGMA busy_timeout=5000")
        await self._conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        await self._migrate()
        await self._conn.commit()
        log.info("База данных подключена: %s", self.path)

    async def _migrate(self) -> None:
        """Добавляет новые поля в уже существующую базу без потери данных."""
        cursor = await self._conn.execute("PRAGMA table_info(tournaments)")
        columns = {row[1] for row in await cursor.fetchall()}
        await cursor.close()
        for name, ddl in (
            ("description", "TEXT"),
            ("prize", "TEXT"),
            ("prize_image_file_id", "TEXT"),
            ("prize_image_local_path", "TEXT"),
            ("prize_image_is_document", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if name not in columns:
                await self._conn.execute(
                    f"ALTER TABLE tournaments ADD COLUMN {name} {ddl}"
                )
                log.info("Миграция: добавлено поле tournaments.%s", name)

        cursor = await self._conn.execute("PRAGMA table_info(images)")
        image_columns = {row[1] for row in await cursor.fetchall()}
        await cursor.close()
        if "is_document" not in image_columns:
            await self._conn.execute(
                "ALTER TABLE images ADD COLUMN is_document INTEGER NOT NULL DEFAULT 0"
            )
            await self._conn.execute(
                """
                UPDATE images SET is_document = 1
                WHERE lower(local_path) NOT LIKE '%.jpg'
                  AND lower(local_path) NOT LIKE '%.jpeg'
                """
            )
            log.info("Миграция: добавлено поле images.is_document")

        cursor = await self._conn.execute("PRAGMA table_info(matches)")
        match_columns = {row[1] for row in await cursor.fetchall()}
        await cursor.close()
        if "user_id" not in match_columns:
            # Старая общая сетка несовместима с персональными прохождениями:
            # очищаем незавершённые тестовые голоса и пересоздаём таблицу пар.
            await self._conn.execute("DELETE FROM votes")
            await self._conn.execute("DELETE FROM matches")
            await self._conn.execute("DROP TABLE matches")
            await self._conn.execute(
                """
                CREATE TABLE matches (
                    id                INTEGER PRIMARY KEY AUTOINCREMENT,
                    tournament_id     INTEGER NOT NULL REFERENCES tournaments(id) ON DELETE CASCADE,
                    user_id           INTEGER REFERENCES users(id) ON DELETE CASCADE,
                    round             INTEGER NOT NULL,
                    slot              INTEGER NOT NULL,
                    image1_id         INTEGER REFERENCES images(id),
                    image2_id         INTEGER REFERENCES images(id),
                    is_bye            INTEGER NOT NULL DEFAULT 0,
                    is_tiebreak       INTEGER NOT NULL DEFAULT 0,
                    parent_match_id   INTEGER REFERENCES matches(id) ON DELETE CASCADE,
                    status            TEXT NOT NULL DEFAULT 'pending',
                    winner_id         INTEGER REFERENCES images(id),
                    is_tie           INTEGER NOT NULL DEFAULT 0,
                    created_at        TEXT NOT NULL,
                    closed_at         TEXT,
                    UNIQUE (tournament_id, user_id, round, slot, is_tiebreak)
                )
                """
            )
            # В старой модели турнир «завершался» после прохождения одним
            # участником. Возвращаем последний такой турнир в работу, чтобы
            # его могли пройти остальные (картинки, описание и награда целы).
            cursor = await self._conn.execute(
                "SELECT 1 FROM tournaments WHERE status IN ('draft', 'active', 'paused') LIMIT 1"
            )
            has_open = await cursor.fetchone()
            await cursor.close()
            if has_open is None:
                cursor = await self._conn.execute(
                    """
                    SELECT id FROM tournaments
                    WHERE status = 'finished'
                    ORDER BY id DESC LIMIT 1
                    """
                )
                latest = await cursor.fetchone()
                await cursor.close()
                if latest is not None:
                    await self._conn.execute(
                        """
                        UPDATE tournaments
                        SET status = 'active', finished_at = NULL, current_round = 1
                        WHERE id = ?
                        """,
                        (int(latest[0]),),
                    )
                    log.info(
                        "Миграция: турнир #%s снова открыт для прохождения", latest[0]
                    )
            log.info("Миграция: таблица matches пересоздана под персональные сетки")
        await self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_matches_user "
            "ON matches(tournament_id, user_id, round, status)"
        )

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None
            log.info("Соединение с базой данных закрыто")

    async def fetchone(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        cursor = await self.conn.execute(sql, params)
        row = await cursor.fetchone()
        await cursor.close()
        return dict(row) if row is not None else None

    async def fetchall(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        cursor = await self.conn.execute(sql, params)
        rows = await cursor.fetchall()
        await cursor.close()
        return [dict(row) for row in rows]

    async def execute(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        """Выполняет одиночный запрос и возвращает lastrowid."""
        async with self._write_lock:
            cursor = await self.conn.execute(sql, params)
            await self.conn.commit()
            last_id = cursor.lastrowid
            await cursor.close()
            return int(last_id or 0)

    async def executemany(self, sql: str, params: list[tuple[Any, ...]]) -> None:
        async with self._write_lock:
            await self.conn.executemany(sql, params)
            await self.conn.commit()

    @asynccontextmanager
    async def write(self) -> AsyncIterator[aiosqlite.Connection]:
        """Транзакция на запись. Внутри используйте только переданный conn."""
        async with self._write_lock:
            try:
                await self.conn.execute("BEGIN IMMEDIATE")
                yield self.conn
                await self.conn.commit()
            except BaseException:
                await self.conn.rollback()
                raise

    async def backup(self, dest_dir: Path, keep: int) -> Path | None:
        """Создаёт консистентную копию базы и удаляет старые копии."""
        dest_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dest = dest_dir / f"tournament-{stamp}.sqlite3"
        async with self._write_lock:
            try:
                await self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                await asyncio.to_thread(self._sync_backup, dest)
            except Exception:
                log.exception("Не удалось создать резервную копию")
                return None
        for old in sorted(dest_dir.glob("tournament-*.sqlite3"), reverse=True)[keep:]:
            try:
                old.unlink()
            except OSError:
                log.warning("Не удалось удалить старую копию %s", old)
        log.info("Резервная копия базы: %s", dest)
        return dest

    def _sync_backup(self, dest: Path) -> None:
        source = sqlite3.connect(self.path)
        try:
            target = sqlite3.connect(dest)
            try:
                source.backup(target)
            finally:
                target.close()
        finally:
            source.close()
