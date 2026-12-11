"""MVP: пост в группе после матча, голоса, итог через 10 минут, +5 в рейтинг; MVP турнира - в личке."""
from datetime import timedelta

import pytest
import pytest_asyncio
from aiogram.methods import EditMessageText, SendMessage

from app.handlers.mvp import mvp_tick
from app.services.bracket_builder import plan_bracket, save_plan
from app.services.bracket_progress import record_winner
from app.services.tournament_setup import utcnow
from tests.harness import Harness
from tests.helpers import make_team

pytestmark = pytest.mark.db


@pytest_asyncio.fixture
async def h(pool):
    hh = Harness(pool)
    yield hh
    assert not hh.errors, [r.getMessage() for r in hh.errors]
    hh.close()


async def _finished_match(pool):
    a = await make_team(pool, 1, "Alpha", size=2)
    b = await make_team(pool, 2, "Beta", size=2)
    async with pool.acquire() as c:
        tid = await c.fetchval("SELECT id FROM tournaments WHERE status='active'")
        async with c.transaction():
            await save_plan(c, tid, plan_bracket([a, b], seed=1))
        m = await c.fetchrow("SELECT id, team_a_id FROM matches WHERE tournament_id=$1 AND team_b_id IS NOT NULL", tid)
        async with c.transaction():
            await record_winner(c, m["id"], m["team_a_id"])
    return m["id"]


async def test_match_mvp_flow(h, pool):
    await _finished_match(pool)
    now = utcnow()
    await mvp_tick(h.bot, h.svc, now)
    posts = [r for r in h.tg.requests if isinstance(r, SendMessage) and r.chat_id == h.cfg.chat_id]
    assert len(posts) == 1 and "MVP матча" in posts[0].text
    buttons = [b.callback_data for row in posts[0].reply_markup.inline_keyboard for b in row]
    assert len(buttons) == 4
    pid = int(buttons[0].split(":")[2])
    await mvp_tick(h.bot, h.svc, now)  # повторно не постится
    assert len([r for r in h.tg.requests if isinstance(r, SendMessage) and r.chat_id == h.cfg.chat_id]) == 1

    target = int(buttons[1].split(":")[3])
    await h.press(target, "self", f"mvp:v:{pid}:{target}")
    assert "За себя" in h.answers()[-1].text
    await h.press(500, "fan1", f"mvp:v:{pid}:{target}")
    await h.press(501, "fan2", buttons[0])
    await h.press(501, "fan2", f"mvp:v:{pid}:{target}")  # передумал
    await h.press(502, "fan3", buttons[0])
    await mvp_tick(h.bot, h.svc, now + timedelta(minutes=11))
    edit = [r for r in h.tg.requests if isinstance(r, EditMessageText)][-1]
    assert "2 из 3 голосов" in edit.text
    await h.press(503, "late", f"mvp:v:{pid}:{target}")
    assert "закончилось" in h.answers()[-1].text
    assert (await h.svc.season.mvp_counts(target)) == {"match": 1}


async def test_tournament_mvp_vote_in_private(h, pool):
    await _finished_match(pool)
    async with pool.acquire() as c:
        tid = await c.fetchval("SELECT id FROM tournaments WHERE status='active'")
    poll = await h.svc.mvp.open_tournament_poll(tid)
    assert poll is not None and await h.svc.mvp.open_tournament_poll(tid) is None
    await h.say(700, "fan", f"/start mvp{poll.id}")
    assert "MVP турнира" in h.last() and len([b for b in h.buttons() if "·" in b]) == 4
    cand = (await h.svc.mvp.candidates(poll.id))[0]["user_id"]
    await h.press(700, "fan", f"mvp:v:{poll.id}:{cand}")
    assert "Ваш голос" in h.answers()[-1].text
