"""Чат поддержки капитанов. Капитаны на время турнира вступают в чат по ссылке (по умолчанию -
ссылка от организатора). Чтобы бот мог проверять участие, сотрудник пишет в этом чате /bind_support
(бот должен быть там админом). Тогда подтверждение чек-ина требует, чтобы капитан был в чате."""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

from app.services.subscription import is_member_status

log = logging.getLogger(__name__)

DEFAULT_LINK = "https://t.me/+2mdpBPUfETs1Y2Fi"
_ACTIVE = "(SELECT id FROM tournaments WHERE status = 'active')"


class SupportService:
    def __init__(self, pool: object):
        self.pool = pool

    async def _get(self, key: str) -> Optional[str]:
        async with self.pool.acquire() as db:
            return await db.fetchval("SELECT value FROM settings WHERE key = $1", key)

    async def _set(self, key: str, value: Optional[str]) -> None:
        async with self.pool.acquire() as db:
            if value is None:
                await db.execute("DELETE FROM settings WHERE key = $1", key)
            else:
                await db.execute("INSERT INTO settings (key, value) VALUES ($1, $2) "
                                 "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value", key, value)

    async def link(self) -> str:
        return await self._get("support_link") or DEFAULT_LINK

    async def set_link(self, link: str) -> None:
        await self._set("support_link", link)

    async def chat_id(self) -> Optional[int]:
        raw = await self._get("support_chat_id")
        return int(raw) if raw else None

    async def bind(self, chat_id: int) -> None:
        await self._set("support_chat_id", str(chat_id))

    async def is_member(self, bot: Bot, user_id: int) -> Optional[bool]:
        """True/False - состоит ли в чате; None - проверить нельзя (чат не привязан или Telegram не ответил)."""
        chat = await self.chat_id()
        if chat is None:
            return None
        try:
            return is_member_status(await asyncio.wait_for(bot.get_chat_member(chat, user_id), 10))
        except (TelegramAPIError, asyncio.TimeoutError):
            return None

    async def captains_to_invite(self) -> list:
        """Капитаны основного состава, которым ещё не отправлено приглашение (помечаются сразу)."""
        async with self.pool.acquire() as db:
            rows = await db.fetch(
                "UPDATE teams SET support_invited = 1 WHERE support_invited = 0 AND waitlisted = 0 "
                f"AND captain_id IS NOT NULL AND tournament_id = {_ACTIVE} RETURNING id, name, captain_id")
        return list(rows)

    async def last_captains(self) -> list[int]:
        """Капитаны последнего завершённого турнира - чтобы убрать их из чата после турнира."""
        async with self.pool.acquire() as db:
            rows = await db.fetch(
                "SELECT DISTINCT captain_id FROM teams WHERE captain_id IS NOT NULL AND tournament_id = "
                "(SELECT id FROM tournaments WHERE status <> 'active' ORDER BY completed_at DESC LIMIT 1)")
        return [r["captain_id"] for r in rows]
