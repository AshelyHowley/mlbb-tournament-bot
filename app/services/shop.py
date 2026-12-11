"""Магазин за монеты, розыгрыши по билетам и учёт активности в группах.

Префикс в группе (1500 монет): игрок пишет текст до 16 символов, монеты списываются, админ получает заявку
и выдаёт (бот сам ставит подпись, если хватает прав) или отклоняет с возвратом монет.
Розыгрыш: админ задаёт приз, цену билета и срок; билеты покупают за монеты участники группы, которые
пишут в группах не меньше 30 дней и отправили за последние 30 дней не меньше 30 сообщений.
Победитель - случайно, шанс пропорционален числу билетов.
"""
from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from app.services.errors import NotFound, ValidationError
from app.services.tournament_setup import from_db, to_db, utcnow

PREFIX_PRICE = 1500
PREFIX_MAX = 16
MIN_DAYS = 30
MIN_MSGS = 30


@dataclass
class Eligibility:
    days: int
    messages: int

    @property
    def ok(self) -> bool:
        return self.days >= MIN_DAYS and self.messages >= MIN_MSGS


def clean_prefix(raw: str) -> str:
    text = " ".join((raw or "").split())
    if not text or len(text) > PREFIX_MAX:
        raise ValidationError(f"❌ Префикс — от 1 до {PREFIX_MAX} символов.")
    if any(ord(ch) > 0xFFFF or 0x2600 <= ord(ch) <= 0x27BF for ch in text):
        raise ValidationError("❌ Telegram не разрешает эмодзи в подписи участника. Только буквы, цифры и знаки.")
    return text


