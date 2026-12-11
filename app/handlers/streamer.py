"""Роль «стример»: «🎥 Стрим» в меню (расписание с ID лобби, сетка, составы и профили, карточка «Матч дня» себе)
и уведомления о начале матчей и результатах. Назначает главный админ: «Админ-панель» → «🎥 Стримеры»."""
from __future__ import annotations

import logging
from types import SimpleNamespace

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardButton as B, Message

from app.bot.context import Services
from app.handlers import user_pick
from app.handlers.common import show
from app.keyboards.common import kb
from app.services.tournament_setup import fmt_local, utcnow
from app.utils.text import esc

log = logging.getLogger(__name__)
router = Router(name="streamer")


class StreamerAdd(StatesGroup):
    username = State()


async def can_watch(svc: Services, uid: int) -> bool:
    return await svc.roles.is_streamer(uid) or await svc.roles.is_staff(uid)


def _back() -> list:
    return [B(text="◀️ Стрим", callback_data="st:menu")]


@router.callback_query(F.data.startswith("st:"))
async def gate(cb: CallbackQuery, svc: Services, state: FSMContext) -> None:
    """Все экраны стримера - через одну точку с проверкой роли."""
    if cb.data.startswith("st:adm") and not svc.cfg.is_bot_admin(cb.from_user.id):
        await cb.answer("Только для главного админа.", show_alert=True)
        return
    if not cb.data.startswith("st:adm") and not await can_watch(svc, cb.from_user.id):
        await cb.answer("Раздел для стримеров турнира.", show_alert=True)
        return
    await cb.answer()
    parts = cb.data.split(":")
    handler = {"menu": st_menu, "sch": st_schedule, "teams": st_teams, "team": st_team, "prof": st_profile,
               "cards": st_cards, "card": st_card, "adm": st_admin}.get(parts[1])
    if handler is not None:
        await handler(cb, svc, parts[2:], state)


async def st_menu(cb, svc, args, state) -> None:
    await show(cb, "🎥 <b>Стрим</b>\nТолько просмотр. Уведомления о начале матчей и результатах приходят сюда автоматически.",
               kb([[B(text="📅 Расписание и лобби", callback_data="st:sch")],
                   [B(text="🏆 Сетка", callback_data="bracket"), B(text="👥 Составы", callback_data="st:teams")],
                   [B(text="🖼 Карточка «Матч дня»", callback_data="st:cards")],
                   [B(text="◀️ В меню", callback_data="menu")]]))


async def st_schedule(cb, svc, args, state) -> None:
    lines = ["📅 <b>Расписание</b>", ""]
    for s in await svc.schedule.slots():
        m = s.match
        if not s.ready:
            continue
        mark = "✅" if m["status"] == "finished" else "🎮"
        lobby = f" · лобби <code>{esc(m['lobby_id'])}</code>" if m["lobby_id"] else ""
        lines.append(f"{mark} {fmt_local(s.at, svc.cfg.timezone)} · {esc(m['stage_title'])}: «{esc(m['team_a'])}» — "
                     f"«{esc(m['team_b'])}»{lobby}")
    if len(lines) == 2:
        lines.append("Пар пока нет.")
    await show(cb, "\n".join(lines)[:4000], kb([_back()]))


async def st_teams(cb, svc, args, state) -> None:
    async with svc.team.pool.acquire() as db:
        teams = await db.fetch("SELECT id, name FROM teams WHERE tournament_id = (SELECT id FROM tournaments "
                               "WHERE status = 'active') AND waitlisted = 0 ORDER BY name_norm")
    rows = [[B(text=t["name"][:30], callback_data=f"st:team:{t['id']}")] for t in teams[:40]]
    await show(cb, "👥 <b>Составы</b>" if teams else "Команд пока нет.", kb(rows + [_back()]))


async def st_team(cb, svc, args, state) -> None:
    async with svc.team.pool.acquire() as db:
        t = await db.fetchrow("SELECT name FROM teams WHERE id = $1", int(args[0]))
        members = await db.fetch(
            "SELECT m.user_id, m.is_captain, m.is_substitute, m.rank, u.username, u.full_name FROM team_members m "
            "JOIN users u ON u.telegram_id = m.user_id WHERE m.team_id = $1 ORDER BY m.is_captain DESC, m.joined_at",
            int(args[0]))
    if t is None:
        await show(cb, "Команда не найдена.", kb([_back()]))
        return
    lines = [f"👥 <b>{esc(t['name'])}</b>", ""]
    rows = []
    for m in members:
        name = f"@{m['username']}" if m["username"] else (m["full_name"] or "игрок")
        tag = " 👑" if m["is_captain"] else (" (запасной)" if m["is_substitute"] else "")
        lines.append(f"• {esc(name)}{tag} — ⭐ {m['rank'] or 0}")
        rows.append([B(text=f"📊 {name[:28]}", callback_data=f"st:prof:{m['user_id']}")])
    await show(cb, "\n".join(lines), kb(rows + [[B(text="◀️ Составы", callback_data="st:teams")]]))


async def st_profile(cb, svc, args, state) -> None:
    from app.handlers.profile import profile_text
    uid = int(args[0])
    async with svc.team.pool.acquire() as db:
        u = await db.fetchrow("SELECT username, full_name FROM users WHERE telegram_id = $1", uid)
    who = SimpleNamespace(id=uid, username=u["username"] if u else None, full_name=(u and u["full_name"]) or "Игрок")
    await show(cb, await profile_text(svc, who), kb([[B(text="◀️ Составы", callback_data="st:teams")]]))


