"""Сводка после турнира для админа: команды, игроки, матчи, неявки, споры, отзывы, прогнозы, MVP."""
from __future__ import annotations

import logging

import aiosqlite

from app.utils.text import esc

log = logging.getLogger(__name__)


class SummaryService:
    def __init__(self, pool: object, archive_path: str):
        self.pool, self.path = pool, archive_path

    async def _checkin_removed(self, since: str, until: str) -> int:
        try:
            conn = await aiosqlite.connect(self.path)
            try:
                cur = await conn.execute(
                    "SELECT count(DISTINCT reason) FROM player_penalties WHERE reason LIKE 'неявка:%' "
                    "AND created_at >= ? AND created_at <= ?", (since, until))
                return (await cur.fetchone())[0]
            finally:
                await conn.close()
        except aiosqlite.OperationalError:
            return 0  # таблицы штрафов ещё нет

    async def build(self, tournament_id: int) -> str:
        async with self.pool.acquire() as db:
            t = await db.fetchrow("SELECT name, started_at, completed_at FROM tournaments WHERE id = $1", tournament_id)
            if t is None:
                return "Турнир не найден."
            q = lambda sql: db.fetchval(sql, tournament_id)  # noqa: E731
            teams = await q("SELECT count(*) FROM teams WHERE tournament_id = $1 AND waitlisted = 0")
            waiting = await q("SELECT count(*) FROM teams WHERE tournament_id = $1 AND waitlisted = 1")
            players = await q("SELECT count(*) FROM team_members m JOIN teams t ON t.id = m.team_id "
                              "WHERE t.tournament_id = $1 AND t.waitlisted = 0")
            solo = await q("SELECT count(*) FROM solo_players WHERE tournament_id = $1")
            played = await q("SELECT count(*) FROM matches WHERE tournament_id = $1 AND status = 'finished' "
                             "AND stage_code <> 'finalist'")
            reports = {r["status"]: r["n"] for r in await db.fetch(
                "SELECT r.status, count(*) AS n FROM match_reports r JOIN matches m ON m.id = r.match_id "
                "WHERE m.tournament_id = $1 GROUP BY r.status", tournament_id)}
            preds = await db.fetchrow(
                "SELECT count(*) AS n, count(DISTINCT p.user_id) AS users FROM predictions p JOIN matches m ON m.id = p.match_id "
                "WHERE m.tournament_id = $1", tournament_id)
            mvp_votes = await q("SELECT count(*) FROM mvp_votes v JOIN mvp_polls p ON p.id = v.poll_id "
                                "WHERE (p.kind = 'match' AND p.ref IN (SELECT id FROM matches WHERE tournament_id = $1)) "
                                "   OR (p.kind = 'tournament' AND p.ref = $1)")
            until = t["completed_at"] or "9999"
            reviews = await db.fetchval("SELECT count(*) FROM reviews WHERE created_at >= $1 AND created_at <= $2",
                                        t["started_at"], until)
        removed = await self._checkin_removed(t["started_at"], until)
        noshow = reports.get("noshow", 0) + reports.get("techwin", 0)
        disputes = reports.get("disputed", 0) + reports.get("resolved", 0)
        auto = reports.get("auto", 0)
        lines = [f"📊 <b>Сводка: «{esc(t['name'] or 'Турнир')}»</b>", "",
                 f"👥 Команд: <b>{teams}</b> (игроков в составах: {players})" + (f", в листе ожидания: {waiting}" if waiting else ""),
                 f"👤 Соло-игроков: {solo}",
                 f"🎮 Сыграно матчей: <b>{played}</b>",
                 f"🚫 Неявки: снято на чек-ине — {removed}, технических поражений в матчах — {noshow}",
                 f"⚠️ Споров по результатам: {disputes}" + (f" (ещё без решения: {reports['disputed']})" if reports.get("disputed") else ""),
                 f"🤖 Засчитано без ответа соперника: {auto}",
                 f"⭐ Отзывов за время турнира: {reviews}",
                 f"🔮 Прогнозов: {preds['n']} от {preds['users']} зрителей",
                 f"🏅 Голосов за MVP: {mvp_votes}"]
        return "\n".join(lines)
