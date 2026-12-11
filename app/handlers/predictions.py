"""Прогнозы зрителей в группе и экран «💰 Монеты и прогнозы»."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, InlineKeyboardButton as B

from app.bot.context import Services
from app.handlers.common import show
from app.keyboards.common import kb
from app.services.coins import DAILY_BONUS
from app.services.errors import ValidationError
from app.services.tournament_setup import fmt_local
from app.utils.text import esc

log = logging.getLogger(__name__)
router = Router(name="predictions")


async def predictions_tick(bot: Bot, svc: Services, now: Optional[datetime] = None) -> None:
    for s in await svc.predictions.due_posts(now):
        m = s.match
        if m["stage_code"] == "final":  # автопост «Матч дня» перед финалом (если включён)
            from app.handlers.cards import autopost, match_png
            await autopost(bot, svc, await match_png(svc, s))
        text = (f"🔮 <b>Прогноз на матч</b>\n{esc(m['stage_title'])}: «{esc(m['team_a'])}» — «{esc(m['team_b'])}»\n"
                f"Начало ≈ {fmt_local(s.at, svc.cfg.timezone)}. Приём прогнозов до начала.\n\n"
                "Угадали — 10 очков и 10 монет, а за победу андердога (в которого верили немногие) — до 20.")
        markup = kb([[B(text=f"🔵 {m['team_a'][:24]}", callback_data=f"pr:{m['id']}:{m['team_a_id']}"),
                      B(text=f"🔴 {m['team_b'][:24]}", callback_data=f"pr:{m['id']}:{m['team_b_id']}")]])
        try:
            msg = await bot.send_message(svc.cfg.chat_id, text, reply_markup=markup)
            await svc.predictions.set_message(m["id"], svc.cfg.chat_id, msg.message_id)
        except TelegramAPIError as e:
            log.warning("predictions: cannot post match %s: %s", m["id"], e)
    for r in await svc.predictions.settle():
        if not (r.chat_id and r.message_id):
            continue
        if r.cancelled:
            res = "Техническая победа — прогнозы не засчитаны."
        elif not r.total:
            res = f"Победитель: «{esc(r.winner)}». Прогнозов не было."
        else:
            res = f"Победитель: «{esc(r.winner)}». Угадали {r.correct} из {r.total}" + (
                f" — по {r.points} очков и монет." if r.points else ".")
        try:
            await bot.edit_message_text(f"🔮 <b>Прогноз на матч</b>\n{esc(r.title)}\n\n✅ {res}",
                                        chat_id=r.chat_id, message_id=r.message_id, reply_markup=None)
        except TelegramAPIError as e:
            log.warning("predictions: cannot update post for match %s: %s", r.match_id, e)


@router.callback_query(F.data.regexp(r"^pr:\d+:\d+$"))
async def predict(cb: CallbackQuery, svc: Services) -> None:
    _, mid, tid = cb.data.split(":")
    try:
        name = await svc.predictions.predict(int(mid), cb.from_user.id, int(tid))
    except ValidationError as e:
        await cb.answer(str(e), show_alert=True)
        return
    await cb.answer(f"🔮 Ваш прогноз: «{name}». Можно передумать до начала матча.", show_alert=True)


def _name(r) -> str:
    return f"@{r['username']}" if r["username"] else (r["full_name"] or f"id{r['user_id']}")


@router.callback_query(F.data.in_({"coins", "coins:all"}))
async def coins_screen(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    uid = cb.from_user.id
    all_time = cb.data == "coins:all"
    pts, hits, n = await svc.predictions.my_stats(uid)
    top = await svc.predictions.leaderboard(10, tournament_only=not all_time)
    lines = ["💰 <b>Монеты и прогнозы</b>", "",
             f"Баланс: <b>{await svc.coins.balance(uid)}</b> монет",
             f"Ваши прогнозы: {pts} очков, угадано {hits} из {n}", "",
             f"🔮 <b>Лучшие прогнозисты</b> ({'за всё время' if all_time else 'текущий турнир'})"]
    lines += [f"{i}. {esc(_name(r))} — <b>{r['pts']}</b> ({r['hits']}/{r['n']})" for i, r in enumerate(top, 1)] or [
        "Пока пусто: прогнозы появляются в группе за час до матча."]
    lines += ["", f"Монеты дают за угаданные прогнозы и ежедневный бонус (+{DAILY_BONUS}). "
                  "Тратятся в магазине и на билеты розыгрышей."]
    rows = [[B(text="🎁 Ежедневный бонус", callback_data="coins:daily")],
            [B(text="🛒 Магазин", callback_data="shop"), B(text="🎟 Розыгрыши", callback_data="raffle")],
            [B(text="📅 Текущий турнир" if all_time else "🏛 За всё время", callback_data="coins" if all_time else "coins:all")],
            [B(text="◀️ В меню", callback_data="menu")]]
    await show(cb, "\n".join(lines), kb(rows))


@router.callback_query(F.data == "coins:daily")
async def daily(cb: CallbackQuery, svc: Services) -> None:
    if await svc.coins.daily(cb.from_user.id):
        await cb.answer(f"🎁 +{DAILY_BONUS} монет! Баланс: {await svc.coins.balance(cb.from_user.id)}", show_alert=True)
    else:
        await cb.answer("Сегодня бонус уже получен. Возвращайтесь завтра!", show_alert=True)
