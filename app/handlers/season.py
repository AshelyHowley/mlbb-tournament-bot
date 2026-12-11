"""«🏆 Рейтинг сезона»: таблица текущего (или прошлого) квартала и место игрока."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton as B

from app.bot.context import Services
from app.handlers.common import show
from app.keyboards.common import kb
from app.services.season import MVP_BONUS, NOSHOW_PENALTY, PARTICIPATION, current_season
from app.utils.text import esc

router = Router(name="season")


@router.callback_query(F.data.in_({"season", "season:prev"}))
async def season_table(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    season = current_season(svc.cfg.timezone)
    prev = cb.data == "season:prev"
    if prev:
        season = season.previous(svc.cfg.timezone)
    table = await svc.season.standings(season)
    lines = [f"🏆 <b>Рейтинг сезона</b> · {season.title}", ""]
    if not table:
        lines.append("Пока нет очков: таблица заполнится после первого завершённого турнира сезона.")
    for i, s in enumerate(table[:10], 1):
        lines.append(f"{i}. {esc(s.name)} — <b>{s.points}</b> {s.medals}")
    me = next(((i, s) for i, s in enumerate(table, 1) if s.user_id == cb.from_user.id), None)
    if me and me[0] > 10:
        lines += ["…", f"{me[0]}. Вы — <b>{me[1].points}</b>"]
    elif me is None and table:
        lines += ["", "Вас пока нет в таблице этого сезона."]
    lines += ["", f"Очки: 🥇 100 · 🥈 85 · 🥉 70 · 4 место 60 · участие {PARTICIPATION}; "
                  f"MVP +{MVP_BONUS}; неявка {NOSHOW_PENALTY}. Сезон — календарный квартал."]
    other = [B(text="▶️ Текущий сезон", callback_data="season")] if prev else [B(text="◀️ Прошлый сезон", callback_data="season:prev")]
    await show(cb, "\n".join(lines), kb([other, [B(text="◀️ В меню", callback_data="menu")]]))
