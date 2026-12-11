"""Лист ожидания команд (демонстрационно, для теста механики). Команда, зарегистрированная сверх лимита, получает waitlisted = 1: её не видно
в счётчике, чек-ине и при создании сетки. Пока сетки нет, освободившееся место автоматически занимает
первая в очереди (по времени регистрации). Админ может перевести команду вручную в обе стороны."""
from __future__ import annotations

from typing import Optional

from app.services.errors import NotFound

_ACTIVE = "(SELECT id FROM tournaments WHERE status = 'active')"


class WaitlistService:
    def __init__(self, pool: object, team):
        self.pool, self.team = pool, team

    async def queue(self) -> list:
        async with self.pool.acquire() as db:
            return await db.fetch(
                "SELECT t.id, t.name, COALESCE(t.captain_id, t.created_by) AS cap, t.created_at, "
                "       (SELECT count(*) FROM team_members m WHERE m.team_id = t.id) AS size "
                f"  FROM teams t WHERE t.tournament_id = {_ACTIVE} AND t.waitlisted = 1 ORDER BY t.waitlisted_at, t.id")

    async def main_teams(self) -> list:
        async with self.pool.acquire() as db:
            return await db.fetch(
                "SELECT t.id, t.name, (SELECT count(*) FROM team_members m WHERE m.team_id = t.id) AS size "
                f"  FROM teams t WHERE t.tournament_id = {_ACTIVE} AND t.waitlisted = 0 ORDER BY t.name_norm")

    async def position(self, team_id: int) -> Optional[int]:
        for i, r in enumerate(await self.queue(), 1):
            if r["id"] == team_id:
                return i
        return None

    async def set(self, team_id: int, waitlisted: bool):
        async with self.pool.acquire() as db:
            row = await db.fetchrow(
                f"UPDATE teams SET waitlisted = $2, waitlisted_at = CASE WHEN $2 = 1 THEN datetime('now') END WHERE id = $1 AND tournament_id = {_ACTIVE} "
                "RETURNING id, name, COALESCE(captain_id, created_by) AS cap", team_id, 1 if waitlisted else 0)
        if row is None:
            raise NotFound("Команда не найдена.")
        return row

    async def promote_free(self) -> list:
        """Занять свободные места командами из очереди (только пока нет сетки). Возвращает повышенные."""
        async with self.pool.acquire() as db:
            if await db.fetchval(f"SELECT 1 FROM matches WHERE tournament_id = {_ACTIVE} LIMIT 1"):
                return []
        out = []
        for r in await self.queue():
            free = await self.team.free_slots()
            if free is not None and free <= 0:
                break
            out.append(await self.set(r["id"], False))
        return out
