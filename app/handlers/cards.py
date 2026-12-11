"""«🖼 Карточки» в админке (тестовая версия): превью админу и публикация в канал / группу, или автопост."""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardButton as B

from app.bot.context import Services
from app.handlers.common import IsStaff, show
from app.keyboards.common import kb
from app.services import cards
from app.services.tournament_setup import fmt_local
from app.utils.text import esc

log = logging.getLogger(__name__)
router = Router(name="cards")
router.callback_query.filter(IsStaff())


async def autopost_on(svc: Services) -> bool:
    async with svc.team.pool.acquire() as db:
        return (await db.fetchval("SELECT value FROM settings WHERE key = 'cards_autopost'") or "false") == "true"


async def _logo(svc: Services, team_id: Optional[int]) -> Optional[bytes]:
    if not team_id:
        return None
    async with svc.team.pool.acquire() as db:
        raw = await db.fetchval("SELECT logo FROM teams WHERE id = $1", team_id)
    return bytes(raw) if raw else None


async def match_png(svc: Services, slot) -> tuple[bytes, str]:
    m = slot.match
    s = await svc.setup.get()
    png = await asyncio.to_thread(cards.match_card, m["team_a"], m["team_b"], m["stage_title"],
                                  fmt_local(slot.at, svc.cfg.timezone), s.name or "Турнир",
                                  await _logo(svc, m["team_a_id"]), await _logo(svc, m["team_b_id"]))
    return png, f"⚔️ <b>Матч дня</b>: «{esc(m['team_a'])}» — «{esc(m['team_b'])}» · {esc(m['stage_title'])}"


async def winner_png(svc: Services, tournament_id: Optional[int] = None) -> Optional[tuple[bytes, str]]:
    async with svc.team.pool.acquire() as db:
        t = await db.fetchrow(
            "SELECT t.id, t.name, t.rewards, t.first_place_team_id AS team_id, w.name AS team FROM tournaments t "
            "JOIN teams w ON w.id = t.first_place_team_id WHERE t.status <> 'active' "
            + ("AND t.id = $1 " if tournament_id else "") + "ORDER BY t.completed_at DESC LIMIT 1",
            *([tournament_id] if tournament_id else []))
        if t is None:
            return None
        roster = [f"@{r['username']}" if r["username"] else (r["full_name"] or "игрок") for r in await db.fetch(
            "SELECT u.username, u.full_name FROM team_members m JOIN users u ON u.telegram_id = m.user_id "
            "WHERE m.team_id = $1 ORDER BY m.is_captain DESC, m.joined_at", t["team_id"])]
    prize = (t["rewards"] or "").split("\n")[0][:60] or None
    png = await asyncio.to_thread(cards.winner_card, t["team"], t["name"] or "Турнир", roster, prize,
                                  await _logo(svc, t["team_id"]))
    return png, f"🏆 <b>Победитель турнира «{esc(t['name'] or 'Турнир')}»</b>: «{esc(t['team'])}»!"


async def team_png(svc: Services, team_id: int) -> Optional[tuple[bytes, str]]:
    async with svc.team.pool.acquire() as db:
        t = await db.fetchrow("SELECT id, name FROM teams WHERE id = $1", team_id)
        if t is None:
            return None
        rows = await db.fetch(
            "SELECT m.user_id, m.is_captain, m.is_substitute, m.rank, u.username, u.full_name FROM team_members m "
            "JOIN users u ON u.telegram_id = m.user_id WHERE m.team_id = $1 ORDER BY m.is_captain DESC, m.joined_at", team_id)
    members = []
    for r in rows:
        a = await svc.archive.get(r["user_id"])
        status = "капитан" if r["is_captain"] else "запасной" if r["is_substitute"] else "игрок"
        role = f"{'кап. ' if r['is_captain'] else ''}{'/'.join(a.roles)}" if a and a.roles else status
        name = f"@{r['username']}" if r["username"] else (r["full_name"] or "игрок")
        members.append((name, role, r["rank"] or 0))
    s = await svc.setup.get()
    png = await asyncio.to_thread(cards.team_card, t["name"], members, s.name or "Турнир", await _logo(svc, team_id))
    return png, f"👥 Команда «{esc(t['name'])}»"


def _publish_kb() -> object:
    return kb([[B(text="📢 В канал", callback_data="card:pub:ch"), B(text="💬 В группу", callback_data="card:pub:gr")],
               [B(text="◀️ Карточки", callback_data="card:menu")]])


