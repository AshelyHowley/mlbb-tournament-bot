"""«📊 Мой профиль»: история турниров и статистика игрока (видна только ему самому)."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton as B

from app.bot.context import Services
from app.handlers.common import show
from app.keyboards.common import kb
from app.services.stats import MEDAL, PLACE_TEXT, pct, result_line
from app.utils.text import esc

router = Router(name="profile")


async def profile_text(svc: Services, user) -> str:
    p = await svc.stats.profile(user.id)
    a = await svc.archive.get(user.id)
    lines = [f"📊 <b>{esc(user.full_name or 'Профиль')}</b>" + (f" (@{esc(user.username)})" if user.username else "")]
    if a and (a.roles or a.stars):
        info = []
        if a.roles:
            info.append("Роли: " + ", ".join(esc(r) for r in a.roles))
        if a.stars:
            info.append(f"Ранг: ⭐ {a.stars}")
        lines.append(" · ".join(info))
    reg = await svc.reg.my_registration(user.id)
    if reg is not None:
        s = await svc.setup.get()
        async with svc.stats.pool.acquire() as conn:
            team = await conn.fetchval(
                "SELECT t.name FROM team_members m JOIN teams t ON t.id = m.team_id WHERE m.user_id = $1 "
                "   AND t.tournament_id = (SELECT id FROM tournaments WHERE status = 'active')", user.id)
        where = f"команда «{esc(team)}»" if team else ("соло-игрок" if reg.solo or reg.kind == "solo" else "регистратор")
        lines.append(f"Сейчас: {where}" + (f", турнир «{esc(s.name)}»" if s.name else ""))
    season = await svc.season.player_line(user.id)
    if season:
        lines.append(season)
    lines += ["", "📊 <b>Статистика</b>"]
    if not p.tournaments:
        lines.append("Пока нет завершённых турниров. Сыграйте первый — статистика появится здесь.")
        return "\n".join(lines)
    best = f"{MEDAL.get(p.best, '')} {PLACE_TEXT.get(p.best, p.best)}" if p.best in PLACE_TEXT else (
        f"вылет: {esc(p.best)}" if p.best else "—")
    lines += [
        f"Турниров: <b>{p.tournaments}</b>",
        f"Лучший результат: {best}",
        f"Медали: 🥇 {p.medals['1']} · 🥈 {p.medals['2']} · 🥉 {p.medals['3']}",
        f"Серии: {p.series_w} побед / {p.series_l} поражений ({pct(p.series_w, p.series_l)})",
        f"Игры: {p.games_w} / {p.games_l} ({pct(p.games_w, p.games_l)})",
    ]
    mvp = await svc.season.mvp_counts(user.id)
    if mvp:
        lines.append(f"🏅 MVP матчей: {mvp.get('match', 0)} · MVP турниров: {mvp.get('tournament', 0)}")
    lines += ["", "🕘 <b>Последние турниры</b>"] + [f"• {esc(result_line(r))}" for r in p.recent]
    return "\n".join(lines)


@router.callback_query(F.data == "prof")
async def profile(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    on = await svc.events.notify_enabled(cb.from_user.id)
    await show(cb, await profile_text(svc, cb.from_user),
               kb([[B(text="🕘 Все турниры", callback_data="prof:all")],
                   [B(text="🔔 Оповещения о турнире: вкл" if on else "🔕 Оповещения о турнире: выкл",
                      callback_data=f"ntf:{0 if on else 1}")],
                   [B(text="◀️ В меню", callback_data="menu")]]))


@router.callback_query(F.data == "prof:all")
async def profile_all(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    rows = await svc.stats.results(cb.from_user.id)
    lines = ["🕘 <b>Мои турниры</b>", ""] + ([f"• {esc(result_line(r))}" for r in rows] or ["Пока пусто."])
    await show(cb, "\n".join(lines)[:4000], kb([[B(text="◀️ Профиль", callback_data="prof")]]))
