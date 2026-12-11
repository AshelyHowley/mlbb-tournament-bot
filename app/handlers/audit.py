"""«🕵️ Действия админов и стримеров» - только главный админ: кто что нажимал и писал в боте."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardButton as B

from app.bot.context import Services
from app.handlers.common import IsAdmin, show
from app.keyboards.common import kb
from app.services.tournament_setup import fmt_local
from app.utils.text import esc

router = Router(name="audit")
router.callback_query.filter(IsAdmin())


@router.callback_query(F.data == "audit:menu")
async def audit_menu(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    people = await svc.audit.people()
    rows = [[B(text=f"{p['name'][:24]} · {p['role']} · {p['n']}", callback_data=f"audit:u:{p['user_id']}:0")]
            for p in people[:40]]
    rows.append([B(text="◀️ Админ-панель", callback_data="adm")])
    await show(cb, "🕵️ <b>Действия админов и стримеров</b>\nВыберите человека — покажу, какие кнопки он нажимал и что "
                   "писал боту (свежие сверху). Записи хранятся 90 дней." if people else
               "🕵️ Пока нет ни заместителей, ни стримеров.", kb(rows))


@router.callback_query(F.data.regexp(r"^audit:u:\d{1,18}:\d{1,6}$"))
async def audit_user(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    _, _, uid, page_no = cb.data.split(":")
    uid = int(uid)
    rows, page_no, last = await svc.audit.page(uid, int(page_no))
    who = next((p for p in await svc.audit.people() if p["user_id"] == uid), None)
    lines = [f"🕵️ <b>{esc(who['name'] if who else f'id{uid}')}</b>" + (f" · {who['role']}" if who else ""), ""]
    for r in rows:
        when = fmt_local(r["created_at"], svc.cfg.timezone)
        if r["kind"] == "button":
            what = f"🔘 «{esc(r['label'])}»" if r["label"] else f"🔘 <code>{esc(r['data'])}</code>"
        else:
            what = f"💬 {esc((r['data'] or '')[:120])}"
        lines.append(f"{when} · {what}")
    if not rows:
        lines.append("Действий пока нет.")
    nav = []
    if page_no > 0:
        nav.append(B(text="⬅️ Новее", callback_data=f"audit:u:{uid}:{page_no - 1}"))
    if page_no < last:
        nav.append(B(text="Старее ➡️", callback_data=f"audit:u:{uid}:{page_no + 1}"))
    buttons = ([nav] if nav else []) + [[B(text="📄 Выгрузить всё (Excel)", callback_data=f"audit:csv:{uid}")],
                                        [B(text="◀️ Список", callback_data="audit:menu")]]
    await show(cb, "\n".join(lines)[:4000], kb(buttons))


@router.callback_query(F.data.regexp(r"^audit:csv:\d{1,18}$"))
async def audit_csv(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer("Готовлю файл...")
    uid = int(cb.data.split(":")[2])
    stamp = datetime.now(ZoneInfo(svc.cfg.timezone)).strftime("%Y-%m-%d_%H-%M")
    await cb.bot.send_document(cb.from_user.id, BufferedInputFile(await svc.audit.export_csv(uid, svc.cfg.timezone),
                                                                  filename=f"actions_{uid}_{stamp}.csv"),
                               caption="🕵️ Все действия за 90 дней. Откройте в Excel или Google Таблицах.")
