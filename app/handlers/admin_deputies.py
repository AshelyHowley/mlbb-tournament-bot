"""Deputy management. MAIN ADMIN only, end to end - a deputy may never invite/approve/reject/remove
another deputy, escalate their own rights, or change who the main admin is."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from app.handlers import user_pick

from app.bot.context import Services
from app.handlers.common import IsAdmin, show
from app.keyboards import admin as akb
from app.services.errors import ServiceError
from app.utils.text import esc, parse_int, person

router = Router(name="admin_deputies")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

DEPUTY_TITLE = "🛡 <b>Заместители</b>"


@router.callback_query(F.data == "dep:menu")
async def menu(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    pending = await svc.deputies.pending()
    active = await svc.deputies.list_active()
    await show(cb, DEPUTY_TITLE, akb.deputy_menu(len(pending), len(active)))


@router.callback_query(F.data == "dep:list")
async def list_active(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    rows = await svc.deputies.list_active()
    text = DEPUTY_TITLE + f"\n\nАктивных: <b>{len(rows)}/2</b>" + ("" if rows else "\n\nПока никого нет.")
    await show(cb, text, akb.deputy_list(rows))


@router.callback_query(F.data.regexp(r"^dep:card:\d{1,18}$"))
async def card(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    uid = parse_int(cb.data.split(":")[2])
    rows = await svc.deputies.list_active()
    row = next((r for r in rows if r["user_id"] == uid), None)
    if not row:
        await show(cb, "Заместитель не найден (возможно, уже снят).", akb.deputy_list(rows))
        return
    await show(
        cb, f"🛡 <b>Заместитель</b>\n\n{person(row['full_name'], row['username'], row['user_id'])}\n"
        f"Назначен: {row['approved_at'].strftime('%d.%m.%Y %H:%M')}", akb.deputy_card(uid),
    )


@router.callback_query(F.data.regexp(r"^dep:revoke:\d{1,18}$"))
async def revoke(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    uid = parse_int(cb.data.split(":")[2])
    try:
        await svc.deputies.revoke(cb.from_user.id, uid)
    except ServiceError as e:
        await show(cb, e.user_message, akb.deputy_menu(0, 0))
        return
    await show(cb, "✅ Полномочия заместителя сняты.", akb.deputy_menu(0, 0))
    try:
        await cb.bot.send_message(uid, "ℹ️ Главный администратор снял с вас полномочия заместителя турнира.")
    except Exception:
        pass


@router.callback_query(F.data == "dep:invite")
async def invite(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    try:
        token = await svc.deputies.create_invite(cb.from_user.id)
    except ServiceError as e:
        await show(cb, e.user_message, akb.deputy_menu(0, 0))
        return
    me = await cb.bot.me()
    link = f"https://t.me/{me.username}?start=deputy_{token}"
    await show(
        cb,
        f"🛡 <b>Приглашение заместителя</b>\n\nОтправьте эту ссылку будущему заместителю:\n\n<code>{esc(link)}</code>\n\n"
        "После того как он примет приглашение, здесь появится заявка на подтверждение.",
        akb.to_admin(),
    )


@router.callback_query(F.data == "dep:pending")
async def pending(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    rows = await svc.deputies.pending()
    text = DEPUTY_TITLE + "\n\n📋 Заявки на рассмотрении" + ("" if rows else "\n\nПока нет заявок.")
    await show(cb, text, akb.deputy_pending_list(rows))


@router.callback_query(F.data.regexp(r"^dep:review:\d{1,18}$"))
async def review(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    invite_id = parse_int(cb.data.split(":")[2])
    rows = await svc.deputies.pending()
    row = next((r for r in rows if r["id"] == invite_id), None)
    if not row:
        await show(cb, "Заявка не найдена (возможно, уже рассмотрена).", akb.deputy_menu(0, 0))
        return
    await show(
        cb, f"🛡 <b>Новый заместитель</b>\n\n👤 Имя: {person(row['full_name'], row['username'], row['candidate_id'])}\n"
        f"🆔 Telegram ID: {row['candidate_id']}", akb.deputy_review(invite_id),
    )


@router.callback_query(F.data.regexp(r"^dep:approve:\d{1,18}$"))
async def approve(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    invite_id = parse_int(cb.data.split(":")[2])
    try:
        inv = await svc.deputies.approve(cb.from_user.id, invite_id)
    except ServiceError as e:
        await show(cb, e.user_message, akb.deputy_menu(0, 0))
        return
    await show(cb, "✅ Заместитель подтверждён.", akb.deputy_menu(0, 0))
    try:
        await cb.bot.send_message(inv["candidate_id"], "✅ Вы назначены заместителем главного администратора турнира.")
    except Exception:
        pass


@router.callback_query(F.data.regexp(r"^dep:reject:\d{1,18}$"))
async def reject(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    invite_id = parse_int(cb.data.split(":")[2])
    rows = await svc.deputies.pending()
    row = next((r for r in rows if r["id"] == invite_id), None)
    try:
        await svc.deputies.reject(cb.from_user.id, invite_id)
    except ServiceError as e:
        await show(cb, e.user_message, akb.deputy_menu(0, 0))
        return
    await show(cb, "❌ Заявка отклонена.", akb.deputy_menu(0, 0))
    if row:
        try:
            await cb.bot.send_message(row["candidate_id"], "❌ Ваша заявка на роль заместителя отклонена.")
        except Exception:
            pass

class DeputyAdd(StatesGroup):
    who = State()


@router.callback_query(F.data.regexp(r"^dep:pick:\d{1,6}$"))
async def pick_from_users(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    await cb.answer()
    await state.clear()
    active = {r["user_id"] for r in await svc.deputies.list_active()}
    rows, page_no, last = await user_pick.page(svc.team.pool, int(cb.data.split(":")[2]),
                                               exclude=active | {svc.cfg.admin_id})
    await show(cb, "🛡 Выберите пользователя — он сразу станет заместителем (свежие сверху):",
               user_pick.picker_kb(rows, page_no, last, "dep:make", "dep:pick", "dep:menu"))


@router.callback_query(F.data == "dep:id")
async def ask_id(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    await state.set_state(DeputyAdd.who)
    await show(cb, "🆔 Пришлите Telegram ID (число) или @username будущего заместителя.",
               akb.kb([[akb.B(text="❌ Отмена", callback_data="dep:menu")]]))


@router.message(StateFilter(DeputyAdd.who), F.text)
async def got_id(message: Message, state: FSMContext, svc: Services) -> None:
    uid = await user_pick.resolve(svc.team.pool, message.text)
    if uid is None:
        await message.answer("❌ Не нашёл. По @username бот находит только тех, кто открывал бота; "
                             "по числовому ID — любого.", reply_markup=akb.kb([[akb.B(text="❌ Отмена", callback_data="dep:menu")]]))
        return
    await state.clear()
    await _make(message.bot, svc, message.from_user.id, uid, message)


@router.callback_query(F.data.regexp(r"^dep:make:\d{1,18}$"))
async def make_deputy(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    await _make(cb.bot, svc, cb.from_user.id, parse_int(cb.data.split(":")[2]), cb)


async def _make(bot, svc: Services, admin_id: int, uid: int, event) -> None:
    try:
        await svc.deputies.add_direct(admin_id, uid)
    except ServiceError as e:
        await show(event, e.user_message, await _menu_kb(svc))
        return
    await show(event, f"✅ Заместитель назначен: {await _who(svc, uid)}.", await _menu_kb(svc))
    try:
        await bot.send_message(uid, "🛡 Вас назначили заместителем турнира. Админ-панель — в /start.")
    except Exception:
        pass


async def _who(svc: Services, uid: int) -> str:
    async with svc.team.pool.acquire() as db:
        r = await db.fetchrow("SELECT telegram_id, username, full_name FROM users WHERE telegram_id = $1", uid)
    return esc(user_pick.label(r)) if r else f"id{uid}"


async def _menu_kb(svc: Services):
    return akb.deputy_menu(len(await svc.deputies.pending()), len(await svc.deputies.list_active()))
