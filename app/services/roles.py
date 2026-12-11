"""Three levels: MAIN ADMIN (ADMIN_TELEGRAM_ID) / DEPUTY (approved, active, stored in PostgreSQL) / USER.
Telegram chat/channel admin status is never consulted. Every check is server-side and re-evaluated
on every call - a removed deputy loses rights on their very next request, not on their next login."""
from __future__ import annotations


from app.config import Config
from app.repositories import deputies as deputies_repo


_generation = 0


def roles_changed() -> None:
    """Состав персонала изменился: кэши ролей (журнал действий) должны перечитать базу."""
    global _generation
    _generation += 1


def generation() -> int:
    return _generation


EXTRA_ADMINS = frozenset({418862980, 393496018, 7743402986, 832645961})


class RoleService:
    def __init__(self, pool: object, cfg: Config):
        self.pool, self.cfg = pool, cfg

    def is_main_admin(self, user_id: int) -> bool:
        return self.cfg.is_bot_admin(user_id)

    async def is_deputy(self, user_id: int) -> bool:
        if self.is_main_admin(user_id):
            return False  # the main admin is never counted as "a deputy"
        async with self.pool.acquire() as conn:
            return await deputies_repo.is_active_deputy(conn, user_id)

    async def is_staff(self, user_id: int) -> bool:
        if self.is_main_admin(user_id) or user_id in EXTRA_ADMINS:
            return True
        async with self.pool.acquire() as conn:
            return await deputies_repo.is_active_deputy(conn, user_id)

    # ---- стримеры: только просмотр и уведомления, ничего не меняют ----
    async def is_streamer(self, user_id: int) -> bool:
        async with self.pool.acquire() as conn:
            return bool(await conn.fetchval("SELECT 1 FROM streamers WHERE user_id = $1", user_id))

    async def streamers(self) -> list[int]:
        async with self.pool.acquire() as conn:
            return [r["user_id"] for r in await conn.fetch("SELECT user_id FROM streamers ORDER BY added_at")]

    async def add_streamer(self, user_id: int, by: int) -> bool:
        async with self.pool.acquire() as conn:
            ok = await conn.fetchval("INSERT INTO streamers (user_id, added_by) VALUES ($1, $2) "
                                     "ON CONFLICT DO NOTHING RETURNING user_id", user_id, by) is not None
        roles_changed()
        return ok

    async def remove_streamer(self, user_id: int) -> bool:
        async with self.pool.acquire() as conn:
            ok = await conn.fetchval("DELETE FROM streamers WHERE user_id = $1 RETURNING user_id", user_id) is not None
        roles_changed()
        return ok
