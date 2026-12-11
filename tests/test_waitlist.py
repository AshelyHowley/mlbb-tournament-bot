"""Лист ожидания: регистрация сверх лимита, автоповышение при освобождении места, ручной перевод админом."""
import pytest
import pytest_asyncio

from app.handlers.waitlist import waitlist_tick
from app.services.registration import TgUser
from tests.harness import ADMIN_ID, Harness
from tests.test_tournament_setup import fill_setup

pytestmark = pytest.mark.db


@pytest_asyncio.fixture
async def h(pool):
    hh = Harness(pool)
    yield hh
    assert not hh.errors, [r.getMessage() for r in hh.errors]
    hh.close()


async def _open(pool):
    async with pool.acquire() as c:
        await c.execute("INSERT INTO settings (key, value) VALUES ('registration_open','true') "
                        "ON CONFLICT (key) DO UPDATE SET value='true'")


async def test_waitlist_flow(h, pool):
    await fill_setup(h.svc, limit=2)
    await _open(pool)
    a = await h.svc.team.create_team(TgUser(1, "a1", "A"), "Alpha")
    b = await h.svc.team.create_team(TgUser(2, "b2", "B"), "Bravo")
    await h.press(3, "c3", "reg:team")
    assert "лист ожидания" in h.last() and "⏳ В лист ожидания" in h.buttons()
    await h.press(3, "c3", "reg:team:wait")
    await h.say(3, "c3", "Charlie")
    await h.pick_team_role(3, "c3", "captain")
    await h.press(3, "c3", "reg:confirm")
    assert "листе ожидания" in h.last() and "место в очереди: 1" in h.last()
    assert await h.svc.setup.team_count() == 2

    await waitlist_tick(h.bot, h.svc)  # мест нет - никто не повышен
    assert (await h.svc.waitlist.position((await h.svc.waitlist.queue())[0]["id"])) == 1
    async with pool.acquire() as c:
        await c.execute("DELETE FROM teams WHERE id = $1", b.team_id)
    await waitlist_tick(h.bot, h.svc)
    assert await h.svc.waitlist.queue() == [] and await h.svc.setup.team_count() == 2
    assert any("Освободилось место" in t for t in h.texts())

    await h.press(ADMIN_ID, "theadmin", "wl:menu")
    assert "Очередь пуста" in h.last()
    await h.press(ADMIN_ID, "theadmin", f"wl:down:{a.team_id}")
    assert "1. «Alpha»" in h.last()
    await h.press(ADMIN_ID, "theadmin", f"wl:up:{a.team_id}")
    assert "Очередь пуста" in h.last() and await h.svc.setup.team_count() == 2
    before = len(h.texts())
    await h.press(1, "a1", "wl:menu")  # не админ: экран не открывается
    assert not any("Лист ожидания" in t for t in h.texts()[before:])
