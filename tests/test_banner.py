"""Баннер: админ загружает картинку, /start и «Главное меню» показывают меню под ней."""
import pytest
import pytest_asyncio
from aiogram.methods import SendPhoto

from tests.harness import ADMIN_ID, Harness

pytestmark = pytest.mark.db


@pytest_asyncio.fixture
async def h(pool):
    hh = Harness(pool)
    yield hh
    assert not hh.errors, [r.getMessage() for r in hh.errors]
    hh.close()


async def test_banner_flow(h):
    await h.say(5, "fan", "/start")
    assert not [r for r in h.tg.requests if isinstance(r, SendPhoto)]
    await h.press(ADMIN_ID, "theadmin", "bn:menu")
    assert "Баннера нет" in h.last()
    await h.press(ADMIN_ID, "theadmin", "bn:up")
    await h.media(ADMIN_ID, "theadmin", "photo", "BANNER1")
    assert "Баннер сохранён" in h.last()
    await h.say(5, "fan", "/start")
    photo = [r for r in h.tg.requests if isinstance(r, SendPhoto)][-1]
    assert photo.chat_id == 5 and photo.photo == "BANNER1" and "Турнир Mobile Legends" in photo.caption
    assert photo.reply_markup is not None
    await h.press(5, "fan", "menu")
    assert [r for r in h.tg.requests if isinstance(r, SendPhoto)][-1].chat_id == 5
    await h.press(ADMIN_ID, "theadmin", "bn:del")
    assert "Баннера нет" in h.last()
