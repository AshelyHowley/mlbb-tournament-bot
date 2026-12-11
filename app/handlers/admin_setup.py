"""Админ-панель → «🔐 Регистрация»: экран регистрации, ручное открытие/закрытие, автоматика и
пошаговая анкета турнира (название → открытие → старт → тип боёв → формат → лимит → награды →
задания → баны → превью → сохранить)."""
from __future__ import annotations

import logging
from dataclasses import replace

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton as B, Message

from app.bot.context import Services
from app.handlers.common import IsStaff, show
from app.keyboards import admin as akb
from app.services.errors import ServiceError
from app.services.tournament import NAME_MAX_LEN, clean_name
from app.services.tournament_setup import (
    BATTLE_TYPES, FIELD_TITLES, FORMATS, LIMIT_MAX, LIMIT_MIN, RULES_MAX_LEN, TEXT_MAX_LEN, Setup, check_order, clean_text, fmt_local, from_db,
    parse_limit, parse_local, summary, to_db, utcnow, with_start,
)
from app.utils.text import esc

log = logging.getLogger(__name__)
router = Router(name="admin_setup")
router.message.filter(IsStaff())
router.callback_query.filter(IsStaff())


class SetupForm(StatesGroup):
    name = State()
    reg_open_at = State()
    starts_at = State()
    reg_close_at = State()
    battle_type = State()
    format = State()
    team_limit = State()
    rewards = State()
    tasks = State()
    hero_bans = State()
    rules = State()
    preview = State()


WIZARD = ("name", "reg_open_at", "starts_at", "battle_type", "format", "team_limit", "rewards", "tasks", "hero_bans",
          "rules")
OPTIONAL = ("rewards", "tasks", "hero_bans", "rules")
TEXT_PROMPTS = {
    "rewards": ("🏆 <b>Награды</b>", "Главный приз и дополнительные награды, например: <code>6000р + 500 алмазов MVP</code>."),
    "tasks": ("🎯 <b>Задания</b>", "Челленджи и ачивки турнира, например: <code>первая кровь до 2-й минуты</code>."),
    "hero_bans": ("🚫 <b>Баны героев</b>", "Герои, запрещённые на турнире, через запятую. Например, запрет повторять героя в серии."),
    "rules": ("📜 <b>Правила турнира</b>", "Общие правила: лобби, драфт, опоздания, поведение. Игроки увидят их в меню и перед каждым матчем."),
}


def _tz_label(tz: str) -> str:
    return "по Москве" if tz == "Europe/Moscow" else f"по времени {tz}"


# ------------------------------------------------------------------ registration screen
async def reg_screen(target, svc: Services, prefix: str = "") -> None:
    open_ = await svc.reg.is_open()
    s = await svc.setup.get()
    lines = [f"{prefix}🔐 <b>Регистрация</b>", f"Сейчас: {'🔓 открыта' if open_ else '🔒 закрыта'}"]
    if s.complete:
        lines.append(f"🤖 Автоматика: {'включена' if s.auto_mode else 'выключена (только вручную)'}")
        lines += ["", summary(s, svc.cfg.timezone, await svc.setup.team_count())]
    else:
        if s.name:
            lines.append(f"🏆 Турнир: <b>{esc(s.name)}</b>")
        lines += ["", "📝 Анкета турнира не заполнена: бот не откроет и не закроет регистрацию сам."]
    await show(target, "\n".join(lines), akb.registration(open_, s.complete, s.auto_mode))


