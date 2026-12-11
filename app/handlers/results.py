"""Капитаны сдают результат матча: «🏆 Мы выиграли» → (счёт BO3) → скриншот → соперник подтверждает
или оспаривает; спор решает админ. Плюс карточка «🎮 Мой матч» для капитана."""
from __future__ import annotations

import logging
from typing import Optional

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton as B, Message

from app.bot.context import Services
from app.handlers.common import IsStaff, show
from app.keyboards.common import kb
from app.services.errors import ServiceError
from app.services.results import CONFIRM_WINDOW, Outcome
from app.services.schedule import lobby_button
from app.utils.text import esc, parse_int

log = logging.getLogger(__name__)
router = Router(name="results")


class Report(StatesGroup):
    screenshot = State()


def _plain(text: str) -> str:
    return text.replace("<b>", "").replace("</b>", "")


def _score(o: Outcome) -> str:
    return f"{o.report['score_w']}:{o.report['score_l']}"


async def _send(bot: Bot, chat_id: Optional[int], text: str, markup=None, photo: Optional[str] = None) -> bool:
    if not chat_id:
        return False
    try:
        if photo:
            await bot.send_photo(chat_id, photo, caption=text, reply_markup=markup)
        else:
            await bot.send_message(chat_id, text, reply_markup=markup)
        return True
    except TelegramAPIError:
        log.info("result message to %s not delivered", chat_id)
        return False


async def announce_result(bot: Bot, svc: Services, o: Outcome, note: str = "") -> None:
    """Сообщить всем игрокам обеих команд, что результат засчитан."""
    m = o.match
    text = (f"✅ <b>Результат засчитан</b>{note}\n\n🏆 {esc(m['stage_title'])}: «{esc(o.winner)}» победила "
            f"«{esc(o.loser)}» ({_score(o)}).")
    people = set(await svc.results.members([m["team_a_id"], m["team_b_id"]])) | {m["cap_a"], m["cap_b"]}
    for uid in people - {None}:
        await _send(bot, uid, text)


async def send_dispute_to_admin(bot: Bot, svc: Services, o: Outcome) -> None:
    m = o.match
    text = (f"⚠️ <b>Спор по результату</b>\n\n🏆 {esc(m['stage_title'])}: «{esc(m['team_a'])}» — «{esc(m['team_b'])}»\n"
            f"Заявка: победа «{esc(o.winner)}» ({_score(o)}). Соперник не согласен.\n\nКто победил?")
    markup = kb([[B(text=f"🏆 {m['team_a'][:25]}", callback_data=f"rs:adm:{o.report['id']}:{m['team_a_id']}")],
                 [B(text=f"🏆 {m['team_b'][:25]}", callback_data=f"rs:adm:{o.report['id']}:{m['team_b_id']}")]])
    await _send(bot, svc.cfg.admin_id, text, markup, o.report.get("photo"))


# ------------------------------------------------------------------ captain: «Мой матч»
@router.callback_query(F.data == "mm:show")
async def my_match(cb: CallbackQuery, svc: Services) -> None:
    await cb.answer()
    m = await svc.results.pending_for(cb.from_user.id)
    back = kb([[B(text="◀️ В меню", callback_data="menu")]])
    if m is None:
        await show(cb, "ℹ️ Сейчас у вашей команды нет незавершённого матча.", back)
        return
    if m["team_a_id"] is None or m["team_b_id"] is None:
        await show(cb, f"⏳ {esc(m['stage_title'])}: соперник ещё определяется.", back)
        return
    slot = next((s for s in await svc.schedule.slots() if s.match["id"] == m["id"]), None)
    from app.services.tournament_setup import fmt_local
    lines = [f"🎮 <b>Мой матч</b> · {esc(m['stage_title'])}", f"«{esc(m['team_a'])}» vs «{esc(m['team_b'])}»"]
    if slot:
        lines.append(f"🕒 Примерно в {fmt_local(slot.at, svc.cfg.timezone)}")
    if m["lobby_id"]:
        lines.append(f"🎮 ID лобби: <code>{esc(m['lobby_id'])}</code>")
    if m["open_report"]:
        lines.append("📨 Результат отправлен и ждёт решения.")
    markup = lobby_button(m["id"])
    markup.inline_keyboard.append([B(text="◀️ В меню", callback_data="menu")])
    await show(cb, "\n".join(lines), markup)


