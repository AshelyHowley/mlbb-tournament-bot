"""Монеты: общий баланс игрока (для всех групп), журнал движений в coin_ledger.

Начисляются за угаданные прогнозы и ежедневный бонус; тратятся в магазине и на билеты розыгрышей.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional
from zoneinfo import ZoneInfo

from app.services.errors import ValidationError
from app.services.tournament_setup import utcnow

DAILY_BONUS = 10


class CoinService:
    def __init__(self, pool: object, tz: str):
        self.pool, self.tz = pool, tz

    async def balance(self, user_id: int, conn=None) -> int:
        if conn is not None:
            return await conn.fetchval("SELECT COALESCE(sum(amount), 0) FROM coin_ledger WHERE user_id = $1", user_id)
        async with self.pool.acquire() as c:
            return await self.balance(user_id, c)

    async def add(self, user_id: int, amount: int, reason: str, ref: Optional[str] = None, conn=None) -> bool:
        """Начислить (или списать при amount < 0). С ref - не больше одного раза на (user, reason, ref)."""
        sql = ("INSERT INTO coin_ledger (user_id, amount, reason, ref) VALUES ($1, $2, $3, $4) "
               "ON CONFLICT DO NOTHING RETURNING id")
        if conn is not None:
            return await conn.fetchval(sql, user_id, amount, reason, ref) is not None
        async with self.pool.acquire() as c:
            return await c.fetchval(sql, user_id, amount, reason, ref) is not None

    async def spend(self, conn, user_id: int, amount: int, reason: str, ref: Optional[str] = None) -> int:
        """Списать внутри транзакции вызывающего; ValidationError, если монет не хватает. Возвращает остаток."""
        have = await self.balance(user_id, conn)
        if have < amount:
            raise ValidationError(f"❌ Не хватает монет: нужно {amount}, у вас {have}.")
        await conn.execute("INSERT INTO coin_ledger (user_id, amount, reason, ref) VALUES ($1, $2, $3, $4)",
                           user_id, -amount, reason, ref)
        return have - amount

    async def daily(self, user_id: int, now: Optional[datetime] = None) -> bool:
        day = (now or utcnow()).replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo(self.tz)).date().isoformat()
        return await self.add(user_id, DAILY_BONUS, "daily", day)