async def _preview(cb: CallbackQuery, made) -> None:
    if made is None:
        await cb.answer("Нет данных для карточки.", show_alert=True)
        return
    await cb.answer()
    png, caption = made
    await cb.bot.send_photo(cb.from_user.id, BufferedInputFile(png, "card.png"), caption=caption, reply_markup=_publish_kb())


@router.callback_query(F.data.in_({"card:menu", "card:auto:0", "card:auto:1"}))
async def cards_menu(cb: CallbackQuery, svc: Services) -> None:
    if cb.data.startswith("card:auto:"):
        async with svc.team.pool.acquire() as db:
            await db.execute("INSERT INTO settings (key, value) VALUES ('cards_autopost', $1) "
                             "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                             "true" if cb.data.endswith(":1") else "false")
    await cb.answer()
    auto = await autopost_on(svc)
    text = ("🖼 <b>Карточки</b> (тестовая версия, фон временный)\n\nКарточка приходит вам превью — опубликуйте её "
            "кнопкой в канал или группу.\n\n🤖 Автопост: " + ("включён — «Матч дня» перед финалом и «Победитель» после "
            "завершения турнира публикуются в канал сами." if auto else "выключен — только через превью."))
    await show(cb, text, kb([
        [B(text="⚔️ Матч дня", callback_data="card:m"), B(text="🏆 Победитель", callback_data="card:w")],
        [B(text="👥 Карточка команды", callback_data="card:t")],
        [B(text="🤖 Автопост: вкл ✅" if auto else "🤖 Автопост: выкл ⬜", callback_data=f"card:auto:{0 if auto else 1}")],
        [B(text="◀️ Админ-панель", callback_data="adm")]]))


@router.callback_query(F.data == "card:m")
async def pick_match(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    slots = [s for s in await svc.schedule.slots() if s.ready and s.match["status"] != "finished"]
    rows = [[B(text=f"{s.match['stage_title']}: {s.match['team_a'][:14]} — {s.match['team_b'][:14]}",
               callback_data=f"card:m:{s.match['id']}")] for s in slots[:20]]
    rows.append([B(text="◀️ Карточки", callback_data="card:menu")])
    await show(cb, "Выберите матч:" if slots else "Нет матчей с известными соперниками.", kb(rows))


@router.callback_query(F.data.regexp(r"^card:m:\d+$"))
async def card_match(cb: CallbackQuery, svc: Services) -> None:
    mid = int(cb.data.split(":")[2])
    slot = next((s for s in await svc.schedule.slots() if s.match["id"] == mid and s.ready), None)
    await _preview(cb, await match_png(svc, slot) if slot else None)


@router.callback_query(F.data == "card:w")
async def card_winner(cb: CallbackQuery, svc: Services) -> None:
    await _preview(cb, await winner_png(svc))


@router.callback_query(F.data == "card:t")
async def pick_team(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    async with svc.team.pool.acquire() as db:
        teams = await db.fetch("SELECT id, name FROM teams WHERE tournament_id = (SELECT id FROM tournaments "
                               "WHERE status = 'active') ORDER BY name_norm")
    rows = [[B(text=t["name"][:30], callback_data=f"card:t:{t['id']}")] for t in teams[:40]]
    rows.append([B(text="◀️ Карточки", callback_data="card:menu")])
    await show(cb, "Выберите команду:" if teams else "Команд пока нет.", kb(rows))


@router.callback_query(F.data.regexp(r"^card:t:\d+$"))
async def card_team(cb: CallbackQuery, svc: Services) -> None:
    await _preview(cb, await team_png(svc, int(cb.data.split(":")[2])))


@router.callback_query(F.data.in_({"card:pub:ch", "card:pub:gr"}))
async def publish(cb: CallbackQuery, svc: Services) -> None:
    if not cb.message or not cb.message.photo:
        await cb.answer("Картинка не найдена — сделайте карточку заново.", show_alert=True)
        return
    chat = svc.cfg.channel_id if cb.data.endswith("ch") else svc.cfg.chat_id
    try:
        await cb.bot.send_photo(chat, cb.message.photo[-1].file_id, caption=cb.message.html_text or None)
    except TelegramAPIError as e:
        await cb.answer(f"Не получилось: {e}"[:200], show_alert=True)
        return
    await cb.answer("✅ Опубликовано", show_alert=True)


async def autopost(bot: Bot, svc: Services, made) -> None:
    if made is None or not await autopost_on(svc):
        return
    png, caption = made
    try:
        await bot.send_photo(svc.cfg.channel_id, BufferedInputFile(png, "card.png"), caption=caption)
    except TelegramAPIError as e:
        log.warning("cards: autopost failed: %s", e)
