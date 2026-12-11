"""Свободные агенты: соло-игроки ищут команду, капитаны неполных команд их зовут.

- Игрок виден капитанам, только если сам нажал «Искать команду» (looking = 1); @username скрыт до вступления.
- Игрок может подать до 3 активных заявок; заявки и приглашения живут 24 часа.
- Принятие: игрок уходит из соло-пула в состав команды, остальные его заявки и приглашения отменяются.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from app.repositories import solo as solo_repo
from app.repositories import teams as teams_repo
from app.services.errors import NotFound, ValidationError
from app.services.team import MAX_TEAM_SIZE
from app.services.tournament_setup import to_db, utcnow
from app.utils.audit import log_registration

MAX_APPLICATIONS = 3
TTL = timedelta(hours=24)
_ACTIVE = "(SELECT id FROM tournaments WHERE status = 'active')"


@dataclass
class Decision:
    kind: str
    accepted: bool
    team_id: int
    team_name: str
    captain_id: int
    user_id: int
    username: Optional[str]


def agent_label(row) -> str:
    roles = (row["role"] or "").replace(",", "/") or "роль не указана"
    return f"{roles}, ⭐ {row['stars'] or 0}"


class AgentService:
    def __init__(self, pool: object):
        self.pool = pool

    @staticmethod
    def _since(now: Optional[datetime]) -> str:
        return to_db((now or utcnow()) - TTL)

    async def set_looking(self, user_id: int, on: bool) -> bool:
        async with self.pool.acquire() as db:
            return await db.fetchval("UPDATE solo_players SET looking = $2 WHERE user_id = $1 RETURNING user_id",
                                     user_id, 1 if on else 0) is not None

    async def solo(self, user_id: int):
        async with self.pool.acquire() as db:
            return await db.fetchrow("SELECT user_id, role, stars, looking FROM solo_players WHERE user_id = $1", user_id)

    async def open_teams(self) -> list:
        async with self.pool.acquire() as db:
            return await db.fetch(
                "SELECT t.id, t.name, t.captain_id, (SELECT count(*) FROM team_members m WHERE m.team_id = t.id) AS size, "
                "       (SELECT COALESCE(sum(rank), 0) FROM team_members m WHERE m.team_id = t.id) AS stars "
                f"  FROM teams t WHERE t.tournament_id = {_ACTIVE} AND t.captain_id IS NOT NULL "
                f"   AND (SELECT count(*) FROM team_members m WHERE m.team_id = t.id) < {MAX_TEAM_SIZE} ORDER BY t.name_norm")

    async def agents(self) -> list:
        async with self.pool.acquire() as db:
            return await db.fetch(f"SELECT user_id, role, stars FROM solo_players WHERE looking = 1 AND tournament_id = {_ACTIVE} "
                                  "ORDER BY stars DESC, created_at")

    async def captain_team(self, user_id: int):
        async with self.pool.acquire() as db:
            return await db.fetchrow(
                "SELECT t.id, t.name, (SELECT count(*) FROM team_members m WHERE m.team_id = t.id) AS size FROM teams t "
                f"WHERE t.captain_id = $1 AND t.tournament_id = {_ACTIVE}", user_id)

    async def pending_of(self, user_id: int, now: Optional[datetime] = None) -> list:
        async with self.pool.acquire() as db:
            return await db.fetch(
                "SELECT r.id, r.kind, t.name FROM agent_requests r JOIN teams t ON t.id = r.team_id "
                "WHERE r.user_id = $1 AND r.status = 'pending' AND r.created_at > $2 ORDER BY r.id",
                user_id, self._since(now))

    async def _create(self, db, team_id: int, user_id: int, kind: str, now: Optional[datetime]) -> int:
        since = self._since(now)
        if await db.fetchval("SELECT 1 FROM agent_requests WHERE team_id = $1 AND user_id = $2 AND status = 'pending' "
                             "AND created_at > $3", team_id, user_id, since):
            raise ValidationError("⏳ Такая заявка уже ждёт ответа.")
        if kind == "apply" and await db.fetchval(
                "SELECT count(*) FROM agent_requests WHERE user_id = $1 AND kind = 'apply' AND status = 'pending' "
                "AND created_at > $2", user_id, since) >= MAX_APPLICATIONS:
            raise ValidationError(f"❌ Активных заявок может быть не больше {MAX_APPLICATIONS}. Дождитесь ответа "
                                  "(заявка живёт 24 часа).")
        if await teams_repo.member_count(db, team_id) >= MAX_TEAM_SIZE:
            raise ValidationError("❌ В команде уже нет мест.")
        return await db.fetchval("INSERT INTO agent_requests (team_id, user_id, kind, created_at) VALUES ($1, $2, $3, $4) "
                                 "RETURNING id", team_id, user_id, kind, to_db(now or utcnow()))

    async def apply(self, user_id: int, team_id: int, now: Optional[datetime] = None):
        async with self.pool.acquire() as db:
            async with db.transaction():
                if await solo_repo.get(db, user_id) is None:
                    raise ValidationError("❌ Подавать заявки могут соло-игроки.")
                team = await db.fetchrow(f"SELECT id, name, captain_id FROM teams WHERE id = $1 AND tournament_id = {_ACTIVE} "
                                         "AND captain_id IS NOT NULL", team_id)
                if team is None:
                    raise NotFound("Команда не найдена.")
                await db.execute("UPDATE solo_players SET looking = 1 WHERE user_id = $1", user_id)
                rid = await self._create(db, team_id, user_id, "apply", now)
                return rid, team

    async def invite(self, captain_id: int, user_id: int, now: Optional[datetime] = None):
        async with self.pool.acquire() as db:
            async with db.transaction():
                team = await db.fetchrow(f"SELECT id, name, captain_id FROM teams WHERE captain_id = $1 AND tournament_id = {_ACTIVE}",
                                         captain_id)
                if team is None:
                    raise ValidationError("❌ Приглашать могут капитаны команд.")
                agent = await db.fetchrow(f"SELECT user_id, role, stars FROM solo_players WHERE user_id = $1 AND looking = 1 AND tournament_id = {_ACTIVE}",
                                         user_id)
                if agent is None:
                    raise NotFound("Игрок уже не ищет команду.")
                rid = await self._create(db, team["id"], user_id, "invite", now)
                return rid, team, agent

    async def request(self, req_id: int):
        async with self.pool.acquire() as db:
            return await db.fetchrow(
                "SELECT r.*, t.name AS team_name, t.captain_id, s.role, s.stars FROM agent_requests r "
                "JOIN teams t ON t.id = r.team_id LEFT JOIN solo_players s ON s.user_id = r.user_id WHERE r.id = $1", req_id)

    async def decide(self, req_id: int, actor_id: int, accept: bool, now: Optional[datetime] = None) -> Decision:
        now = now or utcnow()
        async with self.pool.acquire() as db:
            async with db.transaction():
                r = await db.fetchrow("SELECT r.*, t.name AS team_name, t.captain_id FROM agent_requests r "
                                      "JOIN teams t ON t.id = r.team_id WHERE r.id = $1", req_id)
                if r is None or r["status"] != "pending" or r["created_at"] <= self._since(now):
                    raise NotFound("Заявка уже неактуальна.")
                answerer = r["captain_id"] if r["kind"] == "apply" else r["user_id"]
                if actor_id != answerer:
                    raise ValidationError("Ответить на эту заявку может только адресат.")
                if accept:
                    solo = await solo_repo.get(db, r["user_id"])
                    if solo is None:
                        raise NotFound("Игрок уже не в соло-пуле.")
                    if await teams_repo.member_count(db, r["team_id"]) >= MAX_TEAM_SIZE:
                        raise ValidationError("❌ В команде уже нет мест.")
                    await solo_repo.delete(db, r["user_id"])
                    await teams_repo.add_member(db, r["team_id"], r["user_id"], rank=solo.get("stars") or 0)
                    await log_registration(db, r["user_id"], 'join_team', r["team_name"], team_id=r["team_id"],
                                           member_role="member", stars=solo.get("stars") or 0)
                    await db.execute("UPDATE agent_requests SET status = 'cancelled', decided_at = $2 "
                                     "WHERE user_id = $1 AND status = 'pending'", r["user_id"], to_db(now))
                await db.execute("UPDATE agent_requests SET status = $2, decided_at = $3 WHERE id = $1",
                                 req_id, "accepted" if accept else "declined", to_db(now))
                username = await db.fetchval("SELECT username FROM users WHERE telegram_id = $1", r["user_id"])
                return Decision(r["kind"], accept, r["team_id"], r["team_name"], r["captain_id"], r["user_id"], username)

    async def expire(self, now: Optional[datetime] = None) -> int:
        async with self.pool.acquire() as db:
            res = await db.execute("UPDATE agent_requests SET status = 'expired' WHERE status = 'pending' AND created_at <= $1",
                                   self._since(now))
        try:
            return int(str(res).split()[-1])
        except (ValueError, IndexError):
            return 0
