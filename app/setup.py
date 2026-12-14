from __future__ import annotations

from aiogram import Dispatcher

from .config import Config
from .handlers import (
    admin_images,
    admin_menu,
    admin_results,
    admin_users,
    common,
    voting,
)
from .repositories import Repository


def build_dispatcher(config: Config, repo: Repository) -> Dispatcher:
    dispatcher = Dispatcher()
    dispatcher["config"] = config
    dispatcher["repo"] = repo
    for router in (
        common.router,
        voting.router,
        admin_menu.router,
        admin_users.router,
        admin_results.router,
        admin_images.router,
        common.fallback_router,
    ):
        dispatcher.include_router(router)
    return dispatcher
