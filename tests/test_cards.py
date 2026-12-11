"""Карточки: рендер, превью админу, публикация в канал по file_id, автопост победителя."""
import pytest
import pytest_asyncio
from aiogram.methods import SendPhoto

from app.handlers.cards import autopost, winner_png
from app.services import cards
from tests.harness import ADMIN_ID, Harness
from tests.test_schedule import bracket
from tests.test_stats import play_tournament

pytestmark = pytest.mark.db


def test_cards_render_png():
    for png in (cards.match_card("A", "B", "Финал", "20.12 19:00", "Кубок"),
                cards.winner_card("A", "Кубок", ["@x", "@y"], "5000р"),
                cards.team_card("A", [("@x", "кап. EXP", 900)], "Кубок")):
        assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 5000


@pytest_asyncio.fixture
async def h(pool):
    hh = Harness(pool)
    yield hh
    assert not hh.errors, [r.getMessage() for r in hh.errors]
    hh.close()


async def test_admin_preview_and_publish(h, pool):
    await bracket(pool, 4)
    await h.press(ADMIN_ID, "theadmin", "card:menu")
    assert "Автопост: выкл" in " ".join(h.buttons())
    await h.press(ADMIN_ID, "theadmin", "card:m")
    mid = next(b for b in h.buttons() if "—" in b)
    async with pool.acquire() as c:
        match_id = await c.fetchval("SELECT id FROM matches WHERE team_b_id IS NOT NULL ORDER BY id LIMIT 1")
    await h.press(ADMIN_ID, "theadmin", f"card:m:{match_id}")
    photo = [r for r in h.tg.requests if isinstance(r, SendPhoto)][-1]
    assert photo.chat_id == ADMIN_ID and "Матч дня" in photo.caption
    await h.press(ADMIN_ID, "theadmin", "card:t")
    async with pool.acquire() as c:
        tid = await c.fetchval("SELECT id FROM teams ORDER BY id LIMIT 1")
    await h.press(ADMIN_ID, "theadmin", f"card:t:{tid}")
    assert "Команда" in [r for r in h.tg.requests if isinstance(r, SendPhoto)][-1].caption
    await h.press(5, "fan", "card:menu")  # не админ - ничего
    assert mid


async def test_winner_autopost(h, pool):
    tid = await play_tournament(pool)
    made = await winner_png(h.svc, tid)
    assert made and "Победитель" in made[1]
    await autopost(h.bot, h.svc, made)  # выключен
    assert not [r for r in h.tg.requests if isinstance(r, SendPhoto)]
    await h.press(ADMIN_ID, "theadmin", "card:auto:1")
    await autopost(h.bot, h.svc, made)
    sent = [r for r in h.tg.requests if isinstance(r, SendPhoto)]
    assert sent and sent[-1].chat_id == h.cfg.channel_id
