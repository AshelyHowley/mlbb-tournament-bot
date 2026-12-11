"""Админка → «🎨 Баннер»: картинка над главным меню (в /start и в «Главное меню»)."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton as B, Message

from app.bot.context import Services
from app.handlers.common import IsStaff, banner_id, show
from app.keyboards.common import kb

router = Router(name="banner")
router.callback_query.filter(IsStaff())


class BannerUpload(StatesGroup):
    photo = State()


async def _set(svc: Services, value) -> None:
    async with svc.team.pool.acquire() as db:
        if value is None:
            await db.execute("DELETE FROM settings WHERE key = 'banner'")
        else:
            await db.execute("INSERT INTO settings (key, value) VALUES ('banner', $1) "
                             "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value", value)


@router.callback_query(F.data.in_({"bn:menu", "bn:del"}))
async def banner_menu(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    await cb.answer()
    await state.clear()
    if cb.data == "bn:del":
        await _set(svc, None)
    current = await banner_id(svc)
    if current:
        await cb.bot.send_photo(cb.from_user.id, current, caption="Текущий баннер")
    rows = [[B(text="📤 Загрузить баннер", callback_data="bn:up")]]
    if current:
        rows.append([B(text="🗑 Убрать баннер", callback_data="bn:del")])
    rows.append([B(text="◀️ Админ-панель", callback_data="adm")])
    await show(cb, "🎨 <b>Баннер</b>\nКартинка над главным меню: показывается в /start и по кнопке «🏠 Главное меню». "
                   "Лучше горизонтальная, примерно 1280×640.\n\n" + ("Баннер загружен." if current else "Баннера нет."),
               kb(rows))


@router.callback_query(F.data == "bn:up")
async def banner_up(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    await state.set_state(BannerUpload.photo)
    await show(cb, "📤 Пришлите картинку баннера (как фото).", kb([[B(text="❌ Отмена", callback_data="bn:menu")]]))


@router.message(StateFilter(BannerUpload.photo), F.photo)
async def banner_photo(message: Message, state: FSMContext, svc: Services) -> None:
    if not await svc.roles.is_staff(message.from_user.id):
        return
    await _set(svc, message.photo[-1].file_id)
    await state.clear()
    await message.answer("✅ Баннер сохранён. Проверьте: /start", reply_markup=kb([[B(text="◀️ Баннер", callback_data="bn:menu")]]))
