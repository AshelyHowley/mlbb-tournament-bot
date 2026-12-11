"""Лист ожидания: экран админа и автоматическое повышение команд из очереди."""
from __future__ import annotations

import logging
from typing import Optional

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, InlineKeyboardButton as B

from app.bot.context import Services
from app.handlers.common import IsStaff, show
from app.keyboards.common import kb
from app.services.errors import NotFound
from app.utils.text import esc

log = logging.getLogger(__name__)
router = Router(name="waitlist")
router.callback_query.filter(IsStaff())

PROMOTED = ("🎉 Освободилось место — команда «{name}» переведена из листа ожидания в основной состав турнира! "
            "Следите за чек-ином перед стартом.")


async def notify_promoted(bot: Bot, svc: Services, rows, by_admin: bool = False) -> None:
    for r in rows:
        for chat, text in ((r["cap"], PROMOTED.format(name=esc(r["name"]))),
                           (svc.cfg.admin_id, f"⏳→✅ «{esc(r['name'])}» переведена из листа ожидания "
                                              + ("админом." if by_admin else "автоматически: освободилось место."))):
            if by_admin and chat == svc.cfg.admin_id:
                continue
            try:
                await bot.send_message(chat, text)
            except TelegramAPIError:
                log.warning("waitlist: cannot notify %s", chat)


async def waitlist_tick(bot: Bot, svc: Services, now=None) -> None:
    await notify_promoted(bot, svc, await svc.waitlist.promote_free())


@router.callback_query(F.data == "wl:menu")
async def wl_menu(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    queue = await svc.waitlist.queue()
    main = await svc.waitlist.main_teams()
    free = await svc.team.free_slots()
    lines = ["⏳ <b>Лист ожидания</b>",
             f"Основной состав: {len(main)}" + (f", свободно мест: {free}" if free is not None else " (лимита нет)"), ""]
    rows = []
    if queue:
        for i, r in enumerate(queue, 1):
            lines.append(f"{i}. «{esc(r['name'])}» — {r['size']} игр.")
            rows.append([B(text=f"⬆️ {r['name'][:28]}", callback_data=f"wl:up:{r['id']}")])
    else:
        lines.append("Очередь пуста.")
    lines += ["", "⬆️ — перевести в основной состав (можно и сверх лимита). ⬇️ — отправить команду в конец "
                  "очереди: пока нет сетки, её место сразу займёт первая команда из очереди."]
    rows += [[B(text=f"⬇️ {r['name'][:28]} ({r['size']})", callback_data=f"wl:down:{r['id']}")] for r in main]
    rows.append([B(text="◀️ Регистрация", callback_data="adm:reg")])
    await show(cb, "\n".join(lines), kb(rows))


@router.callback_query(F.data.regexp(r"^wl:(up|down):\d+$"))
async def wl_move(cb: CallbackQuery, svc: Services) -> None:
    _, act, tid = cb.data.split(":")
    try:
        row = await svc.waitlist.set(int(tid), act == "down")
    except NotFound as e:
        await cb.answer(str(e), show_alert=True)
        return
    if act == "up":
        await notify_promoted(cb.bot, svc, [row], by_admin=True)
    else:
        try:
            await cb.bot.send_message(row["cap"], f"⏳ Команда «{esc(row['name'])}» переведена админом в лист ожидания.")
        except TelegramAPIError:
            pass
    await wl_menu(cb, svc)
