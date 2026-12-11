"""Чек-ин: приглашение за 2 ч, напоминание за 1 ч, предупреждение на дедлайне, снятие через 15 минут."""
from datetime import timedelta

import pytest
import pytest_asyncio

from app.services.admin import AdminService
from app.services.checkin import CheckinClosed, CheckinService, Window
from app.services.errors import ServiceError
from app.services.tournament_setup import Setup, SetupService, from_db, to_db
from tests.harness import ADMIN_ID, Harness
from tests.helpers import make_team
from tests.test_tournament_setup import fill_setup

pytestmark = pytest.mark.db
TZ = "Europe/Moscow"
ADMIN = 777


class FakeBot:
    def __init__(self):
        self.sent: list[tuple[int, str, object]] = []

    async def send_message(self, chat_id, text, reply_markup=None, **kw):
        self.sent.append((chat_id, text, reply_markup))

    def to(self, chat_id):
        return [t for c, t, _ in self.sent if c == chat_id]


async def prepare(pool, n_teams=3):
    ids = [await make_team(pool, n, f"Team {n}", size=2) for n in range(1, n_teams + 1)]
    setup = SetupService(pool)
    s = await fill_setup(setup)
    svc = CheckinService(pool, setup, AdminService(pool))
    return svc, Window(from_db(s.starts_at)), ids


async def team_names(pool):
    async with pool.acquire() as c:
        return [r["name"] for r in await c.fetch("SELECT name FROM teams ORDER BY id")]


async def test_full_checkin_cycle(pool):
    svc, w, ids = await prepare(pool)
    bot = FakeBot()
    await svc.tick(bot, ADMIN, TZ, w.opens - timedelta(minutes=1))
    assert bot.sent == []  # ещё рано

    rep = await svc.tick(bot, ADMIN, TZ, w.opens)
    assert rep.opened and rep.messages == 3
    assert "Мы на месте" in str(bot.sent[0][2]) and "Team 1" in bot.to(10)[0]  # капитан команды 1 - id 10
    assert "Открыт чек-ин" in bot.to(ADMIN)[0]
    rep = await svc.tick(bot, ADMIN, TZ, w.opens + timedelta(minutes=5))
    assert rep.messages == 0 and not rep.opened  # без повторов

    await svc.confirm(ids[0], 10, w.opens + timedelta(minutes=10))
    with pytest.raises(ServiceError, match="только капитан"):
        await svc.confirm(ids[1], 11, w.opens + timedelta(minutes=10))  # участник, не капитан

    rep = await svc.tick(bot, ADMIN, TZ, w.reminder)
    assert rep.messages == 2 and len(bot.to(10)) == 1  # подтвердившему не напоминаем
    assert "ещё не подтвердила" in bot.to(20)[-1]

    await svc.confirm(ids[1], 20, w.reminder + timedelta(minutes=1))
    rep = await svc.tick(bot, ADMIN, TZ, w.deadline)
    assert rep.messages == 1 and "15 минут" in bot.to(30)[-1]
    assert "Дедлайн чек-ина" in bot.to(ADMIN)[-1] and "Team 3" in bot.to(ADMIN)[-1]

    rep = await svc.tick(bot, ADMIN, TZ, w.removal)
    assert rep.removed == ["Team 3"] and rep.confirmed == 2
    assert await team_names(pool) == ["Team 1", "Team 2"]
    assert any("не прошла чек-ин" in t for t in bot.to(30)) and any("не прошла чек-ин" in t for t in bot.to(31))
    summary = bot.to(ADMIN)[-1]
    assert "Подтвердили: 2 из 3" in summary and "Свободных мест: 14" in summary
    sent_before = len(bot.sent)
    await svc.tick(bot, ADMIN, TZ, w.removal + timedelta(minutes=5))
    assert len(bot.sent) == sent_before  # итог один раз