async def st_cards(cb, svc, args, state) -> None:
    slots = [s for s in await svc.schedule.slots() if s.ready and s.match["status"] != "finished"]
    rows = [[B(text=f"{s.match['stage_title']}: {s.match['team_a'][:14]} — {s.match['team_b'][:14]}",
               callback_data=f"st:card:{s.match['id']}")] for s in slots[:20]]
    await show(cb, "Выберите матч — карточка придёт вам:" if slots else "Нет матчей с известными соперниками.",
               kb(rows + [_back()]))


async def st_card(cb, svc, args, state) -> None:
    from app.handlers.cards import match_png
    slot = next((s for s in await svc.schedule.slots() if s.match["id"] == int(args[0]) and s.ready), None)
    if slot is None:
        return
    png, caption = await match_png(svc, slot)
    await cb.bot.send_photo(cb.from_user.id, BufferedInputFile(png, "match.png"), caption=caption)


# ---------------------------------------------------------------- главный админ: список стримеров
async def st_admin(cb, svc, args, state) -> None:
    if args and args[0] == "del":
        await svc.roles.remove_streamer(int(args[1]))
    if args and args[0] == "add":
        await state.set_state(StreamerAdd.username)
        await show(cb, "🆔 Пришлите Telegram ID (число) или @username стримера.",
                   kb([[B(text="❌ Отмена", callback_data="st:adm")]]))
        return
    if args and args[0] == "pick":
        rows, page_no, last = await user_pick.page(svc.team.pool, int(args[1]), exclude=set(await svc.roles.streamers()))
        await show(cb, "🎥 Выберите пользователя — он сразу станет стримером (свежие сверху):",
                   user_pick.picker_kb(rows, page_no, last, "st:adm:mk", "st:adm:pick", "st:adm"))
        return
    if args and args[0] == "mk":
        await _grant(cb.bot, svc, int(args[1]), cb.from_user.id)
    await state.clear()
    ids = await svc.roles.streamers()
    async with svc.team.pool.acquire() as db:
        rows = [await db.fetchrow("SELECT telegram_id, username, full_name FROM users WHERE telegram_id = $1", i) for i in ids]
    lines = ["🎥 <b>Стримеры</b>", "Видят расписание с ID лобби, сетку, составы и профили, делают себе карточки, "
             "получают уведомления о матчах. Ничего не меняют.", ""]
    buttons = []
    for uid, r in zip(ids, rows):
        name = (f"@{r['username']}" if r and r["username"] else (r and r["full_name"])) or f"id{uid}"
        lines.append(f"• {esc(name)}")
        buttons.append([B(text=f"❌ Снять {name[:24]}", callback_data=f"st:adm:del:{uid}")])
    if not ids:
        lines.append("Пока никого.")
    buttons += [[B(text="📋 Выбрать из пользователей", callback_data="st:adm:pick:0")],
                [B(text="🆔 Добавить по ID / @username", callback_data="st:adm:add")],
                [B(text="◀️ Админ-панель", callback_data="adm")]]
    await show(cb, "\n".join(lines), kb(buttons))


@router.message(StateFilter(StreamerAdd.username), F.text)
async def st_add(message: Message, state: FSMContext, svc: Services) -> None:
    if not svc.cfg.is_bot_admin(message.from_user.id):
        return
    uid = await user_pick.resolve(svc.team.pool, message.text)
    if uid is None:
        await message.answer("❌ Не нашёл. По @username бот находит только тех, кто открывал бота; по числовому ID — любого.",
                             reply_markup=kb([[B(text="❌ Отмена", callback_data="st:adm")]]))
        return
    await state.clear()
    await _grant(message.bot, svc, uid, message.from_user.id)
    await message.answer("✅ Стример добавлен.", reply_markup=kb([[B(text="◀️ Стримеры", callback_data="st:adm")]]))


async def _grant(bot: Bot, svc: Services, uid: int, by: int) -> None:
    if await svc.roles.add_streamer(uid, by):
        try:
            await bot.send_message(uid, "🎥 Вам выдана роль стримера турнира: в главном меню появилась кнопка «🎥 Стрим».")
        except TelegramAPIError:
            pass


async def streamer_tick(bot: Bot, svc: Services, now=None) -> None:
    """Уведомить стримеров о начале матчей (по времени из расписания, один раз на матч)."""
    ids = await svc.roles.streamers()
    now = now or utcnow()
    for s in await svc.schedule.slots():
        m = s.match
        if not s.ready or m["status"] == "finished" or s.at > now:
            continue
        async with svc.team.pool.acquire() as db:
            fresh = await db.fetchval("UPDATE matches SET streamer_notified = 1 WHERE id = $1 AND streamer_notified = 0 "
                                      "RETURNING id", m["id"])
        if not fresh or not ids:
            continue
        lobby = f"\nЛобби: <code>{esc(m['lobby_id'])}</code>" if m["lobby_id"] else ""
        for uid in ids:
            try:
                await bot.send_message(uid, f"🎥 Начинается матч: {esc(m['stage_title'])} — «{esc(m['team_a'])}» vs "
                                            f"«{esc(m['team_b'])}»{lobby}")
            except TelegramAPIError:
                pass
