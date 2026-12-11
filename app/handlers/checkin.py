"""Чек-ин: кнопка капитана «✅ Мы на месте» и экран админа «✅ Чек-ин» (ход чек-ина, отметить вручную)."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton as B

from app.bot.context import Services
from app.handlers.common import IsStaff, show
from app.keyboards.common import kb
from app.services.errors import ServiceError
from app.services.tournament_setup import fmt_local, utcnow
from app.utils.text import esc, parse_int

log = logging.getLogger(__name__)
router = Router(name="checkin")


@router.callback_query(F.data.regexp(r"^ci:ok:\d{1,18}$"))
async def captain_confirm(cb: CallbackQuery, svc: Services) -> None:
    team_id = parse_int(cb.data.split(":")[2])
    from app.handlers.support import checkin_gate
    if not await checkin_gate(cb, svc):
        return
    try:
        team = await svc.checkin.confirm(team_id, cb.from_user.id)
    except ServiceError as e:
        await cb.answer(e.user_message.replace("<b>", "").replace("</b>", ""), show_alert=True)
        return
    await cb.answer("Участие подтверждено ✅")
    s = await svc.setup.get()
    log.info("check-in: team %s confirmed by %s", team_id, cb.from_user.id)
    await show(cb, f"✅ Команда «{esc(team['name'])}» подтвердила участие в турнире «{esc(s.name)}».\n"
                   f"🚀 Старт в {fmt_local(s.starts_at, svc.cfg.timezone)}. Удачи!")


# ------------------------------------------------------------------ admin screen
async def _screen(cb: CallbackQuery, svc: Services, prefix: str = "") -> None:
    tz = svc.cfg.timezone
    w = await svc.checkin.window()
    s = await svc.setup.get()
    if w is None:
        await show(cb, prefix + "✅ <b>Чек-ин</b>\n\nСначала заполните анкету турнира: чек-ин идёт по времени старта.",
                   kb([[B(text="◀️ Админ-панель", callback_data="adm")]]))
        return
    teams = await svc.checkin.teams()
    done = [t for t in teams if t["checkin_at"]]
    now = utcnow()
    if now < w.opens:
        status = f"⏳ Откроется {fmt_local(w.opens, tz)}"
    elif now < w.removal:
        status = "🟢 Идёт"
    else:
        status = "🏁 Закрыт"
    lines = [
        f"{prefix}✅ <b>Чек-ин</b> · {status}",
        f"🚀 Старт: {fmt_local(w.start, tz)}",
        f"⏰ Дедлайн: {fmt_local(w.deadline, tz)} · снятие: {fmt_local(w.removal, tz)}",
    ]
    if not s.auto_mode:
        lines.append("⚠️ Автоматика выключена: бот не рассылает чек-ин и не снимает команды.")
    lines += ["", f"Подтвердили: <b>{len(done)}</b> из {len(teams)}", ""]
    lines += [f"{'✅' if t['checkin_at'] else '⏳'} {esc(t['name'])}" for t in teams] or ["Команд пока нет."]
    rows = []
    if w.opens <= now < w.start:
        rows += [[B(text=f"✅ Отметить: {t['name'][:30]}", callback_data=f"ci:set:{t['id']}")]
                 for t in teams if not t["checkin_at"]][:40]
    rows += [[B(text="🔄 Обновить", callback_data="ci:menu")], [B(text="◀️ Админ-панель", callback_data="adm")]]
    await show(cb, "\n".join(lines), kb(rows))


@router.callback_query(F.data == "ci:menu", IsStaff())
async def admin_screen(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    await _screen(cb, svc)


@router.callback_query(F.data.regexp(r"^ci:set:\d{1,18}$"), IsStaff())
async def admin_confirm(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    team_id = parse_int(cb.data.split(":")[2])
    try:
        team = await svc.checkin.confirm(team_id, None)
    except ServiceError as e:
        await _screen(cb, svc, e.user_message + "\n\n")
        return
    log.info("check-in: team %s confirmed by staff %s", team_id, cb.from_user.id)
    await _screen(cb, svc, f"✅ «{esc(team['name'])}» отмечена.\n\n")
