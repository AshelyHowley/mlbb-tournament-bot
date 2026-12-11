from __future__ import annotations

from typing import Sequence

from aiogram.types import InlineKeyboardButton as B
from aiogram.types import InlineKeyboardMarkup

from app.keyboards.common import kb
from app.services.broadcast import AUDIENCES
from app.utils.text import person_plain


def admin_menu(is_main_admin: bool = True) -> InlineKeyboardMarkup:
    rows = [
        [B(text="👥 Команды", callback_data="adm:teams"), B(text="👤 Соло-игроки", callback_data="adm:s:0")],
        [B(text="🏆 Турнирная сетка", callback_data="adm:bracket"), B(text="🎨 Баннер", callback_data="bn:menu")],
        [B(text="📢 Рассылка", callback_data="adm:bc"), B(text="🔐 Регистрация", callback_data="adm:reg")],
        [B(text="✅ Чек-ин", callback_data="ci:menu"), B(text="📅 Расписание", callback_data="sch:menu")],
        [B(text="🆘 Чат поддержки", callback_data="sup:menu")],
        [B(text="🔎 Проверка участников", callback_data="chk:menu"), B(text="🖼 Карточки", callback_data="card:menu")],
        [B(text="📋 История регистраций", callback_data="log:reg")],
        [B(text="📚 История турниров", callback_data="hist:0"), B(text="🏁 Завершить турнир", callback_data="tf:start")],
    ]
    if is_main_admin:
        rows.append([B(text="🛡 Заместители", callback_data="dep:menu"), B(text="🎥 Стримеры", callback_data="st:adm")])
        rows.append([B(text="📜 Логи действий", callback_data="log:act")])
        rows.append([B(text="🕵️ Действия админов и стримеров", callback_data="audit:menu")])
        rows.append([B(text="💾 Скачать базу", callback_data="adm:backup"), B(text="♻️ Восстановить базу", callback_data="adm:restore")])
    rows.append([B(text="◀️ В меню", callback_data="menu")])
    return kb(rows)


def to_admin() -> InlineKeyboardMarkup:
    return kb([[B(text="◀️ Админ-панель", callback_data="adm")]])


def pager(prefix: str, page: int, last: int) -> list[B]:
    row = []
    if page > 0:
        row.append(B(text="⬅️", callback_data=f"{prefix}:{page - 1}"))
    row.append(B(text=f"{page + 1}/{last + 1}", callback_data="noop"))
    if page < last:
        row.append(B(text="➡️", callback_data=f"{prefix}:{page + 1}"))
    return row


def teams_menu() -> InlineKeyboardMarkup:
    return kb([
        [B(text="📝 Создать список команд", callback_data="adm:roster")],
        [B(text="👥 Список команд", callback_data="adm:t:0")],
        [B(text="🎲 Формирование команд", callback_data="rnd:solo")],
        [B(text="🗑 Удалить все команды", callback_data="adm:tdelall")],
        [B(text="◀️ Админ-панель", callback_data="adm")],
    ])


def to_teams() -> InlineKeyboardMarkup:
    return kb([[B(text="◀️ К командам", callback_data="adm:teams")]])


def teams_list(rows: Sequence, page: int, last: int) -> InlineKeyboardMarkup:
    items = [[B(text=r["name"][:40], callback_data=f"adm:tc:{r['id']}")] for r in rows]
    return kb(items + [
        pager("adm:t", page, last),
        [B(text="◀️ К командам", callback_data="adm:teams")],
    ])


def team_card(team_id: int) -> InlineKeyboardMarkup:
    return kb([
        [B(text="❌ Снять с регистрации", callback_data=f"adm:td:{team_id}")],
        [B(text="◀️ К списку", callback_data="adm:t:0")],
    ])


def confirm_delete(ok_cb: str, cancel_cb: str) -> InlineKeyboardMarkup:
    return kb([
        [B(text="⚠️ Подтвердить снятие", callback_data=ok_cb)],
        [B(text="❌ Отмена", callback_data=cancel_cb)],
    ])


def solo_list(rows: Sequence, page: int, last: int) -> InlineKeyboardMarkup:
    items = [[B(text=f"{person_plain(r['full_name'], r['username'], r['user_id'])[:30]} — {r['role']} ⭐{r.get('stars', 0)}", callback_data=f"adm:sc:{r['user_id']}")] for r in rows]
    return kb(items + [pager("adm:s", page, last), [B(text="◀️ Админ-панель", callback_data="adm")]])


