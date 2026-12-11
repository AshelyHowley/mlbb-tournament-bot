"""Ключевые события турнира: автопост результатов в группу и личные оповещения участникам.

Всё определяется по состоянию базы на каждом шаге фоновой автоматики (так ловятся и ручные действия
админа, и автоматические): смена «регистрация открыта/закрыта», перенос старта, создание сетки,
завершённые матчи (кто прошёл дальше, кто выбыл), полностью сыгранный раунд (картинка сетки в группу).
Прошлое состояние хранится в settings (ev_*); при самом первом запуске оно запоминается без рассылки.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

from app.services.tournament_setup import to_db, utcnow

FRESH = timedelta(minutes=30)
_ACTIVE = "(SELECT id FROM tournaments WHERE status = 'active')"


@dataclass
class Events:
    reg_changed: Optional[bool] = None          # True - открыта, False - закрыта
    start_moved: Optional[str] = None           # новое время старта (UTC)
    bracket_created: bool = False
    results: list = field(default_factory=list)  # завершённые матчи (dict)
    rounds: list = field(default_factory=list)   # завершённые раунды: (stage_code, title)


class EventsService:
    def __init__(self, pool: object, setup, reg):
        self.pool, self.setup, self.reg = pool, setup, reg

    async def _swap(self, db, key: str, value: str) -> Optional[str]:
        """Записать новое значение; вернуть старое ('' - ключа не было)."""
        old = await db.fetchval("SELECT value FROM settings WHERE key = $1", key)
        if old != value:
            await db.execute("INSERT INTO settings (key, value) VALUES ($1, $2) "
                             "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value", key, value)
        return old if old is not None else ""

    async def collect(self, now: Optional[datetime] = None) -> Events:
        now = now or utcnow()
        ev = Events()
        s = await self.setup.get()
        is_open = await self.reg.is_open()
        async with self.pool.acquire() as db:
            tid = await db.fetchval(f"SELECT {_ACTIVE}")
            old = await self._swap(db, "ev_reg_open", f"{tid}:{is_open}")
            if old and old.split(":")[0] == str(tid) and old != f"{tid}:{is_open}":
                ev.reg_changed = is_open
            if s.starts_at:
                old = await self._swap(db, "ev_start", f"{tid}:{s.starts_at}")
                if old and old.split(":", 1)[0] == str(tid) and old != f"{tid}:{s.starts_at}":
                    ev.start_moved = s.starts_at
            has_bracket = bool(await db.fetchval("SELECT 1 FROM matches WHERE tournament_id = $1 LIMIT 1", tid))
            old = await self._swap(db, "ev_bracket", f"{tid}:{has_bracket}")
            ev.bracket_created = has_bracket and old == f"{tid}:False"
            rows = await db.fetch(
                "SELECT m.id, m.stage_code, s.title AS stage_title, m.winner_id, m.team_a_id, m.team_b_id, m.next_match_id, "
                "       ta.name AS team_a, tb.name AS team_b, "
                "       EXISTS (SELECT 1 FROM match_reports r WHERE r.match_id = m.id AND r.status = 'techwin') AS tech "
                "  FROM matches m JOIN stages s ON s.code = m.stage_code JOIN teams ta ON ta.id = m.team_a_id "
                "  JOIN teams tb ON tb.id = m.team_b_id "
                " WHERE m.tournament_id = $1 AND m.status = 'finished' AND m.autoposted = 0 AND m.stage_code <> 'finalist'",
                tid)
            for m in rows:
                await db.execute("UPDATE matches SET autoposted = 1 WHERE id = $1", m["id"])
            fresh_ids = {r["id"] for r in await db.fetch(
                "SELECT id FROM matches WHERE tournament_id = $1 AND status = 'finished' AND finished_at >= $2",
                tid, to_db(now - FRESH))}
            for m in rows:
                if m["id"] not in fresh_ids:
                    continue  # старые (до запуска функции) - молча отмечаем
                games = await db.fetch("SELECT winner_id FROM match_games WHERE match_id = $1", m["id"])
                w = sum(1 for g in games if g["winner_id"] == m["winner_id"])
                d = dict(m)
                d["score"] = f"{w}:{len(games) - w}" if games and not m["tech"] else None
                d["next_title"] = await db.fetchval(
                    "SELECT s.title FROM matches n JOIN stages s ON s.code = n.stage_code WHERE n.id = $1",
                    m["next_match_id"]) if m["next_match_id"] else None
                ev.results.append(d)
            for st in await db.fetch(
                    "SELECT m.stage_code, s.title FROM matches m JOIN stages s ON s.code = m.stage_code "
                    "WHERE m.tournament_id = $1 AND m.stage_code <> 'finalist' GROUP BY m.stage_code, s.title, s.sort_order "
                    "HAVING sum(CASE WHEN m.status = 'finished' THEN 0 ELSE 1 END) = 0 ORDER BY s.sort_order", tid):
                ok = await db.fetchval("INSERT INTO round_posts (tournament_id, stage_code) VALUES ($1, $2) "
                                       "ON CONFLICT DO NOTHING RETURNING stage_code", tid, st["stage_code"])
                if ok and any(r["stage_code"] == st["stage_code"] for r in ev.results):
                    ev.rounds.append((st["stage_code"], st["title"]))
        return ev

    async def recipients(self, team_ids: Optional[list[int]] = None) -> list[int]:
        """Участники (или игроки указанных команд), не отключившие оповещения."""
        async with self.pool.acquire() as db:
            if team_ids is not None:
                rows = await db.fetch(
                    "SELECT DISTINCT m.user_id FROM team_members m JOIN users u ON u.telegram_id = m.user_id "
                    "WHERE m.team_id IN (SELECT value FROM json_each($1)) AND u.notify_off = 0",
                    "[" + ",".join(str(int(t)) for t in team_ids) + "]")
            else:
                rows = await db.fetch(
                    "SELECT m.user_id FROM team_members m JOIN teams t ON t.id = m.team_id JOIN users u ON u.telegram_id = m.user_id "
                    f"WHERE t.tournament_id = {_ACTIVE} AND t.waitlisted = 0 AND u.notify_off = 0 "
                    "UNION SELECT s.user_id FROM solo_players s JOIN users u ON u.telegram_id = s.user_id "
                    f"WHERE s.tournament_id = {_ACTIVE} AND u.notify_off = 0")
        return [r["user_id"] for r in rows]

    async def notify_enabled(self, user_id: int) -> bool:
        async with self.pool.acquire() as db:
            return not await db.fetchval("SELECT notify_off FROM users WHERE telegram_id = $1", user_id)

    async def set_notify(self, user_id: int, on: bool) -> None:
        async with self.pool.acquire() as db:
            await db.execute("UPDATE users SET notify_off = $2 WHERE telegram_id = $1", user_id, 0 if on else 1)

    async def autopost_on(self) -> bool:
        async with self.pool.acquire() as db:
            return (await db.fetchval("SELECT value FROM settings WHERE key = 'autopost_group'") or "true") == "true"
