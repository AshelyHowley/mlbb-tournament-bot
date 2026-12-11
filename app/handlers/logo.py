"""«Моя команда» → «🖼 Логотип»: капитан загружает или удаляет логотип команды (необязательно)."""
from __future__ import annotations

import logging
from io import BytesIO

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardButton as B, Message

from app.bot.context import Services
from app.handlers.common import show
from app.keyboards.common import kb
from app.services.errors import ServiceError
from app.services.logos import normalize
from app.utils.text import esc

log = logging.getLogger(__name__)
router = Router(name="logo")


class LogoUpload(StatesGroup):
    waiting = State()


def _menu(has_logo: bool):
    rows = [[B(text="📤 Загрузить логотип" if not has_logo else "📤 Заменить логотип", callback_data="tl:up")]]
    if has_logo:
        rows.append([B(text="🗑 Удалить логотип", callback_data="tl:del")])
    rows.append([B(text="◀️ Моя команда", callback_data="team")])
    return kb(rows)


async def _team_or_deny(cb_or_msg, svc: Services):
    team = await svc.logos.team_of_captain(cb_or_msg.from_user.id)
    if team is None:
        text = "ℹ️ Логотип может загрузить только капитан команды."
        if isinstance(cb_or_msg, CallbackQuery):
            await cb_or_msg.answer(text, show_alert=True)
        else:
            await cb_or_msg.answer(text)
    return team


@router.callback_query(F.data == "tl:menu")
async def logo_menu(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    team = await _team_or_deny(cb, svc)
    if team is None:
        return
    await cb.answer()
    await state.clear()
    if team["logo"]:
        await cb.bot.send_photo(cb.from_user.id, BufferedInputFile(bytes(team["logo"]), "logo.png"),
                                caption=f"🖼 Логотип «{esc(team['name'])}»")
    await show(cb, "🖼 <b>Логотип команды</b> (необязательно)\n\nОн появится в турнирной сетке и на карточках.",
               _menu(bool(team["logo"])))


@router.callback_query(F.data == "tl:up")
async def logo_up(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    if await _team_or_deny(cb, svc) is None:
        return
    await cb.answer()
    await state.set_state(LogoUpload.waiting)
    await show(cb, "📤 Пришлите картинку логотипа (как фото или файлом). Бот обрежет её до квадрата.",
               kb([[B(text="✖️ Отмена", callback_data="tl:menu")]]))


@router.callback_query(F.data == "tl:del")
async def logo_del(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    team = await _team_or_deny(cb, svc)
    if team is None:
        return
    await cb.answer("Логотип удалён")
    await svc.logos.set(team["id"], None)
    await show(cb, "🗑 Логотип удалён.", _menu(False))


@router.message(LogoUpload.waiting, F.photo | F.document)
async def logo_got(message: Message, state: FSMContext, svc: Services) -> None:
    team = await _team_or_deny(message, svc)
    await state.clear()
    if team is None:
        return
    file_id = message.photo[-1].file_id if message.photo else message.document.file_id
    buf = BytesIO()
    try:
        await message.bot.download(file_id, destination=buf)
        png = normalize(buf.getvalue())
    except ServiceError as e:
        await message.answer(e.user_message, reply_markup=_menu(bool(team["logo"])))
        return
    except Exception:
        log.exception("logo download failed")
        await message.answer("❌ Не удалось скачать картинку, попробуйте ещё раз.", reply_markup=_menu(bool(team["logo"])))
        return
    await svc.logos.set(team["id"], png)
    log.info("logo set for team %s by %s", team["id"], message.from_user.id)
    await message.answer_photo(BufferedInputFile(png, "logo.png"),
                               caption=f"✅ Логотип «{esc(team['name'])}» сохранён. Он появится в сетке.",
                               reply_markup=_menu(True))


@router.message(LogoUpload.waiting)
async def logo_wrong(message: Message) -> None:
    await message.answer("Пришлите картинку логотипа.", reply_markup=kb([[B(text="✖️ Отмена", callback_data="tl:menu")]]))
