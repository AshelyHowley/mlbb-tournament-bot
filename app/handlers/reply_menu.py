"""Кнопочное меню внизу экрана. Роутер подключается первым: нажатие кнопки меню прерывает любой
незаконченный диалог (иначе, например, «🏠 Главное меню» сохранилось бы как название турнира)."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from app.bot.context import Services
from app.handlers.common import menu_view
from app.handlers.start import show_bracket, show_hof, show_me
from app.keyboards import common as kbs

router = Router(name="reply_menu")


@router.message(F.text.in_(kbs.REPLY_BUTTONS))
async def reply_button(message: Message, state: FSMContext, svc: Services) -> None:
    await state.clear()
    uid = message.from_user.id
    if message.text == kbs.BTN_ADMIN:
        if await svc.roles.is_staff(uid):
            from app.handlers.admin_panel import _menu
            await _menu(message, svc, state)
            return
        # кнопка осталась у снятого заместителя: обновляем клавиатуру и показываем обычное меню
        await message.answer("Админ-панель вам недоступна.", reply_markup=kbs.reply_menu(False))
    if message.text == kbs.BTN_BRACKET:
        await show_bracket(message, svc)
    elif message.text == kbs.BTN_ME:
        await show_me(message, svc)
    elif message.text == kbs.BTN_HOF:
        await show_hof(message, svc)
    else:
        text, markup = await menu_view(svc, uid)
        await message.answer(text, reply_markup=markup)
