"""Карточки-картинки (тестовая версия, фон временный - градиент): «Матч дня», «Победитель турнира», карточка команды."""
from __future__ import annotations

from io import BytesIO
from typing import Optional, Sequence

from PIL import Image, ImageDraw

from app.services.bracket_image import GOLD, TXT, TXT_DIM, _fit, _font
from app.services.logos import round_logo

W, H = 1280, 720
TOP, BOTTOM = (18, 22, 40), (52, 22, 70)
ACCENT_A, ACCENT_B = (64, 156, 255), (255, 84, 96)


def _canvas() -> tuple[Image.Image, ImageDraw.ImageDraw]:
    img = Image.new("RGB", (W, H), TOP)
    d = ImageDraw.Draw(img)
    for y in range(H):  # вертикальный градиент - временный фон, пока нет дизайна
        t = y / (H - 1)
        d.line([(0, y), (W, y)], fill=tuple(round(TOP[i] + (BOTTOM[i] - TOP[i]) * t) for i in range(3)))
    d.rectangle([0, 0, W, 8], fill=GOLD)
    d.rectangle([0, H - 8, W, H], fill=GOLD)
    return img, d


def _emblem(img: Image.Image, d: ImageDraw.ImageDraw, logo: Optional[bytes], name: str, cx: int, cy: int,
            size: int, color) -> None:
    icon = round_logo(logo, size) if logo else None
    if icon is not None:
        img.paste(icon, (cx - size // 2, cy - size // 2), icon)
        return
    d.ellipse([cx - size // 2, cy - size // 2, cx + size // 2, cy + size // 2], fill=color)
    letter = (name.strip()[:1] or "?").upper()
    d.text((cx, cy), letter, fill=(255, 255, 255), font=_font(size // 2, bold=True), anchor="mm")


def _png(img: Image.Image) -> bytes:
    buf = BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def match_card(team_a: str, team_b: str, stage: str, when: str, tournament: str,
               logo_a: Optional[bytes] = None, logo_b: Optional[bytes] = None) -> bytes:
    img, d = _canvas()
    d.text((W // 2, 60), "МАТЧ ДНЯ", fill=GOLD, font=_font(56, bold=True), anchor="mt")
    d.text((W // 2, 130), _fit(f"{tournament} · {stage}", _font(30), W - 120), fill=TXT_DIM, font=_font(30), anchor="mt")
    _emblem(img, d, logo_a, team_a, 320, 360, 220, ACCENT_A)
    _emblem(img, d, logo_b, team_b, W - 320, 360, 220, ACCENT_B)
    d.text((W // 2, 360), "VS", fill=TXT, font=_font(96, bold=True), anchor="mm")
    f = _font(40, bold=True)
    d.text((320, 510), _fit(team_a, f, 460), fill=TXT, font=f, anchor="mt")
    d.text((W - 320, 510), _fit(team_b, f, 460), fill=TXT, font=f, anchor="mt")
    if when:
        d.text((W // 2, 630), when, fill=GOLD, font=_font(36, bold=True), anchor="mt")
    return _png(img)


def winner_card(team: str, tournament: str, roster: Sequence[str], prize: Optional[str] = None,
                logo: Optional[bytes] = None) -> bytes:
    img, d = _canvas()
    d.text((W // 2, 50), "ПОБЕДИТЕЛЬ ТУРНИРА", fill=GOLD, font=_font(54, bold=True), anchor="mt")
    d.text((W // 2, 120), _fit(tournament, _font(32), W - 120), fill=TXT_DIM, font=_font(32), anchor="mt")
    _emblem(img, d, logo, team, W // 2, 300, 220, GOLD)
    d.text((W // 2, 440), _fit(team, _font(60, bold=True), W - 100), fill=TXT,
           font=_font(60, bold=True), anchor="mt")
    if roster:
        d.text((W // 2, 530), _fit(" · ".join(roster), _font(30), W - 100), fill=TXT, font=_font(30), anchor="mt")
    if prize:
        d.text((W // 2, 610), _fit(f"Приз: {prize}", _font(34, bold=True), W - 100), fill=GOLD,
               font=_font(34, bold=True), anchor="mt")
    return _png(img)


def team_card(team: str, members: Sequence[tuple[str, str, int]], tournament: str,
              logo: Optional[bytes] = None) -> bytes:
    """members: (имя, роль/статус, звёзды)."""
    img, d = _canvas()
    _emblem(img, d, logo, team, 190, 200, 220, ACCENT_A)
    d.text((340, 120), _fit(team, _font(64, bold=True), W - 380), fill=TXT, font=_font(64, bold=True), anchor="lt")
    d.text((340, 210), _fit(tournament, _font(30), W - 380), fill=TXT_DIM, font=_font(30), anchor="lt")
    total = sum(m[2] for m in members)
    d.text((340, 260), f"Игроков: {len(members)} · звёзд: {total}", fill=GOLD,
           font=_font(30, bold=True), anchor="lt")
    y = 360
    for name, role, stars in members[:6]:
        d.rounded_rectangle([80, y, W - 80, y + 52], radius=12, fill=(40, 44, 66))
        d.text((110, y + 26), _fit(name, _font(30, bold=True), 620), fill=TXT, font=_font(30, bold=True), anchor="lm")
        d.text((760, y + 26), _fit(role, _font(28), 280), fill=TXT_DIM, font=_font(28), anchor="lm")
        d.text((W - 110, y + 26), f"{stars}", fill=GOLD, font=_font(30, bold=True), anchor="rm")
        y += 60
    return _png(img)
