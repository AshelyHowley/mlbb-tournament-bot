"""Чат поддержки капитанов: приглашение один раз, привязка /bind_support, проверка на чек-ине, кнопка в меню."""
import pytest
import pytest_asyncio

from app.handlers.support import support_tick
from app.services.support import DEFAULT_LINK
from tests.harness import ADMIN_ID, Harness
from tests.helpers import make_team

pytestmark = pytest.mark.db


@pytest_asyncio.fixture
async def h(pool):
    hh = Harness(pool)
    yield hh
    assert not hh.errors, [r.getMessage() for r in hh.errors]
    hh.close()


async def test_invite_bind_and_checkin_gate(h, pool):
    tid = await make_team(pool, 1, "Alpha", size=2)
    await support_tick(h.bot, h.svc)
    await support_tick(h.bot, h.svc)
    invites = [r for r in h.tg.requests if getattr(r, "chat_id", None) == 10 and "чат поддержки" in (getattr(r, "text", "") or "")]
    assert len(invites) == 1 and invites[0].reply_markup.inline_keyboard[0][0].url == DEFAULT_LINK
    await h.press(10, "cap0010", "menu")
    assert "🆘 Чат поддержки капитанов" in h.buttons()

    await h.say(10, "cap0010", "/bind_support", chat_type="supergroup")  # не сотрудник - не привязывает
    assert await h.svc.support.chat_id() is None
    await h.say(ADMIN_ID, "theadmin", "/bind_support", chat_type="supergroup")
    chat = await h.svc.support.chat_id()
    assert chat is not None
    h.tg.chat_state[(chat, 10)] = "left"
    await h.press(10, "cap0010", f"ci:ok:{tid}")
    assert "вступите в чат поддержки" in h.answers()[-1].text
    h.tg.chat_state[(chat, 10)] = "member"
    await h.press(10, "cap0010", f"ci:ok:{tid}")
    assert "вступите" not in (h.answers()[-1].text or "")

    await h.press(ADMIN_ID, "theadmin", "sup:menu")
    assert "Привязан чат" in h.last()
    await h.press(ADMIN_ID, "theadmin", "sup:link")
    await h.say(ADMIN_ID, "theadmin", "https://t.me/+newlink")
    assert await h.svc.support.link() == "https://t.me/+newlink"