async def test_late_start_sends_warning_with_button_and_grace_confirm(pool):
    svc, w, ids = await prepare(pool, 1)
    bot = FakeBot()
    rep = await svc.tick(bot, ADMIN, TZ, w.deadline + timedelta(minutes=1))  # бот поднялся уже после дедлайна
    assert rep.messages == 1 and "Мы на месте" in str(bot.sent[0][2])
    await svc.confirm(ids[0], 10, w.deadline + timedelta(minutes=10))  # успел в доп. время
    rep = await svc.tick(bot, ADMIN, TZ, w.removal)
    assert rep.removed == [] and await team_names(pool) == ["Team 1"]


async def test_team_in_bracket_is_kept_and_reported(pool):
    svc, w, ids = await prepare(pool, 2)
    async with pool.acquire() as c:
        tid = await c.fetchval("SELECT id FROM tournaments WHERE status='active'")
        await c.execute("INSERT INTO matches (stage_code, team_a_id, team_b_id, tournament_id) VALUES ('final', $1, $2, $3)",
                        ids[0], ids[1], tid)
    bot = FakeBot()
    rep = await svc.tick(bot, ADMIN, TZ, w.removal)
    assert rep.removed == [] and sorted(rep.kept_in_bracket) == ["Team 1", "Team 2"]
    assert "уже стоят в сетке" in bot.to(ADMIN)[-1]


async def test_confirm_outside_window_and_auto_off(pool):
    svc, w, ids = await prepare(pool, 1)
    with pytest.raises(CheckinClosed):
        await svc.confirm(ids[0], 10, w.opens - timedelta(minutes=1))
    with pytest.raises(CheckinClosed):
        await svc.confirm(ids[0], 10, w.start)
    await svc.setup.set_auto(False)
    bot = FakeBot()
    await svc.tick(bot, ADMIN, TZ, w.opens)
    assert bot.sent == []


async def test_moving_start_restarts_checkin(pool):
    svc, w, ids = await prepare(pool, 1)
    bot = FakeBot()
    await svc.tick(bot, ADMIN, TZ, w.removal)  # снята
    assert await team_names(pool) == []
    await svc.setup.manual_set_open(True)
    await make_team(pool, 5, "Late", size=1)
    s = await svc.setup.get()
    new_start = from_db(s.starts_at) + timedelta(days=1)
    await svc.setup.save(Setup.from_state({**s.to_state(), "starts_at": to_db(new_start)}))
    nw = Window(new_start)
    rep = await svc.tick(bot, ADMIN, TZ, nw.opens)
    assert rep.opened and rep.messages == 1


# ------------------------------------------------------------------ through the bot
@pytest_asyncio.fixture
async def h(pool):
    hh = Harness(pool)
    yield hh
    assert not hh.errors, [r.getMessage() for r in hh.errors]
    hh.close()


async def test_captain_button_and_admin_screen(h, pool):
    ids = [await make_team(pool, n, f"Team {n}", size=1) for n in (1, 2)]
    await fill_setup(h.svc, open_in=-timedelta(hours=3), start_in=timedelta(hours=1), close_before=timedelta(0))  # чек-ин уже идёт
    await h.press(11, "member11", f"ci:ok:{ids[0]}")  # не капитан
    async with pool.acquire() as c:
        assert await c.fetchval("SELECT checkin_at FROM teams WHERE id=$1", ids[0]) is None
    await h.press(10, "cap0010", f"ci:ok:{ids[0]}")
    assert "подтвердила участие" in h.last()
    await h.press(ADMIN_ID, "theadmin", "ci:menu")
    assert "Подтвердили: <b>1</b> из 2" in h.last() and "⏳ Team 2" in h.last()
    await h.press(ADMIN_ID, "theadmin", f"ci:set:{ids[1]}")
    assert "Подтвердили: <b>2</b> из 2" in h.last()
    before = len(h.texts())
    await h.press(5, "player05", "ci:menu")  # не персонал: экран не показывается
    assert all("Подтвердили" not in t for t in h.texts()[before:])


async def test_admin_screen_without_questionnaire(h, pool):
    await h.press(ADMIN_ID, "theadmin", "ci:menu")
    assert "заполните анкету" in h.last()
