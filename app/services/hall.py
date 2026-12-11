"""Зал славы: победители турниров. Хранится в player_archive.db (переживает очистку основной базы).

Прошлые турниры (до бота) - начальные записи SEED; новые добавляются при «Завершить турнир»: месяц,
название, тип боёв и приз из анкеты, победитель - команда и её капитан. К записи админ может приложить
скриншоты победителей - они показываются под спойлером.
"""
from __future__ import annotations

import logging
from datetime import timezone
from typing import Optional
from zoneinfo import ZoneInfo

import aiosqlite

from app.services.tournament_setup import from_db

log = logging.getLogger(__name__)

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS hall_of_fame (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        t_key       TEXT UNIQUE,
        month       TEXT NOT NULL,          -- 'MM.YYYY'
        emoji       TEXT,
        tournament  TEXT NOT NULL,
        battle_type TEXT,
        prize       TEXT,
        winner      TEXT NOT NULL,
        sort_key    TEXT NOT NULL           -- 'YYYY-MM-..' для порядка
    )""",
    """CREATE TABLE IF NOT EXISTS hall_photos (
        hall_id  INTEGER NOT NULL,
        file_id  TEXT NOT NULL,
        PRIMARY KEY (hall_id, file_id)
    )""",
)

SEED = (
    ("10.2025", "🍁", "Первый", "смешанный", "5000р", "@Stepanova7"),
    ("11.2025", "🦌", "Смежный", "5*5", "5000 алмазов", "Команда нашего чата, капитан @Kim4D"),
    ("12.2025", "👋", "Новогодний Хаос", "смешанный", "6500р", "@Stepanova7"),
    ("02.2026", "🪙", "Зимний", "2*2", "3000р", "\"Мы Едим Лошадей\""),
    ("05.2026", "🌸", "Железный impakt", "5*5", "5000р", "\"Krasavchiki\""),
    ("06.2026", "🌞", "Battle Fury", "5*5", "6000р", "\"Natus amittere\""),
    ("07.2026", "🌞", "Кубок Огня", "5*5", "6500р", "\"Dobeg squad\""),
    ("09.2026", "🌞", "Sun Straike", "5*5", "6000р", "\"Rakuzan\""),
    ("10.2026", "🌞", "Sunset", "5*5", "6000р", "\"APBE\""),
)
SEASON_EMOJI = {12: "❄️", 1: "❄️", 2: "❄️", 3: "🌸", 4: "🌸", 5: "🌸", 6: "🌞", 7: "🌞", 8: "🌞", 9: "🍁", 10: "🍁", 11: "🍁"}


def _sort_key(month: str) -> str:
    mm, yyyy = month.split(".")
    return f"{yyyy}-{mm}"


class HallService:
    def __init__(self, archive_path: str, pool: object, tz: str):
        self.path, self.pool, self.tz = archive_path, pool, tz
        self._ready = False

    async def _connect(self) -> aiosqlite.Connection:
        conn = await aiosqlite.connect(self.path)
        conn.row_factory = aiosqlite.Row
        if not self._ready:
            for sql in _SCHEMA:
                await conn.execute(sql)
            cur = await conn.execute("SELECT count(*) FROM hall_of_fame")
            if (await cur.fetchone())[0] == 0:
                await conn.executemany(
                    "INSERT INTO hall_of_fame (t_key, month, emoji, tournament, battle_type, prize, winner, sort_key) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    [(f"seed{i}", m, e, t, b, p, w, _sort_key(m) + f"-{i:02}") for i, (m, e, t, b, p, w) in enumerate(SEED)])
            await conn.commit()
            self._ready = True
        return conn

    async def entries(self) -> list[dict]:
        conn = await self._connect()
        try:
            cur = await conn.execute(
                "SELECT h.*, (SELECT count(*) FROM hall_photos p WHERE p.hall_id = h.id) AS photos "
                "FROM hall_of_fame h ORDER BY sort_key, id")
            return [dict(r) for r in await cur.fetchall()]
        finally:
            await conn.close()

    async def add_tournament(self, tournament_id: int) -> Optional[dict]:
        """Записать победителя завершённого турнира (повторно не дублируется)."""
        async with self.pool.acquire() as db:
            t = await db.fetchrow(
                "SELECT t.id, t.name, t.completed_at, t.battle_type, t.rewards, w.name AS team, "
                "       u.username AS cap_username, u.full_name AS cap_name "
                "  FROM tournaments t JOIN teams w ON w.id = t.first_place_team_id "
                "  LEFT JOIN users u ON u.telegram_id = COALESCE(w.captain_id, w.created_by) "
                " WHERE t.id = $1 AND t.status <> 'active'", tournament_id)
        if t is None:
            return None
        local = (from_db(t["completed_at"])).replace(tzinfo=timezone.utc).astimezone(ZoneInfo(self.tz))
        month = local.strftime("%m.%Y")
        cap = f"@{t['cap_username']}" if t["cap_username"] else (t["cap_name"] or "")
        winner = f"\"{t['team']}\"" + (f", капитан {cap}" if cap else "")
        prize = (t["rewards"] or "").split("\n")[0][:80] or None
        row = (f"{t['id']}@{t['completed_at']}", month, SEASON_EMOJI[local.month], t["name"] or "Турнир",
               t["battle_type"], prize, winner, local.strftime("%Y-%m-%d %H:%M"))
        conn = await self._connect()
        try:
            await conn.execute(
                "INSERT OR IGNORE INTO hall_of_fame (t_key, month, emoji, tournament, battle_type, prize, winner, sort_key) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", row)
            await conn.commit()
        finally:
            await conn.close()
        return dict(zip(("t_key", "month", "emoji", "tournament", "battle_type", "prize", "winner"), row))

    async def add_photo(self, hall_id: int, file_id: str) -> int:
        conn = await self._connect()
        try:
            await conn.execute("INSERT OR IGNORE INTO hall_photos (hall_id, file_id) VALUES (?, ?)", (hall_id, file_id))
            await conn.commit()
            cur = await conn.execute("SELECT count(*) FROM hall_photos WHERE hall_id = ?", (hall_id,))
            return (await cur.fetchone())[0]
        finally:
            await conn.close()

    async def photos(self, hall_id: int) -> list[str]:
        conn = await self._connect()
        try:
            cur = await conn.execute("SELECT file_id FROM hall_photos WHERE hall_id = ? ORDER BY rowid", (hall_id,))
            return [r[0] for r in await cur.fetchall()]
        finally:
            await conn.close()

    async def clear_photos(self, hall_id: int) -> None:
        conn = await self._connect()
        try:
            await conn.execute("DELETE FROM hall_photos WHERE hall_id = ?", (hall_id,))
            await conn.commit()
        finally:
            await conn.close()

    async def records(self) -> dict:
        """Рекорды: чаще всех побеждавшие (по залу славы) и рекордсмены по статистике игроков."""
        out: dict = {}
        conn = await self._connect()
        try:
            cur = await conn.execute(
                "SELECT winner, count(*) AS n FROM hall_of_fame GROUP BY winner HAVING n > 1 ORDER BY n DESC LIMIT 3")
            out["champions"] = [(r[0], r[1]) for r in await cur.fetchall()]
            for key, sql in (
                ("titles", "SELECT user_id, count(*) FROM player_results WHERE place = '1' GROUP BY user_id ORDER BY 2 DESC LIMIT 3"),
                ("played", "SELECT user_id, count(*) FROM player_results GROUP BY user_id ORDER BY 2 DESC LIMIT 3"),
                ("series", "SELECT user_id, sum(series_w) FROM player_results GROUP BY user_id ORDER BY 2 DESC LIMIT 3"),
                ("mvp", "SELECT user_id, count(*) FROM mvp_awards GROUP BY user_id ORDER BY 2 DESC LIMIT 3"),
            ):
                try:
                    cur = await conn.execute(sql)
                    out[key] = [(r[0], r[1]) for r in await cur.fetchall() if r[1]]
                except aiosqlite.OperationalError:  # таблицы статистики ещё не созданы
                    out[key] = []
        finally:
            await conn.close()
        return out
