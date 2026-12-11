from __future__ import annotations

import logging
from typing import Optional, Union

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message, TelegramObject

from app.bot.context import Services
from app.keyboards.common import main_menu, need_username
from app.services.registration import MyRegistration, TgUser
from app.services.team import MAX_TEAM_SIZE, TeamView
from app.utils.text import esc, person

log = logging.getLogger(__name__)


class IsAdmin(BaseFilter):
    """Server-side check for the MAIN ADMIN only (ADMIN_TELEGRAM_ID). Used for the handful of actions
    a deputy may never perform: appointing/removing deputies. Nothing in callback_data grants access."""

    async def __call__(self, event: TelegramObject, svc: Services) -> bool:
        user = getattr(event, "from_user", None)
        return user is not None and svc.cfg.is_bot_admin(user.id)


class IsStaff(BaseFilter):
    """Server-side check for MAIN ADMIN or an active DEPUTY - the broad "run the tournament" role.
    A removed deputy fails this on their very next request (re-checked from PostgreSQL every time)."""

    async def __call__(self, event: TelegramObject, svc: Services) -> bool:
        user = getattr(event, "from_user", None)
        return user is not None and await svc.roles.is_staff(user.id)


def tg_user(event: Union[Message, CallbackQuery]) -> TgUser:
    u = event.from_user
    return TgUser(id=u.id, username=u.username, full_name=u.full_name or "")


USERNAME_REQUIRED = (
    "⚠️ <b>Нужен username в Telegram</b>\n\n"
    "Для регистрации на турнир у вашего аккаунта должен быть username (@имя) — "
    "по нему с вами свяжутся организаторы и соперники.\n\n"
    "Как создать: Telegram → Настройки → Имя пользователя. "
    "Задайте его и нажмите «Проверить», чтобы продолжить регистрацию."
)


async def require_username(cb: CallbackQuery, retry_cb: str, cancel_cb: str = "menu") -> bool:
    """True when the user has a Telegram @username; otherwise asks them to create one and returns False.
    Telegram sends the current username with every update, so the retry button sees a fresh value."""
    if (cb.from_user.username or "").strip():
        return True
    await show(cb, USERNAME_REQUIRED, need_username(retry_cb, cancel_cb))
    return False


_last_bot_msg: dict[int, int] = {}

async def show(event: Union[Message, CallbackQuery], text: str, markup: Optional[InlineKeyboardMarkup] = None) -> None:
    """Edit or send message, delete previous to keep chat clean."""
    if isinstance(event, CallbackQuery):
        msg = event.message
        chat_id = event.from_user.id
        if isinstance(msg, Message):
            try:
                await msg.edit_text(text, reply_markup=markup)
                return
            except TelegramBadRequest as e:
                if "message is not modified" in str(e):
                    return
            except TelegramAPIError:
                pass
        # Delete previous
        prev = _last_bot_msg.get(chat_id)
        if prev:
            try:
                await event.bot.delete_message(chat_id, prev)
            except Exception:
                pass
        sent = await event.bot.send_message(chat_id, text, reply_markup=markup)
        _last_bot_msg[chat_id] = sent.message_id
    else:
        chat_id = event.chat.id
        prev = _last_bot_msg.get(chat_id)
        if prev:
            try:
                await event.bot.delete_message(chat_id, prev)
            except Exception:
                pass
        sent = await event.answer(text, reply_markup=markup)
        _last_bot_msg[chat_id] = sent.message_id


async def banner_id(svc) -> Optional[str]:
    async with svc.team.pool.acquire() as conn:
        return await conn.fetchval("SELECT value FROM settings WHERE key = 'banner'") or None


async def show_menu(event: Union[Message, CallbackQuery], svc, user_id: int, prefix: str = "") -> None:
    """Главное меню; если админ загрузил баннер - картинкой с подписью (длинный текст - отдельным сообщением)."""
    text, markup = await menu_view(svc, user_id)
    text = prefix + text
    banner = await banner_id(svc)
    if not banner:
        if isinstance(event, CallbackQuery):
            await show(event, text, markup)
        else:
            await event.answer(text, reply_markup=markup)
        return
    bot = event.bot
    chat_id = event.from_user.id if isinstance(event, CallbackQuery) else event.chat.id
    old = [event.message.message_id] if isinstance(event, CallbackQuery) and event.message else []
    old += [_last_bot_msg[chat_id]] if chat_id in _last_bot_msg else []
    for mid in dict.fromkeys(old):
        try:
            await bot.delete_message(chat_id, mid)
        except Exception:
            pass
    try:
        if len(text) <= 1024:
            sent = await bot.send_photo(chat_id, banner, caption=text, reply_markup=markup)
        else:
            await bot.send_photo(chat_id, banner)
            sent = await bot.send_message(chat_id, text, reply_markup=markup)
    except TelegramAPIError:  # баннер удалён из Telegram или недоступен - меню без картинки
        sent = await bot.send_message(chat_id, text, reply_markup=markup)
    _last_bot_msg[chat_id] = sent.message_id


