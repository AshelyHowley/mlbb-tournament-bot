"""Магазин за монеты (префикс в группе) и розыгрыши по билетам."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton as B, Message

from app.bot.context import Services
from app.handlers.common import show
from app.keyboards.common import kb
from app.services.errors import NotFound, ValidationError
from app.services.shop import MIN_DAYS, MIN_MSGS, PREFIX_MAX, PREFIX_PRICE, clean_prefix
from app.services.tournament_setup import fmt_local
from app.utils.text import esc

log = logging.getLogger(__name__)
router = Router(name="shop")


class ShopFlow(StatesGroup):
    prefix = State()
    prefix_ok = State()


class RaffleNew(StatesGroup):
    prize = State()
    price = State()
    days = State()


def _back(to: str = "coins") -> list:
    return [B(text="◀️ Назад", callback_data=to)]


# ---------------------------------------------------------------- магазин
@router.callback_query(F.data == "shop")
async def shop(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    await cb.answer()
    await state.clear()
    bal = await svc.coins.balance(cb.from_user.id)
    await show(cb, f"🛒 <b>Магазин</b>\nБаланс: <b>{bal}</b> монет\n\n"
                   f"🏷 <b>Префикс в группе</b> — {PREFIX_PRICE} монет\nПодпись рядом с вашим именем в группе турнира "
                   f"(до {PREFIX_MAX} символов). Выдаёт админ; при отказе монеты вернутся.",
               kb([[B(text=f"🏷 Префикс — {PREFIX_PRICE}", callback_data="shop:prefix")], _back()]))


@router.callback_query(F.data == "shop:prefix")
async def shop_prefix(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    await cb.answer()
    bal = await svc.coins.balance(cb.from_user.id)
    if bal < PREFIX_PRICE:
        await show(cb, f"❌ Не хватает монет: нужно {PREFIX_PRICE}, у вас {bal}.", kb([_back("shop")]))
        return
    await state.set_state(ShopFlow.prefix)
    await show(cb, f"🏷 Напишите текст префикса (до {PREFIX_MAX} символов, без эмодзи).", kb([_back("shop")]))


@router.message(StateFilter(ShopFlow.prefix), F.text)
async def shop_prefix_text(message: Message, state: FSMContext, svc: Services) -> None:
    try:
        text = clean_prefix(message.text)
    except ValidationError as e:
        await message.answer(str(e), reply_markup=kb([_back("shop")]))
        return
    await state.set_state(ShopFlow.prefix_ok)
    await state.update_data(prefix=text)
    await message.answer(f"Префикс «<b>{esc(text)}</b>» за {PREFIX_PRICE} монет. Покупаем?",
                         reply_markup=kb([[B(text="✅ Купить", callback_data="shop:buy")], _back("shop")]))


@router.callback_query(StateFilter(ShopFlow.prefix_ok), F.data == "shop:buy")
async def shop_buy(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    text = (await state.get_data()).get("prefix", "")
    await state.clear()
    try:
        oid = await svc.shop.buy_prefix(cb.from_user.id, text)
    except ValidationError as e:
        await cb.answer(str(e), show_alert=True)
        return
    await cb.answer()
    await show(cb, "✅ Заявка отправлена админу. Префикс появится в группе после проверки.", kb([_back()]))
    who = f"@{cb.from_user.username}" if cb.from_user.username else esc(cb.from_user.full_name)
    try:
        await cb.bot.send_message(svc.cfg.admin_id, f"🛒 Заявка #{oid}: префикс «<b>{esc(text)}</b>» для {who} "
                                                    f"(id {cb.from_user.id}), {PREFIX_PRICE} монет списано.",
                                  reply_markup=kb([[B(text="✅ Выдать", callback_data=f"shop:ok:{oid}"),
                                                    B(text="↩️ Отказать", callback_data=f"shop:no:{oid}")]]))
    except TelegramAPIError:
        log.warning("shop: admin notification failed for order %s", oid)


@router.callback_query(F.data.regexp(r"^shop:(ok|no):\d+$"))
async def shop_decide(cb: CallbackQuery, svc: Services) -> None:
    if not await svc.roles.is_staff(cb.from_user.id):
        await cb.answer("Только для админов.", show_alert=True)
        return
    _, act, oid = cb.data.split(":")
    done = act == "ok"
    note = ""
    if done:
        o = await svc.shop.order(int(oid))
        if o is not None and o["status"] == "pending":
            note = await _apply_prefix(cb.bot, svc, o["user_id"], o["payload"])
    try:
        o = await svc.shop.close_order(int(oid), done)
    except NotFound as e:
        await cb.answer(str(e), show_alert=True)
        return
    await cb.answer()
    await show(cb, (f"✅ Заявка #{oid} выполнена. {note}" if done else f"↩️ Заявка #{oid} отклонена, монеты возвращены."),
               kb([[B(text="◀️ Админ-панель", callback_data="adm")]]))
    msg = (f"🏷 Ваш префикс «{esc(o['payload'])}» выдан в группе!" if done
           else f"↩️ Заявка на префикс «{esc(o['payload'])}» отклонена, {o['price']} монет возвращены.")
    try:
        await cb.bot.send_message(o["user_id"], msg)
    except TelegramAPIError:
        pass


async def _apply_prefix(bot: Bot, svc: Services, user_id: int, title: str) -> str:
    """Поставить подпись участнику. Обычному участнику Telegram даёт подпись только как админу без прав,
    поэтому бот сначала повышает его с одним правом «приглашать пользователей»."""
    chat = svc.cfg.chat_id
    try:
        await bot.set_chat_administrator_custom_title(chat, user_id, title)
        return "Подпись поставлена."
    except TelegramAPIError:
        pass
    try:
        await bot.promote_chat_member(chat, user_id, can_invite_users=True)
        await bot.set_chat_administrator_custom_title(chat, user_id, title)
        return "Бот выдал роль «админ без прав» (только приглашения) и поставил подпись."
    except TelegramAPIError as e:
        return f"⚠️ Бот не смог поставить подпись сам ({esc(str(e))[:120]}). Поставьте её вручную в настройках группы."


# ---------------------------------------------------------------- розыгрыши
@router.message(CommandStart(deep_link=True, magic=F.args == "raffle"))
async def raffle_link(message: Message, svc: Services) -> None:
    await _raffle_screen(message, svc, message.from_user.id)


@router.callback_query(F.data == "raffle")
async def raffle(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    await cb.answer()
    await state.clear()
    await _raffle_screen(cb, svc, cb.from_user.id)


async def _raffle_screen(event, svc: Services, uid: int) -> None:
    rows = await svc.shop.open_raffles(uid)
    el = await svc.shop.eligibility(uid)
    lines = ["🎟 <b>Розыгрыши</b>", f"Баланс: <b>{await svc.coins.balance(uid)}</b> монет", ""]
    buttons = []
    for r in rows:
        lines.append(f"🎁 <b>{esc(r['prize'])}</b>\nБилет — {r['ticket_price']} монет · до "
                     f"{fmt_local(r['ends_at'], svc.cfg.timezone)} · билетов: {r['total']}, ваших: {r['mine'] or 0}")
        buttons.append([B(text=f"🎟 Билет: {r['prize'][:20]} — {r['ticket_price']}", callback_data=f"raffle:buy:{r['id']}")])
    if not rows:
        lines.append("Сейчас розыгрышей нет.")
    lines += ["", f"Участвовать могут активные участники группы: {MIN_DAYS}+ дней в группе и {MIN_MSGS}+ сообщений "
                  f"за 30 дней. У вас: {el.days} дн., {el.messages} сообщ. — " + ("✅ подходите" if el.ok else "пока нет")]
    if await svc.roles.is_staff(uid):
        buttons.append([B(text="➕ Новый розыгрыш", callback_data="raffle:new")])
    buttons.append(_back())
    await show(event, "\n".join(lines), kb(buttons))


@router.callback_query(F.data.regexp(r"^raffle:buy:\d+$"))
async def raffle_buy(cb: CallbackQuery, svc: Services) -> None:
    try:
        n = await svc.shop.buy_ticket(int(cb.data.split(":")[2]), cb.from_user.id)
    except ValidationError as e:
        await cb.answer(str(e)[:200], show_alert=True)
        return
    await cb.answer(f"🎟 Билет куплен! Ваших билетов: {n}", show_alert=True)
    await _raffle_screen(cb, svc, cb.from_user.id)


@router.callback_query(F.data == "raffle:new")
async def raffle_new(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    await cb.answer()
    if not await svc.roles.is_staff(cb.from_user.id):
        return
    await state.set_state(RaffleNew.prize)
    await show(cb, "🎁 Какой приз? (например: «500 алмазов»)", kb([_back("raffle")]))


@router.message(StateFilter(RaffleNew.prize), F.text)
async def raffle_prize(message: Message, state: FSMContext) -> None:
    await state.update_data(prize=message.text.strip()[:200])
    await state.set_state(RaffleNew.price)
    await message.answer("💰 Цена одного билета в монетах?", reply_markup=kb([_back("raffle")]))


@router.message(StateFilter(RaffleNew.price), F.text)
async def raffle_price(message: Message, state: FSMContext) -> None:
    if not message.text.strip().isdigit():
        await message.answer("Нужно число, например 100.")
        return
    await state.update_data(price=int(message.text.strip()))
    await state.set_state(RaffleNew.days)
    await message.answer("📅 Сколько дней продлится розыгрыш?", reply_markup=kb([_back("raffle")]))


@router.message(StateFilter(RaffleNew.days), F.text)
async def raffle_days(message: Message, state: FSMContext, svc: Services) -> None:
    if not message.text.strip().isdigit():
        await message.answer("Нужно число дней, например 7.")
        return
    data = await state.get_data()
    try:
        rid = await svc.shop.create_raffle(data.get("prize", ""), data.get("price", 0), int(message.text.strip()))
    except ValidationError as e:
        await message.answer(str(e))
        return
    await state.clear()
    me = await message.bot.me()
    try:
        await message.bot.send_message(
            svc.cfg.chat_id, f"🎟 <b>Розыгрыш: {esc(data['prize'])}</b>\nБилет — {data['price']} монет, "
                             f"розыгрыш через {message.text.strip()} дн. Чем больше билетов, тем выше шанс!",
            reply_markup=kb([[B(text="🎟 Участвовать", url=f"https://t.me/{me.username}?start=raffle")]]))
    except TelegramAPIError as e:
        log.warning("raffle: cannot announce %s: %s", rid, e)
    await message.answer(f"✅ Розыгрыш #{rid} создан и объявлен в группе.", reply_markup=kb([_back("raffle")]))


async def raffle_tick(bot: Bot, svc: Services, now: Optional[datetime] = None) -> None:
    for r, winner, total in await svc.shop.draw_due(now):
        if winner is None:
            text = f"🎟 Розыгрыш «{esc(r['prize'])}» закончился: билетов не купили, победителя нет."
        else:
            async with svc.team.pool.acquire() as db:
                u = await db.fetchrow("SELECT username, full_name FROM users WHERE telegram_id = $1", winner)
            name = f"@{u['username']}" if u and u["username"] else esc((u and u["full_name"]) or f"id{winner}")
            text = f"🎉 Розыгрыш «{esc(r['prize'])}»: победил {name}! Всего билетов: {total}."
            for chat, msg in ((winner, f"🎉 Вы выиграли «{esc(r['prize'])}»! Админ свяжется с вами."),
                              (svc.cfg.admin_id, f"🎟 Розыгрыш #{r['id']} «{esc(r['prize'])}»: победитель {name} "
                                                 f"(id {winner}). Выдайте приз.")):
                try:
                    await bot.send_message(chat, msg)
                except TelegramAPIError:
                    pass
        try:
            await bot.send_message(svc.cfg.chat_id, text)
        except TelegramAPIError as e:
            log.warning("raffle: cannot announce result %s: %s", r["id"], e)