def solo_card(uid: int) -> InlineKeyboardMarkup:
    return kb([
        [B(text="❌ Снять с регистрации", callback_data=f"adm:sd:{uid}")],
        [B(text="◀️ К списку", callback_data="adm:s:0")],
    ])


def registration(open_: bool, complete: bool = True, auto: bool = True) -> InlineKeyboardMarkup:
    if open_:
        btn = B(text="🔒 Закрыть регистрацию сейчас", callback_data="adm:reg:set:0")
    else:
        btn = B(text="🔓 Открыть регистрацию сейчас", callback_data="adm:reg:set:1")
    rows = [[btn], [B(text="📝 Анкета турнира", callback_data="ts:start")],
            [B(text="⏳ Лист ожидания", callback_data="wl:menu")]]
    if complete:
        rows.append([B(text="🤖 Автоматика: включена ✅" if auto else "🤖 Автоматика: выключена ⬜",
                       callback_data=f"ts:auto:{0 if auto else 1}")])
    rows.append([B(text="◀️ Админ-панель", callback_data="adm")])
    return kb(rows)


SETUP_EDIT_FIELDS = (
    ("name", "Название"), ("reg_open_at", "Открытие"), ("starts_at", "Старт"), ("reg_close_at", "Закрытие"),
    ("battle_type", "Тип боёв"), ("format", "Формат"), ("team_limit", "Лимит"), ("rewards", "Награды"),
    ("tasks", "Задания"), ("hero_bans", "Баны героев"), ("rules", "Правила"),
)


def setup_preview() -> InlineKeyboardMarkup:
    btns = [B(text=f"✏️ {title}", callback_data=f"ts:e:{field}") for field, title in SETUP_EDIT_FIELDS]
    rows = [btns[i:i + 2] for i in range(0, len(btns), 2)]
    rows.append([B(text="✅ Сохранить", callback_data="ts:save")])
    rows.append([B(text="✖️ Отмена", callback_data="ts:cancel")])
    return kb(rows)


def setup_step(extra: Sequence[Sequence[B]] = (), *, edit: bool = False, keep: str | None = None) -> InlineKeyboardMarkup:
    rows = [list(r) for r in extra]
    if keep:
        rows.append([B(text=f"✅ Оставить: {keep[:40]}", callback_data="ts:keep")])
    if edit:
        rows.append([B(text="◀️ К анкете", callback_data="ts:pv")])
    rows.append([B(text="✖️ Отмена", callback_data="ts:cancel")])
    return kb(rows)


# ---- matches ----
def matches_menu() -> InlineKeyboardMarkup:
    return kb([
        [B(text="➕ Создать матч", callback_data="mt:new")],
        [B(text="⏳ Ожидающие матчи / победитель", callback_data="mt:l:scheduled:0")],
        [B(text="✅ Завершённые", callback_data="mt:l:finished:0")],
        [B(text="◀️ Админ-панель", callback_data="adm")],
    ])


def pick_team(rows: Sequence, prefix: str, page: int, last: int, exclude: int = 0) -> InlineKeyboardMarkup:
    items = [[B(text=r["name"][:40], callback_data=f"{prefix}:pick:{r['id']}")] for r in rows if r["id"] != exclude]
    nav = pager(f"{prefix}:pg", page, last) if last > 0 else []
    return kb(items + ([nav] if nav else []) + [[B(text="❌ Отмена", callback_data="mt:cancel")]])


def pick_stage(stages: Sequence) -> InlineKeyboardMarkup:
    items = [[B(text=s["title"], callback_data=f"mt:stage:{s['code']}")] for s in stages]
    return kb(items + [[B(text="❌ Отмена", callback_data="mt:cancel")]])


def confirm_match() -> InlineKeyboardMarkup:
    return kb([[B(text="✅ Создать матч", callback_data="mt:ok")], [B(text="❌ Отмена", callback_data="mt:cancel")]])


def match_list(rows: Sequence, status: str, page: int, last: int) -> InlineKeyboardMarkup:
    items = [[B(text=f"#{r['id']} {r['team_a'][:16]} vs {r['team_b'][:16]} ({r['stage_title']})", callback_data=f"mt:c:{r['id']}")] for r in rows]
    return kb(items + [pager(f"mt:l:{status}", page, last), [B(text="◀️ Матчи", callback_data="adm:m")]])


