"""Автопост результатов в группу (матч - текстом, раунд - картинкой сетки) и оповещения участникам."""
import pytest
import pytest_asyncio
from aiogram.methods import SendMessage, SendPhoto

from app.handlers.events import events_tick
from app.services.bracket_progress import record_winner
from tests.harness import ADMIN_ID, Harness
from tests.test_schedule import bracket

pytestmark = pytest.mark.db


@pytest_asyncio.fixture
async def h(pool):
    hh = Harness(pool)
    yield hh
    assert not hh.errors, [r.getMessage() for r in hh.errors]
    hh.close()


def group(h):
    return [r for r in h.tg.requests if isinstance(r, (SendMessage, SendPhoto)) and r.chat_id == h.cfg.chat_id]


def dms(h, uid):
    return [r.text for r in h.tg.requests if isinstance(r, SendMessage) and r.chat_id == uid]


async def test_results_rounds_and_notifications(h, pool):
    await events_tick(h.bot, h.svc)  # первый запуск: состояние запоминается без рассылки
    await bracket(pool, 4)
    await events_tick(h.bot, h.svc)
    assert any("Сетка турнира" in t for t in dms(h, 10))
    async with pool.acquire() as c:
        semis = await c.fetch("SELECT id, team_a_id, team_b_id FROM matches WHERE stage_code='semi' ORDER BY id")
        async with c.transaction():
            await record_winner(c, semis[0]["id"], semis[0]["team_a_id"])
            await c.execute("INSERT INTO match_games (match_id, game_no, winner_id) VALUES ($1, 1, $2)",
                            semis[0]["id"], semis[0]["team_a_id"])
        a_cap = await c.fetchval("SELECT captain_id FROM teams WHERE id=$1", semis[0]["team_a_id"])
        b_cap = await c.fetchval("SELECT captain_id FROM teams WHERE id=$1", semis[0]["team_b_id"])
    await events_tick(h.bot, h.svc)
    posts = group(h)
    assert len(posts) == 1 and "1:0" in posts[0].text and "Полуфинал" in posts[0].text
    assert any("проходит дальше" in t and "Финал" in t for t in dms(h, a_cap))
    assert any("за 3 место" in t for t in dms(h, b_cap))  # матч за 3-е место включён
    await events_tick(h.bot, h.svc)
    assert len(group(h)) == 1  # без повторов
    async with pool.acquire() as c:
        async with c.transaction():
            await record_winner(c, semis[1]["id"], semis[1]["team_b_id"])
    await events_tick(h.bot, h.svc)
    posts = group(h)
    assert isinstance(posts[-1], SendPhoto) and "Полуфинал" in posts[-1].caption  # раунд сыгран - сетка


async def test_reg_close_start_move_and_opt_out(h, pool):
    await bracket(pool, 2)
    await events_tick(h.bot, h.svc)
    await h.press(10, "cap0010", "ntf:0")
    async with pool.acquire() as c:
        await c.execute("UPDATE settings SET value='true' WHERE key='registration_open'")
    await events_tick(h.bot, h.svc)
    assert not any("снова открыта" in t for t in dms(h, 10))  # отключил
    assert any("снова открыта" in t for t in dms(h, 20))
    await h.press(ADMIN_ID, "theadmin", "br:ap:0")
    assert not await h.svc.events.autopost_on()
