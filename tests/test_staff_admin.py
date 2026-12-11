"""Назначение заместителей и стримеров без ссылок (список / ID / @username), логи - только главному админу,
журнал действий персонала."""
import pytest
import pytest_asyncio

from tests.harness import ADMIN_ID, Harness

pytestmark = pytest.mark.db


@pytest_asyncio.fixture
async def h(pool):
    hh = Harness(pool)
    yield hh
    assert not hh.errors, [r.getMessage() for r in hh.errors]
    hh.close()


async def test_deputy_from_list_and_by_id(h, pool):
    await h.say(501, "alice", "/start")
    await h.press(ADMIN_ID, "boss", "dep:menu")
    assert "📋 Выбрать из пользователей" in h.buttons() and "🆔 Добавить по ID / @username" in h.buttons()
    await h.press(ADMIN_ID, "boss", "dep:pick:0")
    assert any("@alice" in b for b in h.buttons())
    await h.press(ADMIN_ID, "boss", "dep:make:501")
    assert any("Заместитель назначен" in t for t in h.texts()) and await h.svc.roles.is_staff(501)
    await h.press(ADMIN_ID, "boss", "dep:id")
    await h.say(ADMIN_ID, "boss", "@nobody_here")
    assert "Не нашёл" in h.last()
    await h.say(ADMIN_ID, "boss", "777000111")  # неизвестный, но числовой ID - можно
    assert await h.svc.roles.is_staff(777000111)


async def test_streamer_from_list_and_by_id(h, pool):
    await h.say(502, "bobby_tv", "/start")
    await h.press(ADMIN_ID, "boss", "st:adm:pick:0")
    assert any("@bobby_tv" in b for b in h.buttons())
    await h.press(ADMIN_ID, "boss", "st:adm:mk:502")
    assert await h.svc.roles.is_streamer(502)
    await h.press(ADMIN_ID, "boss", "st:adm:add")
    await h.say(ADMIN_ID, "boss", "123456789")
    assert await h.svc.roles.is_streamer(123456789)


async def test_logs_main_admin_only_and_audit(h, pool):
    await h.say(501, "alice", "/start")
    await h.svc.deputies.add_direct(ADMIN_ID, 501)
    await h.press(501, "alice", "adm")
    assert "📜 Логи действий" not in h.buttons()
    await h.press(501, "alice", "log:act")
    assert "только главному" in h.answers()[-1].text
    assert "📋 История регистраций" in h.buttons()  # история регистраций остаётся у заместителей
    await h.press(501, "alice", "log:reg")
    assert "только главному" not in (h.answers()[-1].text or "")
    await h.press(ADMIN_ID, "boss", "adm")
    assert "📜 Логи действий" in h.buttons() and "🕵️ Действия админов и стримеров" in h.buttons()

    await h.say(501, "alice", "привет бот")
    await h.press(ADMIN_ID, "boss", "audit:menu")
    assert any("@alice" in b and "заместитель" in b for b in h.buttons())
    await h.press(ADMIN_ID, "boss", "audit:u:501:0")
    text = h.last()
    assert "log:act" in text or "Логи действий" in text
    assert "привет бот" in text
    await h.press(501, "alice", "audit:menu")  # заместитель журнал не видит
    assert "audit" not in (h.answers()[-1].text or "audit")
    async with pool.acquire() as c:
        assert await c.fetchval("SELECT count(*) FROM staff_actions WHERE user_id = $1", ADMIN_ID) == 0