class ShopService:
    def __init__(self, pool: object, coins, tz: str):
        self.pool, self.coins, self.tz = pool, coins, tz

    def _day(self, now: datetime) -> str:
        return now.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(self.tz)).date().isoformat()

    # ---- активность ----
    async def track(self, user_id: int, now: Optional[datetime] = None) -> None:
        async with self.pool.acquire() as db:
            await db.execute("INSERT INTO group_activity (user_id, day, n) VALUES ($1, $2, 1) "
                             "ON CONFLICT (user_id, day) DO UPDATE SET n = group_activity.n + 1",
                             user_id, self._day(now or utcnow()))

    async def eligibility(self, user_id: int, now: Optional[datetime] = None) -> Eligibility:
        now = now or utcnow()
        today = datetime.fromisoformat(self._day(now))
        since = (today - timedelta(days=30)).date().isoformat()
        async with self.pool.acquire() as db:
            first = await db.fetchval("SELECT min(day) FROM group_activity WHERE user_id = $1", user_id)
            msgs = await db.fetchval("SELECT COALESCE(sum(n), 0) FROM group_activity WHERE user_id = $1 AND day > $2",
                                     user_id, since)
        days = (today - datetime.fromisoformat(first)).days if first else 0
        return Eligibility(days, msgs)

    # ---- магазин ----
    async def buy_prefix(self, user_id: int, text: str) -> int:
        text = clean_prefix(text)
        async with self.pool.acquire() as db:
            async with db.transaction():
                if await db.fetchval("SELECT 1 FROM shop_orders WHERE user_id = $1 AND status = 'pending'", user_id):
                    raise ValidationError("⏳ Прошлая заявка ещё ждёт админа.")
                await self.coins.spend(db, user_id, PREFIX_PRICE, "shop", None)
                return await db.fetchval("INSERT INTO shop_orders (user_id, item, payload, price) "
                                         "VALUES ($1, 'prefix', $2, $3) RETURNING id", user_id, text, PREFIX_PRICE)

    async def order(self, order_id: int):
        async with self.pool.acquire() as db:
            return await db.fetchrow("SELECT * FROM shop_orders WHERE id = $1", order_id)

    async def close_order(self, order_id: int, done: bool):
        async with self.pool.acquire() as db:
            async with db.transaction():
                o = await db.fetchrow("SELECT * FROM shop_orders WHERE id = $1 AND status = 'pending'", order_id)
                if o is None:
                    raise NotFound("Заявка уже обработана.")
                await db.execute("UPDATE shop_orders SET status = $2 WHERE id = $1", order_id,
                                 "done" if done else "refunded")
                if not done:
                    await self.coins.add(o["user_id"], o["price"], "refund", f"order{order_id}", conn=db)
                return o

    # ---- розыгрыши ----
    async def create_raffle(self, prize: str, price: int, days: int, now: Optional[datetime] = None) -> int:
        prize = " ".join((prize or "").split())[:200]
        if not prize:
            raise ValidationError("❌ Укажите приз.")
        if not 1 <= price <= 100000 or not 1 <= days <= 60:
            raise ValidationError("❌ Цена билета 1–100000 монет, срок 1–60 дней.")
        async with self.pool.acquire() as db:
            return await db.fetchval("INSERT INTO raffles (prize, ticket_price, ends_at) VALUES ($1, $2, $3) RETURNING id",
                                     prize, price, to_db((now or utcnow()) + timedelta(days=days)))

    async def open_raffles(self, user_id: int) -> list:
        async with self.pool.acquire() as db:
            return await db.fetch(
                "SELECT r.*, (SELECT COALESCE(sum(n), 0) FROM raffle_tickets t WHERE t.raffle_id = r.id) AS total, "
                "       (SELECT n FROM raffle_tickets t WHERE t.raffle_id = r.id AND t.user_id = $1) AS mine "
                "  FROM raffles r WHERE r.status = 'open' ORDER BY r.ends_at", user_id)

    async def buy_ticket(self, raffle_id: int, user_id: int, now: Optional[datetime] = None) -> int:
        now = now or utcnow()
        el = await self.eligibility(user_id, now)
        if not el.ok:
            raise ValidationError(
                f"❌ Розыгрыш — для активных участников группы: нужно писать в группе не меньше {MIN_DAYS} дней "
                f"(у вас {el.days}) и {MIN_MSGS}+ сообщений за последние 30 дней (у вас {el.messages}).")
        async with self.pool.acquire() as db:
            async with db.transaction():
                r = await db.fetchrow("SELECT * FROM raffles WHERE id = $1 AND status = 'open'", raffle_id)
                if r is None or from_db(r["ends_at"]) <= now:
                    raise ValidationError("Розыгрыш уже закончился.")
                await self.coins.spend(db, user_id, r["ticket_price"], "raffle", None)
                await db.execute("INSERT INTO raffle_tickets (raffle_id, user_id, n) VALUES ($1, $2, 1) "
                                 "ON CONFLICT (raffle_id, user_id) DO UPDATE SET n = raffle_tickets.n + 1",
                                 raffle_id, user_id)
                return await db.fetchval("SELECT n FROM raffle_tickets WHERE raffle_id = $1 AND user_id = $2",
                                         raffle_id, user_id)

    async def draw_due(self, now: Optional[datetime] = None) -> list[tuple]:
        """Разыграть закончившиеся розыгрыши. [(raffle_row, winner_id|None, tickets_total)]."""
        out = []
        async with self.pool.acquire() as db:
            for r in await db.fetch("SELECT * FROM raffles WHERE status = 'open' AND ends_at <= $1",
                                    to_db(now or utcnow())):
                tickets = await db.fetch("SELECT user_id, n FROM raffle_tickets WHERE raffle_id = $1 ORDER BY user_id",
                                         r["id"])
                total = sum(t["n"] for t in tickets)
                winner = None
                if total:
                    pick = secrets.randbelow(total)
                    for t in tickets:
                        pick -= t["n"]
                        if pick < 0:
                            winner = t["user_id"]
                            break
                await db.execute("UPDATE raffles SET status = 'drawn', winner_id = $2 WHERE id = $1", r["id"], winner)
                out.append((dict(r), winner, total))
        return out
