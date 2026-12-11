"""Прогресс регистрации и отсчёт: строки меню, личное время матча, напоминания 24ч/1ч/15м, живой пост в группе."""
from datetime import timedelta

import pytest
import pytest_asyncio
from aiogram.methods import EditMessageText, PinChatMessage, SendMessage, UnpinChatMessage

from app.services.countdown import human
from app.services.tournament_setup import from_db, utcnow
from tests.harness import Harness
from tests.helpers import make_team
from tests.test_schedule import bracket
from tests.test_tournament_setup import fill_setup

pytestmark = pytest.mark.db


def test_human():
    assert human(timedelta(days=2, hours=3)) == "2 д 3 ч" and human(timedelta(minutes=75)) == "1 ч 15 мин"
    assert human(timedelta(minutes=9)) == "9 мин" and human(timedelta(seconds=-5)) == "0 мин"


@pytest_asyncio.fixture
async def h(pool):
    hh = Harness(pool)
    yield hh
    assert not hh.errors, [r.getMessage() for r in hh.errors]
    hh.close()


async def test_menu_progress_and_my_match(h, pool):
    await bracket(pool, 4)
    await h.press(10, "cap0010", "menu")
    text = h.last()
    assert "Зарегистрировано 4/16 команд" in text and "До старта:" in text and "Ваш матч: ≈" in text


async def test_reminders_once_latest_only(h, pool):
    await make_team(pool, 1, "Alpha", size=2)
    s = await fill_setup(h.svc)
    start = from_db(s.starts_at)
    cd = h.svc.countdown
    assert await cd.remind(h.bot, start - timedelta(hours=25)) == 0
    assert await cd.remind(h.bot, start - timedelta(hours=23)) == 2
    assert await cd.remind(h.bot, start - timedelta(hours=22)) == 0
    assert await cd.remind(h.bot, start - timedelta(minutes=10)) == 2  # 1 ч пропущен - только «15 минут»
    assert "15 минут" in h.texts()[-1]
    assert await cd.remind(h.bot, start - timedelta(minutes=5)) == 0


async def test_live_post_lifecycle(h, pool):
    s = await fill_setup(h.svc)
    start = from_db(s.starts_at)
    cd, chat = h.svc.countdown, h.cfg.chat_id
    assert await cd.live_post(h.bot, chat) is None  # регистрация закрыта - поста нет
    await h.svc.setup.manual_set_open(True)
    assert await cd.live_post(h.bot, chat) == "posted"
    assert any(isinstance(r, PinChatMessage) for r in h.tg.requests)
    assert await cd.live_post(h.bot, chat) is None  # текст не изменился
    await make_team(pool, 1, "Alpha", size=1)
    assert await cd.live_post(h.bot, chat) == "edited"
    assert "Зарегистрировано 1/16" in [r for r in h.tg.requests if isinstance(r, EditMessageText)][-1].text
    assert await cd.live_post(h.bot, chat, start + timedelta(minutes=1)) == "done"
    assert any(isinstance(r, UnpinChatMessage) for r in h.tg.requests)
    assert await cd.live_post(h.bot, chat, start + timedelta(minutes=2)) is None