def series_card(m) -> InlineKeyboardMarkup:
    rows = []
    if m["status"] == "scheduled":
        rows.append([B(text="🎮 Внести результат", callback_data=f"mt:gnew:{m['id']}")])
    rows.append([B(text="✏️ Исправить результат", callback_data=f"mt:gedit:{m['id']}")])
    if m["status"] == "finished":
        rows.append([B(text="📨 Уведомления", callback_data=f"sn:pick:{m['id']}")])
    rows.append([B(text="🗑 Удалить матч", callback_data=f"mt:d:{m['id']}")])
    rows.append([B(text="◀️ Матчи", callback_data="adm:m")])
    return kb(rows)


def game_winner_pick(m) -> InlineKeyboardMarkup:
    return kb([
        [B(text=f"🏆 {m['team_a'][:28]}", callback_data=f"mt:gw:{m['id']}:{m['team_a_id']}")],
        [B(text=f"🏆 {m['team_b'][:28]}", callback_data=f"mt:gw:{m['id']}:{m['team_b_id']}")],
        [B(text="❌ Отмена", callback_data=f"mt:c:{m['id']}")],
    ])


def confirm_game(mid: int, tid: int, game_no: int) -> InlineKeyboardMarkup:
    return kb([
        [B(text="✅ Подтвердить", callback_data=f"mt:gok:{mid}:{tid}:{game_no}")],
        [B(text="❌ Отмена", callback_data=f"mt:c:{mid}")],
    ])


def games_edit_list(mid: int, games: Sequence) -> InlineKeyboardMarkup:
    rows = [[B(text=f"Катка {g['game_number']}: 🏆 {g['winner_name'][:24]}", callback_data=f"mt:gec:{g['id']}")] for g in games]
    return kb(rows + [[B(text="⬅️ Назад", callback_data=f"mt:c:{mid}")]])


def game_edit_pick(g, m) -> InlineKeyboardMarkup:
    return kb([
        [B(text=f"🏆 {m['team_a'][:28]}", callback_data=f"mt:gew:{g['id']}:{m['team_a_id']}")],
        [B(text=f"🏆 {m['team_b'][:28]}", callback_data=f"mt:gew:{g['id']}:{m['team_b_id']}")],
        [B(text="❌ Отмена", callback_data=f"mt:c:{m['id']}")],
    ])


def confirm_game_edit(game_id: int, tid: int, mid: int) -> InlineKeyboardMarkup:
    return kb([
        [B(text="✅ Подтвердить", callback_data=f"mt:gewok:{game_id}:{tid}")],
        [B(text="❌ Отмена", callback_data=f"mt:c:{mid}")],
    ])


# ---- broadcast ----
def bc_audience() -> InlineKeyboardMarkup:
    rows = [[B(text=title, callback_data=f"bc:aud:{key}")] for key, title in AUDIENCES.items()]
    rows.append([B(text="✉️ Написать капитану лично", callback_data="dm:list:0")])
    rows.append([B(text="📤 Сетка всем", callback_data="qb:bracket:all"), B(text="📤 Сетка капитанам", callback_data="qb:bracket:captains")])
    rows.append([B(text="◀️ Админ-панель", callback_data="adm")])
    return kb(rows)


def bc_cancel() -> InlineKeyboardMarkup:
    return kb([[B(text="❌ Отмена", callback_data="bc:abort")]])


def bc_confirm(bid: int) -> InlineKeyboardMarkup:
    return kb([
        [B(text="📤 Отправить", callback_data=f"bc:send:{bid}"), B(text="⏰ Отложить", callback_data=f"bc:later:{bid}")],
        [B(text="✏️ Изменить", callback_data=f"bc:edit:{bid}"), B(text="❌ Отмена", callback_data=f"bc:cancel:{bid}")],
    ])


def bc_resume(bid: int) -> InlineKeyboardMarkup:
    return kb([[B(text="▶️ Дослать оставшимся", callback_data=f"bc:resume:{bid}"),
                B(text="✖️ Не досылать", callback_data=f"bc:noresume:{bid}")]])


# ---- personal messages to captains ----
def dm_captains(rows: Sequence, page: int, last: int) -> InlineKeyboardMarkup:
    items = [[B(text=f"{r['name'][:24]} — {person_plain(r['full_name'], r['username'], r['captain_id'])[:30]}",
                callback_data=f"dm:to:{r['captain_id']}")] for r in rows]
    nav = [pager("dm:list", page, last)] if last > 0 else []
    return kb(items + nav + [[B(text="◀️ Рассылка", callback_data="adm:bc")]])


