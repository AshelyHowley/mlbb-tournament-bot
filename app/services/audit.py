"""Журнал действий персонала: что нажимали и писали боту заместители, доп. админы и стримеры.
Главный админ не журналируется. Записи старше 90 дней удаляются."""
from __future__ import annotations

import csv
import io
import logging
import time
from typing import Optional

from app.services.roles import EXTRA_ADMINS, generation

log = logging.getLogger(__name__)

KEEP_DAYS = 90
_ROLE_TTL = 60.0


def button_label(markup, data: str) -> Optional[str]:
    for row in getattr(markup, "inline_keyboard", None) or []:
        for b in row:
            if b.callback_data == data:
                return b.text
    return None


def describe_message(msg) -> str:
    if msg.text:
        return msg.text[:300]
    for kind, title in (("photo", "фото"), ("video", "видео"), ("document", "документ"), ("sticker", "стикер"),
                        ("voice", "голосовое"), ("animation", "GIF")):
        if getattr(msg, kind, None):
            return f"[{title}]" + (f" {msg.caption[:200]}" if msg.caption else "")
    return "[сообщение]"


class AuditService:
    def __init__(self, pool: object, roles, cfg):
        self.pool, self.roles, self.cfg = pool, roles, cfg
        self._cache: dict[int, tuple[float, bool]] = {}
        self._gen = generation()
        self._writes = 0

    async def watched(self, user_id: int) -> bool:
        if self.cfg.is_bot_admin(user_id):
            return False
        if user_id in EXTRA_ADMINS:
            return True
        if self._gen != generation():  # кого-то назначили или сняли - кэш устарел
            self._cache.clear()
            self._gen = generation()
        hit = self._cache.get(user_id)
        now = time.monotonic()
        if hit and now - hit[0] < _ROLE_TTL:
            return hit[1]
        ok = await self.roles.is_staff(user_id) or await self.roles.is_streamer(user_id)
        if len(self._cache) > 5000:
            self._cache.clear()
        self._cache[user_id] = (now, ok)
        return ok

    async def record(self, user_id: int, kind: str, data: str, label: Optional[str] = None) -> None:
        async with self.pool.acquire() as db:
            await db.execute("INSERT INTO staff_actions (user_id, kind, data, label) VALUES ($1, $2, $3, $4)",
                             user_id, kind, (data or "")[:300], (label or None) and label[:100])
            self._writes += 1
            if self._writes % 500 == 0:
                await db.execute(f"DELETE FROM staff_actions WHERE created_at < datetime('now', '-{KEEP_DAYS} days')")

    async def people(self) -> list[dict]:
        """Кого можно смотреть: текущие заместители, доп. админы, стримеры и все, у кого есть записи."""
        async with self.pool.acquire() as db:
            deps = {r["user_id"] for r in await db.fetch("SELECT user_id FROM deputies WHERE revoked_at IS NULL")}
            streamers = {r["user_id"] for r in await db.fetch("SELECT user_id FROM streamers")}
            counts = {r["user_id"]: r["n"] for r in await db.fetch(
                "SELECT user_id, count(*) AS n FROM staff_actions GROUP BY user_id")}
            ids = deps | streamers | set(EXTRA_ADMINS) | set(counts)
            out = []
            for uid in ids:
                u = await db.fetchrow("SELECT username, full_name FROM users WHERE telegram_id = $1", uid)
                role = ("заместитель" if uid in deps else "админ" if uid in EXTRA_ADMINS
                        else "стример" if uid in streamers else "бывший")
                name = (f"@{u['username']}" if u and u["username"] else (u and u["full_name"])) or f"id{uid}"
                out.append({"user_id": uid, "name": name, "role": role, "n": counts.get(uid, 0)})
        order = {"админ": 0, "заместитель": 1, "стример": 2, "бывший": 3}
        return sorted(out, key=lambda r: (order[r["role"]], r["name"].lower()))

    async def page(self, user_id: int, page_no: int, size: int = 25) -> tuple[list, int, int]:
        async with self.pool.acquire() as db:
            total = await db.fetchval("SELECT count(*) FROM staff_actions WHERE user_id = $1", user_id)
            last = max((total - 1) // size, 0)
            page_no = min(max(page_no, 0), last)
            rows = await db.fetch("SELECT kind, data, label, created_at FROM staff_actions WHERE user_id = $1 "
                                  "ORDER BY id DESC LIMIT $2 OFFSET $3", user_id, size, page_no * size)
        return rows, page_no, last

    async def export_csv(self, user_id: int, tz: str) -> bytes:
        from app.services.tournament_setup import fmt_local
        async with self.pool.acquire() as db:
            rows = await db.fetch("SELECT kind, data, label, created_at FROM staff_actions WHERE user_id = $1 ORDER BY id",
                                  user_id)
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow(["время", "тип", "кнопка", "данные"])
        for r in rows:
            w.writerow([fmt_local(r["created_at"], tz), "кнопка" if r["kind"] == "button" else "сообщение",
                        r["label"] or "", r["data"] or ""])
        return ("\ufeff" + buf.getvalue()).encode("utf-8")
