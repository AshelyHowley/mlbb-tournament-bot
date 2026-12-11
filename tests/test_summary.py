"""Сводка после турнира: приходит админу при завершении и видна в статистике истории."""
import pytest
import pytest_asyncio

from tests.harness import ADMIN_ID, Harness
from tests.test_stats import play_tournament

pytestmark = pytest.mark.db


@pytest_asyncio.fixture
async def h(pool):
    hh = Harness(pool)
    yield hh
    assert not hh.errors, [r.getMessage() for r in hh.errors]
    hh.close()


async def test_summary_numbers(h, pool):
    tid = await play_tournament(pool)
    async with pool.acquire() as c:
        m = await c.fetchval("SELECT id FROM matches WHERE tournament_id=$1 AND stage_code='semi' LIMIT 1", tid)
        await c.execute("INSERT INTO match_reports (match_id, reporter_id, winner_id, score_w, score_l, status) "
                        "SELECT $1, 1, team_a_id, 1, 0, 'resolved' FROM matches WHERE id=$1", m)
    await h.svc.season.penalize([5], "неявка: Ghost")
    async with pool.acquire() as c:  # в жизни неявки снимают до завершения; здесь штраф позже - сдвигаем конец
        await c.execute("UPDATE tournaments SET completed_at = datetime('now', '+1 minute') WHERE id = $1", tid)
    text = await h.svc.summary.build(tid)
    assert "Команд: <b>4</b>" in text and "Сыграно матчей: <b>4</b>" in text
    assert "Споров по результатам: 1" in text and "снято на чек-ине — 1" in text
    await h.press(ADMIN_ID, "theadmin", f"hist:stat:{tid}")
    assert "Сводка" in h.last()
