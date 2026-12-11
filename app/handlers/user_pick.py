"""Выбор пользователя для назначения (заместитель, стример): список тех, кто открывал бота, или ID / @username."""
from __future__ import annotations

from typing import Optional

from aiogram.types import InlineKeyboardButton as B

from app.keyboards.common import kb

PAGE = 10


def label(r) -> str:
    name = r["full_name"] or ""
    uname = f"@{r['username']}" if r["username"] else ""
    return (f"{name} {uname}".strip() or f"id{r['telegram_id']}")[:40]


async def page(pool, page_no: int, exclude: set[int] = frozenset()) -> tuple[list, int, int]:
    """Пользователи бота, свежие сверху. Возвращает (строки, номер страницы, последняя страница)."""
    async with pool.acquire() as db:
        rows = [r for r in await db.fetch(
            "SELECT telegram_id, username, full_name FROM users ORDER BY last_seen_at DESC, telegram_id")
            if r["telegram_id"] not in exclude]
    last = max((len(rows) - 1) // PAGE, 0)
    page_no = min(max(page_no, 0), last)
    return rows[page_no * PAGE:(page_no + 1) * PAGE], page_no, last


def picker_kb(rows, page_no: int, last: int, pick: str, nav: str, back: str):
    """pick - префикс выбора (pick:uid), nav - префикс листания (nav:page)."""
    buttons = [[B(text=label(r), callback_data=f"{pick}:{r['telegram_id']}")] for r in rows]
    row = []
    if page_no > 0:
        row.append(B(text="⬅️", callback_data=f"{nav}:{page_no - 1}"))
    row.append(B(text=f"{page_no + 1}/{last + 1}", callback_data="noop"))
    if page_no < last:
        row.append(B(text="➡️", callback_data=f"{nav}:{page_no + 1}"))
    buttons.append(row)
    buttons.append([B(text="◀️ Назад", callback_data=back)])
    return kb(buttons)


async def resolve(pool, text: str) -> Optional[int]:
    """'123456789' или '@name' -> telegram id. Неизвестный числовой ID заводится в users (бот узнает имя,
    когда человек откроет бота); неизвестный @username - None (бот не может найти его сам)."""
    raw = (text or "").strip()
    if raw.lstrip("-").isdigit():
        uid = int(raw)
        if uid <= 0:
            return None
        async with pool.acquire() as db:
            await db.execute("INSERT INTO users (telegram_id, full_name) VALUES ($1, '') ON CONFLICT DO NOTHING", uid)
        return uid
    uname = raw.lstrip("@").lower()
    if not uname:
        return None
    async with pool.acquire() as db:
        return await db.fetchval("SELECT telegram_id FROM users WHERE lower(username) = $1", uname)
