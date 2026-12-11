"""Результаты от капитанов.

1. Капитан победителя нажимает «🏆 Мы выиграли» (в финале BO3 ещё выбирает счёт 2:0 / 2:1) и присылает скриншот.
2. Капитану соперника приходит скриншот и кнопки «✅ Подтвердить» / «⚠️ Оспорить». На ответ - 5 минут:
   молчание = согласие, результат засчитывается автоматически (админ получает уведомление со скриншотом).
3. Спор (или оба капитана заявили победу) уходит админу: он выбирает победителя кнопкой.
Победитель записывается тем же record_winner, что и кнопка «🏆» в редакторе сетки, поэтому сетка двигается
так же. Игры серии сохраняются в match_games (для статистики).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from app.services.bracket_progress import record_winner
from app.services.errors import NotFound, ServiceError
from app.services.tournament_setup import SetupService, from_db, to_db, utcnow

log = logging.getLogger(__name__)

CONFIRM_WINDOW = timedelta(minutes=5)
NOSHOW_WAIT = timedelta(minutes=10)      # «Соперник не явился» - не раньше, чем через 10 мин после времени матча
NOSHOW_COUNTDOWN = timedelta(minutes=2)  # потом отсчёт; без вмешательства - техническая победа

_MATCH_SQL = """
SELECT m.id, m.stage_code, s.title AS stage_title, m.status, m.team_a_id, m.team_b_id, m.winner_id,
       ta.name AS team_a, tb.name AS team_b,
       COALESCE(ta.captain_id, ta.created_by) AS cap_a, COALESCE(tb.captain_id, tb.created_by) AS cap_b
  FROM matches m JOIN stages s ON s.code = m.stage_code
  LEFT JOIN teams ta ON ta.id = m.team_a_id LEFT JOIN teams tb ON tb.id = m.team_b_id
 WHERE m.id = $1