def dm_cancel() -> InlineKeyboardMarkup:
    return kb([[B(text="❌ Отмена", callback_data="dm:abort")]])


def dm_reply(staff_id: int) -> InlineKeyboardMarkup:
    """Under a staff message delivered to a captain."""
    return kb([[B(text="✉️ Ответить организатору", callback_data=f"dmr:{staff_id}")]])


def dm_answer(captain_id: int) -> InlineKeyboardMarkup:
    """Under a captain's reply delivered to staff."""
    return kb([[B(text="✉️ Ответить капитану", callback_data=f"dm:to:{captain_id}")]])


# ---- participant checks ----
def checks_menu() -> InlineKeyboardMarkup:
    return kb([
        [B(text="📢 Канал и чат (все участники)", callback_data="chk:sub")],
        [B(text="🔤 Наличие username", callback_data="chk:uname")],
        [B(text="◀️ Админ-панель", callback_data="adm")],
    ])


def checks_sub_result(has_offenders: bool) -> InlineKeyboardMarkup:
    rows = []
    if has_offenders:
        rows.append([B(text="📨 Напомнить нарушителям", callback_data="chk:subnotify")])
    rows.append([B(text="🔄 Проверить снова", callback_data="chk:sub")])
    rows.append([B(text="◀️ Проверка участников", callback_data="chk:menu")])
    return kb(rows)


def checks_back() -> InlineKeyboardMarkup:
    return kb([[B(text="◀️ Проверка участников", callback_data="chk:menu")]])


# ---- series/final result notifications ----
def sn_audience_series(mid: int) -> InlineKeyboardMarkup:
    return kb([
        [B(text="🏆 Победителям", callback_data=f"sn:aud:series_winners:{mid}")],
        [B(text="❌ Проигравшим", callback_data=f"sn:aud:series_losers:{mid}")],
        [B(text="⬅️ Назад", callback_data=f"mt:c:{mid}")],
    ])


def sn_audience_final(tournament_id: int) -> InlineKeyboardMarkup:
    return kb([
        [B(text="👑 1 месту", callback_data=f"sn:aud:final_first:{tournament_id}")],
        [B(text="🥈 2 месту", callback_data=f"sn:aud:final_second:{tournament_id}")],
        [B(text="🥉 3 месту", callback_data=f"sn:aud:final_third:{tournament_id}")],
        [B(text="🎮 Остальным участникам", callback_data=f"sn:aud:final_others:{tournament_id}")],
        [B(text="👥 Всем участникам", callback_data=f"sn:aud:final_all:{tournament_id}")],
        [B(text="◀️ Админ-панель", callback_data="adm")],
    ])


def sn_cancel() -> InlineKeyboardMarkup:
    return kb([[B(text="❌ Отмена", callback_data="sn:abort")]])


def sn_confirm(rid: int) -> InlineKeyboardMarkup:
    return kb([
        [B(text="✅ Отправить", callback_data=f"sn:send:{rid}")],
        [B(text="✏️ Изменить", callback_data=f"sn:edit:{rid}"), B(text="❌ Отмена", callback_data=f"sn:cancel:{rid}")],
    ])


# ---- deputies ----
def deputy_menu(pending_count: int, active_count: int) -> InlineKeyboardMarkup:
    rows = [[B(text=f"👥 Активные заместители ({active_count}/2)", callback_data="dep:list")]]
    if pending_count:
        rows.append([B(text=f"📋 Заявки на рассмотрении ({pending_count})", callback_data="dep:pending")])
    if active_count < 2:
        rows.append([B(text="📋 Выбрать из пользователей", callback_data="dep:pick:0")])
        rows.append([B(text="🆔 Добавить по ID / @username", callback_data="dep:id")])
        rows.append([B(text="🔗 Пригласить по ссылке", callback_data="dep:invite")])
    rows.append([B(text="◀️ Админ-панель", callback_data="adm")])
    return kb(rows)


def deputy_list(rows: Sequence) -> InlineKeyboardMarkup:
    items = [[B(text=f"🛡 {person_plain(r['full_name'], r['username'], r['user_id'])[:36]}", callback_data=f"dep:card:{r['user_id']}")] for r in rows]
    return kb(items + [[B(text="◀️ Назад", callback_data="dep:menu")]])