def format_solo(reg: MyRegistration, user_id: int) -> str:
    stars = getattr(reg, "stars", 0) or 0
    stars_line = f"\n⭐ Звёзды: <b>{stars}</b>" if stars else ""
    return (
        "👤 <b>Ваша регистрация: соло</b>\n\n"
        f"Telegram: {person(reg.full_name, reg.username, user_id)}\nРоль: <b>{esc(reg.role)}</b>{stars_line}\nСтатус: ✅ Зарегистрирован"
    )


_ROLE_LINE = {"captain": "👑 Ваша роль: Капитан", "member": "🎮 Ваша роль: Участник", "registrar": "📝 Ваша роль: Регистратор"}


def format_team(view: TeamView, viewer_id: Optional[int] = None, *, title: Optional[str] = None) -> str:
    """Team card as seen by `viewer_id` (captain / member / registrar)."""
    role = view.role_of(viewer_id) if viewer_id is not None else None
    cap = view.captain
    lines = [title or "👥 <b>Моя команда</b>", "", f"🏆 Команда: <b>{esc(view.name)}</b>"]
    if role:
        lines.append(_ROLE_LINE[role])
    if role != "captain":
        lines.append(f"👑 Капитан: {cap.display if cap else 'ожидается'}")
    if role == "registrar":
        pos = view.creator_position or "Регистратор"
        lines.append(f"📝 Вы: {pos} (не входите в игровой состав)")
    lines.append(f"👥 Состав: {view.size}/{MAX_TEAM_SIZE}")
    if view.creator_position and role != "registrar":
        lines.append(f"📝 Регистратор: {view.registrar_display} ({view.creator_position})")
    if getattr(view, "total_rank", 0):
        lines.append(f"⭐ Суммарный ранг: <b>{view.total_rank}</b>")
    if view.members:
        lines.append("")
        lines += [f"{i}. {'👑 ' if m.is_captain else ''}{m.display}" for i, m in enumerate(view.members, 1)]
    if view.captain_pending:
        lines.append("\n⏳ Капитан не назначен. Набор игроков откроется после назначения капитана.")
    elif view.free:
        lines.append(f"\nСвободных мест: {view.free}")
    return "\n".join(lines)

async def tournament_block(svc: Services) -> str:
    """Название, тип боёв, даты, места и награды из анкеты - для главного меню."""
    from app.services.tournament_setup import BATTLE_TYPES, fmt_local
    s = await svc.setup.get()
    if not s.name:
        return ""
    tz = svc.cfg.timezone
    head = f"🌎 «{esc(s.name)}»"
    if s.battle_type in BATTLE_TYPES:
        head += f" · {BATTLE_TYPES[s.battle_type]}"
    lines = [head]
    if s.complete:
        lines.append(f"📋 Регистрация: {fmt_local(s.reg_open_at, tz)} – {fmt_local(s.reg_close_at, tz)}")
        lines.append(f"🚀 Старт: {fmt_local(s.starts_at, tz)}")
        lines += await svc.countdown.progress_lines()
    if s.rewards:
        lines.append(f"🏆 Награды: {esc(s.rewards)}")
    return "\n".join(lines) + "\n\n"


async def menu_view(svc: Services, user_id: int):
    reg = await svc.reg.my_registration(user_id)
    text = "🎮 <b>Турнир Mobile Legends</b>\n\n" + await tournament_block(svc)
    if reg is None:
        text += "Вы пока не зарегистрированы. Нажмите «Регистрация»."
        if not await svc.reg.is_open():
            text += "\n🔒 Регистрация сейчас закрыта."
    else:
        text += "✅ Вы зарегистрированы."
        mine = await svc.countdown.my_match(user_id)
        if mine:
            text += "\n" + mine
    markup = main_menu(svc.cfg, reg, await svc.roles.is_staff(user_id))
    s = await svc.setup.get()
    if s.rules or s.hero_bans:
        from aiogram.types import InlineKeyboardButton
        markup.inline_keyboard.insert(len(markup.inline_keyboard) - 1 if markup.inline_keyboard else 0,
                                      [InlineKeyboardButton(text="📜 Правила турнира", callback_data="rules:show")])
    if reg is not None and reg.kind == "captain":
        from aiogram.types import InlineKeyboardButton
        markup.inline_keyboard.insert(len(markup.inline_keyboard) - 1,
                                      [InlineKeyboardButton(text="🆘 Чат поддержки капитанов", url=await svc.support.link())])
    if await svc.roles.is_streamer(user_id):
        from aiogram.types import InlineKeyboardButton
        markup.inline_keyboard.insert(0, [InlineKeyboardButton(text="🎥 Стрим", callback_data="st:menu")])
    if reg is not None and await svc.results.pending_for(user_id):  # капитан с незавершённым матчем
        from aiogram.types import InlineKeyboardButton
        markup.inline_keyboard.insert(0, [InlineKeyboardButton(text="🎮 Мой матч", callback_data="mm:show")])
    return text, markup
