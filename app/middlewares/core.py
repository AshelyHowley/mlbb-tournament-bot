from __future__ import annotations

import logging
import time
from typing import Any, Callable

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject, User

from app.repositories import users as users_repo

log = logging.getLogger(__name__)


class UserTrackMiddleware(BaseMiddleware):
    """Keeps `users` fresh (username/last seen) with at most one write per user per interval."""

    def __init__(self, pool, interval: float = 300.0, max_cache: int = 5000) -> None:
        self.pool, self.interval, self.max_cache = pool, interval, max_cache
        self._seen: dict[int, tuple[float, str | None]] = {}

    async def __call__(self, handler: Callable, event: TelegramObject, data: dict[str, Any]):
        user: User | None = data.get("event_from_user")
        if user is not None and not user.is_bot:
            now = time.monotonic()
            prev = self._seen.get(user.id)
            # /start always refreshes: it is how a user who blocked the bot earlier becomes reachable again
            is_start = bool(getattr(event, "message", None) and (event.message.text or "").startswith("/start"))
            if is_start or prev is None or now - prev[0] > self.interval or prev[1] != user.username:
                try:
                    async with self.pool.acquire() as conn:
                        await users_repo.upsert_user(conn, user.id, user.username, user.full_name)
                    if len(self._seen) >= self.max_cache:
                        self._seen.clear()
                    self._seen[user.id] = (now, user.username)
                except Exception:
                    log.exception("user tracking failed")
        return await handler(event, data)


class GroupActivityMiddleware(BaseMiddleware):
    """Считает сообщения участников в группах (допуск к розыгрышам). Ничего не блокирует.
    Боту в группе нужно выключить privacy mode (BotFather → /setprivacy → Disable), иначе он видит
    только команды и ответы себе."""

    def __init__(self, shop, cfg) -> None:
        self.shop, self.cfg = shop, cfg

    async def __call__(self, handler: Callable, event: TelegramObject, data: dict[str, Any]):
        msg = getattr(event, "message", None)
        if (msg is not None and msg.chat.type in ("group", "supergroup") and msg.from_user and not msg.from_user.is_bot
                and self.cfg.can_access_bot(msg.from_user.id)):  # закрытый режим: чужих не трогаем вовсе
            try:
                await self.shop.track(msg.from_user.id)
            except Exception:
                log.exception("group activity tracking failed")
        return await handler(event, data)


class GroupCommandMiddleware(BaseMiddleware):
    """Команды бота внутри групп (всё прочее в группах бот не обрабатывает): /bind_support от сотрудника."""

    async def __call__(self, handler: Callable, event: TelegramObject, data: dict[str, Any]):
        msg = getattr(event, "message", None)
        if (msg is not None and msg.chat.type in ("group", "supergroup") and msg.from_user
                and (msg.text or "").split("@")[0].strip() == "/bind_support"):
            from app.handlers.support import bind_in_group
            try:
                await bind_in_group(msg, data["svc"])
            except Exception:
                log.exception("bind_support failed")
            return None
        return await handler(event, data)


class StaffAuditMiddleware(BaseMiddleware):
    """Пишет в журнал каждую кнопку и личное сообщение персонала (кроме главного админа). Ничего не блокирует."""

    def __init__(self, audit) -> None:
        self.audit = audit

    async def __call__(self, handler: Callable, event: TelegramObject, data: dict[str, Any]):
        try:
            cb = getattr(event, "callback_query", None)
            msg = getattr(event, "message", None)
            if cb is not None and cb.from_user and await self.audit.watched(cb.from_user.id):
                from app.services.audit import button_label
                label = button_label(getattr(cb.message, "reply_markup", None), cb.data) if cb.message else None
                await self.audit.record(cb.from_user.id, "button", cb.data or "", label)
            elif (msg is not None and msg.chat.type == "private" and msg.from_user
                  and await self.audit.watched(msg.from_user.id)):
                from app.services.audit import describe_message
                await self.audit.record(msg.from_user.id, "message", describe_message(msg))
        except Exception:
            log.exception("staff audit failed")
        return await handler(event, data)
