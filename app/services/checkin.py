"""Чек-ин: капитаны подтверждают, что команда на месте.

Время отсчитывается от старта турнира (анкета, tournaments.starts_at):
- за 2 ч - капитану приходит приглашение с кнопкой «✅ Мы на месте»;
- за 1 ч - напоминание тем, кто не подтвердил;
- за 45 мин (дедлайн) - предупреждение: 15 минут дополнительного времени;
- за 30 мин - неподтвердившие команды снимаются, админ получает итог и распределяет места.
Команду, которая уже стоит в сетке, бот не снимает (удаление стёрло бы её матчи) - только сообщает админу.

Кнопку получает капитан, а у команды без капитана - регистратор. Чек-ин работает, когда анкета заполнена
и включена автоматика (та же, что открывает и закрывает регистрацию).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.services.admin import AdminService
from app.services.errors import NotFound, ServiceError
from app.services.tournament_setup import SetupService, fmt_local, from_db, to_db, utcnow
from app.utils.text import esc

log = logging.getLogger(__name__)

OPEN_BEFORE = timedelta(hours=2)
REMIND_BEFORE = timedelta(hours=1)
DEADLINE_BEFORE = timedelta(minutes=45)
GRACE = timedelta(minutes=15)
REMOVE_BEFORE = DEADLINE_BEFORE - GRACE  # 30 мин до старта

INVITED, REMINDED, WARNED = 1, 2, 3


class CheckinClosed(ServiceError):
    def __init__(self):
        super().__init__("ℹ️ Чек-ин сейчас не идёт.")


@dataclass(frozen=True)
class Window:
    start: datetime

    @property
    def opens(self) -> datetime:
        return self.start - OPEN_BEFORE

    @property
    def reminder(self) -> datetime:
        return self.start - REMIND_BEFORE

    @property
    def deadline(self) -> datetime:
        return self.start - DEADLINE_BEFORE

    @property
    def removal(self) -> datetime:
        return self.start - REMOVE_BEFORE


@dataclass
class TickReport:
    opened: bool = False
    messages: int = 0
    removed: list[str] = field(default_factory=list)
    kept_in_bracket: list[str] = field(default_factory=list)
    confirmed: int = 0
    total: int = 0


def button(team_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ Мы на месте", callback_data=f"ci:ok:{team_id}")]])


_TEAMS_SQL = (
    "SELECT t.id, t.name, t.captain_id, t.created_by, t.checkin_at, t.checkin_stage "
    "  FROM teams t WHERE t.tournament_id = (SELECT id FROM tournaments WHERE status = 'active') AND t.waitlisted = 0 "
    " ORDER BY t.name_norm, t.id"
)


class CheckinService:
    def __init__(self, pool: object, setup: SetupService, admin: AdminService, season=None):
        self.pool, self.setup, self.admin, self.season = pool, setup, admin, season

    async def window(self) -> Optional[Window]:
        s = await self.setup.get()
        if not s.complete:
            return None
        return Window(from_db(s.starts_at))

    async def teams(self) -> list[dict]:
        async with self.pool.acquire() as conn:
            return [dict(r) for r in await conn.fetch(_TEAMS_SQL)]

    async def confirm(self, team_id: int, user_id: Optional[int], now: Optional[datetime] = None) -> dict:
        """Отметить команду. user_id=None - отмечает админ (без проверки, что это капитан)."""
        now = now or utcnow()
        w = await self.window()
        if w is None or not (w.opens <= now < w.start):
            raise CheckinClosed()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                t = await conn.fetchrow(
                    "SELECT id, name, captain_id, created_by, checkin_at FROM teams WHERE id = $1 "
                    "   AND tournament_id = (SELECT id FROM tournaments WHERE status = 'active')", team_id,
                )
                if t is None:
                    raise NotFound("Команда")
                if user_id is not None and user_id not in (t["captain_id"], t["created_by"]):
                    raise ServiceError("❌ Подтвердить участие может только капитан команды.")
                if t["checkin_at"] is None:
                    await conn.execute("UPDATE teams SET checkin_at = $1 WHERE id = $2", to_db(now), team_id)
                return dict(t)

    async def tick(self, bot: Bot, admin_id: int, tz: str, now: Optional[datetime] = None) -> TickReport:
        now = now or utcnow()
        rep = TickReport()
        s = await self.setup.get()
        if not s.complete or not s.auto_mode:
            return rep
        w = Window(from_db(s.starts_at))
        if not (w.opens <= now < w.start):
            return rep
        async with self.pool.acquire() as conn:
            flags = await conn.fetchrow("SELECT id, checkin_opened, checkin_done FROM tournaments WHERE status = 'active'")
        if flags["checkin_done"]:
            return rep
        teams = await self.teams()
        rep.total = len(teams)
        pending = [t for t in teams if t["checkin_at"] is None]
        rep.confirmed = rep.total - len(pending)
        start_txt = fmt_local(s.starts_at, tz)

        if now >= w.removal:
            await self._remove(bot, pending, rep)
            async with self.pool.acquire() as conn:
                await conn.execute("UPDATE tournaments SET checkin_done = 1 WHERE status = 'active'")
            await self._send(bot, admin_id, self._summary(s.name, s.team_limit, rep))
            return rep

        if now >= w.deadline:
            stage, text = WARNED, (
                "⚠️ <b>Вы не подтвердили участие</b> в турнире «{name}».\n\n"
                f"Осталось 15 минут: до {fmt_local(w.removal, tz)} нажмите «✅ Мы на месте», иначе команда «{{team}}» "
                "будет снята с турнира."
            )
        elif now >= w.reminder:
            stage, text = REMINDED, (
                "⏰ <b>Чек-ин турнира «{name}»</b>\n\n"
                f"Старт в {start_txt}. Команда «{{team}}» ещё не подтвердила участие — "
                f"успейте до {fmt_local(w.deadline, tz)}."
            )
        else:
            stage, text = INVITED, (
                "✅ <b>Чек-ин турнира «{name}»</b>\n\n"
                f"Старт в {start_txt}. Подтвердите, что команда «{{team}}» на месте, до {fmt_local(w.deadline, tz)}.\n"
                "Если не подтвердить, команда будет снята с турнира."
            )
        for t in pending:
            if t["checkin_stage"] >= stage:
                continue
            to = t["captain_id"] or t["created_by"]
            if to and await self._send(bot, to, text.format(name=esc(s.name), team=esc(t["name"])), button(t["id"])):
                rep.messages += 1
            async with self.pool.acquire() as conn:
                await conn.execute("UPDATE teams SET checkin_stage = $1 WHERE id = $2", stage, t["id"])
        if not flags["checkin_opened"]:
            rep.opened = True
            async with self.pool.acquire() as conn:
                await conn.execute("UPDATE tournaments SET checkin_opened = 1 WHERE status = 'active'")
            await self._send(bot, admin_id, (
                f"✅ Открыт чек-ин турнира «{esc(s.name)}»: приглашено команд {rep.total}.\n"
                f"Дедлайн {fmt_local(w.deadline, tz)}, неподтвердившие будут сняты в {fmt_local(w.removal, tz)}.\n"
                "Ход чек-ина: Админ-панель → ✅ Чек-ин."
            ))
        elif stage == WARNED and rep.messages:
            names = ", ".join(f"«{esc(t['name'])}»" for t in pending)
            await self._send(bot, admin_id, f"⚠️ Дедлайн чек-ина: не подтвердили {len(pending)} — {names}. "
                                            f"Через 15 минут они будут сняты.")
        return rep

    async def _remove(self, bot: Bot, pending: list[dict], rep: TickReport) -> None:
        for t in pending:
            async with self.pool.acquire() as conn:
                in_bracket = await conn.fetchval(
                    "SELECT count(*) FROM matches WHERE team_a_id = $1 OR team_b_id = $1", t["id"])
                members = await conn.fetch("SELECT user_id FROM team_members WHERE team_id = $1", t["id"])
            if in_bracket:
                rep.kept_in_bracket.append(t["name"])
                continue
            try:
                await self.admin.delete_team(t["id"])
            except ServiceError:
                continue
            rep.removed.append(t["name"])
            if self.season is not None:  # неявка: штраф в рейтинге сезона
                await self.season.penalize([m["user_id"] for m in members], f"неявка: {t['name']}")
            note = f"❌ Команда «{esc(t['name'])}» не прошла чек-ин и снята с турнира."
            for uid in {m["user_id"] for m in members} | ({t["created_by"]} if t["created_by"] else set()):
                await self._send(bot, uid, note)

    @staticmethod
    def _summary(name: str, limit: Optional[int], rep: TickReport) -> str:
        lines = [f"🏁 <b>Чек-ин турнира «{esc(name)}» закрыт</b>", f"Подтвердили: {rep.confirmed} из {rep.total}"]
        if rep.removed:
            lines.append("❌ Сняты: " + ", ".join(f"«{esc(n)}»" for n in rep.removed))
            free = (limit or 0) - (rep.total - len(rep.removed))
            if free > 0:
                lines.append(f"🔓 Свободных мест: {free} — распределите их вручную.")
        if rep.kept_in_bracket:
            lines.append("⚠️ Не подтвердили, но уже стоят в сетке (не сняты, решите вручную): "
                         + ", ".join(f"«{esc(n)}»" for n in rep.kept_in_bracket))
        return "\n".join(lines)

    @staticmethod
    async def _send(bot: Bot, chat_id: int, text: str, markup: Optional[InlineKeyboardMarkup] = None) -> bool:
        try:
            await bot.send_message(chat_id, text, reply_markup=markup)
            return True
        except TelegramAPIError:
            log.info("check-in message to %s not delivered", chat_id)
            return False
