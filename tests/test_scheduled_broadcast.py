"""Отложенная рассылка: черновик получает время, фоновый шаг запускает его, отмена из списка."""
from datetime import timedelta

import pytest
import pytest_asyncio

from app.handlers.admin_broadcast import scheduled_tick
from app.services.tournament_setup import utcnow
from tests.harness import ADMIN_ID, Harness
from tests.helpers import make_team

pytestmark = pytest.mark.db


@pytest_asyncio.fixture
async def h(pool):
    hh = Harness(pool)
    hh.svc.bc.interval = 0
    yield hh
    assert not hh.errors, [r.getMessage() for r in hh.errors]
    hh.close()


async def _draft(h):
    await h.press(ADMIN_ID, "boss", "adm:bc")
    await h.press(ADMIN_ID, "boss", "bc:aud:all")
    await h.say(ADMIN_ID, "boss", "Анонс в 18:00")
    async with h.svc.bc.pool.acquire() as c:
        return await c.fetchval("SELECT max(id) FROM broadcasts")


async def test_schedule_and_run(h, pool):
    await make_team(pool, 1, "Alpha", size=2)
    bid = await _draft(h)
    assert "⏰ Отложить" in h.buttons()
    await h.press(ADMIN_ID, "boss", f"bc:later:{bid}")
    await h.say(ADMIN_ID, "boss", "01.01.2020 10:00")
    assert "уже прошло" in h.last()
    when = (utcnow() + timedelta(days=2)).strftime("%d.%m.%Y") + " 18:00"
    await h.say(ADMIN_ID, "boss", when)
    assert "запланирована" in h.last()
    await h.press(ADMIN_ID, "boss", "adm:bc")
    assert "Запланировано" in h.last() and f"❌ Отменить отложенную #{bid}" in h.buttons()
    await scheduled_tick(h.bot, h.svc, utcnow())
    async with pool.acquire() as c:
        assert await c.fetchval("SELECT status FROM broadcasts WHERE id=$1", bid) == "draft"
    await scheduled_tick(h.bot, h.svc, utcnow() + timedelta(days=3))
    async with pool.acquire() as c:
        assert await c.fetchval("SELECT status FROM broadcasts WHERE id=$1", bid) in ("sending", "done")
    assert any("Отложенная рассылка" in t for t in h.texts())
    for t in list(h.svc.bc._tasks):
        await t


async def test_cancel_scheduled(h, pool):
    await make_team(pool, 1, "Alpha", size=2)
    bid = await _draft(h)
    await h.press(ADMIN_ID, "boss", f"bc:later:{bid}")
    await h.say(ADMIN_ID, "boss", (utcnow() + timedelta(days=2)).strftime("%d.%m.%Y") + " 18:00")
    await h.press(ADMIN_ID, "boss", f"bc:unsched:{bid}")
    async with pool.acquire() as c:
        assert await c.fetchval("SELECT status FROM broadcasts WHERE id=$1", bid) == "cancelled"
