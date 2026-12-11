"""Роль «стример»: назначение главным админом, экраны только для просмотра, уведомления о начале матча."""
from datetime import timedelta

import pytest
import pytest_asyncio
from aiogram.methods import SendPhoto

from app.handlers.streamer import streamer_tick
from app.services.tournament_setup import utcnow
from tests.harness import ADMIN_ID, Harness
from tests.test_schedule import bracket

pytestmark = pytest.mark.db


@pytest_asyncio.fixture
async def h(pool):
    hh = Harness(pool)
    yield hh
    assert not hh.errors, [r.getMessage() for r in hh.errors]
    hh.close()


async def test_streamer_role(h, pool):
    _, start = await bracket(pool, 4)
    await h.say(900, "streamy", "/start")
    await h.press(900, "streamy", "st:menu")
    assert "для стримеров" in h.answers()[-1].text
    await h.press(ADMIN_ID, "theadmin", "st:adm")
    await h.press(ADMIN_ID, "theadmin", "st:adm:add")
    await h.say(ADMIN_ID, "theadmin", "@streamy")
    assert "стример" in h.last().lower()
    await h.press(900, "streamy", "menu")
    assert "🎥 Стрим" in h.buttons()
    async with pool.acquire() as c:
        m = await c.fetchrow("SELECT id, team_a_id FROM matches WHERE team_b_id IS NOT NULL ORDER BY id LIMIT 1")
        await c.execute("UPDATE matches SET lobby_id = '777' WHERE id = $1", m["id"])
    await h.press(900, "streamy", "st:sch")
    assert "<code>777</code>" in h.last()
    await h.press(900, "streamy", f"st:team:{m['team_a_id']}")
    assert "👑" in h.last()
    uid = int(next(b for b in h.tg.requests[-1].reply_markup.inline_keyboard[0] ).callback_data.split(":")[2])
    await h.press(900, "streamy", f"st:prof:{uid}")
    assert "Статистика" in h.last()
    await h.press(900, "streamy", f"st:card:{m['id']}")
    assert [r for r in h.tg.requests if isinstance(r, SendPhoto) and r.chat_id == 900]
    await streamer_tick(h.bot, h.svc, start - timedelta(minutes=1))
    assert not any("Начинается матч" in t for t in h.texts())
    await streamer_tick(h.bot, h.svc, start + timedelta(minutes=1))
    assert sum("Начинается матч" in t for t in h.texts()) == 2 and any("777" in t for t in h.texts())
    await streamer_tick(h.bot, h.svc, start + timedelta(minutes=2))
    assert sum("Начинается матч" in t for t in h.texts()) == 2
    await h.press(900, "streamy", "st:adm")
    assert "главного админа" in h.answers()[-1].text
