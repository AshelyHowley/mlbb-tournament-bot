"""Рейтинг сезона: квартал, очки за места, штраф за неявку, MVP, посев в сетке."""
from datetime import datetime, timedelta

import pytest
import pytest_asyncio

from app.services.bracket_builder import plan_bracket
from app.services.season import SeasonService, current_season, season_of
from app.services.stats import StatsService
from tests.harness import ADMIN_ID, Harness
from tests.test_stats import play_tournament

pytestmark = pytest.mark.db
TZ = "Europe/Moscow"


def test_quarters_in_local_time():
    s = season_of(2026, 4, TZ)
    assert (s.start, s.end) == ("2026-09-30 21:00:00", "2026-12-31 21:00:00") and s.title == "IV квартал 2026"
    assert current_season(TZ, datetime(2026, 12, 31, 21, 30)).quarter == 1  # 1 января по Москве
    assert s.previous(TZ).quarter == 3 and season_of(2027, 1, TZ).previous(TZ).year == 2026


def test_seeded_plan_separates_top_seeds_and_gives_byes():
    teams = list(range(1, 7))
    plan = plan_bracket(teams, seed=5, strengths={t: 100 - t for t in teams})
    semis = [m for m in plan if m.stage == "semi"]
    assert {semis[0].team_a, semis[1].team_a} == {1, 2}  # сильнейшие - в разных половинах, с bye
    first = [m for m in plan if m.stage == "r4"]
    assert sorted((m.team_a, m.team_b) for m in first) == [(3, 6), (4, 5)]


async def test_standings_points_penalty_mvp(pool, tmp_path):
    path = str(tmp_path / "arch.db")
    tid = await play_tournament(pool)  # 4 команды: места 1..4
    await StatsService(path, pool).record_tournament(tid)
    season = SeasonService(path, pool, TZ)
    await season.penalize([10], "неявка")
    assert await season.award_mvp(20, "match", "m1", "x")
    assert not await season.award_mvp(21, "match", "m1", "x")  # один MVP на матч
    table = {s.user_id: s.points for s in await season.standings()}
    assert len(table) == 8 and sorted(set(table.values()) - {85 - 20, 85 + 5, 100 + 5}) != []
    assert table[10] == table[11] - 20 and table[20] == table[21] + 5  # штраф и бонус MVP - лично игроку
    assert sorted({table[u] for u in (11, 21, 31, 41)}) == [60, 70, 85, 100]
    async with pool.acquire() as c:
        team_ids = [r["id"] for r in await c.fetch("SELECT id FROM teams")]
    strengths = await season.team_strengths(team_ids)
    assert sorted(strengths.values()) == sorted([table[u] + table[u + 1] for u in (10, 20, 30, 40)])
    line = await season.player_line(20)
    assert line and "квартал" in line


@pytest_asyncio.fixture
async def h(pool):
    hh = Harness(pool)
    yield hh
    assert not hh.errors, [r.getMessage() for r in hh.errors]
    hh.close()


async def test_season_screen_and_seeding_toggle(h, pool):
    await h.press(5, "player05", "season")
    assert "Пока нет очков" in h.last()
    tid = await play_tournament(pool)
    await h.svc.stats.record_tournament(tid)
    await h.press(5, "player05", "season")
    assert "1. @" in h.last() and "<b>100</b>" in h.last()
    await h.press(5, "player05", "season:prev")
    assert "Пока нет очков" in h.last() and "▶️ Текущий сезон" in h.buttons()
    await h.press(ADMIN_ID, "theadmin", "adm:bracket")
    assert any("Посев по рейтингу: вкл" in b for b in h.buttons())
    await h.press(ADMIN_ID, "theadmin", "br:seed:0")
    async with pool.acquire() as c:
        assert await c.fetchval("SELECT value FROM settings WHERE key='seeding'") == "false"
