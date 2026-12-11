"""MVP матча и турнира голосованием участников группы.

- Матч: когда матч активного турнира завершён, в группе появляется пост с игроками обеих команд;
  голосовать 10 минут, один голос на человека (можно передумать), за себя нельзя.
- Турнир: после «Завершить турнир» в группе - пост с кнопкой; голосование в личке с ботом (кандидаты -
  все игроки турнира, по командам), 24 часа.
По итогу - больше всех голосов (при равенстве - кто раньше набрал), +5 к рейтингу сезона.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from app.services.tournament_setup import from_db, to_db, utcnow

log = logging.getLogger(__name__)

MATCH_VOTE = timedelta(minutes=10)
TOURNAMENT_VOTE = timedelta(hours=24)
FRESH = timedelta(minutes=30)  # матчи, завершённые раньше, голосования уже не получают


class VoteError(Exception):
    pass


@dataclass
class Poll:
    id: int
    kind: str
    ref: int
    title: str
    ends_at: datetime
    chat_id: Optional[str] = None
    message_id: Optional[int] = None


def _label(u) -> str:
    return f"@{u['username']}" if u["username"] else (u["full_name"] or f"id{u['user_id']}")


class MvpService:
    def __init__(self, pool: object, season):
        self.pool, self.season = pool, season

    async def _create(self, db, kind: str, ref: int, title: str, ends: datetime, cands: list) -> Optional[Poll]:
        if len(cands) < 2:
            return None
        pid = await db.fetchval(
            "INSERT INTO mvp_polls (kind, ref, title, ends_at) VALUES ($1, $2, $3, $4) "
            "ON CONFLICT (kind, ref) DO NOTHING RETURNING id", kind, ref, title, to_db(ends))
        if pid is None:
            return None
        for c in cands:
            await db.execute("INSERT INTO mvp_candidates (poll_id, user_id, label, team) VALUES ($1, $2, $3, $4) "
                             "ON CONFLICT DO NOTHING", pid, c["user_id"], _label(c), c["team"])
        return Poll(pid, kind, ref, title, ends)

    async def _players(self, db, team_ids: list[int]) -> list:
        out = []
        for tid in team_ids:
            out += await db.fetch(
                "SELECT m.user_id, u.username, u.full_name, t.name AS team FROM team_members m "
                "JOIN users u ON u.telegram_id = m.user_id JOIN teams t ON t.id = m.team_id "
                "WHERE m.team_id = $1 ORDER BY m.is_captain DESC, m.joined_at", tid)
        return out

    async def open_match_polls(self, now: Optional[datetime] = None) -> list[Poll]:
        now = now or utcnow()
        polls = []
        async with self.pool.acquire() as db:
            rows = await db.fetch(
                "SELECT m.id, m.team_a_id, m.team_b_id, s.title, ta.name AS a, tb.name AS b FROM matches m "
                "JOIN stages s ON s.code = m.stage_code JOIN teams ta ON ta.id = m.team_a_id "
                "JOIN teams tb ON tb.id = m.team_b_id JOIN tournaments t ON t.id = m.tournament_id "
                "WHERE t.status = 'active' AND m.status = 'finished' AND m.stage_code <> 'finalist' AND m.finished_at >= $1 "
                "  AND NOT EXISTS (SELECT 1 FROM mvp_polls p WHERE p.kind = 'match' AND p.ref = m.id) "
                "  AND NOT EXISTS (SELECT 1 FROM match_reports r WHERE r.match_id = m.id AND r.status = 'techwin')",
                to_db(now - FRESH))
            for m in rows:
                async with db.transaction():
                    p = await self._create(db, "match", m["id"], f"{m['title']}: «{m['a']}» — «{m['b']}»",
                                           now + MATCH_VOTE, await self._players(db, [m["team_a_id"], m["team_b_id"]]))
                if p:
                    polls.append(p)
        return polls

    async def open_tournament_poll(self, tournament_id: int, now: Optional[datetime] = None) -> Optional[Poll]:
        now = now or utcnow()
        async with self.pool.acquire() as db:
            t = await db.fetchrow("SELECT name FROM tournaments WHERE id = $1", tournament_id)
            teams = [r["id"] for r in await db.fetch(
                "SELECT DISTINCT tm.id FROM teams tm JOIN matches m ON tm.id IN (m.team_a_id, m.team_b_id) "
                "WHERE tm.tournament_id = $1 ORDER BY tm.name", tournament_id)]
            if t is None:
                return None
            async with db.transaction():
                return await self._create(db, "tournament", tournament_id, t["name"] or "Турнир",
                                          now + TOURNAMENT_VOTE, await self._players(db, teams))

    async def set_message(self, poll_id: int, chat_id, message_id: int) -> None:
        async with self.pool.acquire() as db:
            await db.execute("UPDATE mvp_polls SET chat_id = $2, message_id = $3 WHERE id = $1",
                             poll_id, str(chat_id), message_id)

    async def get(self, poll_id: int):
        async with self.pool.acquire() as db:
            return await db.fetchrow("SELECT * FROM mvp_polls WHERE id = $1", poll_id)

    async def candidates(self, poll_id: int) -> list:
        async with self.pool.acquire() as db:
            return await db.fetch("SELECT user_id, label, team FROM mvp_candidates WHERE poll_id = $1 "
                                  "ORDER BY team, rowid", poll_id)

    async def vote(self, poll_id: int, voter: int, candidate: int, now: Optional[datetime] = None) -> str:
        now = now or utcnow()
        async with self.pool.acquire() as db:
            p = await db.fetchrow("SELECT closed, ends_at FROM mvp_polls WHERE id = $1", poll_id)
            if p is None or p["closed"] or from_db(p["ends_at"]) <= now:
                raise VoteError("Голосование уже закончилось.")
            if voter == candidate:
                raise VoteError("За себя голосовать нельзя.")
            label = await db.fetchval("SELECT label FROM mvp_candidates WHERE poll_id = $1 AND user_id = $2",
                                      poll_id, candidate)
            if label is None:
                raise VoteError("Такого кандидата нет.")
            await db.execute(
                "INSERT INTO mvp_votes (poll_id, voter_id, candidate_id, voted_at) VALUES ($1, $2, $3, $4) "
                "ON CONFLICT (poll_id, voter_id) DO UPDATE SET candidate_id = EXCLUDED.candidate_id, "
                "voted_at = EXCLUDED.voted_at", poll_id, voter, candidate, to_db(now))
        return label

    async def close_due(self, now: Optional[datetime] = None) -> list[tuple]:
        """Закрыть истёкшие голосования. Возвращает [(poll_row, winner_label|None, votes, total)]."""
        now = now or utcnow()
        out = []
        async with self.pool.acquire() as db:
            due = await db.fetch("SELECT * FROM mvp_polls WHERE closed = 0 AND ends_at <= $1", to_db(now))
            for p in due:
                rows = await db.fetch(
                    "SELECT v.candidate_id, c.label, count(*) AS n, max(v.voted_at) AS last FROM mvp_votes v "
                    "JOIN mvp_candidates c ON c.poll_id = v.poll_id AND c.user_id = v.candidate_id "
                    "WHERE v.poll_id = $1 GROUP BY v.candidate_id, c.label ORDER BY n DESC, last ASC", p["id"])
                total = sum(r["n"] for r in rows)
                win = rows[0] if rows else None
                await db.execute("UPDATE mvp_polls SET closed = 1, winner_id = $2 WHERE id = $1",
                                 p["id"], win["candidate_id"] if win else None)
                out.append((dict(p), win["label"] if win else None, win["n"] if win else 0, total, win))
        for p, _, _, _, win in out:
            if win is not None:
                await self.season.award_mvp(win["candidate_id"], p["kind"], f"{p['kind']}{p['ref']}@{p['created_at']}",
                                            p["title"])
        return [(p, label, n, total) for p, label, n, total, _ in out]