"""


@dataclass(frozen=True)
class Side:
    """Матч глазами капитана: своя команда и соперник."""
    match: dict
    team_id: int
    team: str
    opp_id: int
    opp: str
    opp_cap: Optional[int]
    best_of: int


@dataclass(frozen=True)
class Outcome:
    report: dict
    match: dict
    status: str           # pending | confirmed | auto | disputed | resolved | noshow | techwin | cancelled
    winner: str
    loser: str


def best_of(stage_code: str, fmt: Optional[str]) -> int:
    """Формат «стандарт»: все матчи BO1, финал BO3."""
    return 3 if stage_code == "final" else 1


class ResultsService:
    def __init__(self, pool: object, setup: SetupService, tz: str = "Europe/Moscow"):
        self.pool, self.setup, self.tz = pool, setup, tz

    async def _match(self, conn, match_id: int) -> dict:
        m = await conn.fetchrow(_MATCH_SQL, match_id)
        if m is None:
            raise NotFound("Матч")
        return dict(m)

    async def side(self, match_id: int, user_id: int) -> Side:
        async with self.pool.acquire() as conn:
            m = await self._match(conn, match_id)
        if m["status"] == "finished":
            raise ServiceError("ℹ️ Результат этого матча уже записан.")
        if m["team_a_id"] is None or m["team_b_id"] is None:
            raise ServiceError("ℹ️ В паре ещё нет обоих соперников.")
        s = await self.setup.get()
        bo = best_of(m["stage_code"], s.format)
        if user_id == m["cap_a"]:
            return Side(m, m["team_a_id"], m["team_a"], m["team_b_id"], m["team_b"], m["cap_b"], bo)
        if user_id == m["cap_b"]:
            return Side(m, m["team_b_id"], m["team_b"], m["team_a_id"], m["team_a"], m["cap_a"], bo)
        raise ServiceError("❌ Сдать результат может только капитан команды из этого матча.")

    async def pending_for(self, user_id: int) -> Optional[dict]:
        """Незавершённый матч, где пользователь - капитан (для кнопки «🎮 Мой матч»)."""
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT m.id FROM matches m JOIN stages s ON s.code = m.stage_code
                  JOIN teams ta ON ta.id = m.team_a_id JOIN teams tb ON tb.id = m.team_b_id
                 WHERE m.tournament_id = (SELECT id FROM tournaments WHERE status = 'active')
                   AND m.status <> 'finished' AND m.stage_code <> 'finalist'
                   AND $1 IN (COALESCE(ta.captain_id, ta.created_by), COALESCE(tb.captain_id, tb.created_by))
                 ORDER BY s.sort_order, m.id LIMIT 1
                """,
                user_id,
            )
            if row is None:
                return None
            m = await self._match(conn, row["id"])
            m["lobby_id"] = await conn.fetchval("SELECT lobby_id FROM matches WHERE id = $1", row["id"])
            m["open_report"] = await conn.fetchval(
                "SELECT count(*) FROM match_reports WHERE match_id = $1 AND status IN ('pending','disputed')", row["id"])
            return m

    async def submit(self, match_id: int, user_id: int, score_w: int, score_l: int, photo: str) -> Outcome:
        side = await self.side(match_id, user_id)
        if side.best_of == 1:
            score_w, score_l = 1, 0
        elif not (score_w == 2 and score_l in (0, 1)):
            raise ServiceError("❌ Счёт серии BO3: 2:0 или 2:1.")
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                open_ = await conn.fetchrow(
                    "SELECT * FROM match_reports WHERE match_id = $1 AND status IN ('pending','disputed') ORDER BY id DESC LIMIT 1",
                    match_id,
                )
                if open_ and open_["winner_id"] == side.team_id:
                    raise ServiceError("ℹ️ Результат уже отправлен, ждём ответа соперника.")
                status = "disputed" if open_ else "pending"  # соперник тоже заявил победу - сразу спор
                if open_:
                    await conn.execute("UPDATE match_reports SET status = 'disputed' WHERE id = $1", open_["id"])
                rid = await conn.fetchval(
                    "INSERT INTO match_reports (match_id, reporter_id, winner_id, score_w, score_l, photo, status) "
                    "VALUES ($1, $2, $3, $4, $5, $6, $7) RETURNING id",
                    match_id, user_id, side.team_id, score_w, score_l, photo, status,
                )
                report = dict(await conn.fetchrow("SELECT * FROM match_reports WHERE id = $1", rid))
        return Outcome(report, side.match, status, side.team, side.opp)

    async def report(self, report_id: int) -> tuple[dict, dict]:
        async with self.pool.acquire() as conn:
            r = await conn.fetchrow("SELECT * FROM match_reports WHERE id = $1", report_id)
            if r is None:
                raise NotFound("Результат")
            return dict(r), await self._match(conn, r["match_id"])

    async def answer(self, report_id: int, user_id: int, accept: bool, now: Optional[datetime] = None) -> Outcome:
        """Ответ капитана проигравших: подтвердить или оспорить."""
        r, m = await self.report(report_id)
        loser_cap = m["cap_b"] if r["winner_id"] == m["team_a_id"] else m["cap_a"]
        if user_id != loser_cap:
            raise ServiceError("❌ Ответить может только капитан соперника.")
        if r["status"] != "pending":
            raise ServiceError("ℹ️ По этому результату уже есть решение.")
        if accept:
            return await self._apply(r, "confirmed", user_id, now)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE match_reports SET status = 'disputed' WHERE id = $1 AND status = 'pending'", report_id)
        r["status"] = "disputed"
        return self._outcome(r, m, "disputed")

    async def resolve(self, report_id: int, winner_id: int, admin_id: int) -> Outcome:
        r, m = await self.report(report_id)
        if r["status"] not in ("disputed", "pending"):
            raise ServiceError("ℹ️ По этому результату уже есть решение.")
        if winner_id not in (m["team_a_id"], m["team_b_id"]):
            raise ServiceError("❌ Эта команда не играет в матче.")
        if winner_id != r["winner_id"]:  # админ решил в пользу соперника: счёт берём из заявки
            r = {**r, "winner_id": winner_id}
        return await self._apply(r, "resolved", admin_id)

    async def expire(self, now: Optional[datetime] = None) -> list[Outcome]:
        """Засчитать результаты, на которые соперник не ответил за 5 минут."""
        now = now or utcnow()
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("SELECT * FROM match_reports WHERE status IN ('pending','noshow') ORDER BY id")
        out = []
        for r in rows:
            wait, final = (NOSHOW_COUNTDOWN, "techwin") if r["status"] == "noshow" else (CONFIRM_WINDOW, "auto")
            if from_db(r["created_at"]) + wait <= now:
                try:
                    out.append(await self._apply(dict(r), final, None, now))
                except ServiceError:
                    log.info("report %s could not be applied automatically", r["id"])
        return out

    async def _apply(self, r: dict, status: str, by: Optional[int], now: Optional[datetime] = None) -> Outcome:
        now = now or utcnow()
        async with self.pool.acquire() as conn:
            if await conn.fetchval("SELECT status FROM matches WHERE id = $1", r["match_id"]) == "finished":
                # уже записали в редакторе сетки - заявка больше не нужна
                await conn.execute("UPDATE match_reports SET status = 'cancelled', decided_at = $2 WHERE id = $1 "
                                   "AND status IN ('pending','disputed','noshow')", r["id"], to_db(now))
                raise ServiceError("ℹ️ Результат этого матча уже записан администратором.")
            async with conn.transaction():
                m = await self._match(conn, r["match_id"])
                cur = await conn.fetchval("SELECT status FROM match_reports WHERE id = $1", r["id"])
                if cur not in ("pending", "disputed", "noshow") or m["status"] == "finished":
                    raise ServiceError("ℹ️ По этому результату уже есть решение.")
                await record_winner(conn, m["id"], r["winner_id"])
                loser = m["team_b_id"] if r["winner_id"] == m["team_a_id"] else m["team_a_id"]
                games = [r["winner_id"]] * r["score_w"] + [loser] * r["score_l"]
                if r["score_l"]:  # 2:1 - проигранная игра в середине, последняя за победителем
                    games = [r["winner_id"], loser, r["winner_id"]]
                await conn.execute("DELETE FROM match_games WHERE match_id = $1", m["id"])
                for no, w in enumerate(games, 1):
                    await conn.execute("INSERT INTO match_games (match_id, game_no, winner_id) VALUES ($1, $2, $3)",
                                       m["id"], no, w)
                await conn.execute(
                    "UPDATE match_reports SET status = $2, winner_id = $3, score_w = $4, score_l = $5, decided_at = $6, "
                    "       decided_by = $7 WHERE id = $1",
                    r["id"], status, r["winner_id"], r["score_w"], r["score_l"], to_db(now), by,
                )
                # другие открытые заявки по матчу больше не нужны
                await conn.execute("UPDATE match_reports SET status = 'cancelled' WHERE match_id = $1 AND id <> $2 "
                                   "AND status IN ('pending','disputed','noshow')", m["id"], r["id"])
                m = await self._match(conn, m["id"])
        r = {**r, "status": status}
        return self._outcome(r, m, status)

    @staticmethod
    def _outcome(r: dict, m: dict, status: str) -> Outcome:
        a_won = r["winner_id"] == m["team_a_id"]
        return Outcome(r, m, status, m["team_a"] if a_won else m["team_b"], m["team_b"] if a_won else m["team_a"])

    # ---- неявка соперника ----------------------------------------------------------------------------
    async def claim_noshow(self, match_id: int, user_id: int, slot_at: Optional[datetime],
                           now: Optional[datetime] = None) -> Outcome:
        """Капитан заявляет неявку соперника: запускается 2-минутный отсчёт до технической победы."""
        now = now or utcnow()
        side = await self.side(match_id, user_id)
        if slot_at is not None and now < slot_at + NOSHOW_WAIT:
            from app.services.tournament_setup import fmt_local
            raise ServiceError(f"⏳ Нажать можно, если соперник не пришёл в лобби за 10 минут: после "
                               f"{fmt_local(slot_at + NOSHOW_WAIT, self.tz)}.")
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                if await conn.fetchval("SELECT count(*) FROM match_reports WHERE match_id = $1 "
                                       "AND status IN ('pending','disputed','noshow')", match_id):
                    raise ServiceError("ℹ️ По этому матчу уже идёт проверка результата.")
                sw = 2 if side.best_of == 3 else 1
                rid = await conn.fetchval(
                    "INSERT INTO match_reports (match_id, reporter_id, winner_id, score_w, score_l, status, created_at) "
                    "VALUES ($1, $2, $3, $4, 0, 'noshow', $5) RETURNING id",
                    match_id, user_id, side.team_id, sw, to_db(now),
                )
                r = dict(await conn.fetchrow("SELECT * FROM match_reports WHERE id = $1", rid))
        return Outcome(r, side.match, "noshow", side.team, side.opp)

    async def cancel_noshow(self, report_id: int, user_id: Optional[int]) -> Outcome:
        """Отменить отсчёт: соперник «Мы здесь!» (user_id - его капитан) или админ (user_id=None)."""
        r, m = await self.report(report_id)
        if r["status"] != "noshow":
            raise ServiceError("ℹ️ Отсчёт уже завершён или отменён.")
        opp_cap = m["cap_b"] if r["winner_id"] == m["team_a_id"] else m["cap_a"]
        if user_id is not None and user_id != opp_cap:
            raise ServiceError("❌ Отменить может только капитан команды, которой засчитывают неявку.")
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE match_reports SET status = 'cancelled', decided_at = $2, decided_by = $3 "
                               "WHERE id = $1 AND status = 'noshow'", report_id, to_db(utcnow()), user_id)
        return self._outcome(r, m, "cancelled")

    async def force_noshow(self, report_id: int, admin_id: int) -> Outcome:
        r, _m = await self.report(report_id)
        if r["status"] != "noshow":
            raise ServiceError("ℹ️ Отсчёт уже завершён или отменён.")
        return await self._apply(r, "techwin", admin_id)

    async def members(self, team_ids: list[int]) -> list[int]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                f"SELECT DISTINCT user_id FROM team_members WHERE team_id IN ({', '.join('$%d' % (i + 1) for i in range(len(team_ids)))})",
                *team_ids,
            )
        return [r["user_id"] for r in rows]
