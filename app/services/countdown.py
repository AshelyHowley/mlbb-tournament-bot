"""Прогресс регистрации и обратный отсчёт до старта.

- В главном меню: команды N/лимит (полных составов, в листе ожидания), сколько до закрытия регистрации
  и до старта, личное время матча игрока.
- Напоминания всем зарегистрированным за 24 ч, 1 ч и 15 мин до старта (если бот был выключен -
  только самое свежее из пропущенных).
- Живой пост в группе: появляется, когда анкета заполнена и регистрация открыта, закрепляется и
  обновляется (не чаще раза в минуту и только если текст изменился); на старте - «Турнир начался!».
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Optional

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

from app.services.team import MAX_TEAM_SIZE
from app.services.tournament_setup import fmt_local, from_db, utcnow
from app.utils.text import esc

log = logging.getLogger(__name__)

REMINDERS = ((1, timedelta(hours=24), "24 часа"), (2, timedelta(hours=1), "1 час"), (3, timedelta(minutes=15), "15 минут"))
_ACTIVE = "(SELECT id FROM tournaments WHERE status = 'active')"


def human(delta: timedelta) -> str:
    mins = max(int(delta.total_seconds() // 60), 0)
    d, rest = divmod(mins, 24 * 60)
    h, m = divmod(rest, 60)
    if d:
        return f"{d} д {h} ч" if h else f"{d} д"
    if h:
        return f"{h} ч {m} мин" if m else f"{h} ч"
    return f"{m} мин"


class CountdownService:
    def __init__(self, pool: object, setup, schedule, reg, tz: str):
        self.pool, self.setup, self.schedule, self.reg, self.tz = pool, setup, schedule, reg, tz

    async def counts(self) -> dict:
        async with self.pool.acquire() as db:
            rows = await db.fetch(
                "SELECT t.waitlisted, (SELECT count(*) FROM team_members m WHERE m.team_id = t.id) AS size "
                f"  FROM teams t WHERE t.tournament_id = {_ACTIVE}")
        main = [r for r in rows if not r["waitlisted"]]
        wait = [r for r in rows if r["waitlisted"]]
        return {"teams": len(main), "full": sum(1 for r in main if r["size"] >= MAX_TEAM_SIZE),
                "wait": len(wait), "wait_full": sum(1 for r in wait if r["size"] >= MAX_TEAM_SIZE)}

    async def progress_lines(self, now: Optional[datetime] = None) -> list[str]:
        now = now or utcnow()
        s = await self.setup.get()
        if not s.complete:
            return []
        c = await self.counts()
        line = f"👥 Зарегистрировано {c['teams']}/{s.team_limit} команд (полных составов: {c['full']})"
        if c["wait"]:
            line += f"\n⏳ В листе ожидания: {c['wait']} (полных: {c['wait_full']})"
        lines = [line]
        close, start = from_db(s.reg_close_at), from_db(s.starts_at)
        if await self.reg.is_open() and close and close > now:
            lines.append(f"⏰ До закрытия регистрации: {human(close - now)}")
        if start and start > now:
            lines.append(f"🚀 До старта: {human(start - now)}")
        return lines

    async def my_match(self, user_id: int) -> Optional[str]:
        async with self.pool.acquire() as db:
            team = await db.fetchval(f"SELECT team_id FROM team_members m JOIN teams t ON t.id = m.team_id "
                                     f"WHERE m.user_id = $1 AND t.tournament_id = {_ACTIVE}", user_id)
        if team is None:
            return None
        for sl in await self.schedule.slots():
            m = sl.match
            if m["status"] == "finished" or team not in (m["team_a_id"], m["team_b_id"]):
                continue
            rival = m["team_b"] if m["team_a_id"] == team else m["team_a"]
            vs = f" против «{esc(rival)}»" if rival and sl.ready else " (соперник определится позже)"
            return f"🎮 Ваш матч: ≈ {fmt_local(sl.at, self.tz)} · {esc(m['stage_title'])}{vs}"
        return None

    async def _players(self) -> list[int]:
        async with self.pool.acquire() as db:
            rows = await db.fetch(
                f"SELECT m.user_id FROM team_members m JOIN teams t ON t.id = m.team_id WHERE t.tournament_id = {_ACTIVE} "
                f"AND t.waitlisted = 0 UNION SELECT user_id FROM solo_players WHERE tournament_id = {_ACTIVE}")
        return [r["user_id"] for r in rows]

    async def remind(self, bot: Bot, now: Optional[datetime] = None) -> int:
        now = now or utcnow()
        s = await self.setup.get()
        start = from_db(s.starts_at) if s.complete else None
        if start is None or now >= start:
            return 0
        async with self.pool.acquire() as db:
            stage = await db.fetchval("SELECT countdown_stage FROM tournaments WHERE status = 'active'") or 0
        due = [r for r in REMINDERS if r[0] > stage and now >= start - r[1]]
        if not due:
            return 0
        code, _, label = due[-1]  # пропущенные ранние не догоняем - только самое свежее
        async with self.pool.acquire() as db:
            await db.execute("UPDATE tournaments SET countdown_stage = $1 WHERE status = 'active'", code)
        sent = 0
        for uid in await self._players():
            text = f"⏰ До старта турнира «{esc(s.name)}» осталось {label} ({fmt_local(start, self.tz)})."
            mine = await self.my_match(uid)
            if mine:
                text += "\n" + mine
            try:
                await bot.send_message(uid, text)
                sent += 1
            except TelegramAPIError:
                pass
        return sent

    async def live_post(self, bot: Bot, chat_id, now: Optional[datetime] = None) -> Optional[str]:
        """Создать / обновить живой пост в группе. Возвращает действие ('posted' / 'edited' / 'done') или None."""
        now = now or utcnow()
        s = await self.setup.get()
        if not s.complete:
            return None
        async with self.pool.acquire() as db:
            t = await db.fetchrow("SELECT live_chat, live_msg, live_text, live_done FROM tournaments WHERE status = 'active'")
        if t is None or t["live_done"]:
            return None
        start = from_db(s.starts_at)
        started = start is not None and now >= start
        if t["live_msg"] is None and (started or not await self.reg.is_open()):
            return None  # пост появляется только с открытием регистрации
        if started:
            text = f"🚀 <b>Турнир «{esc(s.name)}» начался!</b>\nСетка и результаты — в боте. Удачи всем командам!"
        else:
            text = "\n".join([f"🏆 <b>Турнир «{esc(s.name)}»</b>", f"🚀 Старт: {fmt_local(start, self.tz)}", ""]
                             + await self.progress_lines(now)
                             + ["", "🔓 Регистрация открыта — жмите в боте «Регистрация»." if await self.reg.is_open()
                                else "🔒 Регистрация закрыта."])
        if t["live_msg"] is not None and text == t["live_text"]:
            return None
        try:
            if t["live_msg"] is None:
                msg = await bot.send_message(chat_id, text)
                chat, mid, action = str(chat_id), msg.message_id, "posted"
                try:
                    await bot.pin_chat_message(chat_id, mid, disable_notification=True)
                except TelegramAPIError as e:
                    log.info("countdown: cannot pin live post: %s", e)
            else:
                chat, mid, action = t["live_chat"], t["live_msg"], "edited"
                await bot.edit_message_text(text, chat_id=chat, message_id=mid)
        except TelegramAPIError as e:
            log.warning("countdown: live post failed: %s", e)
            return None
        done = 1 if started else 0
        if started:
            action = "done"
            try:
                await bot.unpin_chat_message(chat, message_id=mid)
            except TelegramAPIError:
                pass
        async with self.pool.acquire() as db:
            await db.execute("UPDATE tournaments SET live_chat = $1, live_msg = $2, live_text = $3, live_done = $4 "
                             "WHERE status = 'active'", chat, mid, text, done)
        return action
