"""Прогнозы зрителей: за час до матча в группе - пост с двумя кнопками, приём до начала матча.

Очки за угаданный исход: 10 + бонус за андердога round(10 * (1 - доля угадавших)), то есть от 10 до 20:
чем меньше людей поверили в победителя, тем больше очков. Столько же монет. Неверный прогноз - 0.
Техническая победа - прогнозы на матч не считаются.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from app.services.errors import ValidationError
from app.services.tournament_setup import from_db, to_db, utcnow

log = logging.getLogger(__name__)

OPEN_BEFORE = timedelta(hours=1)
BASE = 10


def points_for(correct: int, total: int) -> int:
    return BASE + round(BASE * (1 - correct / total)) if correct and total else 0


@dataclass
class Settled:
    match_id: int
    chat_id: Optional[str]
    message_id: Optional[int]
    title: str
    winner: Optional[str]
    correct: int
    total: int
    points: int
    cancelled: bool


class PredictionService:
    def __init__(self, pool: object, schedule, coins):
        self.pool, self.schedule, self.coins = pool, schedule, coins

    async def due_posts(self, now: Optional[datetime] = None) -> list:
        """Матчи, для которых пора открыть прогнозы (создаёт записи). Возвращает слоты."""
        now = now or utcnow()
        out = []
        slots = await self.schedule.slots()
        async with self.pool.acquire() as db:
            for s in slots:
                m = s.match
                if not s.ready or m["status"] == "finished" or not (s.at - OPEN_BEFORE <= now < s.at):
                    continue
                ok = await db.fetchval("INSERT INTO prediction_posts (match_id, closes_at) VALUES ($1, $2) "
                                       "ON CONFLICT DO NOTHING RETURNING match_id", m["id"], to_db(s.at))
                if ok is not None:
                    out.append(s)
        return out

    async def set_message(self, match_id: int, chat_id, message_id: int) -> None:
        async with self.pool.acquire() as db:
            await db.execute("UPDATE prediction_posts SET chat_id = $2, message_id = $3 WHERE match_id = $1",
                             match_id, str(chat_id), message_id)

    async def predict(self, match_id: int, user_id: int, team_id: int, now: Optional[datetime] = None) -> str:
        now = now or utcnow()
        async with self.pool.acquire() as db:
            m = await db.fetchrow(
                "SELECT p.closes_at, m.status, m.team_a_id, m.team_b_id, ta.name AS a, tb.name AS b, "
                "       (SELECT 1 FROM team_members tm WHERE tm.user_id = $2 AND tm.team_id IN (m.team_a_id, m.team_b_id)) AS plays "
                "  FROM prediction_posts p JOIN matches m ON m.id = p.match_id "
                "  JOIN teams ta ON ta.id = m.team_a_id JOIN teams tb ON tb.id = m.team_b_id WHERE p.match_id = $1",
                match_id, user_id)
            if m is None or m["status"] == "finished" or from_db(m["closes_at"]) <= now:
                raise ValidationError("Приём прогнозов на этот матч закрыт.")
            if m["plays"]:
                raise ValidationError("Игроки матча не делают прогнозы на свой матч.")
            if team_id not in (m["team_a_id"], m["team_b_id"]):
                raise ValidationError("Такой команды в матче нет.")
            await db.execute(
                "INSERT INTO predictions (match_id, user_id, team_id, created_at) VALUES ($1, $2, $3, $4) "
                "ON CONFLICT (match_id, user_id) DO UPDATE SET team_id = EXCLUDED.team_id, created_at = EXCLUDED.created_at",
                match_id, user_id, team_id, to_db(now))
            return m["a"] if team_id == m["team_a_id"] else m["b"]

    async def counts(self, match_id: int) -> dict[int, int]:
        async with self.pool.acquire() as db:
            return {r["team_id"]: r["n"] for r in await db.fetch(
                "SELECT team_id, count(*) AS n FROM predictions WHERE match_id = $1 GROUP BY team_id", match_id)}

    async def settle(self) -> list[Settled]:
        """Подвести итоги по завершённым матчам: очки и монеты угадавшим."""
        out = []
        async with self.pool.acquire() as db:
            rows = await db.fetch(
                "SELECT p.match_id, p.chat_id, p.message_id, m.winner_id, s.title, ta.name AS a, tb.name AS b, w.name AS winner, "
                "       EXISTS (SELECT 1 FROM match_reports r WHERE r.match_id = m.id AND r.status = 'techwin') AS tech "
                "  FROM prediction_posts p JOIN matches m ON m.id = p.match_id JOIN stages s ON s.code = m.stage_code "
                "  JOIN teams ta ON ta.id = m.team_a_id JOIN teams tb ON tb.id = m.team_b_id "
                "  LEFT JOIN teams w ON w.id = m.winner_id "
                " WHERE p.settled = 0 AND m.status = 'finished'")
            for r in rows:
                async with db.transaction():
                    preds = await db.fetch("SELECT user_id, team_id FROM predictions WHERE match_id = $1", r["match_id"])
                    total = len(preds)
                    right = [p for p in preds if p["team_id"] == r["winner_id"]]
                    pts = 0 if r["tech"] else points_for(len(right), total)
                    await db.execute("UPDATE predictions SET points = 0 WHERE match_id = $1", r["match_id"])
                    if pts:
                        for p in right:
                            await db.execute("UPDATE predictions SET points = $3 WHERE match_id = $1 AND user_id = $2",
                                             r["match_id"], p["user_id"], pts)
                            await self.coins.add(p["user_id"], pts, "prediction", f"m{r['match_id']}", conn=db)
                    await db.execute("UPDATE prediction_posts SET settled = 1 WHERE match_id = $1", r["match_id"])
                out.append(Settled(r["match_id"], r["chat_id"], r["message_id"], f"{r['title']}: «{r['a']}» — «{r['b']}»",
                                   r["winner"], len(right), total, pts, bool(r["tech"])))
        return out

    async def leaderboard(self, limit: int = 10, tournament_only: bool = False) -> list:
        where = ("AND m.tournament_id = (SELECT id FROM tournaments WHERE status = 'active')"
                 if tournament_only else "")
        async with self.pool.acquire() as db:
            return await db.fetch(
                "SELECT p.user_id, u.username, u.full_name, sum(p.points) AS pts, "
                "       sum(CASE WHEN p.points > 0 THEN 1 ELSE 0 END) AS hits, count(*) AS n "
                "  FROM predictions p JOIN matches m ON m.id = p.match_id LEFT JOIN users u ON u.telegram_id = p.user_id "
                f" WHERE p.points IS NOT NULL {where} GROUP BY p.user_id, u.username, u.full_name "
                " ORDER BY pts DESC, hits DESC LIMIT $1", limit)

    async def my_stats(self, user_id: int) -> tuple[int, int, int]:
        async with self.pool.acquire() as db:
            r = await db.fetchrow(
                "SELECT COALESCE(sum(points), 0) AS pts, COALESCE(sum(CASE WHEN points > 0 THEN 1 ELSE 0 END), 0) AS hits, "
                "count(*) AS n FROM predictions WHERE user_id = $1 AND points IS NOT NULL", user_id)
            return r["pts"], r["hits"], r["n"]
