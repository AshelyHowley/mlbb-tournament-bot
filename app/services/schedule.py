"""Расписание матчей (примерное) и напоминания капитанам.

Время считается от старта турнира:
- первый раунд сетки - все матчи одновременно в момент старта, на раунд отводится 1 час;
- дальше матчи идут по очереди (раунд за раундом, матч за 3-е место перед финалом), по 30 минут.
Расписание пересчитывается по факту: сыгранный матч сдвигает следующий на время своего окончания.

За 15 минут до матча обоим капитанам (у команды без капитана - регистратору) приходит напоминание:
соперник, его капитан, примерное время и кнопка «🎮 Отправить ID лобби» - бот перешлёт ID сопернику.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.services.errors import NotFound, ServiceError, ValidationError
from app.services.tournament_setup import SetupService, fmt_local, from_db, utcnow
from app.utils.text import esc

log = logging.getLogger(__name__)

FIRST_ROUND_SLOT = timedelta(hours=1)
MATCH_SLOT = timedelta(minutes=30)
REMIND_BEFORE = timedelta(minutes=15)
_LOBBY_RE = re.compile(r"^[A-Za-z0-9\-]{3,20}$")

_MATCHES_SQL = """
SELECT m.id, m.stage_code, s.title AS stage_title, s.sort_order, m.status, m.finished_at, m.reminded,
       m.team_a_id, m.team_b_id, m.winner_id, m.lobby_id, m.lobby_from,
       ta.name AS team_a, tb.name AS team_b,
       COALESCE(ta.captain_id, ta.created_by) AS cap_a, COALESCE(tb.captain_id, tb.created_by) AS cap_b
  FROM matches m JOIN stages s ON s.code = m.stage_code
  LEFT JOIN teams ta ON ta.id = m.team_a_id LEFT JOIN teams tb ON tb.id = m.team_b_id
 WHERE m.tournament_id = (SELECT id FROM tournaments WHERE status = 'active') AND m.stage_code <> 'finalist'
 ORDER BY s.sort_order, m.id
"""


@dataclass(frozen=True)
class Slot:
    match: dict
    at: datetime          # примерное время начала (UTC)
    parallel: bool        # первый раунд: все одновременно

    @property
    def ready(self) -> bool:
        return self.match["team_a_id"] is not None and self.match["team_b_id"] is not None


def lobby_button(match_id: int) -> InlineKeyboardMarkup:
    """Кнопки капитана к матчу: ID лобби сопернику и сдача результата."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎮 Отправить ID лобби", callback_data=f"lb:send:{match_id}")],
        [InlineKeyboardButton(text="🏆 Мы выиграли", callback_data=f"rs:win:{match_id}")],
        [InlineKeyboardButton(text="🚫 Соперник не явился", callback_data=f"ns:claim:{match_id}")],
        [InlineKeyboardButton(text="📜 Правила", callback_data="rules:show")],
    ])


def clean_lobby(raw: str) -> str:
    value = "".join((raw or "").split())
    if not _LOBBY_RE.match(value):
        raise ValidationError("❌ ID лобби: от 3 до 20 латинских букв, цифр или «-». Отправьте ещё раз.")
    return value


def plan(rows: list[dict], start: datetime) -> list[Slot]:
    if not rows:
        return []
    first = min(r["sort_order"] for r in rows)
    round1 = [r for r in rows if r["sort_order"] == first]
    queue = [r for r in rows if r["sort_order"] != first]
    slots = [Slot(r, start, True) for r in round1]
    finished = [from_db(r["finished_at"]) for r in round1 if r["status"] == "finished" and r["finished_at"]]
    cursor = max(finished) if round1 and len(finished) == len(round1) else start + FIRST_ROUND_SLOT
    for r in queue:
        slots.append(Slot(r, cursor, False))
        if r["status"] == "finished" and r["finished_at"]:
            cursor = from_db(r["finished_at"])
        else:
            cursor = cursor + MATCH_SLOT
    return slots


