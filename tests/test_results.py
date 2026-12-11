"""Результаты от капитанов: скриншот, подтверждение соперника, спор через админа, автозачёт через 5 минут."""
from datetime import timedelta

import pytest
import pytest_asyncio

from app.handlers.results import results_tick
from app.services.bracket_builder import plan_bracket, save_plan
from app.services.bracket_progress import record_winner
from app.services.tournament_setup import utcnow
from tests.harness import ADMIN_ID, Harness
from tests.helpers import make_team
from tests.test_tournament_setup import fill_setup

pytestmark = pytest.mark.db


@pytest_asyncio.fixture
async def h(pool):
    hh = Harness(pool)
    yield hh
    assert not hh.errors, [r.getMessage() for r in hh.errors]
    hh.close()


async def setup_bracket(h, pool, n=4):
    ids = [await make_team(pool, k, f"Team {k}", size=2) for k in range(1, n + 1)]
    await fill_setup(h.svc)
    async with pool.acquire() as c:
        tid = await c.fetchval("SELECT id FROM tournaments WHERE status='active'")
        async with c.transaction():
            await save_plan(c, tid, plan_bracket(ids, seed=3))
    return ids


async def match(pool, stage="semi"):
    async with pool.acquire() as c:
        return dict(await c.fetchrow(
            "SELECT m.id, m.team_a_id, m.team_b_id, ta.captain_id AS a, tb.captain_id AS b FROM matches m "
            "JOIN teams ta ON ta.id=m.team_a_id JOIN teams tb ON tb.id=m.team_b_id WHERE m.stage_code=$1 ORDER BY m.id LIMIT 1",
            stage))


async def state_of(pool, mid):
    async with pool.acquire() as c:
        m = await c.fetchrow("SELECT status, winner_id FROM matches WHERE id=$1", mid)
        games = [r["winner_id"] for r in await c.fetch("SELECT winner_id FROM match_games WHERE match_id=$1 ORDER BY game_no", mid)]
        rep = await c.fetchval("SELECT status FROM match_reports WHERE match_id=$1 ORDER BY id DESC LIMIT 1", mid)
    return m["status"], m["winner_id"], games, rep


def u(uid):
    return f"cap{uid:04}"


def sent_to(h, uid):
    return [getattr(r, "text", None) or getattr(r, "caption", None) for r in h.tg.requests
            if getattr(r, "chat_id", None) == uid and (getattr(r, "text", None) or getattr(r, "caption", None))]


async def report(h, m, who="a"):
    cap = m[who]
    await h.press(cap, u(cap), f"rs:win:{m['id']}")
    await h.media(cap, u(cap), "photo", "PHOTO1")


async def test_bo1_confirmed_by_opponent(h, pool):
    await setup_bracket(h, pool)
    m = await match(pool)
    await h.press(999, "stranger", f"rs:win:{m['id']}")
    await report(h, m)
    assert "отправлен капитану" in h.last()
    ask = sent_to(h, m["b"])[-1]
    assert "заявляет победу" in ask and "5 минут" in ask
    async with pool.acquire() as c:
        rid = await c.fetchval("SELECT id FROM match_reports WHERE match_id=$1", m["id"])
    await h.press(m["a"], u(m["a"]), f"rs:ok:{rid}")  # победитель не может подтвердить сам себе
    assert (await state_of(pool, m["id"]))[0] != "finished"
    await h.press(m["b"], u(m["b"]), f"rs:ok:{rid}")
    assert await state_of(pool, m["id"]) == ("finished", m["team_a_id"], [m["team_a_id"]], "confirmed")
    assert any("Результат засчитан" in t for t in sent_to(h, m["b"] + 1))  # участник команды тоже знает
    async with pool.acquire() as c:  # победитель прошёл в финал
        assert await c.fetchval("SELECT count(*) FROM matches WHERE stage_code='final' AND $1 IN (team_a_id, team_b_id)",
                                m["team_a_id"]) == 1


async def test_dispute_goes_to_admin(h, pool):
    await setup_bracket(h, pool)
    m = await match(pool)
    await report(h, m)
    async with pool.acquire() as c:
        rid = await c.fetchval("SELECT id FROM match_reports WHERE match_id=$1", m["id"])
    await h.press(m["b"], u(m["b"]), f"rs:no:{rid}")
    assert any("Спор по результату" in t for t in sent_to(h, ADMIN_ID))
    assert (await state_of(pool, m["id"]))[3] == "disputed"
    await h.press(m["a"], u(m["a"]), f"rs:adm:{rid}:{m['team_b_id']}")  # капитан не может решать спор
    assert (await state_of(pool, m["id"]))[0] != "finished"
    await h.press(ADMIN_ID, "theadmin", f"rs:adm:{rid}:{m['team_b_id']}")
    assert await state_of(pool, m["id"]) == ("finished", m["team_b_id"], [m["team_b_id"]], "resolved")
    assert any("решение администратора" in t for t in sent_to(h, m["a"]))


async def test_both_claim_win_is_dispute(h, pool):
    await setup_bracket(h, pool)
    m = await match(pool)
    await report(h, m, "a")
    await report(h, m, "b")
    assert any("Спор передан" in t for t in sent_to(h, m["b"]))
    async with pool.acquire() as c:
        assert [r["status"] for r in await c.fetch("SELECT status FROM match_reports WHERE match_id=$1", m["id"])] == ["disputed"] * 2


