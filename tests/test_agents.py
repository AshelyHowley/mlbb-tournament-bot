"""Свободные агенты: заявки игрока (до 3, 24 часа), приглашения капитана, скрытый @username."""
from datetime import timedelta

import pytest
import pytest_asyncio

from app.services.registration import TgUser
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


async def _solo(h, uid, uname, role="EXP", stars=900):
    await h.svc.reg.register_solo(TgUser(uid, uname, f"Solo {uid}"), role, stars)


async def test_apply_accept_and_limits(h, pool):
    teams = [await make_team(pool, k, f"Team {k}", size=2) for k in range(1, 5)]
    await _solo(h, 300, "agent300")
    await h.press(300, "agent300", "me")
    assert "🔎 Искать команду" in h.buttons()
    await h.press(300, "agent300", "fa:menu")
    assert "капитаны вас пока не видят" in h.last().lower() and "Team 1" in " ".join(h.buttons())
    for t in teams[:3]:
        await h.press(300, "agent300", f"fa:apply:{t}")
    await h.press(300, "agent300", f"fa:apply:{teams[3]}")
    assert "не больше 3" in h.answers()[-1].text
    note = [r for r in h.tg.requests if getattr(r, "chat_id", None) == 10 and "Свободный агент" in (getattr(r, "text", "") or "")]
    assert note and "agent300" not in note[-1].text and "EXP, ⭐ 900" in note[-1].text
    rid = note[-1].reply_markup.inline_keyboard[0][0].callback_data.split(":")[2]
    await h.press(20, "cap0020", f"fa:ok:{rid}")  # чужой капитан
    assert "только адресат" in h.answers()[-1].text
    await h.press(10, "cap0010", f"fa:ok:{rid}")
    assert any("@agent300" in t and "в составе" in t for t in h.texts())
    async with pool.acquire() as c:
        assert await c.fetchval("SELECT team_id FROM team_members WHERE user_id = 300") == teams[0]
        assert await c.fetchval("SELECT count(*) FROM solo_players WHERE user_id = 300") == 0
        assert await c.fetchval("SELECT count(*) FROM agent_requests WHERE status = 'pending'") == 0


async def test_captain_invites_visible_agent_and_expiry(h, pool):
    await make_team(pool, 1, "Team 1", size=2)
    await _solo(h, 301, "hidden301")
    await _solo(h, 302, "agent302", "GOLD", 1500)
    await h.svc.agents.set_looking(302, True)
    await h.press(10, "cap0010", "fa:agents")
    labels = " ".join(h.buttons())
    assert "GOLD, ⭐ 1500" in labels and "EXP" not in labels and "agent302" not in labels
    await h.press(10, "cap0010", "fa:inv:302")
    await h.press(10, "cap0010", "fa:inv:302")
    assert "уже ждёт ответа" in h.answers()[-1].text
    rid = (await h.svc.agents.pending_of(302))[0]["id"]
    assert await h.svc.agents.expire(utcnow() + timedelta(hours=25)) == 1
    await h.press(302, "agent302", f"fa:ok:{rid}")
    assert "неактуальна" in h.answers()[-1].text
