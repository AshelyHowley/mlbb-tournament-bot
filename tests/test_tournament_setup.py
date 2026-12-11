"""Анкета турнира: разбор дат, пошаговый ввод, автооткрытие/автозакрытие регистрации, лимит команд."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio

from app.services.errors import TournamentFull, ValidationError
from app.services.registration import TgUser
from app.services.team import TeamService
from app.services.tournament_setup import (
    RegistrationAutomation, Setup, SetupService, fmt_local, from_db, parse_limit, parse_local, to_db, utcnow,
)
from tests.harness import ADMIN_ID, Harness
from tests.helpers import make_team

pytestmark = pytest.mark.db
TZ = "Europe/Moscow"


async def fill_setup(svc, *, name="Кубок", open_in=timedelta(hours=-1), start_in=timedelta(days=3), limit=16,
                     close_before=timedelta(hours=24), **extra):
    """Сохранить полную анкету через сервис (время относительно текущего момента)."""
    now = utcnow()
    start = now + start_in
    s = Setup(name=name, reg_open_at=to_db(now + open_in), starts_at=to_db(start),
              reg_close_at=to_db(start - close_before), battle_type="5x5", format="standard",
              team_limit=limit, **extra)
    setup = svc.setup if hasattr(svc, "setup") else svc
    async with setup.pool.acquire() as c:  # как после «Завершить турнир»: новый турнир с закрытой регистрацией
        await c.execute("INSERT INTO settings (key, value) VALUES ('registration_open','false') "
                        "ON CONFLICT (key) DO UPDATE SET value='false'")
    return await setup.save(s)


def local_text(dt_utc: datetime) -> str:
    return dt_utc.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(TZ)).strftime("%d.%m.%Y %H:%M")


@pytest_asyncio.fixture
async def h(pool):
    hh = Harness(pool)
    yield hh
    assert not hh.errors, [r.getMessage() for r in hh.errors]
    hh.close()


# ------------------------------------------------------------------ parsing
def test_parse_local_moscow_to_utc():
    now = datetime(2026, 12, 11, 9, 0)
    assert parse_local("20.12 18:00", TZ, now) == datetime(2026, 12, 20, 15, 0)
    assert parse_local("20.12.2027 18:00", TZ, now) == datetime(2027, 12, 20, 15, 0)
    assert parse_local("1/2/27 9.05", TZ, now) == datetime(2027, 2, 1, 6, 5)
    assert parse_local("05.01 10:00", TZ, now) == datetime(2027, 1, 5, 7, 0)  # без года и уже прошло -> следующий год
    for bad in ("", "завтра", "32.12 10:00", "20.12", "20.12 25:00", "20.13 10:00"):
        with pytest.raises(ValueError):
            parse_local(bad, TZ, now)


def test_parse_limit_and_format():
    assert parse_limit(" 16 ") == 16
    for bad in ("1", "129", "abc", "-5", "١٦"):
        with pytest.raises(ValueError):
            parse_limit(bad)
    assert fmt_local(to_db(datetime(utcnow().year, 12, 20, 15, 0)), TZ) == "20.12 18:00"
    assert fmt_local(None, TZ) == "—"


# ------------------------------------------------------------------ service
async def test_save_requires_all_fields_and_order(pool):
    svc = SetupService(pool)
    with pytest.raises(ValidationError, match="Заполните"):
        await svc.save(Setup(name="X"))
    now = utcnow()
    bad = Setup(name="X", reg_open_at=to_db(now + timedelta(days=2)), reg_close_at=to_db(now + timedelta(days=1)),
                starts_at=to_db(now + timedelta(days=3)), battle_type="5x5", format="standard", team_limit=8)
    with pytest.raises(ValidationError, match="раньше"):
        await svc.save(bad)
    s = await fill_setup(svc, rewards="6000р")
    assert s.complete and s.rewards == "6000р" and s.team_limit == 16


async def test_tick_opens_then_closes_once(pool):
    svc = SetupService(pool)
    s = await fill_setup(svc, open_in=timedelta(hours=1))
    await svc.manual_set_open(False)  # ручное закрытие до открытия...
    await svc.save(Setup.from_state({**s.to_state(), "reg_open_at": to_db(utcnow() + timedelta(hours=2))}))  # ...но время открытия изменили - автоматика снова взведена
    s = await svc.get()
    open_at, close_at = from_db(s.reg_open_at), from_db(s.reg_close_at)
    assert await svc.tick(open_at - timedelta(minutes=1)) is None
    assert await svc.tick(open_at) == "opened"
    assert await svc.tick(open_at + timedelta(minutes=1)) is None  # один раз
    async with pool.acquire() as c:
        assert await c.fetchval("SELECT value FROM settings WHERE key='registration_open'") == "true"
    assert await svc.tick(close_at) == "closed"
    assert await svc.tick(close_at + timedelta(hours=1)) is None


async def test_manual_close_beats_automation(pool):
    svc = SetupService(pool)
    s = await fill_setup(svc, open_in=timedelta(hours=-1))
    assert await svc.tick() == "opened"
    await svc.manual_set_open(False)
    assert await svc.tick() is None  # не открывает обратно
    assert await svc.tick(from_db(s.reg_close_at) + timedelta(minutes=1)) is None  # и не «закрывает» повторно
    await svc.manual_set_open(True)  # открыли вручную до закрытия - закрытие по времени остаётся
    assert await svc.tick(from_db(s.reg_close_at)) == "closed"


async def test_manual_open_after_close_time_is_not_reclosed(pool):
    svc = SetupService(pool)
    s = await fill_setup(svc, open_in=timedelta(hours=-1))
    late = from_db(s.reg_close_at) + timedelta(hours=1)
    assert await svc.tick() == "opened"
    assert await svc.tick(late) == "closed"
    await svc.manual_set_open(True, now=late)  # админ продлил регистрацию
    assert await svc.tick(late + timedelta(minutes=5)) is None


async def test_auto_mode_off_and_incomplete_do_nothing(pool):
    svc = SetupService(pool)
    assert await svc.tick() is None  # анкеты нет
    await fill_setup(svc)
    await svc.set_auto(False)
    assert await svc.tick() is None
    await svc.set_auto(True)
    assert await svc.tick() == "opened"


async def test_automation_reports_to_admin(pool):
    class FakeBot:
        def __init__(self):
            self.sent = []

        async def send_message(self, chat_id, text, **kw):
            self.sent.append((chat_id, text))

    bot = FakeBot()
    auto = RegistrationAutomation(SetupService(pool), bot, 777, TZ)
    await fill_setup(auto.setup, name="Зимний")
    assert await auto.run_once() == "opened"
    assert bot.sent[0][0] == 777 and "Зимний" in bot.sent[0][1] and "открыта" in bot.sent[0][1]


# ------------------------------------------------------------------ team limit
async def test_team_limit_blocks_new_teams_but_not_admin_or_solo(pool):
    await fill_setup(SetupService(pool), limit=2)
    async with pool.acquire() as c:
        await c.execute("INSERT INTO settings (key, value) VALUES ('registration_open','true') "
                        "ON CONFLICT (key) DO UPDATE SET value='true'")
    await make_team(pool, 1, size=1)
    await make_team(pool, 2, size=1)
    teams = TeamService(pool)
    assert await teams.free_slots() == 0
    with pytest.raises(TournamentFull, match="2/2"):
        await teams.create_team(TgUser(31, "cap00031", "C"), "Third")
    await teams.create_team(TgUser(32, "adm00032", "A"), "Admin Team", is_admin=True)  # админ сверх лимита
    from app.services.registration import RegistrationService
    await RegistrationService(pool).register_solo(TgUser(33, "solo0033", "S"), "EXP", 10)  # соло без лимита


async def test_team_registration_button_says_full(h, pool):
    await fill_setup(h.svc, limit=2)
    await h.svc.setup.manual_set_open(True)
    await make_team(pool, 1, size=1)
    await make_team(pool, 2, size=1)
    await h.press(5, "player05", "reg:team")
    assert "места для команд заняты" in h.last()


# ------------------------------------------------------------------ the questionnaire through the bot
async def test_questionnaire_full_flow_opens_registration(h, pool):
    await h.press(ADMIN_ID, "theadmin", "adm:reg:set:0")
    await h.press(ADMIN_ID, "theadmin", "adm:reg:set:1")
    await h.say(ADMIN_ID, "theadmin", "Зимний кубок")
    await h.press(ADMIN_ID, "theadmin", "ts:now")
    assert "Старт турнира" in h.last()
    await h.say(ADMIN_ID, "theadmin", "вчера")
    assert "Не понял дату" in h.last()
    await h.say(ADMIN_ID, "theadmin", local_text(utcnow() - timedelta(hours=1)))
    assert "в будущем" in h.last()
    start = (utcnow() + timedelta(days=3)).replace(second=0)
    await h.say(ADMIN_ID, "theadmin", local_text(start))
    assert "Тип боёв" in h.last()
    await h.press(ADMIN_ID, "theadmin", "ts:bt:5x5")
    await h.press(ADMIN_ID, "theadmin", "ts:fmt:standard")
    assert "Лимит команд" in h.last()
    await h.say(ADMIN_ID, "theadmin", "500")
    assert "от 2 до 128" in h.last()
    await h.press(ADMIN_ID, "theadmin", "ts:lim:16")
    await h.say(ADMIN_ID, "theadmin", "6000р")
    await h.press(ADMIN_ID, "theadmin", "ts:skip")
    await h.say(ADMIN_ID, "theadmin", "Ling, Fanny")
    assert "Правила турнира" in h.last()
    await h.say(ADMIN_ID, "theadmin", "x" * 3001)
    assert "до 3000" in h.last()
    await h.say(ADMIN_ID, "theadmin", "Опоздание 10 минут — техническое поражение.")
    assert "Анкета турнира" in h.last() and "6000р" in h.last() and "Ling, Fanny" in h.last()
    await h.press(ADMIN_ID, "theadmin", "ts:save")
    assert "Анкета сохранена" in h.last()
    s = await h.svc.setup.get()
    assert s.complete and s.name == "Зимний кубок" and s.team_limit == 16 and s.tasks is None
    assert from_db(s.starts_at) == start and from_db(s.reg_close_at) == start - timedelta(hours=24)
    assert await h.svc.reg.is_open()  # открывали кнопкой «Открыть» - после сохранения открыто
    await h.say(5, "player05", "/start")
    assert "Зимний кубок" in h.last() and "Зарегистрировано 0/16 команд" in h.last() and "До старта:" in h.last() and "6000р" in h.last()


async def test_short_notice_start_closes_at_start(h, pool):
    await h.press(ADMIN_ID, "theadmin", "ts:start")
    await h.say(ADMIN_ID, "theadmin", "Блиц")
    await h.press(ADMIN_ID, "theadmin", "ts:now")
    start = (utcnow() + timedelta(hours=5)).replace(second=0)
    await h.say(ADMIN_ID, "theadmin", local_text(start))
    assert "закроется в момент старта" in h.last()
    data = await h.dp.storage.get_data(key=_key(h))
    assert from_db(data["reg_close_at"]) == start


async def test_edit_single_field_returns_to_preview_and_cancel_keeps_db(h, pool):
    await fill_setup(h.svc, name="Старое")
    await h.press(ADMIN_ID, "theadmin", "ts:start")
    assert "Анкета турнира" in h.last()
    await h.press(ADMIN_ID, "theadmin", "ts:e:team_limit")
    await h.press(ADMIN_ID, "theadmin", "ts:lim:32")
    assert "Анкета турнира" in h.last() and "32" in h.last()
    await h.press(ADMIN_ID, "theadmin", "ts:cancel")
    assert (await h.svc.setup.get()).team_limit == 16
    await h.press(ADMIN_ID, "theadmin", "ts:save")  # устаревшая кнопка
    assert (await h.svc.setup.get()).team_limit == 16


async def test_registration_screen_and_auto_toggle(h, pool):
    await h.press(ADMIN_ID, "theadmin", "adm:reg")
    assert "Анкета турнира не заполнена" in h.last()
    await fill_setup(h.svc, name="Кубок")
    await h.press(ADMIN_ID, "theadmin", "adm:reg")
    assert "Автоматика: включена" in h.last() and "Кубок" in h.last()
    await h.press(ADMIN_ID, "theadmin", "ts:auto:0")
    assert not (await h.svc.setup.get()).auto_mode and "выключена" in h.last()


async def test_questionnaire_is_staff_only(h, pool):
    await h.press(5, "player05", "ts:start")
    await h.press(5, "player05", "ts:auto:0")
    assert (await h.svc.setup.get()).auto_mode
    assert "Анкета" not in h.last()


def _key(h):
    from aiogram.fsm.storage.base import StorageKey
    return StorageKey(bot_id=h.bot.id, chat_id=ADMIN_ID, user_id=ADMIN_ID)


async def test_rules_visible_in_menu(h, pool):
    await h.say(5, "player05", "/start")
    assert "📜 Правила турнира" not in h.buttons()
    await fill_setup(h.svc, rules="Без читов <b>", hero_bans="Ling")
    await h.say(5, "player05", "/start")
    assert "📜 Правила турнира" in h.buttons()
    await h.press(5, "player05", "rules:show")
    assert "Без читов &lt;b&gt;" in h.last() and "Ling" in h.last()