@router.callback_query(F.data == "adm:reg")
async def reg_status(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    await cb.answer()
    await state.clear()
    await reg_screen(cb, svc)


@router.callback_query(F.data.in_({"adm:reg:set:0", "adm:reg:set:1"}))
async def reg_set(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    await cb.answer()
    value = cb.data.endswith(":1")
    if value and not (await svc.setup.get()).complete:
        # без анкеты регистрацию не открываем: сначала анкета, после сохранения - открытие
        await _start_wizard(cb, state, svc, open_after=True)
        return
    await svc.setup.manual_set_open(value)  # explicit value -> idempotent on double click
    log.info("registration manually %s by %s", "opened" if value else "closed", cb.from_user.id)
    await reg_screen(cb, svc)


@router.callback_query(F.data.in_({"ts:auto:0", "ts:auto:1"}))
async def auto_toggle(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    await cb.answer()
    await state.clear()
    await svc.setup.set_auto(cb.data.endswith(":1"))
    await reg_screen(cb, svc)


# ------------------------------------------------------------------ questionnaire
async def _start_wizard(cb: CallbackQuery, state: FSMContext, svc: Services, open_after: bool = False) -> None:
    s = await svc.setup.get()
    await state.clear()
    await state.update_data(**s.to_state(), edit=s.complete, open_after=open_after)
    if s.complete:
        await _preview(cb, state, svc)
    else:
        await _ask(cb, state, svc, "name", note="Перед открытием регистрации заполните анкету турнира.\n\n" if open_after else "")


@router.callback_query(F.data.in_({"ts:start", "adm:tname"}))
async def setup_start(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    await cb.answer()
    await _start_wizard(cb, state, svc)


def _current_label(field: str, data: dict, tz: str) -> str | None:
    v = data.get(field)
    if v in (None, ""):
        return None
    if field in ("reg_open_at", "starts_at", "reg_close_at"):
        return fmt_local(v, tz)
    if field == "battle_type":
        return BATTLE_TYPES.get(v, v)
    if field == "format":
        return "стандарт"
    return str(v)


async def _ask(target, state: FSMContext, svc: Services, field: str, note: str = "", error: str = "") -> None:
    data = await state.get_data()
    edit = bool(data.get("edit"))
    tz = svc.cfg.timezone
    await state.set_state(getattr(SetupForm, field))
    current = _current_label(field, data, tz)
    keep = current if (current and not edit) else None
    extra: list[list[B]] = []
    head = f"{error}\n\n" if error else ""
    head += note
    if field == "name":
        text = f"✏️ <b>Название турнира</b>\n\nОтправьте название одним сообщением (до {NAME_MAX_LEN} символов)."
    elif field == "reg_open_at":
        text = (f"📋 <b>Открытие регистрации</b>\n\nКогда открыть регистрацию? Дата и время {_tz_label(tz)}, "
                "например <code>20.12 18:00</code>.")
        extra.append([B(text="⚡ Открыть сразу после сохранения", callback_data="ts:now")])
    elif field == "starts_at":
        text = (f"🚀 <b>Старт турнира</b>\n\nДата и время {_tz_label(tz)}, например <code>23.12 12:00</code>.\n"
                "Регистрация закроется автоматически за 24 часа до старта.")
    elif field == "reg_close_at":
        text = (f"🔒 <b>Закрытие регистрации</b>\n\nДата и время {_tz_label(tz)}. Не раньше открытия и не позже "
                "старта турнира.")
    elif field == "battle_type":
        text = "🦿 <b>Тип боёв</b>"
        extra += [[B(text=t, callback_data=f"ts:bt:{code}") for code, t in BATTLE_TYPES.items()]]
    elif field == "format":
        text = "🎮 <b>Формат турнира</b>\n\n" + "\n".join(f"• {esc(t)}" for t in FORMATS.values())
        extra.append([B(text="✅ Стандарт", callback_data="ts:fmt:standard")])
    elif field == "team_limit":
        text = f"👥 <b>Лимит команд</b>\n\nВыберите или отправьте число от {LIMIT_MIN} до {LIMIT_MAX}. Соло-игроки без лимита."
        extra.append([B(text=str(n), callback_data=f"ts:lim:{n}") for n in (8, 16, 32)])
    else:
        title, hint = TEXT_PROMPTS[field]
        limit = RULES_MAX_LEN if field == "rules" else TEXT_MAX_LEN
        text = f"{title} (необязательно)\n\n{hint}\nДо {limit} символов."
        extra.append([B(text="🗑 Убрать" if edit else "⏭ Пропустить", callback_data="ts:skip")])
    if current and edit:
        text += f"\n\nСейчас: <b>{esc(current)}</b>"
    await show(target, head + text, akb.setup_step(extra, edit=edit, keep=keep))


async def _preview(target, state: FSMContext, svc: Services, error: str = "") -> None:
    await state.set_state(SetupForm.preview)
    await state.update_data(edit=True)
    s = Setup.from_state(await state.get_data())
    text = (f"{error}\n\n" if error else "") + "📝 <b>Анкета турнира</b>\n\n" + summary(s, svc.cfg.timezone)
    if s.missing:
        text += "\n\n⚠️ Не заполнено: " + ", ".join(FIELD_TITLES[f] for f in s.missing)
    await show(target, text, akb.setup_preview())


async def _next(target, state: FSMContext, svc: Services, field: str, note: str = "") -> None:
    """После ввода поля: в режиме правки - обратно в превью, иначе - следующий шаг анкеты."""
    data = await state.get_data()
    if data.get("edit") or field not in WIZARD or field == WIZARD[-1]:
        await _preview(target, state, svc, note)
        return
    await _ask(target, state, svc, WIZARD[WIZARD.index(field) + 1], note=f"{note}\n\n" if note else "")


async def _set(state: FSMContext, **values) -> None:
    await state.update_data(**values)


def _field_of(raw_state: str | None) -> str | None:
    return raw_state.split(":", 1)[1] if raw_state and raw_state.startswith("SetupForm:") else None


# ---- text input -----------------------------------------------------------------------------------
@router.message(StateFilter(SetupForm.name), F.text)
async def got_name(message: Message, state: FSMContext, svc: Services) -> None:
    try:
        name = clean_name(message.text)
    except ValueError:
        await _ask(message, state, svc, "name", error=f"❌ Название должно быть непустым и не длиннее {NAME_MAX_LEN} символов.")
        return
    await _set(state, name=name)
    await _next(message, state, svc, "name")


def _parse_time(text: str, svc: Services) -> tuple[str | None, str]:
    try:
        return to_db(parse_local(text, svc.cfg.timezone)), ""
    except ValueError:
        return None, "❌ Не понял дату. Формат: <code>ДД.ММ ЧЧ:ММ</code>, например <code>20.12 18:00</code>."


@router.message(StateFilter(SetupForm.reg_open_at), F.text)
async def got_open(message: Message, state: FSMContext, svc: Services) -> None:
    value, err = _parse_time(message.text, svc)
    if value and from_db(value) < utcnow():
        value, err = None, "❌ Это время уже прошло. Чтобы открыть регистрацию сразу, нажмите «⚡ Открыть сразу»."
    if value:
        err = _order_error(replace(Setup.from_state(await state.get_data()), reg_open_at=value))
    if err:
        await _ask(message, state, svc, "reg_open_at", error=err)
        return
    await _set(state, reg_open_at=value)
    await _next(message, state, svc, "reg_open_at")


def _order_error(s: Setup) -> str:
    try:
        check_order(s)
    except ServiceError as e:
        return e.user_message
    return ""


@router.message(StateFilter(SetupForm.starts_at), F.text)
async def got_start(message: Message, state: FSMContext, svc: Services) -> None:
    value, err = _parse_time(message.text, svc)
    if value and from_db(value) <= utcnow():
        value, err = None, "❌ Старт должен быть в будущем."
    if err:
        await _ask(message, state, svc, "starts_at", error=err)
        return
    s = with_start(Setup.from_state(await state.get_data()), value)
    note = ""
    open_at = from_db(s.reg_open_at) or utcnow()
    if from_db(s.reg_close_at) <= open_at:
        if from_db(value) <= open_at:
            await _ask(message, state, svc, "starts_at", error="❌ Старт должен быть позже открытия регистрации.")
            return
        s = replace(s, reg_close_at=value)
        note = ("⚠️ До старта меньше 24 часов после открытия, поэтому регистрация закроется в момент старта. "
                "Время закрытия можно изменить в анкете.")
    await _set(state, starts_at=s.starts_at, reg_close_at=s.reg_close_at)
    await _next(message, state, svc, "starts_at", note)


@router.message(StateFilter(SetupForm.reg_close_at), F.text)
async def got_close(message: Message, state: FSMContext, svc: Services) -> None:
    value, err = _parse_time(message.text, svc)
    if value:
        err = _order_error(replace(Setup.from_state(await state.get_data()), reg_close_at=value))
    if err:
        await _ask(message, state, svc, "reg_close_at", error=err)
        return
    await _set(state, reg_close_at=value)
    await _preview(message, state, svc)


@router.message(StateFilter(SetupForm.team_limit), F.text)
async def got_limit(message: Message, state: FSMContext, svc: Services) -> None:
    try:
        limit = parse_limit(message.text)
    except ValueError:
        await _ask(message, state, svc, "team_limit", error=f"❌ Нужно число от {LIMIT_MIN} до {LIMIT_MAX}.")
        return
    await _set(state, team_limit=limit)
    await _next(message, state, svc, "team_limit")


@router.message(StateFilter(SetupForm.rewards, SetupForm.tasks, SetupForm.hero_bans, SetupForm.rules), F.text)
async def got_text(message: Message, state: FSMContext, svc: Services) -> None:
    field = _field_of(await state.get_state())
    try:
        limit = RULES_MAX_LEN if field == "rules" else TEXT_MAX_LEN
        value = clean_text(message.text, limit)
    except ValueError:
        await _ask(message, state, svc, field, error=f"❌ Слишком длинно: до {limit} символов.")
        return
    await _set(state, **{field: value})
    await _next(message, state, svc, field)


@router.message(StateFilter(SetupForm))
async def got_wrong(message: Message, state: FSMContext, svc: Services) -> None:
    field = _field_of(await state.get_state())
    if field == "preview" or field is None:
        await _preview(message, state, svc, "ℹ️ Выберите поле кнопкой или нажмите «✅ Сохранить».")
        return
    await _ask(message, state, svc, field, error="❌ Отправьте ответ текстом или выберите кнопку.")


# ---- buttons --------------------------------------------------------------------------------------
@router.callback_query(StateFilter(SetupForm.reg_open_at), F.data == "ts:now")
async def open_now(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    await cb.answer()
    now = to_db(utcnow())
    err = _order_error(replace(Setup.from_state(await state.get_data()), reg_open_at=now))
    if err:
        await _ask(cb, state, svc, "reg_open_at", error=err)
        return
    await _set(state, reg_open_at=now)
    await _next(cb, state, svc, "reg_open_at")


@router.callback_query(StateFilter(SetupForm.battle_type), F.data.regexp(r"^ts:bt:[a-z0-9]{1,8}$"))
async def pick_battle(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    await cb.answer()
    code = cb.data.split(":")[2]
    if code not in BATTLE_TYPES:
        await _ask(cb, state, svc, "battle_type")
        return
    await _set(state, battle_type=code)
    await _next(cb, state, svc, "battle_type")


@router.callback_query(StateFilter(SetupForm.format), F.data.regexp(r"^ts:fmt:[a-z]{1,16}$"))
async def pick_format(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    await cb.answer()
    code = cb.data.split(":")[2]
    if code not in FORMATS:
        await _ask(cb, state, svc, "format")
        return
    await _set(state, format=code)
    await _next(cb, state, svc, "format")


@router.callback_query(StateFilter(SetupForm.team_limit), F.data.regexp(r"^ts:lim:\d{1,3}$"))
async def pick_limit(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    await cb.answer()
    try:
        limit = parse_limit(cb.data.split(":")[2])
    except ValueError:
        await _ask(cb, state, svc, "team_limit")
        return
    await _set(state, team_limit=limit)
    await _next(cb, state, svc, "team_limit")


@router.callback_query(StateFilter(SetupForm.rewards, SetupForm.tasks, SetupForm.hero_bans, SetupForm.rules), F.data == "ts:skip")
async def skip_text(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    await cb.answer()
    field = _field_of(await state.get_state())
    await _set(state, **{field: None})
    await _next(cb, state, svc, field)


@router.callback_query(StateFilter(SetupForm), F.data == "ts:keep")
async def keep_value(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    await cb.answer()
    field = _field_of(await state.get_state())
    if field is None or field == "preview" or (await state.get_data()).get(field) in (None, ""):
        await _preview(cb, state, svc)
        return
    await _next(cb, state, svc, field)


@router.callback_query(StateFilter(SetupForm), F.data == "ts:pv")
async def back_to_preview(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    await cb.answer()
    await _preview(cb, state, svc)


@router.callback_query(StateFilter(SetupForm), F.data.regexp(r"^ts:e:[a-z_]{1,16}$"))
async def edit_field(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    await cb.answer()
    field = cb.data.split(":")[2]
    if field not in Setup.FIELDS:
        await _preview(cb, state, svc)
        return
    await state.update_data(edit=True)
    await _ask(cb, state, svc, field)


@router.callback_query(StateFilter(SetupForm), F.data == "ts:save")
async def save(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    await cb.answer()
    data = await state.get_data()
    try:
        await svc.setup.save(Setup.from_state(data))
    except ServiceError as e:
        await _preview(cb, state, svc, e.user_message)
        return
    except ValueError:
        await _preview(cb, state, svc, "❌ Проверьте название турнира.")
        return
    await state.clear()
    log.info("tournament setup saved by %s", cb.from_user.id)
    if data.get("open_after"):
        await svc.setup.manual_set_open(True)
        await reg_screen(cb, svc, "✅ Анкета сохранена, регистрация открыта.\n\n")
        return
    action = await svc.setup.tick()  # время открытия уже наступило - открываем сразу
    note = ", регистрация открыта" if action == "opened" else (", регистрация закрыта" if action == "closed" else "")
    await reg_screen(cb, svc, f"✅ Анкета сохранена{note}.\n\n")


@router.callback_query(StateFilter(SetupForm), F.data == "ts:cancel")
async def cancel(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    await cb.answer()
    await state.clear()
    await reg_screen(cb, svc, "✖️ Изменения анкеты не сохранены.\n\n")


@router.callback_query(F.data.startswith("ts:"))
async def stale(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    await cb.answer("Действие устарело, начните заново.", show_alert=True)
