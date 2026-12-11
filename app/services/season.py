"""Рейтинг сезона. Сезон - календарный квартал (по часовому поясу бота).

Очки каждому игроку команды за турнир: 1 место 100, 2 - 85, 3 (и общее 3–4) - 70, 4 - 60, остальные участники 30.
Неявка (команда снята на чек-ине) - штраф −20 каждому игроку. MVP (матча или турнира) - +5 за каждый.
Источник - player_archive.db (итоги турниров, штрафы, MVP), поэтому рейтинг переживает очистку основной базы.
Сила команды для посева = сумма очков её игроков в текущем сезоне.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable, Optional
from zoneinfo import ZoneInfo

import aiosqlite

from app.services.tournament_setup import to_db, utcnow

log = logging.getLogger(__name__)

POINTS = {"1": 100, "2": 85, "3": 70, "3-4": 70, "4": 60}
PARTICIPATION = 30
NOSHOW_PENALTY = -20
MVP_BONUS = 5
ROMAN = {1: "I", 2: "II", 3: "III", 4: "IV"}

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS player_penalties (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id    INTEGER NOT NULL,
        points     INTEGER NOT NULL,
        reason     TEXT,
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    )""",
    """CREATE TABLE IF NOT EXISTS mvp_awards (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id    INTEGER NOT NULL,
        kind       TEXT NOT NULL,          -- 'match' | 'tournament'
        ref        TEXT,                   -- матч / турнир
        title      TEXT,
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        UNIQUE (kind, ref)
    )""",
)


@dataclass(frozen=True)
class Season:
    year: int
    quarter: int
    start: str   # UTC, DB-формат
    end: str

    @property
    def title(self) -> str:
        return f"{ROMAN[self.quarter]} квартал {self.year}"

    def previous(self, tz: str) -> "Season":
        y, q = (self.year, self.quarter - 1) if self.quarter > 1 else (self.year - 1, 4)
        return season_of(y, q, tz)


def season_of(year: int, quarter: int, tz: str) -> Season:
    z = ZoneInfo(tz)
    start = datetime(year, 3 * quarter - 2, 1, tzinfo=z)
    end = datetime(year + (quarter == 4), 1 if quarter == 4 else 3 * quarter + 1, 1, tzinfo=z)
    utc = lambda d: to_db(d.astimezone(timezone.utc).replace(tzinfo=None))  # noqa: E731
    return Season(year, quarter, utc(start), utc(end))


