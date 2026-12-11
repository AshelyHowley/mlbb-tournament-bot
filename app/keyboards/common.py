from __future__ import annotations

from typing import Optional, Sequence

from aiogram.types import InlineKeyboardButton as B
from aiogram.types import InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup

from app.config import Config
from app.services.registration import ROLES, MyRegistration


def kb(rows: Sequence[Sequence[B]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[list(r) for r in rows])


def main_menu(cfg: Config, reg: Optional[MyRegistration], is_admin: bool) -> InlineKeyboardMarkup:
    rows = []
    if reg is None or not reg.plays:  # a registrar-only user does not play yet and may still register / join
        rows.append([B(text="🏆 Регистрация", callback_data="reg:start")])
    if reg is not None:
        rows.append([B(text="👤 Моя регистрация", callback_data="me")])
        if reg.has_team:
            rows.append([B(text="👥 Моя команда", callback_data="team")])
    rows.append([B(text="🏆 Турнирная сетка", callback_data="bracket"), B(text="📊 Мой профиль", callback_data="prof")])
    rows.append([B(text="🏆 Рейтинг сезона", callback_data="season"), B(text="⭐ Отзывы", callback_data="reviews")])
    rows.append([B(text="🏅 Зал славы", callback_data="hof"), B(text="💰 Монеты и прогнозы", callback_data="coins")])
    rows.append([B(text="📢 Канал", url=cfg.channel_url), B(text="💬 Чат", url=cfg.chat_url)])
    if is_admin:
        rows.append([B(text="🛠 Админ-панель", callback_data="adm")])
    return kb(rows)

# ---- кнопочное меню внизу экрана (вместо обычной клавиатуры) ----
BTN_MENU = "🏠 Главное меню"
BTN_BRACKET = "🏆 Турнирная сетка"
BTN_ME = "👤 Моя регистрация"
BTN_HOF = "🏅 Зал славы"
BTN_ADMIN = "🛠 Админ-панель"
REPLY_BUTTONS = frozenset({BTN_MENU, BTN_BRACKET, BTN_ME, BTN_HOF, BTN_ADMIN})


def reply_menu(is_staff: bool) -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text=BTN_MENU), KeyboardButton(text=BTN_BRACKET)],
        [KeyboardButton(text=BTN_ME), KeyboardButton(text=BTN_HOF)],
    ]
    if is_staff:
        rows.append([KeyboardButton(text=BTN_ADMIN)])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True, is_persistent=True,
                               input_field_placeholder="Выберите пункт меню")


def back_to_menu() -> InlineKeyboardMarkup:
    return kb([[B(text="◀️ В меню", callback_data="menu")]])


def reg_type() -> InlineKeyboardMarkup:
    return kb([
        [B(text="👥 Зарегистрировать команду", callback_data="reg:team")],
        [B(text="👤 Соло-регистрация", callback_data="reg:solo")],
        [B(text="◀️ В меню", callback_data="menu")],
    ])


def nav(back: bool = True) -> InlineKeyboardMarkup:
    row = []
    if back:
        row.append(B(text="◀️ Назад", callback_data="reg:back"))
    row.append(B(text="❌ Отмена", callback_data="reg:cancel"))
    return kb([row])


def team_role() -> InlineKeyboardMarkup:
    return kb([
        [B(text="👑 Я капитан", callback_data="reg:trole:captain")],
        [B(text="🎮 Я участник, капитан другой", callback_data="reg:trole:member")],
        [B(text="📝 Я только регистрирую команду", callback_data="reg:trole:registrar")],
        [B(text="❌ Отмена", callback_data="reg:cancel")],
    ])


def confirm_reg(edit: bool = False) -> InlineKeyboardMarkup:
    rows = [[B(text="✅ Подтвердить", callback_data="reg:confirm")]]
    if edit:  # solo: data pre-filled from the player archive, only roles / stars can be corrected
        rows.append([B(text="✏️ Изменить роли", callback_data="reg:edit:roles"),
                     B(text="⭐ Изменить звёзды", callback_data="reg:edit:stars")])
    rows.append([B(text="◀️ Назад", callback_data="reg:back"), B(text="❌ Отмена", callback_data="reg:cancel")])
    return kb(rows)


def keep_value(label: str, callback_data: str, back: bool = True, cancel_cb: str = "reg:cancel") -> InlineKeyboardMarkup:
    """A text-input prompt with a one-tap button to reuse the value saved in the player archive."""
    row = []
    if back:
        row.append(B(text="◀️ Назад", callback_data="reg:back"))
    row.append(B(text="❌ Отмена", callback_data=cancel_cb))
    return kb([[B(text=label, callback_data=callback_data)], row])


def roles() -> InlineKeyboardMarkup:
    rows = [[B(text=r, callback_data=f"reg:role:{r}") for r in ROLES[:3]], [B(text=r, callback_data=f"reg:role:{r}") for r in ROLES[3:]]]
    rows.append([B(text="❌ Отмена", callback_data="reg:cancel")])
    return kb(rows)


def subscribe(cfg: Config, retry_cb: str = "sub:check", cancel_cb: str = "reg:cancel") -> InlineKeyboardMarkup:
    return kb([
        [B(text="📢 Подписаться на канал", url=cfg.channel_url)],
        [B(text="💬 Вступить в чат", url=cfg.chat_url)],
        [B(text="🔄 Проверить подписку", callback_data=retry_cb)],
        [B(text="❌ Отмена", callback_data=cancel_cb)],
    ])


def subscribe_links(cfg: Config) -> InlineKeyboardMarkup:
    return kb([
        [B(text="📢 Подписаться на канал", url=cfg.channel_url)],
        [B(text="💬 Вступить в чат", url=cfg.chat_url)],
    ])


def need_username(retry_cb: str, cancel_cb: str = "menu") -> InlineKeyboardMarkup:
    return kb([
        [B(text="🔄 Я создал username — проверить", callback_data=retry_cb)],
        [B(text="❌ Отмена", callback_data=cancel_cb)],
    ])


def my_reg_menu(can_unregister: bool = False, solo: bool = False) -> InlineKeyboardMarkup:
    rows = []
    if solo:
        rows.append([B(text="🔎 Искать команду", callback_data="fa:menu")])
    if can_unregister:
        rows.append([B(text="❌ Сняться с регистрации", callback_data="me:unregister")])
    rows.append([B(text="◀️ В меню", callback_data="menu")])
    return kb(rows)


def roles_multi(selected: list[str] | None = None) -> InlineKeyboardMarkup:
    selected = selected or []
    rows = []
    for r in ROLES:
        mark = "✅ " if r in selected else ""
        rows.append([B(text=f"{mark}{r}", callback_data=f"reg:role:{r}")])
    rows.append([B(text="🌟 Все роли", callback_data="reg:role:ALL")])
    rows.append([B(text="✅ Готово", callback_data="reg:role:done")])
    rows.append([B(text="◀️ Назад", callback_data="reg:back")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def reviews_menu() -> InlineKeyboardMarkup:
    return kb([
        [B(text="✍️ Написать отзыв", callback_data="reviews:write")],
        [B(text="◀️ В меню", callback_data="menu")],
    ])
