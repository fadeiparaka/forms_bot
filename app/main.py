from __future__ import annotations

import asyncio
import logging
from contextlib import suppress

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BotCommand, BotCommandScopeChat, LinkPreviewOptions

from .config import Config, load_config
from .database import Database
from .repositories import Repository
from .setup import build_dispatcher

log = logging.getLogger(__name__)

USER_COMMANDS = [
    BotCommand(command="start", description="Начать и получить пару"),
]

ADMIN_COMMANDS = [
    BotCommand(command="start", description="Начать и получить пару"),
    BotCommand(command="help", description="Справка"),
    BotCommand(command="admin", description="Админ-панель"),
    BotCommand(command="results", description="Результаты опроса"),
    BotCommand(command="export", description="Экспорт CSV"),
    BotCommand(command="user", description="Поиск участника"),
    BotCommand(command="delete", description="Удалить прошедшего участника"),
]


async def _setup_commands(bot: Bot, config: Config) -> None:
    await bot.set_my_commands(USER_COMMANDS)
    for admin_id in config.admin_ids:
        try:
            await bot.set_my_commands(
                ADMIN_COMMANDS, scope=BotCommandScopeChat(chat_id=admin_id)
            )
        except TelegramAPIError as exc:
            log.warning("Не удалось установить команды для админа %s: %s", admin_id, exc)


async def _backup_loop(config: Config, db: Database) -> None:
    while True:
        await asyncio.sleep(config.backup_interval_minutes * 60)
        try:
            await db.backup(config.backups_dir, config.backup_keep)
        except Exception:
            log.exception("Ошибка фонового резервного копирования")


async def main() -> None:
    config = load_config()
    logging.basicConfig(
        level=getattr(logging, config.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)

    config.images_dir.mkdir(parents=True, exist_ok=True)
    config.backups_dir.mkdir(parents=True, exist_ok=True)

    db = Database(config.db_path)
    await db.connect()
    repo = Repository(db)

    bot = Bot(
        token=config.bot_token,
        default=DefaultBotProperties(
            parse_mode=ParseMode.HTML,
            link_preview=LinkPreviewOptions(is_disabled=True),
        ),
    )
    dispatcher = build_dispatcher(config, repo)

    backup_task = asyncio.create_task(_backup_loop(config, db))
    try:
        await _setup_commands(bot, config)
        await db.backup(config.backups_dir, config.backup_keep)
        log.info("Бот запущен. Администраторы: %s", sorted(config.admin_ids))
        await dispatcher.start_polling(
            bot, allowed_updates=dispatcher.resolve_used_update_types()
        )
    finally:
        backup_task.cancel()
        with suppress(asyncio.CancelledError):
            await backup_task
        await db.backup(config.backups_dir, config.backup_keep)
        await db.close()
        await bot.session.close()
        log.info("Бот остановлен")
