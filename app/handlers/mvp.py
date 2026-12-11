"""Голосование за MVP: пост в группе (матч - кнопки с игроками, турнир - ссылка в личку с ботом)."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import CommandObject, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton as B, Message

from app.bot.context import Services
from app.handlers.common import show
from app.keyboards.common import kb
from app.services.mvp import MATCH_VOTE, VoteError
from app.services.season import MVP_BONUS
from app.utils.text import esc

log = logging.getLogger(__name__)
router = Router(name="mvp")
PAGE = 10


def _match_buttons(poll_id: int, cands) -> list:
    rows, row = [], []
    for c in cands:
        row.append(B(text=c["label"][:28], callback_data=f"mvp:v:{poll_id}:{c['user_id']}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    return rows + ([row] if row else [])


async def post_match_poll(bot: Bot, svc: Services, poll) -> None:
    cands = await svc.mvp.candidates(poll.id)
    minutes = int(MATCH_VOTE.total_seconds() // 60)
    text = (f"🏅 <b>MVP матча</b>\n{esc(poll.title)}\n\nКто сыграл лучше всех? Голосовать {minutes} минут, "
            f"один голос (можно передумать), за себя нельзя. MVP получит +{MVP_BONUS} к рейтингу сезона.")
    await _post(bot, svc, poll, text, _match_buttons(poll.id, cands))


async def post_tournament_poll(bot: Bot, svc: Services, poll) -> None:
    me = await bot.me()
    text = (f"🏅 <b>MVP турнира «{esc(poll.title)}»</b>\n\nВыберите лучшего игрока турнира — голосование в личке "
            f"с ботом, 24 часа. Победитель получит +{MVP_BONUS} к рейтингу сезона.")
    await _post(bot, svc, poll, text, [[B(text="🗳 Голосовать", url=f"https://t.me/{me.username}?start=mvp{poll.id}")]])


async def _post(bot: Bot, svc: Services, poll, text: str, rows: list) -> None:
    try:
        msg = await bot.send_message(svc.cfg.chat_id, text, reply_markup=kb(rows))
        await svc.mvp.set_message(poll.id, svc.cfg.chat_id, msg.message_id)
    except TelegramAPIError as e:
        log.warning("mvp: cannot post poll %s to the group: %s", poll.id, e)


async def mvp_tick(bot: Bot, svc: Services, now: Optional[datetime] = None) -> None:
    for p in await svc.mvp.open_match_polls(now):
        await post_match_poll(bot, svc, p)
    for p, label, n, total in await svc.mvp.close_due(now):
        what = "матча" if p["kind"] == "match" else "турнира"
        if label:
            text = (f"🏅 <b>MVP {what}</b>\n{esc(p['title'])}\n\n👑 {esc(label)} — {n} из {total} голосов. "
                    f"+{MVP_BONUS} к рейтингу сезона!")
        else:
            text = f"🏅 <b>MVP {what}</b>\n{esc(p['title'])}\n\nГолосов не было — MVP не выбран."
        if p["chat_id"] and p["message_id"]:
            try:
                await bot.edit_message_text(text, chat_id=p["chat_id"], message_id=p["message_id"], reply_markup=None)
            except TelegramAPIError:
                try:
                    await bot.send_message(p["chat_id"], text)
                except TelegramAPIError as e:
                    log.warning("mvp: cannot announce poll %s: %s", p["id"], e)


@router.callback_query(F.data.regexp(r"^mvp:v:\d+:\d+$"))
async def vote(cb: CallbackQuery, svc: Services) -> None:
    _, _, pid, uid = cb.data.split(":")
    poll = await svc.mvp.get(int(pid))
    if poll is not None and poll["kind"] == "tournament" and not await _in_group(svc, cb.from_user.id):
        await cb.answer("Голосовать могут участники группы турнира.", show_alert=True)
        return
    try:
        label = await svc.mvp.vote(int(pid), cb.from_user.id, int(uid))
    except VoteError as e:
        await cb.answer(str(e), show_alert=True)
        return
    await cb.answer(f"✅ Ваш голос: {label}", show_alert=True)


async def _in_group(svc: Services, user_id: int) -> bool:
    try:
        return await svc.sub._is_in(svc.cfg.chat_id, user_id)
    except Exception:
        return False


@router.message(CommandStart(deep_link=True, magic=F.args.regexp(r"^mvp\d+$")))
async def start_vote(message: Message, command: CommandObject, svc: Services) -> None:
    await _tournament_page(message, svc, int(command.args[3:]), 0)


@router.callback_query(F.data.regexp(r"^mvp:p:\d+:\d+$"))
async def vote_page(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    _, _, pid, page = cb.data.split(":")
    await _tournament_page(cb, svc, int(pid), int(page))


async def _tournament_page(event, svc: Services, pid: int, page: int) -> None:
    poll = await svc.mvp.get(pid)
    if poll is None or poll["closed"]:
        await show(event, "Голосование за MVP уже закончилось.", kb([[B(text="◀️ В меню", callback_data="menu")]]))
        return
    cands = await svc.mvp.candidates(pid)
    pages = max(1, (len(cands) + PAGE - 1) // PAGE)
    page = min(max(page, 0), pages - 1)
    rows = [[B(text=f"{c['label'][:24]} · {c['team'][:14]}", callback_data=f"mvp:v:{pid}:{c['user_id']}")]
            for c in cands[page * PAGE:(page + 1) * PAGE]]
    nav = []
    if page > 0:
        nav.append(B(text="◀️", callback_data=f"mvp:p:{pid}:{page - 1}"))
    if page < pages - 1:
        nav.append(B(text="▶️", callback_data=f"mvp:p:{pid}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([B(text="◀️ В меню", callback_data="menu")])
    await show(event, f"🏅 <b>MVP турнира «{esc(poll['title'])}»</b>\nВыберите игрока (стр. {page + 1}/{pages}). "
                      "Можно передумать до конца голосования; за себя нельзя.", kb(rows))
