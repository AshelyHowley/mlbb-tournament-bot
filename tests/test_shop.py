"""Магазин (префикс за монеты), активность в группе, розыгрыш по билетам."""
from datetime import timedelta

import pytest
import pytest_asyncio
from aiogram.methods import SendMessage

from app.handlers.shop import raffle_tick
from app.services.shop import PREFIX_PRICE
from app.services.tournament_setup import utcnow
from tests.harness import ADMIN_ID, Harness

pytestmark = pytest.mark.db


@pytest_asyncio.fixture
async def h(pool):
    hh = Harness(pool)
    yield hh
    assert not hh.errors, [r.getMessage() for r in hh.errors]
    hh.close()


async def test_prefix_purchase_and_refund(h, pool):
    await h.press(600, "rich", "shop:prefix")
    assert "Не хватает монет" in h.last()
    await h.svc.coins.add(600, 2000, "admin")
    await h.press(600, "rich", "shop:prefix")
    await h.say(600, "rich", "Слишком длинный префикс тут")
    assert "до 16" in h.last()
    await h.say(600, "rich", "Легенда")
    await h.press(600, "rich", "shop:buy")
    assert any("Заявка отправлена" in t for t in h.texts()) and await h.svc.coins.balance(600) == 2000 - PREFIX_PRICE
    note = [r for r in h.tg.requests if isinstance(r, SendMessage) and r.chat_id == ADMIN_ID][-1]
    oid = note.reply_markup.inline_keyboard[0][1].callback_data.split(":")[2]
    await h.press(600, "rich", f"shop:no:{oid}")
    assert "Только для админов" in h.answers()[-1].text
    await h.press(ADMIN_ID, "theadmin", f"shop:no:{oid}")
    assert await h.svc.coins.balance(600) == 2000
    await h.press(ADMIN_ID, "theadmin", f"shop:no:{oid}")
    assert "уже обработана" in h.answers()[-1].text
    assert await h.svc.coins.balance(600) == 2000  # повторный отказ не возвращает дважды


async def test_group_messages_are_counted(h, pool):
    await h.say(700, "talker", "привет всем", chat_type="supergroup")
    await h.say(700, "talker", "как дела", chat_type="supergroup")
    el = await h.svc.shop.eligibility(700)
    assert el.messages == 2 and el.days == 0 and not el.ok


async def test_raffle_eligibility_and_draw(h, pool):
    rid = await h.svc.shop.create_raffle("500 алмазов", 100, 7)
    await h.svc.coins.add(800, 300, "admin")
    await h.press(800, "fan", f"raffle:buy:{rid}")
    assert "активных участников" in h.answers()[-1].text
    async with pool.acquire() as c:
        day = (utcnow() - timedelta(days=40)).date().isoformat()
        await c.execute("INSERT INTO group_activity (user_id, day, n) VALUES (800, $1, 5), (800, $2, 40)",
                        day, (utcnow() - timedelta(days=2)).date().isoformat())
    await h.press(800, "fan", f"raffle:buy:{rid}")
    await h.press(800, "fan", f"raffle:buy:{rid}")
    assert "Ваших билетов: 2" in h.answers()[-1].text and await h.svc.coins.balance(800) == 100
    await h.press(800, "fan", "raffle")
    assert "500 алмазов" in h.last() and "ваших: 2" in h.last()
    await raffle_tick(h.bot, h.svc, utcnow() + timedelta(days=8))
    sent = [r.text for r in h.tg.requests if isinstance(r, SendMessage)]
    assert any("Вы выиграли" in t for t in sent) and any("победил" in t and "Всего билетов: 2" in t for t in sent)


async def test_admin_creates_raffle(h, pool):
    await h.press(ADMIN_ID, "theadmin", "raffle")
    assert "➕ Новый розыгрыш" in h.buttons()
    await h.press(ADMIN_ID, "theadmin", "raffle:new")
    await h.say(ADMIN_ID, "theadmin", "Скин")
    await h.say(ADMIN_ID, "theadmin", "50")
    await h.say(ADMIN_ID, "theadmin", "3")
    assert "создан" in h.last()
    group = [r for r in h.tg.requests if isinstance(r, SendMessage) and r.chat_id == h.cfg.chat_id]
    assert group and "Скин" in group[-1].text
