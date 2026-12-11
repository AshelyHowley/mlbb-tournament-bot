"""Автопост результатов в группу и личные оповещения участникам о ключевых событиях турнира."""
from __future__ import annotations

import logging
from typing import Optional

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BufferedInputFile, CallbackQuery

from app.bot.context import Services
from app.services.bracket_png import active_bracket_png
from app.services.bracket_progress import third_place_enabled
from app.services.tournament_setup import fmt_local
from app.utils.text import esc

log = logging.getLogger(__name__)
router = Router(name="events")


async def _dm(bot: Bot, users, text: str) -> None:
    for uid in users:
        try:
            await bot.send_message(uid, text)
        except TelegramAPIError:
            pass


async def _streamers(svc: Services) -> list[int]:
    return await svc.roles.streamers() if hasattr(svc.roles, "streamers") else []


def result_line(m: dict) -> str:
    winner = m["team_a"] if m["winner_id"] == m["team_a_id"] else m["team_b"]
    loser = m["team_b"] if m["winner_id"] == m["team_a_id"] else m["team_a"]
    score = f" {m['score']}" if m["score"] else (" (техническая победа)" if m["tech"] else "")
    return f"✅ {esc(m['stage_title'])}: «{esc(winner)}»{score} «{esc(loser)}»"


async def events_tick(bot: Bot, svc: Services, now=None) -> None:
    ev = await svc.events.collect(now)
    s = await svc.setup.get()
    name = esc(s.name or "турнира")
    if ev.reg_changed is not None:
        if ev.reg_changed:
            await _dm(bot, await svc.events.recipients(), f"🔓 Регистрация на турнир «{name}» снова открыта.")
        else:
            await _dm(bot, await svc.events.recipients(),
                      f"🔒 Регистрация на турнир «{name}» закрыта. Старт: {fmt_local(s.starts_at, svc.cfg.timezone)}.")
    if ev.start_moved:
        await _dm(bot, await svc.events.recipients(),
                  f"🕒 Время старта турнира «{name}» изменилось: {fmt_local(ev.start_moved, svc.cfg.timezone)}.")
    if ev.bracket_created:
        await _dm(bot, await svc.events.recipients(), f"🏆 Сетка турнира «{name}» готова! Ваш первый соперник и время — "
                                                     "в боте: «🏆 Турнирная сетка» и главное меню.")
    async with svc.team.pool.acquire() as db:
        tid = await db.fetchval("SELECT id FROM tournaments WHERE status = 'active'")
        third = await third_place_enabled(db, tid) if tid else False
    autopost = await svc.events.autopost_on()
    streamers = await _streamers(svc)
    for m in ev.results:
        line = result_line(m)
        if autopost:
            try:
                await bot.send_message(svc.cfg.chat_id, line)
            except TelegramAPIError as e:
                log.warning("events: autopost failed: %s", e)
        await _dm(bot, streamers, "🎥 " + line)
        win, lose = m["winner_id"], (m["team_b_id"] if m["winner_id"] == m["team_a_id"] else m["team_a_id"])
        wname = m["team_a"] if win == m["team_a_id"] else m["team_b"]
        lname = m["team_b"] if win == m["team_a_id"] else m["team_a"]
        if m["stage_code"] == "final":
            wt, lt = f"🏆 «{esc(wname)}» — чемпионы турнира! Поздравляем!", f"🥈 «{esc(lname)}» — 2 место. Отличный турнир!"
        elif m["stage_code"] == "third":
            wt, lt = f"🥉 «{esc(wname)}» — 3 место!", f"«{esc(lname)}» — 4 место. Спасибо за игру!"
        else:
            nxt = f" Следующий этап: {esc(m['next_title'])}." if m["next_title"] else ""
            wt = f"➡️ «{esc(wname)}» проходит дальше!{nxt} Время матча — в главном меню."
            lt = (f"«{esc(lname)}» сыграет в матче за 3 место." if m["stage_code"] == "semi" and third
                  else f"«{esc(lname)}» завершает турнир на этапе «{esc(m['stage_title'])}». Спасибо за игру!")
        await _dm(bot, await svc.events.recipients([win]), wt)
        await _dm(bot, await svc.events.recipients([lose]), lt)
    if ev.rounds and autopost:
        png = await active_bracket_png(svc.team.pool)
        if png:
            titles = ", ".join(esc(t) for _, t in ev.rounds)
            try:
                await bot.send_photo(svc.cfg.chat_id, BufferedInputFile(png, "bracket.png"),
                                     caption=f"🏆 Сетка после раунда: {titles}")
            except TelegramAPIError as e:
                log.warning("events: bracket autopost failed: %s", e)


@router.callback_query(F.data.in_({"ntf:0", "ntf:1"}))
async def toggle_notify(cb: CallbackQuery, svc: Services) -> None:
    on = cb.data.endswith(":1")
    await svc.events.set_notify(cb.from_user.id, on)
    await cb.answer("🔔 Оповещения включены" if on else "🔕 Оповещения выключены", show_alert=True)
    from app.handlers.profile import profile
    await profile(cb, svc)