def current_season(tz: str, now: Optional[datetime] = None) -> Season:
    local = (now or utcnow()).replace(tzinfo=timezone.utc).astimezone(ZoneInfo(tz))
    return season_of(local.year, (local.month - 1) // 3 + 1, tz)


@dataclass
class Standing:
    user_id: int
    points: int
    tournaments: int
    medals: str
    name: str


class SeasonService:
    def __init__(self, archive_path: str, pool: object, tz: str):
        self.path, self.pool, self.tz = archive_path, pool, tz
        self._ready = False

    async def _connect(self) -> aiosqlite.Connection:
        conn = await aiosqlite.connect(self.path)
        conn.row_factory = aiosqlite.Row
        if not self._ready:
            from app.services.stats import _SCHEMA as RESULTS
            for sql in (RESULTS, *_SCHEMA):
                await conn.execute(sql)
            await conn.commit()
            self._ready = True
        return conn

    async def penalize(self, user_ids: Iterable[int], reason: str, points: int = NOSHOW_PENALTY) -> None:
        try:
            conn = await self._connect()
            try:
                await conn.executemany("INSERT INTO player_penalties (user_id, points, reason) VALUES (?, ?, ?)",
                                       [(u, points, reason) for u in set(user_ids)])
                await conn.commit()
            finally:
                await conn.close()
        except Exception:
            log.exception("season: penalty failed")

    async def award_mvp(self, user_id: int, kind: str, ref: str, title: str) -> bool:
        """Записать MVP (один на матч / турнир). False - уже был записан."""
        conn = await self._connect()
        try:
            cur = await conn.execute("INSERT OR IGNORE INTO mvp_awards (user_id, kind, ref, title) VALUES (?, ?, ?, ?)",
                                     (user_id, kind, ref, title))
            await conn.commit()
            return cur.rowcount > 0
        finally:
            await conn.close()

    async def mvp_counts(self, user_id: int) -> dict:
        conn = await self._connect()
        try:
            cur = await conn.execute("SELECT kind, count(*) FROM mvp_awards WHERE user_id = ? GROUP BY kind", (user_id,))
            return {r[0]: r[1] for r in await cur.fetchall()}
        finally:
            await conn.close()

    async def standings(self, season: Optional[Season] = None) -> list[Standing]:
        season = season or current_season(self.tz)
        conn = await self._connect()
        try:
            args = (season.start, season.end)
            res = await (await conn.execute(
                "SELECT user_id, place FROM player_results WHERE finished_at >= ? AND finished_at < ?", args)).fetchall()
            pen = await (await conn.execute(
                "SELECT user_id, sum(points) FROM player_penalties WHERE created_at >= ? AND created_at < ? GROUP BY user_id",
                args)).fetchall()
            mvp = await (await conn.execute(
                "SELECT user_id, count(*) FROM mvp_awards WHERE created_at >= ? AND created_at < ? GROUP BY user_id",
                args)).fetchall()
            names = {r[0]: (r[1], r[2]) for r in await (await conn.execute(
                "SELECT user_id, username, full_name FROM players")).fetchall()} if await self._has_players(conn) else {}
        finally:
            await conn.close()
        table: dict[int, Standing] = {}

        def row(uid):
            if uid not in table:
                uname, full = names.get(uid, (None, None))
                table[uid] = Standing(uid, 0, 0, "", f"@{uname}" if uname else (full or f"id{uid}"))
            return table[uid]
        for r in res:
            s = row(r["user_id"])
            s.points += POINTS.get(r["place"] or "", PARTICIPATION)
            s.tournaments += 1
            if r["place"] in ("1", "2", "3", "3-4"):
                s.medals += {"1": "🥇", "2": "🥈"}.get(r["place"], "🥉")
        for uid, pts in pen:
            row(uid).points += pts
        for uid, n in mvp:
            row(uid).points += MVP_BONUS * n
        missing = [uid for uid, st in table.items() if st.name.startswith("id")]
        if missing:  # в архиве нет - берём из основной базы
            try:
                async with self.pool.acquire() as db:
                    for uid in missing:
                        u = await db.fetchrow("SELECT username, full_name FROM users WHERE telegram_id = $1", uid)
                        if u:
                            table[uid].name = f"@{u['username']}" if u["username"] else (u["full_name"] or table[uid].name)
            except Exception:
                log.exception("season: names lookup failed")
        return sorted(table.values(), key=lambda s: (-s.points, -s.tournaments, s.name.lower()))

    @staticmethod
    async def _has_players(conn) -> bool:
        cur = await conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='players'")
        return await cur.fetchone() is not None

    async def points_of(self, season: Optional[Season] = None) -> dict[int, int]:
        return {s.user_id: s.points for s in await self.standings(season)}

    async def player_line(self, user_id: int) -> Optional[str]:
        season = current_season(self.tz)
        table = await self.standings(season)
        for i, s in enumerate(table, 1):
            if s.user_id == user_id:
                return f"🏆 Сезон ({season.title}): {i} место, {s.points} очков"
        return None

    async def team_strengths(self, team_ids: list[int]) -> dict[int, int]:
        """Сила команды для посева: сумма очков игроков в текущем сезоне."""
        pts = await self.points_of()
        async with self.pool.acquire() as db:
            out = {}
            for tid in team_ids:
                members = await db.fetch("SELECT user_id FROM team_members WHERE team_id = $1", tid)
                out[tid] = sum(pts.get(m["user_id"], 0) for m in members)
        return out
