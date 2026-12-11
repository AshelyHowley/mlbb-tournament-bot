"""Статистика игроков: итог каждого завершённого турнира для каждого игрока.

Строки пишутся в player_archive.db (таблица player_results), а не в основную базу: очистка tournament.db
статистику не стирает. Запись делается при «Завершить турнир», а при запуске бота досчитываются
завершённые турниры, которых в архиве ещё нет. Турнир в архиве опознаётся по ключу «id@время завершения»:
после пересоздания основной базы id турниров начинаются заново, а ключ остаётся уникальным.

Правила:
- победа засчитывается всем, кто был в составе команды (бот не знает, кто играл конкретную игру);
- место: 1, 2, 3 по итогам; 4 - проигравший матч за 3-е место; если матча за 3-е место не было,
  оба проигравших полуфиналиста получают «3–4»; иначе - этап вылета;
- техническая победа идёт в серии, но не в игры.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

import aiosqlite

log = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS player_results (
    user_id         INTEGER NOT NULL,
    t_key           TEXT NOT NULL,
    tournament_name TEXT,
    finished_at     TEXT,
    team_name       TEXT,
    place           TEXT,          -- '1' | '2' | '3' | '3-4' | '4' | NULL
    stage_out       TEXT,          -- этап вылета, если не призёр
    series_w        INTEGER NOT NULL DEFAULT 0,
    series_l        INTEGER NOT NULL DEFAULT 0,
    games_w         INTEGER NOT NULL DEFAULT 0,
    games_l         INTEGER NOT NULL DEFAULT 0,
    is_sub          INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, t_key)
)
"""

MEDAL = {"1": "🥇", "2": "🥈", "3": "🥉", "3-4": "🥉", "4": "4️⃣"}
PLACE_TEXT = {"1": "1 место", "2": "2 место", "3": "3 место", "3-4": "3–4 место", "4": "4 место"}
_RANK = {"1": 1, "2": 2, "3": 3, "3-4": 3, "4": 4}


def t_key(row) -> str:
    return f"{row['id']}@{row['completed_at']}"


@dataclass
class Profile:
    tournaments: int = 0
    best: Optional[str] = None            # '1'..'4' или этап
    medals: dict = field(default_factory=lambda: {"1": 0, "2": 0, "3": 0})
    series_w: int = 0
    series_l: int = 0
    games_w: int = 0
    games_l: int = 0
    recent: list[dict] = field(default_factory=list)


def pct(w: int, l: int) -> str:
    return f"{round(100 * w / (w + l))}%" if w + l else "—"


