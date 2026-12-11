"""Команды бота: из них Telegram строит кнопку «Меню» слева от поля ввода."""
from __future__ import annotations

import logging

from aiogram import Bot
from aiogram.types import BotCommand, BotCommandScopeChat, BotCommandScopeDefault, MenuButtonCommands

log = logging.getLogger(__name__)

USER_COMMANDS = [
    BotCommand(command="start", description="Главное меню"),
    BotCommand(command="cancel", description="Отменить текущее действие"),
]
ADMIN_COMMANDS = [*USER_COMMANDS, BotCommand(command="admin", description="Панель администратора")]


async def setup_commands(bot: Bot, admin_id: int) -> None:
    """Все видят /start и /cancel, главный админ - ещё и /admin. Ошибка Telegram запуск не роняет."""
    try:
        await bot.set_my_commands(USER_COMMANDS, scope=BotCommandScopeDefault())
        await bot.set_my_commands(ADMIN_COMMANDS, scope=BotCommandScopeChat(chat_id=admin_id))
        await bot.set_chat_menu_button(menu_button=MenuButtonCommands())
    except Exception:
        log.exception("could not set bot commands / menu button")
