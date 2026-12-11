"""Свободные агенты: «🔎 Искать команду» для соло-игрока и «🔎 Свободные агенты» для капитана."""
from __future__ import annotations

import logging
from typing import Optional

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, InlineKeyboardButton as B

from app.bot.context import Services
from app.handlers.common import show
from app.keyboards.common import kb
from app.services.agents import MAX_APPLICATIONS, agent_label
from app.services.errors import ServiceError
from app.services.team import MAX_TEAM_SIZE
from app.utils.text import esc

log = logging.getLogger(__name__)
router = Router(name="agents")


async def _send(bot: Bot, chat_id: int, text: str, markup=None) -> None:
    try:
        await bot.send_message(chat_id, text, reply_markup=markup)
    except TelegramAPIError:
        log.warning("agents: cannot message %s", chat_id)


def _answer_kb(req_id: int):
    return kb([[B(text="✅ Принять", callback_data=f"fa:ok:{req_id}"), B(text="❌ Отклонить", callback_data=f"fa:no:{req_id}")]])


# ---------------------------------------------------------------- игрок
@router.callback_query(F.data.in_({"fa:menu", "fa:look:1", "fa:look:0"}))
async def agent_menu(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    uid = cb.from_user.id
    if cb.data.startswith("fa:look:"):
        await svc.agents.set_looking(uid, cb.data.endswith(":1"))
    me = await svc.agents.solo(uid)
    if me is None:
        await show(cb, "🔎 Искать команду могут соло-игроки текущего турнира.", kb([[B(text="◀️ В меню", callback_data="menu")]]))
        return
    pending = await svc.agents.pending_of(uid)
    applies = [p for p in pending if p["kind"] == "apply"]
    lines = ["🔎 <b>Поиск команды</b>",
             ("✅ Вы видны капитанам как свободный агент" if me["looking"] else "⬜ Капитаны вас пока не видят")
             + f" ({esc(agent_label(me))}). Ваш @username они увидят только после вступления.", "",
             f"Заявки: {len(applies)}/{MAX_APPLICATIONS} активных, каждая живёт 24 часа."]
    lines += [f"• {'📨 заявка в' if p['kind'] == 'apply' else '💌 приглашение от'} «{esc(p['name'])}»" for p in pending]
    teams = await svc.agents.open_teams()
    lines += ["", "<b>Команды, где есть места:</b>" if teams else "Сейчас нет команд со свободными местами."]
    rows = [[B(text=f"📨 {t['name'][:24]} ({t['size']}/{MAX_TEAM_SIZE}, ⭐{t['stars']})", callback_data=f"fa:apply:{t['id']}")]
            for t in teams[:20]]
    rows.append([B(text="🙈 Скрыться от капитанов" if me["looking"] else "👀 Показываться капитанам",
                   callback_data=f"fa:look:{0 if me['looking'] else 1}")])
    rows.append([B(text="◀️ В меню", callback_data="menu")])
    await show(cb, "\n".join(lines), kb(rows))


@router.callback_query(F.data.regexp(r"^fa:apply:\d+$"))
async def agent_apply(cb: CallbackQuery, svc: Services) -> None:
    try:
        rid, team = await svc.agents.apply(cb.from_user.id, int(cb.data.split(":")[2]))
    except ServiceError as e:
        await cb.answer(e.user_message[:200], show_alert=True)
        return
    await cb.answer(f"📨 Заявка в «{team['name']}» отправлена капитану.", show_alert=True)
    me = await svc.agents.solo(cb.from_user.id)
    await _send(cb.bot, team["captain_id"],
                f"📨 <b>Свободный агент просится в «{esc(team['name'])}»</b>\nИгрок: {esc(agent_label(me))}\n"
                "@username откроется после принятия. Заявка действует 24 часа.", _answer_kb(rid))
    await agent_menu(cb, svc)


# ---------------------------------------------------------------- капитан
@router.callback_query(F.data == "fa:agents")
async def agents_list(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    team = await svc.agents.captain_team(cb.from_user.id)
    if team is None:
        await show(cb, "Список свободных агентов доступен капитанам.", kb([[B(text="◀️ В меню", callback_data="menu")]]))
        return
    agents = await svc.agents.agents()
    lines = [f"🔎 <b>Свободные агенты</b> · «{esc(team['name'])}» {team['size']}/{MAX_TEAM_SIZE}", "",
             "Соло-игроки, которые сами ищут команду. @username откроется, когда игрок примет приглашение."]
    if not agents:
        lines.append("\nСейчас никто не ищет команду.")
    rows = [[B(text=f"💌 Игрок {i}: {agent_label(a)[:30]}", callback_data=f"fa:inv:{a['user_id']}")]
            for i, a in enumerate(agents[:30], 1)]
    rows.append([B(text="◀️ Моя команда", callback_data="team")])
    await show(cb, "\n".join(lines), kb(rows))


@router.callback_query(F.data.regexp(r"^fa:inv:\d+$"))
async def agent_invite(cb: CallbackQuery, svc: Services) -> None:
    try:
        rid, team, agent = await svc.agents.invite(cb.from_user.id, int(cb.data.split(":")[2]))
    except ServiceError as e:
        await cb.answer(e.user_message[:200], show_alert=True)
        return
    await cb.answer("💌 Приглашение отправлено. Ответ придёт сюда.", show_alert=True)
    await _send(cb.bot, agent["user_id"],
                f"💌 <b>Команда «{esc(team['name'])}» приглашает вас</b> в состав. Приглашение действует 24 часа.",
                _answer_kb(rid))


# ---------------------------------------------------------------- ответ
@router.callback_query(F.data.regexp(r"^fa:(ok|no):\d+$"))
async def agent_decide(cb: CallbackQuery, svc: Services) -> None:
    _, act, rid = cb.data.split(":")
    try:
        d = await svc.agents.decide(int(rid), cb.from_user.id, act == "ok")
    except ServiceError as e:
        await cb.answer(e.user_message[:200], show_alert=True)
        return
    await cb.answer()
    who = f"@{esc(d.username)}" if d.username else "игрок"
    if d.accepted:
        await show(cb, f"✅ Готово: {who if d.kind == 'apply' else 'вы'} в составе «{esc(d.team_name)}».",
                   kb([[B(text="👥 Моя команда", callback_data="team")]]))
        other = d.user_id if d.kind == "apply" else d.captain_id
        await _send(cb.bot, other, f"✅ {'Капитан принял вашу заявку' if d.kind == 'apply' else f'{who} принял приглашение'}: "
                                   f"«{esc(d.team_name)}»." + (f" Связь с игроком: {who}." if d.kind == "invite" else ""))
    else:
        await show(cb, "❌ Отклонено.", kb([[B(text="◀️ В меню", callback_data="menu")]]))
        other = d.user_id if d.kind == "apply" else d.captain_id
        await _send(cb.bot, other, f"❌ {'Заявка в' if d.kind == 'apply' else 'Приглашение в'} «{esc(d.team_name)}» "
                                   "отклонено.")


async def agents_tick(bot: Bot, svc: Services, now=None) -> None:
    await svc.agents.expire(now)
