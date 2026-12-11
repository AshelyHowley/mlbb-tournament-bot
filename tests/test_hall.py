"""Зал славы из базы: прошлые турниры, автодобавление победителя, рекорды, скриншоты под спойлером."""
import pytest
import pytest_asyncio
from aiogram.methods import SendPhoto

from app.handlers.hall import hall_text
from tests.harness import ADMIN_ID, Harness
from tests.test_stats import play_tournament
from tests.test_tournament_setup import fill_setup

pytestmark = pytest.mark.db


@pytest_asyncio.fixture
async def h(pool):
    hh = Harness(pool)
    yield hh
    assert not hh.errors, [r.getMessage() for r in hh.errors]
    hh.close()


async def test_seed_and_new_winner(h, pool):
    entries = await h.svc.hall.entries()
    assert len(entries) == 9 and entries[-1]["tournament"] == "Sunset"
    await fill_setup(h.svc, name="Зимний кубок", rewards="7000р\nи скины")
    async with pool.acquire() as c:
        await c.execute("UPDATE tournaments SET battle_type = '5x5' WHERE status = 'active'")
        await c.execute("UPDATE settings SET value = 'true' WHERE key = 'registration_open'")
    tid = await play_tournament(pool)
    e = await h.svc.hall.add_tournament(tid)
    assert e["tournament"] == "Зимний кубок" and e["prize"] == "7000р" and e["winner"].startswith('"Team ')
    assert "капитан @cap" in e["winner"]
    await h.svc.hall.add_tournament(tid)  # без дублей
    assert len(await h.svc.hall.entries()) == 10
    await h.press(5, "fan", "hof")
    assert "Зал Славы" in h.last() and "Зимний кубок" in h.last() and "Sunset" in h.last()


def test_long_hall_cuts_oldest():
    e = {"emoji": "🌞", "month": "01.2026", "tournament": "x" * 200, "battle_type": "5*5", "prize": "1", "winner": "W"}
    text = hall_text([dict(e, tournament=f"T{i}" + "x" * 200) for i in range(40)])
    assert len(text) < 4096 and "T39" in text and "T0x" not in text and "не поместились" in text


async def test_records_and_spoiler_photos(h, pool):
    tid = await play_tournament(pool)
    await h.svc.stats.record_tournament(tid)
    await h.press(5, "fan", "hof:rec")
    assert "Рекорды" in h.last() and "Чемпионы среди игроков" in h.last()
    await h.press(ADMIN_ID, "theadmin", "hof")
    assert "📎 Добавить скриншоты (админ)" in h.buttons()
    hid = (await h.svc.hall.entries())[-1]["id"]
    await h.press(ADMIN_ID, "theadmin", f"hof:to:{hid}")
    await h.media(ADMIN_ID, "theadmin", "photo", "WIN1")
    assert "всего 1" in h.last()
    await h.press(5, "fan", f"hof:ph:{hid}")
    sent = [r for r in h.tg.requests if isinstance(r, SendPhoto)]
    assert sent and sent[-1].has_spoiler and sent[-1].photo == "WIN1"
