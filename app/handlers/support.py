"""Чат поддержки капитанов: приглашение капитанам, проверка при чек-ине, экран админа."""
from __future__ import annotations

import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton as B, Message

from app.bot.context import Services
from app.handlers.common import IsStaff, show
from app.keyboards.common import kb
from app.utils.text import esc

log = logging.getLogger(__name__)
router = Router(name="support")
router.callback_query.filter(IsStaff())


class SupportLink(StatesGroup):
    link = State()


def join_kb(link: str):
    return kb([[B(text="🆘 Вступить в чат поддержки", url=link)]])


async def support_tick(bot: Bot, svc: Services, now=None) -> None:
    rows = await svc.support.captains_to_invite()
    if not rows:
        return
    link = await svc.support.link()
    for r in rows:
        try:
            await bot.send_message(
                r["captain_id"], f"📌 Вы капитан «{esc(r['name'])}». На время турнира вступите в <b>чат поддержки "
                                 "капитанов</b> — там решаем проблемы во время матчей. Без него подтвердить участие "
                                 "на чек-ине не получится.", reply_markup=join_kb(link))
        except TelegramAPIError:
            pass


async def checkin_gate(cb: CallbackQuery, svc: Services) -> bool:
    """Перед подтверждением чек-ина: капитан должен быть в чате поддержки (если чат привязан)."""
    member = await svc.support.is_member(cb.bot, cb.from_user.id)
    if member is False:
        await cb.answer("Сначала вступите в чат поддержки капитанов — ссылка пришла сообщением ниже.", show_alert=True)
        try:
            await cb.bot.send_message(cb.from_user.id, "🆘 Вступите в чат поддержки и нажмите «Подтвердить» ещё раз.",
                                      reply_markup=join_kb(await svc.support.link()))
        except TelegramAPIError:
            pass
        return False
    return True


async def bind_in_group(message: Message, svc: Services) -> bool:
    """/bind_support в группе от сотрудника - запомнить этот чат как чат поддержки. Вызывается из middleware."""
    if not await svc.roles.is_staff(message.from_user.id):
        return False
    await svc.support.bind(message.chat.id)
    try:
        await message.answer("✅ Этот чат привязан как чат поддержки капитанов. Сделайте бота админом, чтобы он мог "
                             "проверять участников.")
    except TelegramAPIError:
        pass
    return True


@router.callback_query(F.data.in_({"sup:menu", "sup:link"}))
async def support_menu(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    await cb.answer()
    if cb.data == "sup:link":
        await state.set_state(SupportLink.link)
        await show(cb, "Пришлите новую ссылку-приглашение в чат поддержки (https://t.me/...).",
                   kb([[B(text="❌ Отмена", callback_data="sup:menu")]]))
        return
    await state.clear()
    chat = await svc.support.chat_id()
    text = ("🆘 <b>Чат поддержки капитанов</b>\n\n"
            f"Ссылка: {esc(await svc.support.link())}\n"
            + (f"Привязан чат: <code>{chat}</code> — чек-ин требует, чтобы капитан был в чате." if chat else
               "Чат не привязан: бот не может проверять участие. Добавьте бота в чат админом и напишите там /bind_support.")
            + "\n\nКаждый капитан основного состава получает приглашение один раз за турнир. После турнира можно убрать "
              "капитанов прошлого турнира из чата (они смогут вернуться по ссылке).")
    await show(cb, text, kb([[B(text="✏️ Изменить ссылку", callback_data="sup:link")],
                             [B(text="🧹 Убрать капитанов прошлого турнира", callback_data="sup:clean")],
                             [B(text="◀️ Админ-панель", callback_data="adm")]]))


@router.message(StateFilter(SupportLink.link), F.text)
async def support_link(message: Message, state: FSMContext, svc: Services) -> None:
    if not await svc.roles.is_staff(message.from_user.id):
        return
    link = message.text.strip()
    if not link.startswith("https://t.me/"):
        await message.answer("❌ Нужна ссылка вида https://t.me/...")
        return
    await svc.support.set_link(link)
    await state.clear()
    await message.answer("✅ Ссылка сохранена.", reply_markup=kb([[B(text="◀️ Чат поддержки", callback_data="sup:menu")]]))


@router.callback_query(F.data == "sup:clean")
async def support_clean(cb: CallbackQuery, svc: Services) -> None:
    chat = await svc.support.chat_id()
    if chat is None:
        await cb.answer("Сначала привяжите чат: /bind_support в нём.", show_alert=True)
        return
    removed = 0
    for uid in await svc.support.last_captains():
        if await svc.roles.is_staff(uid) or await svc.roles.is_streamer(uid):
            continue
        try:
            await cb.bot.ban_chat_member(chat, uid)
            await cb.bot.unban_chat_member(chat, uid, only_if_banned=True)  # убрать, но оставить возможность вернуться
            removed += 1
        except TelegramAPIError as e:
            log.info("support: cannot remove %s: %s", uid, e)
    await cb.answer(f"Убрано капитанов: {removed}", show_alert=True)
