"""Прогнозы: пост за час до матча, приём до начала, очки с бонусом за андердога, монеты, бонус дня."""
from datetime import timedelta

import pytest
import pytest_asyncio
from aiogram.methods import EditMessageText, SendMessage

from app.handlers.predictions import predictions_tick
from app.services.bracket_builder import plan_bracket, save_plan
from app.services.bracket_progress import record_winner
from app.services.predictions import points_for
from app.services.tournament_setup import from_db
from tests.harness import Harness
from tests.helpers import make_team
from tests.test_tournament_setup import fill_setup

pytestmark = pytest.mark.db


def test_underdog_bonus():
    assert points_for(1, 10) == 19 and points_for(9, 10) == 11 and points_for(5, 5) == 10 and points_for(0, 4) == 0


@pytest_asyncio.fixture
async def h(pool):
    hh = Harness(pool)
    yield hh
    assert not hh.errors, [r.getMessage() for r in hh.errors]
    hh.close()


async def test_prediction_flow(h, pool):
    a = await make_team(pool, 1, "Alpha", size=1)
    b = await make_team(pool, 2, "Beta", size=1)
    s = await fill_setup(h.svc)
    start = from_db(s.starts_at)
    async with pool.acquire() as c:
        tid = await c.fetchval("SELECT id FROM tournaments WHERE status='active'")
        async with c.transaction():
            await save_plan(c, tid, plan_bracket([a, b], seed=1))
        mid = await c.fetchval("SELECT id FROM matches WHERE team_b_id IS NOT NULL")
    await predictions_tick(h.bot, h.svc, start - timedelta(hours=2))
    assert not [r for r in h.tg.requests if isinstance(r, SendMessage) and r.chat_id == h.cfg.chat_id]
    await predictions_tick(h.bot, h.svc, start - timedelta(minutes=50))
    await predictions_tick(h.bot, h.svc, start - timedelta(minutes=40))
    posts = [r for r in h.tg.requests if isinstance(r, SendMessage) and r.chat_id == h.cfg.chat_id]
    assert len(posts) == 1 and "Прогноз на матч" in posts[0].text

    await h.press(10, "cap0010", f"pr:{mid}:{a}")  # игрок матча
    assert "свой матч" in h.answers()[-1].text
    for uid in (500, 501, 502):
        await h.press(uid, f"fan{uid}", f"pr:{mid}:{b}")
    await h.press(503, "fan503", f"pr:{mid}:{a}")
    assert "Ваш прогноз: «Alpha»" in h.answers()[-1].text
    async with pool.acquire() as c:
        async with c.transaction():
            await record_winner(c, mid, a)  # победил андердог: 1 из 4
    await predictions_tick(h.bot, h.svc, start)
    edit = [r for r in h.tg.requests if isinstance(r, EditMessageText)][-1]
    assert "Угадали 1 из 4" in edit.text and "по 18 очков" in edit.text
    assert await h.svc.coins.balance(503) == 18 and await h.svc.coins.balance(500) == 0
    await predictions_tick(h.bot, h.svc, start)  # без повторного начисления
    assert await h.svc.coins.balance(503) == 18

    await h.press(503, "fan503", "coins")
    assert "Баланс: <b>18</b>" in h.last() and "@fan503 — <b>18</b>" in h.last()
    await h.press(503, "fan503", "coins:daily")
    await h.press(503, "fan503", "coins:daily")
    assert "уже получен" in h.answers()[-1].text and await h.svc.coins.balance(503) == 28