class ScheduleService:
    def __init__(self, pool: object, setup: SetupService):
        self.pool, self.setup = pool, setup

    async def slots(self) -> list[Slot]:
        s = await self.setup.get()
        if not s.complete:
            return []
        async with self.pool.acquire() as conn:
            rows = [dict(r) for r in await conn.fetch(_MATCHES_SQL)]
        return plan(rows, from_db(s.starts_at))

    async def _contact(self, conn, user_id: Optional[int]) -> str:
        if not user_id:
            return "не назначен"
        u = await conn.fetchrow("SELECT username, full_name FROM users WHERE telegram_id = $1", user_id)
        if u and u["username"]:
            return "@" + esc(u["username"])
        return esc(u["full_name"]) + " (без username — пишите через бота)" if u and u["full_name"] else "без username"

    async def tick(self, bot: Bot, tz: str, now: Optional[datetime] = None) -> int:
        """Разослать напоминания, время которых пришло. Возвращает число отправленных сообщений."""
        now = now or utcnow()
        s = await self.setup.get()
        if not s.complete or not s.auto_mode:
            return 0
        sent = 0
        for slot in await self.slots():
            m = slot.match
            if m["reminded"] or m["status"] == "finished" or not slot.ready or slot.at - REMIND_BEFORE > now:
                continue
            async with self.pool.acquire() as conn:
                # помечаем сразу: напоминание не повторится, даже если Telegram ответит ошибкой
                if await conn.execute("UPDATE matches SET reminded = 1 WHERE id = $1 AND reminded = 0", m["id"]) != "UPDATE 1":
                    continue
                contact_a, contact_b = await self._contact(conn, m["cap_a"]), await self._contact(conn, m["cap_b"])
            minutes = int((slot.at - now).total_seconds() // 60)
            when = (f"через {minutes} мин (≈ {fmt_local(slot.at, tz)})" if minutes >= 2 else "начинается сейчас")
            bans = f"\n🚫 Баны героев: {esc(s.hero_bans)}" if s.hero_bans else ""
            if s.rules:
                bans += "\n📜 Перед матчем проверьте правила турнира: кнопка «📜 Правила»."
            for cap, me, opp, opp_contact in ((m["cap_a"], m["team_a"], m["team_b"], contact_b),
                                             (m["cap_b"], m["team_b"], m["team_a"], contact_a)):
                if not cap:
                    continue
                text = (
                    f"⏰ <b>Ваш матч {when}</b>\n\n"
                    f"🏆 {esc(m['stage_title'])} · «{esc(me)}» vs «{esc(opp)}»\n"
                    f"👑 Капитан соперника: {opp_contact}\n"
                    "🕒 Расписание примерное: время сдвигается, если предыдущие матчи идут дольше или быстрее.\n\n"
                    f"Лобби создаётся по договорённости. Когда лобби будет готово, нажмите кнопку ниже и отправьте "
                    f"ID — бот перешлёт его сопернику. После игры капитан победителя нажимает «🏆 Мы выиграли».{bans}"
                )
                try:
                    await bot.send_message(cap, text, reply_markup=lobby_button(m["id"]))
                    sent += 1
                except TelegramAPIError:
                    log.info("match reminder to %s not delivered", cap)
        return sent

    async def match_for_captain(self, match_id: int, user_id: int) -> tuple[dict, int, str, str]:
        """Матч, где user_id - капитан (или регистратор) одной из команд.
        Возвращает (матч, капитан соперника, своя команда, команда соперника)."""
        async with self.pool.acquire() as conn:
            rows = [dict(r) for r in await conn.fetch(_MATCHES_SQL)]
        m = next((r for r in rows if r["id"] == match_id), None)
        if m is None:
            raise NotFound("Матч")
        if m["status"] == "finished":
            raise ServiceError("ℹ️ Этот матч уже сыгран.")
        if user_id == m["cap_a"]:
            return m, m["cap_b"], m["team_a"], m["team_b"]
        if user_id == m["cap_b"]:
            return m, m["cap_a"], m["team_b"], m["team_a"]
        raise ServiceError("❌ Отправить ID лобби может только капитан команды из этого матча.")

    async def save_lobby(self, match_id: int, user_id: int, lobby: str) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE matches SET lobby_id = $1, lobby_from = $2 WHERE id = $3", lobby, user_id, match_id)