def deputy_card(uid: int) -> InlineKeyboardMarkup:
    return kb([
        [B(text="🗑 Снять полномочия", callback_data=f"dep:revoke:{uid}")],
        [B(text="◀️ Назад", callback_data="dep:list")],
    ])


def deputy_pending_list(rows: Sequence) -> InlineKeyboardMarkup:
    items = [[B(text=f"🛡 {person_plain(r['full_name'], r['username'], r['candidate_id'])[:36]}", callback_data=f"dep:review:{r['id']}")] for r in rows]
    return kb(items + [[B(text="◀️ Назад", callback_data="dep:menu")]])


def deputy_review(invite_id: int) -> InlineKeyboardMarkup:
    return kb([
        [B(text="✅ Подтвердить", callback_data=f"dep:approve:{invite_id}")],
        [B(text="❌ Отклонить", callback_data=f"dep:reject:{invite_id}")],
        [B(text="◀️ Назад", callback_data="dep:pending")],
    ])


def deputy_invitation(token: str) -> InlineKeyboardMarkup:
    return kb([
        [B(text="✅ Принять приглашение", callback_data=f"dep:acc:{token}")],
        [B(text="❌ Отказаться", callback_data="menu")],
    ])


# ---- tournament finish / history ----
def finish_confirm(ready: bool) -> InlineKeyboardMarkup:
    if ready:
        return kb([[B(text="⚠️ Продолжить", callback_data="tf:go")], [B(text="❌ Отмена", callback_data="adm")]])
    return kb([[B(text="⚠️ Завершить досрочно", callback_data="tf:early")], [B(text="❌ Отмена", callback_data="adm")]])


def finish_final() -> InlineKeyboardMarkup:
    return kb([[B(text="🏁 ЗАВЕРШИТЬ ТУРНИР", callback_data="tf:ok")], [B(text="❌ Отмена", callback_data="adm")]])


def finish_done() -> InlineKeyboardMarkup:
    return kb([[B(text="📝 Анкета нового турнира", callback_data="ts:start")],
               [B(text="📚 Открыть историю", callback_data="hist:0")], [B(text="🏠 Главное меню", callback_data="menu")]])


def _history_label(r) -> str:
    done = r["completed_at"]
    when = (done[:16].replace("T", " ") if isinstance(done, str) else done.strftime("%d.%m.%Y %H:%M")) if done else "—"
    name = r.get("name")
    return f"🏆 {name[:40]} · {when}" if name else f"🏆 {when}"


def history_list(rows: Sequence, page: int, last: int) -> InlineKeyboardMarkup:
    items = [[B(text=_history_label(r), callback_data=f"hist:c:{r['id']}")] for r in rows]
    return kb(items + [pager("hist", page, last), [B(text="◀️ Админ-панель", callback_data="adm")]])


def history_card(tid: int) -> InlineKeyboardMarkup:
    return kb([
        [B(text="🏆 Турнирная сетка", callback_data=f"hist:b:{tid}")],
        [B(text="👥 Список команд", callback_data=f"hist:t:{tid}"), B(text="👤 Соло-участники", callback_data=f"hist:s:{tid}")],
        [B(text="🎮 Матчи и результаты", callback_data=f"hist:m:{tid}")],
        [B(text="📊 Статистика", callback_data=f"hist:stat:{tid}")],
        [B(text="⬅️ К истории", callback_data="hist:0")],
    ])


def history_back(tid: int) -> InlineKeyboardMarkup:
    return kb([[B(text="⬅️ Назад", callback_data=f"hist:c:{tid}")]])


def history_teams_list(rows: Sequence, tid: int) -> InlineKeyboardMarkup:
    items = [[B(text=r["name"][:40], callback_data=f"hist:tc:{r['id']}:{tid}")] for r in rows]
    return kb(items + [[B(text="⬅️ Назад", callback_data=f"hist:c:{tid}")]])


def history_matches_list(rows: Sequence, tid: int) -> InlineKeyboardMarkup:
    items = [[B(text=f"{r['stage_title']}: {r['team_a'][:16]} vs {r['team_b'][:16]}", callback_data=f"hist:mc:{r['id']}:{tid}")] for r in rows]
    return kb(items + [[B(text="⬅️ Назад", callback_data=f"hist:c:{tid}")]])
