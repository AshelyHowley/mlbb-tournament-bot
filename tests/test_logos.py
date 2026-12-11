"""Логотипы команд: нормализация картинки, загрузка капитаном, рисование в сетке."""
from io import BytesIO

import pytest
import pytest_asyncio
from PIL import Image

from app.services.bracket_builder import plan_bracket, save_plan
from app.services.bracket_png import active_bracket_png
from app.services.errors import ServiceError
from app.services.logos import LOGO_SIZE, LogoService, normalize
from tests.harness import Harness
from tests.helpers import make_team

pytestmark = pytest.mark.db


def png(w=300, h=200, color=(200, 30, 30)):
    buf = BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="PNG")
    return buf.getvalue()


def test_normalize_makes_square_png():
    out = Image.open(BytesIO(normalize(png())))
    assert out.size == (LOGO_SIZE, LOGO_SIZE) and out.format == "PNG"
    with pytest.raises(ServiceError):
        normalize(b"not an image")


async def test_bracket_draws_logo(pool):
    ids = [await make_team(pool, k, f"Team {k}", size=1) for k in (1, 2)]
    async with pool.acquire() as c:
        tid = await c.fetchval("SELECT id FROM tournaments WHERE status='active'")
        async with c.transaction():
            await save_plan(c, tid, plan_bracket(ids, seed=1))
    plain = await active_bracket_png(pool)
    await LogoService(pool).set(ids[0], normalize(png(color=(0, 200, 0))))
    with_logo = await active_bracket_png(pool)
    assert plain and with_logo and plain != with_logo  # кэш учитывает логотип, картинка перерисована


@pytest_asyncio.fixture
async def h(pool):
    hh = Harness(pool)
    yield hh
    assert not hh.errors, [r.getMessage() for r in hh.errors]
    hh.close()


async def test_captain_uploads_and_deletes_logo(h, pool, monkeypatch):
    team_id = await make_team(pool, 1, "Logo Team", size=2)

    async def fake_download(self, file, destination=None, **kw):
        destination.write(png())
        return destination
    monkeypatch.setattr(type(h.bot), "download", fake_download)
    await h.press(11, "mem0011", "tl:menu")  # участник, не капитан
    assert any("только капитан" in (a.text or "") for a in h.answers())
    await h.press(10, "cap0010", "tl:menu")
    await h.press(10, "cap0010", "tl:up")
    await h.media(10, "cap0010", "photo", "LOGO1")
    assert "Логотип «Logo Team» сохранён" in h.last()
    async with pool.acquire() as c:
        assert await c.fetchval("SELECT length(logo) FROM teams WHERE id=$1", team_id) > 100
    await h.press(10, "cap0010", "tl:del")
    async with pool.acquire() as c:
        assert await c.fetchval("SELECT logo FROM teams WHERE id=$1", team_id) is None
