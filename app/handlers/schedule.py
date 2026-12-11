"""Матчи по расписанию: капитан отправляет ID лобби (бот пересылает сопернику), админ смотрит расписание."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton as B, Message

from app.bot.context import Services
from app.handlers.common import IsStaff, show
from app.keyboards.common import kb
from app.services.errors import ServiceError
from app.services.schedule import clean_lobby, lobby_button
from app.services.tournament_setup import fmt_local
from app.utils.text import esc, parse_int

log = logging.getLogger(__name__)
router = Router(name="schedule")


class Lobby(StatesGroup):
    waiting = State()


def _cancel_kb():
    return kb([[B(text="✖️ Отмена", callback_data="lb:cancel")]])


@router.callback_query(F.data.regexp(r"^lb:send:\d{1,18}$"))
async def lobby_start(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    mid = parse_int(cb.data.split(":")[2])
    try:
        _m, _opp, _me, opp_team = await svc.schedule.match_for_captain(mid, cb.from_user.id)
    except ServiceError as e:
        await cb.answer(e.user_message.replace("<b>", "").replace("</b>", ""), show_alert=True)
        return
    await cb.answer()
    await state.set_state(Lobby.waiting)
    await state.update_data(lobby_match=mid)
    await cb.bot.send_message(cb.from_user.id, f"🎮 Отправьте ID лобби одним сообщением — бот перешлёт его капитану «{esc(opp_team)}».",
                              reply_markup=_cancel_kb())


@router.callback_query(Lobby.waiting, F.data == "lb:cancel")
async def lobby_cancel(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    await state.clear()
    await show(cb, "✖️ ID лобби не отправлен.")


@router.message(Lobby.waiting, F.text)
async def lobby_got(message: Message, state: FSMContext, svc: Services) -> None:
    mid = (await state.get_data()).get("lobby_match")
    try:
        lobby = clean_lobby(message.text)
        m, opp_cap, my_team, opp_team = await svc.schedule.match_for_captain(mid, message.from_user.id)
    except ServiceError as e:
        if "ID лобби" in e.user_message:
            await message.answer(e.user_message, reply_markup=_cancel_kb())
        else:
            await state.clear()
            await message.answer(e.user_message)
        return
    await state.clear()
    await svc.schedule.save_lobby(mid, message.from_user.id, lobby)
    log.info("lobby %s for match %s sent by %s", lobby, mid, message.from_user.id)
    delivered = False
    if opp_cap:
        try:
            await message.bot.send_message(
                opp_cap,
                f"🎮 <b>ID лобби от «{esc(my_team)}»</b>: <code>{esc(lobby)}</code>\n\n"
                f"🏆 {esc(m['stage_title'])} · «{esc(opp_team)}» vs «{esc(my_team)}»\n"
                "Если вы создали своё лобби, отправьте его ID кнопкой ниже.",
                reply_markup=lobby_button(mid),
            )
            delivered = True
        except Exception:
            log.info("lobby id to %s not delivered", opp_cap)
    if delivered:
        await message.answer(f"✅ ID лобби <code>{esc(lobby)}</code> отправлен капитану «{esc(opp_team)}». "
                             "Если лобби поменяется, отправьте новый ID той же кнопкой.", reply_markup=lobby_button(mid))
    else:
        await message.answer(f"⚠️ Не удалось доставить ID капитану «{esc(opp_team)}» (не запускал бота или заблокировал). "
                             "Свяжитесь с ним напрямую или с администратором.")


@router.message(Lobby.waiting)
async def lobby_wrong(message: Message) -> None:
    await message.answer("Отправьте ID лобби текстом.", reply_markup=_cancel_kb())


# ------------------------------------------------------------------ admin: schedule
@router.callback_query(F.data == "sch:menu", IsStaff())
async def admin_schedule(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    tz = svc.cfg.timezone
    slots = await svc.schedule.slots()
    back = kb([[B(text="🔄 Обновить", callback_data="sch:menu")], [B(text="◀️ Админ-панель", callback_data="adm")]])
    if not slots:
        await show(cb, "📅 <b>Расписание</b>\n\nНет данных: нужна заполненная анкета и сгенерированная сетка.", back)
        return
    lines = ["📅 <b>Расписание матчей</b> (примерное)", "Первый раунд — все одновременно, дальше по очереди по 30 мин.", ""]
    for sl in slots:
        m = sl.match
        a, b = m["team_a"] or "?", m["team_b"] or "?"
        mark = "✅" if m["status"] == "finished" else ("🎮" if m["lobby_id"] else ("🔔" if m["reminded"] else "⏳"))
        lines.append(f"{mark} {fmt_local(sl.at, tz)} · {esc(m['stage_title'])} · {esc(a)} — {esc(b)}")
    lines += ["", "✅ сыгран · 🎮 ID лобби передан · 🔔 напоминание отправлено · ⏳ ждёт"]
    text = "\n".join(lines)
    await show(cb, text[:4000], back)


# ------------------------------------------------------------------ rules of the tournament
async def rules_text(svc: Services) -> str:
    s = await svc.setup.get()
    parts = [f"📜 <b>Правила турнира{' «' + esc(s.name) + '»' if s.name else ''}</b>"]
    if s.rules:
        parts.append(esc(s.rules))
    if s.hero_bans:
        parts.append(f"🚫 <b>Баны героев:</b> {esc(s.hero_bans)}")
    if s.tasks:
        parts.append(f"🎯 <b>Задания:</b> {esc(s.tasks)}")
    if s.rewards:
        parts.append(f"🏆 <b>Награды:</b> {esc(s.rewards)}")
    if len(parts) == 1:
        parts.append("Правила пока не опубликованы.")
    return "\n\n".join(parts)[:4000]


@router.callback_query(F.data == "rules:show")
async def rules_show(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    await show(cb, await rules_text(svc), kb([[B(text="◀️ В меню", callback_data="menu")]]))
