"""Статистика игроков: итог турнира пишется в архив, профиль считает медали, серии, игры; 3–4 место."""
from pathlib import Path

import pytest
import pytest_asyncio

from app.services.bracket_builder import plan_bracket, save_plan
from app.services.bracket_progress import record_winner, set_third_place
from app.services.registration import TgUser
from app.services.stats import StatsService
from app.services.tournament import TournamentService
from tests.harness import Harness
from tests.helpers import make_team

pytestmark = pytest.mark.db


async def play_tournament(pool, n=4, third=True):
    """Сетка на n команд; всегда побеждает team_a. Возвращает id завершённого турнира."""
    ids = [await make_team(pool, k, f"Team {k}", size=2) for k in range(1, n + 1)]
    async with pool.acquire() as c:
        tid = await c.fetchval("SELECT id FROM tournaments WHERE status='active'")
        async with c.transaction():
            await save_plan(c, tid, plan_bracket(ids, seed=7))
            await set_third_place(c, tid, third)
        for stage in ("r8", "r4", "semi", "third", "final"):
            for m in await c.fetch("SELECT id, team_a_id FROM matches WHERE stage_code=$1 AND tournament_id=$2", stage, tid):
                async with c.transaction():
                    await record_winner(c, m["id"], m["team_a_id"])
                    await c.execute("INSERT INTO match_games (match_id, game_no, winner_id) VALUES ($1, 1, $2)",
                                    m["id"], m["team_a_id"])
    done, _ = await TournamentService(pool).finalize(TgUser(1, "adm", "A"), force=True)
    return done


async def test_record_and_profile(pool, tmp_path):
    tid = await play_tournament(pool)
    st = StatsService(str(tmp_path / "arch.db"), pool)
    assert await st.record_tournament(tid) == 8  # 4 команды по 2 игрока
    rows = await st.all_results()
    places = sorted(r["place"] for r in rows if r["user_id"] % 10 == 0)
    assert places == ["1", "2", "3", "4"]
    champ = next(r["user_id"] for r in rows if r["place"] == "1" and r["user_id"] % 10 == 0)
    p = await st.profile(champ)
    assert p.tournaments == 1 and p.best == "1" and p.medals["1"] == 1
    assert (p.series_w, p.series_l, p.games_w, p.games_l) == (2, 0, 2, 0)
    assert await st.backfill() == 0  # уже записан
    assert await StatsService(str(tmp_path / "other.db"), pool).backfill() == 8  # пустой архив досчитывается


async def test_shared_third_without_third_match(pool, tmp_path):
    tid = await play_tournament(pool, third=False)
    st = StatsService(str(tmp_path / "a.db"), pool)
    await st.record_tournament(tid)
    places = sorted(r["place"] for r in await st.all_results() if r["user_id"] % 10 == 0)
    assert places == ["1", "2", "3-4", "3-4"]


@pytest_asyncio.fixture
async def h(pool):
    hh = Harness(pool)
    yield hh
    assert not hh.errors, [r.getMessage() for r in hh.errors]
    hh.close()


async def test_profile_screen(h, pool):
    await h.press(10, "cap0010", "prof")
    assert "Пока нет завершённых турниров" in h.last()
    tid = await play_tournament(pool)
    await h.svc.stats.record_tournament(tid)
    await h.press(10, "cap0010", "prof")
    text = h.last()
    assert "Турниров: <b>1</b>" in text and "Медали" in text and "Team 1" in text
    await h.press(10, "cap0010", "prof:all")
    assert "Мои турниры" in h.last()
