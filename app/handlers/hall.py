"""«🏅 Зал славы» из базы: победители, рекорды, скриншоты победителей под спойлером."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton as B, InputMediaPhoto, Message

from app.bot.context import Services
from app.handlers.common import show
from app.keyboards.common import kb
from app.utils.text import esc

router = Router(name="hall")
HEADER = "〰️Чат Mobile Legends/ Tournament Chat 〰️\n\n❤️‍🔥<b>Зал Славы</b>❤️‍🔥"


class HallPhoto(StatesGroup):
    wait = State()


def entry_text(e: dict) -> str:
    lines = [f"{e['emoji'] or '🏆'}<b>{esc(e['month'])}</b>{e['emoji'] or ''}", f"🌎Турнир \"{esc(e['tournament'])}\""]
    if e["battle_type"]:
        lines.append(f"🦿Тип боёв \"{esc(e['battle_type'])}\"")
    if e["prize"]:
        lines.append(f"🏆Приз {esc(e['prize'])}")
    lines.append(f"🏆Победитель {esc(e['winner'])}")
    return "\n".join(lines)


def hall_text(entries: list[dict], limit: int = 3800) -> str:
    blocks, size = [], len(HEADER)
    for e in reversed(entries):  # свежие важнее: если не влезает - отрезаем самые старые
        t = entry_text(e)
        if size + len(t) + 2 > limit:
            blocks.append("…более ранние турниры не поместились")
            break
        blocks.append(t)
        size += len(t) + 2
    return HEADER + "\n\n" + "\n\n".join(reversed(blocks))


async def show_hall(event, svc: Services) -> None:
    entries = await svc.hall.entries()
    rows = [[B(text="📊 Рекорды", callback_data="hof:rec")]]
    rows += [[B(text=f"🖼 Скриншоты: {e['tournament'][:24]} ({e['month']})", callback_data=f"hof:ph:{e['id']}")]
             for e in entries if e["photos"]][-5:]
    if await svc.roles.is_staff(event.from_user.id):
        rows.append([B(text="📎 Добавить скриншоты (админ)", callback_data="hof:add")])
    rows.append([B(text="◀️ В меню", callback_data="menu")])
    await show(event, hall_text(entries), kb(rows))


@router.callback_query(F.data == "hof")
async def hall(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    await cb.answer()
    await state.clear()
    await show_hall(cb, svc)


async def _name(svc: Services, uid: int) -> str:
    async with svc.team.pool.acquire() as db:
        u = await db.fetchrow("SELECT username, full_name FROM users WHERE telegram_id = $1", uid)
    return f"@{u['username']}" if u and u["username"] else ((u and u["full_name"]) or f"id{uid}")


@router.callback_query(F.data == "hof:rec")
async def records(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    r = await svc.hall.records()
    lines = ["📊 <b>Рекорды</b>", ""]
    if r["champions"]:
        lines.append("👑 <b>Больше всех побед</b>")
        lines += [f"• {esc(w)} — {n}" for w, n in r["champions"]]
        lines.append("")
    for key, title, unit in (("titles", "🥇 Чемпионы среди игроков", "побед"),
                             ("played", "🎮 Больше всех турниров", "турн."),
                             ("series", "⚔️ Больше всех выигранных серий", "серий"),
                             ("mvp", "🏅 Больше всех MVP", "MVP")):
        if r[key]:
            lines.append(f"<b>{title}</b>")
            lines += [f"• {esc(await _name(svc, uid))} — {n} {unit}" for uid, n in r[key]]
            lines.append("")
    if len(lines) == 2:
        lines.append("Рекорды появятся после первых турниров со статистикой.")
    await show(cb, "\n".join(lines), kb([[B(text="◀️ Зал славы", callback_data="hof")]]))


@router.callback_query(F.data.regexp(r"^hof:ph:\d+$"))
async def photos(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    files = await svc.hall.photos(int(cb.data.split(":")[2]))
    if not files:
        return
    if len(files) == 1:
        await cb.bot.send_photo(cb.from_user.id, files[0], has_spoiler=True)
    else:
        await cb.bot.send_media_group(cb.from_user.id, [InputMediaPhoto(media=f, has_spoiler=True) for f in files[:10]])


# ---------------------------------------------------------------- админ: скриншоты к записи
@router.callback_query(F.data == "hof:add")
async def add_pick(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    if not await svc.roles.is_staff(cb.from_user.id):
        return
    entries = (await svc.hall.entries())[-10:]
    rows = [[B(text=f"{e['month']} — {e['tournament'][:28]} ({e['photos']} фото)", callback_data=f"hof:to:{e['id']}")]
            for e in reversed(entries)]
    rows.append([B(text="◀️ Зал славы", callback_data="hof")])
    await show(cb, "К какому турниру добавить скриншоты победителей?", kb(rows))


@router.callback_query(F.data.regexp(r"^hof:(to|clr):\d+$"))
async def add_to(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    await cb.answer()
    if not await svc.roles.is_staff(cb.from_user.id):
        return
    _, act, hid = cb.data.split(":")
    if act == "clr":
        await svc.hall.clear_photos(int(hid))
    await state.set_state(HallPhoto.wait)
    await state.update_data(hall_id=int(hid))
    await show(cb, "📎 Пришлите скриншоты (по одному или альбомом, до 10). Игроки увидят их под спойлером.",
               kb([[B(text="✅ Готово", callback_data="hof"), B(text="🗑 Удалить все", callback_data=f"hof:clr:{hid}")]]))


@router.message(StateFilter(HallPhoto.wait), F.photo)
async def add_photo(message: Message, state: FSMContext, svc: Services) -> None:
    hid = (await state.get_data()).get("hall_id")
    n = await svc.hall.add_photo(hid, message.photo[-1].file_id)
    await message.answer(f"✅ Добавлено (всего {n}). Пришлите ещё или нажмите «Готово».",
                         reply_markup=kb([[B(text="✅ Готово", callback_data="hof")]]))