class StatsService:
    def __init__(self, archive_path: str, pool: object):
        self.path, self.pool = archive_path, pool
        self._ready = False

    async def _connect(self) -> aiosqlite.Connection:
        conn = await aiosqlite.connect(self.path)
        conn.row_factory = aiosqlite.Row
        if not self._ready:
            await conn.execute(_SCHEMA)
            await conn.commit()
            self._ready = True
        return conn

    # ---- computing from the main DB ----------------------------------------------------------------
    async def _rows_for(self, db, tour) -> list[tuple]:
        tid = tour["id"]
        matches = [dict(r) for r in await db.fetch(
            "SELECT m.id, m.stage_code, s.title, m.team_a_id, m.team_b_id, m.winner_id, m.status, "
            "       (SELECT count(*) FROM match_reports r WHERE r.match_id = m.id AND r.status = 'techwin') AS tech "
            "  FROM matches m JOIN stages s ON s.code = m.stage_code "
            " WHERE m.tournament_id = $1 AND m.stage_code <> 'finalist' AND m.status = 'finished'", tid)]
        games = {}
        for g in await db.fetch("SELECT g.match_id, g.winner_id FROM match_games g JOIN matches m ON m.id = g.match_id "
                                "WHERE m.tournament_id = $1", tid):
            games.setdefault(g["match_id"], []).append(g["winner_id"])
        third_played = any(m["stage_code"] == "third" for m in matches)
        places = {tour["first_place_team_id"]: "1", tour["second_place_team_id"]: "2", tour["third_place_team_id"]: "3"}
        places.pop(None, None)
        teams = await db.fetch("SELECT id, name FROM teams WHERE tournament_id = $1 AND waitlisted = 0", tid)
        rows = []
        for t in teams:
            mine = [m for m in matches if t["id"] in (m["team_a_id"], m["team_b_id"])]
            sw = sum(1 for m in mine if m["winner_id"] == t["id"])
            sl = len(mine) - sw
            gw = gl = 0
            for m in mine:
                if m["tech"]:
                    continue
                for w in games.get(m["id"], []):
                    gw, gl = (gw + 1, gl) if w == t["id"] else (gw, gl + 1)
            place = places.get(t["id"])
            stage_out = None
            lost = [m for m in mine if m["winner_id"] != t["id"]]
            if place is None and lost:
                last = lost[-1]
                if last["stage_code"] == "third":
                    place = "4"
                elif last["stage_code"] == "semi" and not third_played:
                    place = "3-4"
                else:
                    stage_out = last["title"]
            members = await db.fetch("SELECT user_id, is_substitute FROM team_members WHERE team_id = $1", t["id"])
            for mem in members:
                rows.append((mem["user_id"], t_key(tour), tour["name"], tour["completed_at"], t["name"], place,
                             stage_out, sw, sl, gw, gl, 1 if mem["is_substitute"] else 0))
        return rows

    async def record_tournament(self, tournament_id: int) -> int:
        """Записать итоги турнира в архив (повторная запись перезаписывает). Возвращает число строк."""
        try:
            async with self.pool.acquire() as db:
                tour = await db.fetchrow(
                    "SELECT id, name, completed_at, first_place_team_id, second_place_team_id, third_place_team_id "
                    "  FROM tournaments WHERE id = $1 AND status <> 'active'", tournament_id)
                if tour is None:
                    return 0
                rows = await self._rows_for(db, tour)
            conn = await self._connect()
            try:
                await conn.execute("DELETE FROM player_results WHERE t_key = ?", (t_key(tour),))
                await conn.executemany(
                    "INSERT OR REPLACE INTO player_results (user_id, t_key, tournament_name, finished_at, team_name, place, "
                    "stage_out, series_w, series_l, games_w, games_l, is_sub) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
                await conn.commit()
            finally:
                await conn.close()
            return len(rows)
        except Exception:
            log.exception("stats: recording tournament %s failed", tournament_id)
            return 0

    async def backfill(self) -> int:
        """Досчитать завершённые турниры основной базы, которых в архиве ещё нет."""
        try:
            async with self.pool.acquire() as db:
                tours = await db.fetch("SELECT id, completed_at FROM tournaments WHERE status <> 'active'")
            conn = await self._connect()
            try:
                cur = await conn.execute("SELECT DISTINCT t_key FROM player_results")
                have = {r[0] for r in await cur.fetchall()}
            finally:
                await conn.close()
        except Exception:
            log.exception("stats: backfill failed")
            return 0
        n = 0
        for t in tours:
            if t_key(t) not in have:
                n += await self.record_tournament(t["id"])
        return n

    # ---- reading ---------------------------------------------------------------------------------
    async def results(self, user_id: int) -> list[dict]:
        conn = await self._connect()
        try:
            cur = await conn.execute(
                "SELECT * FROM player_results WHERE user_id = ? ORDER BY finished_at DESC", (user_id,))
            return [dict(r) for r in await cur.fetchall()]
        finally:
            await conn.close()

    async def all_results(self, since: Optional[str] = None, until: Optional[str] = None) -> list[dict]:
        conn = await self._connect()
        try:
            q, args = "SELECT * FROM player_results WHERE 1=1", []
            if since:
                q, args = q + " AND finished_at >= ?", args + [since]
            if until:
                q, args = q + " AND finished_at < ?", args + [until]
            cur = await conn.execute(q, args)
            return [dict(r) for r in await cur.fetchall()]
        finally:
            await conn.close()

    async def profile(self, user_id: int) -> Profile:
        p = Profile()
        rows = await self.results(user_id)
        p.tournaments = len(rows)
        p.recent = rows[:5]
        best_rank = None
        for r in rows:
            p.series_w += r["series_w"]
            p.series_l += r["series_l"]
            p.games_w += r["games_w"]
            p.games_l += r["games_l"]
            if r["place"] in ("1", "2"):
                p.medals[r["place"]] += 1
            elif r["place"] in ("3", "3-4"):
                p.medals["3"] += 1
            rank = _RANK.get(r["place"])
            if rank is not None and (best_rank is None or rank < best_rank):
                best_rank, p.best = rank, r["place"]
        if p.best is None and rows:
            p.best = next((r["stage_out"] for r in rows if r["stage_out"]), None)
        return p


def result_line(r: dict) -> str:
    if r["place"]:
        res = f"{MEDAL.get(r['place'], '')} {PLACE_TEXT.get(r['place'], r['place'])}"
    elif r["stage_out"]:
        res = f"вылет: {r['stage_out']}"
    else:
        res = "участие"
    name = r["tournament_name"] or "Турнир"
    when = (r["finished_at"] or "")[:7]
    return f"{name} ({when[5:7]}.{when[:4]}) — «{r['team_name']}» — {res}" if when else f"{name} — «{r['team_name']}» — {res}"