# ------------------------------------------------------------------ captain reports a win
@router.callback_query(F.data.regexp(r"^rs:win:\d{1,18}$"))
async def report_start(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    mid = parse_int(cb.data.split(":")[2])
    try:
        side = await svc.results.side(mid, cb.from_user.id)
    except ServiceError as e:
        await cb.answer(_plain(e.user_message), show_alert=True)
        return
    await cb.answer()
    await state.clear()
    if side.best_of == 3:
        await cb.bot.send_message(
            cb.from_user.id, f"🏆 Финал BO3 против «{esc(side.opp)}». С каким счётом вы выиграли серию?",
            reply_markup=kb([[B(text="2:0", callback_data=f"rs:sc:{mid}:0"), B(text="2:1", callback_data=f"rs:sc:{mid}:1")],
                             [B(text="✖️ Отмена", callback_data="rs:cancel")]]))
        return
    await _ask_shot(cb, state, mid, 1, 0, side.opp)


async def _ask_shot(cb: CallbackQuery, state: FSMContext, mid: int, sw: int, sl: int, opp: str) -> None:
    await state.set_state(Report.screenshot)
    await state.update_data(rs_match=mid, rs_w=sw, rs_l=sl)
    await cb.bot.send_message(
        cb.from_user.id,
        f"📸 Пришлите скриншот итогов матча против «{esc(opp)}» (как фото). Его увидит капитан соперника.",
        reply_markup=kb([[B(text="✖️ Отмена", callback_data="rs:cancel")]]))


@router.callback_query(F.data.regexp(r"^rs:sc:\d{1,18}:[01]$"))
async def report_score(cb: CallbackQuery, state: FSMContext, svc: Services) -> None:
    _, _, mid, sl = cb.data.split(":")
    mid = parse_int(mid)
    try:
        side = await svc.results.side(mid, cb.from_user.id)
    except ServiceError as e:
        await cb.answer(_plain(e.user_message), show_alert=True)
        return
    await cb.answer()
    await _ask_shot(cb, state, mid, 2, int(sl), side.opp)


@router.callback_query(F.data == "rs:cancel")
async def report_cancel(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    await state.clear()
    await show(cb, "✖️ Результат не отправлен.")


@router.message(Report.screenshot, F.photo)
async def report_photo(message: Message, state: FSMContext, svc: Services) -> None:
    data = await state.get_data()
    await state.clear()
    photo = message.photo[-1].file_id
    try:
        o = await svc.results.submit(data["rs_match"], message.from_user.id, data["rs_w"], data["rs_l"], photo)
    except ServiceError as e:
        await message.answer(e.user_message)
        return
    m = o.match
    loser_cap = m["cap_b"] if o.report["winner_id"] == m["team_a_id"] else m["cap_a"]
    log.info("result report %s for match %s by %s (%s)", o.report["id"], m["id"], message.from_user.id, o.status)
    if o.status == "disputed":
        await message.answer("⚠️ Соперник тоже заявил победу. Спор передан администратору.")
        await _send(message.bot, loser_cap, f"⚠️ Обе команды заявили победу в матче «{esc(m['team_a'])}» — "
                                             f"«{esc(m['team_b'])}». Спор передан администратору.")
        await send_dispute_to_admin(message.bot, svc, o)
        return
    minutes = int(CONFIRM_WINDOW.total_seconds() // 60)
    text = (f"📨 <b>Результат матча</b> · {esc(m['stage_title'])}\n\n«{esc(o.winner)}» заявляет победу над "
            f"«{esc(o.loser)}» ({_score(o)}).\n\nПодтвердите или оспорьте. Если не ответить за {minutes} минут, "
            "результат засчитается автоматически.")
    markup = kb([[B(text="✅ Подтвердить", callback_data=f"rs:ok:{o.report['id']}"),
                  B(text="⚠️ Оспорить", callback_data=f"rs:no:{o.report['id']}")]])
    if await _send(message.bot, loser_cap, text, markup, photo):
        await message.answer(f"✅ Результат отправлен капитану «{esc(o.loser)}». Ждём подтверждения до {minutes} минут.")
    else:
        await message.answer(f"✅ Результат сохранён. Капитану «{esc(o.loser)}» доставить не удалось — "
                             f"через {minutes} минут результат засчитается автоматически.")


@router.message(Report.screenshot)
async def report_not_photo(message: Message) -> None:
    await message.answer("📸 Нужен скриншот как фото (не файлом).", reply_markup=kb([[B(text="✖️ Отмена", callback_data="rs:cancel")]]))


# ------------------------------------------------------------------ opponent answers
@router.callback_query(F.data.regexp(r"^rs:(ok|no):\d{1,18}$"))
async def report_answer(cb: CallbackQuery, svc: Services) -> None:
    _, kind, rid = cb.data.split(":")
    try:
        o = await svc.results.answer(parse_int(rid), cb.from_user.id, accept=kind == "ok")
    except ServiceError as e:
        await cb.answer(_plain(e.user_message), show_alert=True)
        return
    await cb.answer()
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    if o.status == "disputed":
        await cb.bot.send_message(cb.from_user.id, "⚠️ Спор передан администратору. Он свяжется с капитанами.")
        await _send(cb.bot, o.report["reporter_id"], f"⚠️ Капитан «{esc(o.loser)}» оспорил результат. Решает администратор.")
        await send_dispute_to_admin(cb.bot, svc, o)
        return
    await announce_result(cb.bot, svc, o)


# ------------------------------------------------------------------ admin resolves a dispute
@router.callback_query(F.data.regexp(r"^rs:adm:\d{1,18}:\d{1,18}$"), IsStaff())
async def admin_resolve(cb: CallbackQuery, svc: Services) -> None:
    _, _, rid, tid = cb.data.split(":")
    try:
        o = await svc.results.resolve(parse_int(rid), parse_int(tid), cb.from_user.id)
    except ServiceError as e:
        await cb.answer(_plain(e.user_message), show_alert=True)
        return
    await cb.answer("Решение записано")
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    log.info("dispute %s resolved by %s for team %s", rid, cb.from_user.id, tid)
    await cb.bot.send_message(cb.from_user.id, f"✅ Спор решён: победа «{esc(o.winner)}».")
    await announce_result(cb.bot, svc, o, " (решение администратора)")


# ------------------------------------------------------------------ no-show: technical defeat by timer
@router.callback_query(F.data.regexp(r"^ns:claim:\d{1,18}$"))
async def noshow_claim(cb: CallbackQuery, svc: Services) -> None:
    mid = parse_int(cb.data.split(":")[2])
    slot = next((s for s in await svc.schedule.slots() if s.match["id"] == mid), None)
    try:
        o = await svc.results.claim_noshow(mid, cb.from_user.id, slot.at if slot else None)
    except ServiceError as e:
        await cb.answer(_plain(e.user_message), show_alert=True)
        return
    await cb.answer()
    m, rid = o.match, o.report["id"]
    opp_cap = m["cap_b"] if o.report["winner_id"] == m["team_a_id"] else m["cap_a"]
    log.info("no-show claimed for match %s by %s", mid, cb.from_user.id)
    await cb.bot.send_message(cb.from_user.id, f"⏳ Запущен отсчёт 2 минуты. Если «{esc(o.loser)}» не отзовутся и "
                                               "администратор не вмешается, вам засчитают техническую победу.")
    await _send(cb.bot, opp_cap, f"🚫 <b>«{esc(o.winner)}» сообщают, что вы не пришли в лобби</b> "
                                 f"({esc(m['stage_title'])}).\n\nЧерез 2 минуты вам засчитают техническое поражение. "
                                 "Если вы на месте — нажмите кнопку.",
                kb([[B(text="🙋 Мы здесь!", callback_data=f"ns:here:{rid}")]]))
    await _send(cb.bot, svc.cfg.admin_id,
                f"🚫 Неявка: «{esc(o.winner)}» заявляют, что «{esc(o.loser)}» не пришли ({esc(m['stage_title'])}). "
                "Через 2 минуты — техническая победа.",
                kb([[B(text="✖️ Отменить", callback_data=f"ns:adm:cancel:{rid}"),
                     B(text="✅ Засчитать сейчас", callback_data=f"ns:adm:force:{rid}")]]))


@router.callback_query(F.data.regexp(r"^ns:here:\d{1,18}$"))
async def noshow_here(cb: CallbackQuery, svc: Services) -> None:
    try:
        o = await svc.results.cancel_noshow(parse_int(cb.data.split(":")[2]), cb.from_user.id)
    except ServiceError as e:
        await cb.answer(_plain(e.user_message), show_alert=True)
        return
    await cb.answer("Отсчёт остановлен")
    await cb.bot.send_message(cb.from_user.id, "✅ Отсчёт остановлен. Зайдите в лобби к сопернику.")
    await _send(cb.bot, o.report["reporter_id"], f"🙋 «{esc(o.loser)}» на месте — отсчёт остановлен. Играйте матч.")
    await _send(cb.bot, svc.cfg.admin_id, f"🙋 «{esc(o.loser)}» отозвались: техническая победа «{esc(o.winner)}» отменена.")


@router.callback_query(F.data.regexp(r"^ns:adm:(cancel|force):\d{1,18}$"), IsStaff())
async def noshow_admin(cb: CallbackQuery, svc: Services) -> None:
    _, _, action, rid = cb.data.split(":")
    try:
        if action == "cancel":
            o = await svc.results.cancel_noshow(parse_int(rid), None)
        else:
            o = await svc.results.force_noshow(parse_int(rid), cb.from_user.id)
    except ServiceError as e:
        await cb.answer(_plain(e.user_message), show_alert=True)
        return
    await cb.answer("Готово")
    if action == "cancel":
        await cb.bot.send_message(cb.from_user.id, "✖️ Техническая победа отменена.")
        await _send(cb.bot, o.report["reporter_id"], "✖️ Администратор отменил техническую победу. Свяжитесь с ним.")
        return
    await cb.bot.send_message(cb.from_user.id, f"✅ Техническая победа «{esc(o.winner)}» засчитана.")
    await announce_result(cb.bot, svc, o, " (техническое поражение: соперник не явился)")


# ------------------------------------------------------------------ automation: silence = consent
async def results_tick(bot: Bot, svc: Services, now=None) -> int:
    """Засчитать результаты без ответа соперника за 5 минут; админу - уведомление со скриншотом."""
    done = await svc.results.expire(now)
    for o in done:
        m = o.match
        if o.status == "techwin":
            await announce_result(bot, svc, o, " (техническое поражение: соперник не явился)")
            await _send(bot, svc.cfg.admin_id, f"🤖 Техническая победа «{esc(o.winner)}»: «{esc(o.loser)}» не явились "
                                                f"({esc(m['stage_title'])}).")
            continue
        await announce_result(bot, svc, o, " (соперник не ответил за 5 минут)")
        await _send(bot, svc.cfg.admin_id,
                    f"🤖 Засчитано без подтверждения: {esc(m['stage_title'])} — «{esc(o.winner)}» "
                    f"{_score(o)} «{esc(o.loser)}». Если что-то не так, исправьте в редакторе сетки.",
                    photo=o.report.get("photo"))
    return len(done)
