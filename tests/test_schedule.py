"""Расписание матчей: первый раунд одновременно (1 ч), дальше по очереди по 30 мин; напоминания за 15 мин;
ID лобби пересылается сопернику."""
from datetime import timedelta

import pytest
import pytest_asyncio

from app.services.bracket_builder import plan_bracket, save_plan
from app.services.bracket_progress import record_winner
from app.services.schedule import FIRST_ROUND_SLOT, MATCH_SLOT, ScheduleService
from app.services.tournament_setup import SetupService, from_db
from tests.harness import ADMIN_ID, Harness
from tests.helpers import make_team
from tests.test_checkin import FakeBot
from tests.test_tournament_setup import fill_setup

pytestmark = pytest.mark.db
TZ = "Europe/Moscow"


async def bracket(pool, n=8):
    ids = [await make_team(pool, k, f"Team {k}", size=1) for k in range(1, n + 1)]
    setup = SetupService(pool)
    s = await fill_setup(setup, hero_bans="Ling")
    async with pool.acquire() as c:
        tid = await c.fetchval("SELECT id FROM tournaments WHERE status='active'")
        async with c.transaction():
            await save_plan(c, tid, plan_bracket(ids, seed=1))
    return ScheduleService(pool, setup), from_db(s.starts_at)


async def win_all(pool, stage):
    async with pool.acquire() as c:
        async with c.transaction():
            for m in await c.fetch("SELECT id, team_a_id FROM matches WHERE stage_code=$1", stage):
                await record_winner(c, m["id"], m["team_a_id"])


async def test_plan_first_round_parallel_then_queue(pool):
    sch, start = await bracket(pool)
    slots = await sch.slots()
    stages = [s.match["stage_code"] for s in slots]
    assert stages == ["r4"] * 4 + ["semi", "semi", "final"]  # матч за 3-е место появится после полуфиналов
    assert all(s.at == start and s.parallel for s in slots[:4])
    queue = slots[4:]
    assert [s.at for s in queue] == [start + FIRST_ROUND_SLOT + MATCH_SLOT * i for i in range(3)]


async def test_reminders_once_and_only_for_known_pairs(pool):
    sch, start = await bracket(pool)
    bot = FakeBot()
    assert await sch.tick(bot, TZ, start - timedelta(minutes=16)) == 0
    assert await sch.tick(bot, TZ, start - timedelta(minutes=15)) == 8  # 4 пары первого раунда, оба капитана
    text = bot.sent[0][1]
    assert "через 15 мин" in text and "Капитан соперника: @" in text and "примерное" in text and "Ling" in text
    assert "Отправить ID лобби" in str(bot.sent[0][2])
    assert await sch.tick(bot, TZ, start) == 0  # без повторов
    # полуфиналы: пар ещё нет - напоминаний нет даже после их времени
    assert await sch.tick(bot, TZ, start + FIRST_ROUND_SLOT) == 0


async def test_queue_moves_with_actual_results(pool):
    sch, start = await bracket(pool)
    await win_all(pool, "r4")  # первый раунд сыгран сейчас - раньше часа
    slots = await sch.slots()
    semis = [s for s in slots if s.match["stage_code"] == "semi"]
    assert semis[0].ready and semis[0].at < start + FIRST_ROUND_SLOT  # очередь стартует по факту
    bot = FakeBot()
    assert await sch.tick(bot, TZ, semis[0].at - timedelta(minutes=15)) == 2
    assert "Полуфинал" in bot.sent[0][1]


# ------------------------------------------------------------------ lobby relay through the bot
@pytest_asyncio.fixture
async def h(pool):
    hh = Harness(pool)
    yield hh
    assert not hh.errors, [r.getMessage() for r in hh.errors]
    hh.close()


async def test_lobby_id_is_forwarded_to_opponent(h, pool):
    await bracket(pool, 4)
    async with pool.acquire() as c:
        m = await c.fetchrow(
            "SELECT m.id, ta.captain_id AS a, tb.captain_id AS b FROM matches m "
            "JOIN teams ta ON ta.id=m.team_a_id JOIN teams tb ON tb.id=m.team_b_id ORDER BY m.id LIMIT 1")
    await h.press(999, "stranger", f"lb:send:{m['id']}")  # не капитан
    await h.press(m["a"], f"cap{m['a']:04}", f"lb:send:{m['id']}")
    assert "Отправьте ID лобби" in h.last()
    await h.say(m["a"], f"cap{m['a']:04}", "12 34")
    assert "отправлен капитану" in h.last()
    forwarded = [r for r in h.tg.requests if getattr(r, "chat_id", None) == m["b"] and "ID лобби" in (getattr(r, "text", "") or "")]
    assert forwarded and "<code>1234</code>" in forwarded[-1].text
    async with pool.acquire() as c:
        assert await c.fetchval("SELECT lobby_id FROM matches WHERE id=$1", m["id"]) == "1234"
    await h.press(m["b"], f"cap{m['b']:04}", f"lb:send:{m['id']}")
    await h.say(m["b"], f"cap{m['b']:04}", "!!")
    assert "от 3 до 20" in h.last()


async def test_admin_schedule_screen(h, pool):
    await h.press(ADMIN_ID, "theadmin", "sch:menu")
    assert "Нет данных" in h.last()
    await bracket(pool, 4)
    await h.press(ADMIN_ID, "theadmin", "sch:menu")
    assert "Расписание матчей" in h.last() and "Полуфинал" in h.last() and "Team" in h.last()
