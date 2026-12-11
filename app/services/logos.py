"""Логотипы команд: капитан присылает картинку, бот обрезает её до квадрата 128×128 и хранит PNG в teams.logo."""
from __future__ import annotations

from io import BytesIO
from typing import Optional

from PIL import Image, ImageDraw, ImageOps

from app.services.errors import ServiceError

LOGO_SIZE = 128
MAX_INPUT = 10 * 1024 * 1024


def normalize(raw: bytes) -> bytes:
    """Любая картинка -> квадрат 128×128 PNG (центр). Не картинка - ServiceError."""
    if not raw or len(raw) > MAX_INPUT:
        raise ServiceError("❌ Картинка слишком большая (до 10 МБ).")
    try:
        img = Image.open(BytesIO(raw))
        img.load()
    except Exception as e:
        raise ServiceError("❌ Не удалось открыть картинку. Пришлите логотип как фото.") from e
    img = ImageOps.exif_transpose(img).convert("RGBA")
    img = ImageOps.fit(img, (LOGO_SIZE, LOGO_SIZE), Image.LANCZOS)
    buf = BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def round_logo(png: bytes, size: int) -> Optional[Image.Image]:
    """Круглая версия логотипа размера size×size (RGBA) для рисования в сетке."""
    try:
        img = Image.open(BytesIO(png)).convert("RGBA").resize((size, size), Image.LANCZOS)
    except Exception:
        return None
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, size - 1, size - 1], fill=255)
    img.putalpha(mask)
    return img


class LogoService:
    def __init__(self, pool: object):
        self.pool = pool

    async def team_of_captain(self, user_id: int) -> Optional[dict]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT id, name, logo FROM teams WHERE captain_id = $1 "
                "   AND tournament_id = (SELECT id FROM tournaments WHERE status = 'active')", user_id)
        return dict(row) if row else None

    async def set(self, team_id: int, png: Optional[bytes]) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE teams SET logo = $1 WHERE id = $2", png, team_id)

    async def active_logos(self) -> dict[str, bytes]:
        """Название команды -> PNG для активного турнира."""
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT name, logo FROM teams WHERE logo IS NOT NULL "
                "   AND tournament_id = (SELECT id FROM tournaments WHERE status = 'active')")
        return {r["name"]: bytes(r["logo"]) for r in rows}