async def test_silence_means_consent_after_5_minutes(h, pool):
    await setup_bracket(h, pool)
    m = await match(pool)
    await report(h, m)
    assert await results_tick(h.bot, h.svc, utcnow() + timedelta(minutes=4)) == 0
    assert await results_tick(h.bot, h.svc, utcnow() + timedelta(minutes=5, seconds=1)) == 1
    assert await state_of(pool, m["id"]) == ("finished", m["team_a_id"], [m["team_a_id"]], "auto")
    assert any("Засчитано без подтверждения" in t for t in sent_to(h, ADMIN_ID))
    assert any("не ответил за 5 минут" in t for t in sent_to(h, m["b"]))


async def test_final_bo3_score_and_games(h, pool):
    ids = await setup_bracket(h, pool, 2)
    m = await match(pool, "final")
    await h.press(m["a"], u(m["a"]), f"rs:win:{m['id']}")
    assert "2:1" in str(h.tg.requests[-1].reply_markup)
    await h.press(m["a"], u(m["a"]), f"rs:sc:{m['id']}:1")
    await h.media(m["a"], u(m["a"]), "photo", "PHOTO2")
    async with pool.acquire() as c:
        rid = await c.fetchval("SELECT id FROM match_reports WHERE match_id=$1", m["id"])
    await h.press(m["b"], u(m["b"]), f"rs:ok:{rid}")
    a, b = m["team_a_id"], m["team_b_id"]
    assert await state_of(pool, m["id"]) == ("finished", a, [a, b, a], "confirmed")


async def test_admin_already_set_result_cancels_report(h, pool):
    await setup_bracket(h, pool)
    m = await match(pool)
    await report(h, m)
    async with pool.acquire() as c:
        async with c.transaction():
            await record_winner(c, m["id"], m["team_b_id"])
        rid = await c.fetchval("SELECT id FROM match_reports WHERE match_id=$1", m["id"])
    await h.press(m["b"], u(m["b"]), f"rs:ok:{rid}")
    st = await state_of(pool, m["id"])
    assert st[1] == m["team_b_id"] and st[3] == "cancelled"


async def test_my_match_button_for_captain(h, pool):
    await setup_bracket(h, pool)
    m = await match(pool)
    await h.say(m["a"], u(m["a"]), "/start")
    assert "🎮 Мой матч" in h.buttons()
    await h.press(m["a"], u(m["a"]), "mm:show")
    assert "Мой матч" in h.last() and "Примерно в" in h.last()


# ------------------------------------------------------------------ no-show (technical defeat)
async def _late(h, pool, minutes=11):
    """Сдвинуть старт так, чтобы матч первого раунда начался `minutes` минут назад."""
    from app.services.tournament_setup import to_db
    async with pool.acquire() as c:
        await c.execute("UPDATE tournaments SET starts_at=$1 WHERE status='active'",
                        to_db(utcnow() - timedelta(minutes=minutes)))


async def test_noshow_countdown_gives_tech_win(h, pool):
    await setup_bracket(h, pool)
    m = await match(pool)
    await h.press(m["a"], u(m["a"]), f"ns:claim:{m['id']}")  # матч ещё не начался
    assert any("10 минут" in (a.text or "") for a in h.answers())
    await _late(h, pool)
    await h.press(m["a"], u(m["a"]), f"ns:claim:{m['id']}")
    assert any("Мы здесь" in str(getattr(r, "reply_markup", "")) for r in h.tg.requests if getattr(r, "chat_id", None) == m["b"])
    assert any("Неявка" in t for t in sent_to(h, ADMIN_ID))
    assert await results_tick(h.bot, h.svc, utcnow() + timedelta(minutes=1)) == 0
    assert await results_tick(h.bot, h.svc, utcnow() + timedelta(minutes=2, seconds=1)) == 1
    assert await state_of(pool, m["id"]) == ("finished", m["team_a_id"], [m["team_a_id"]], "techwin")
    assert any("техническое поражение" in t for t in sent_to(h, m["b"]))


async def test_noshow_cancelled_by_opponent_or_admin(h, pool):
    await setup_bracket(h, pool)
    m = await match(pool)
    await _late(h, pool)
    await h.press(m["a"], u(m["a"]), f"ns:claim:{m['id']}")
    async with pool.acquire() as c:
        rid = await c.fetchval("SELECT id FROM match_reports WHERE match_id=$1", m["id"])
    await h.press(m["a"], u(m["a"]), f"ns:here:{rid}")  # заявитель не может отменить за соперника
    assert (await state_of(pool, m["id"]))[3] == "noshow"
    await h.press(m["b"], u(m["b"]), f"ns:here:{rid}")
    assert (await state_of(pool, m["id"]))[3] == "cancelled"
    assert await results_tick(h.bot, h.svc, utcnow() + timedelta(minutes=3)) == 0
    # второй раз - админ засчитывает сразу
    await h.press(m["a"], u(m["a"]), f"ns:claim:{m['id']}")
    async with pool.acquire() as c:
        rid = await c.fetchval("SELECT max(id) FROM match_reports WHERE match_id=$1", m["id"])
    await h.press(ADMIN_ID, "theadmin", f"ns:adm:force:{rid}")
    assert (await state_of(pool, m["id"]))[0] == "finished"
