"""Анкета активного турнира и автоматика регистрации.

Анкета: название, открытие регистрации, старт турнира (закрытие регистрации по умолчанию - за 24 ч до
старта), тип боёв, формат, лимит команд, награды, задания, баны героев. Время вводится по часовому поясу
бота (cfg.timezone, по умолчанию Москва), хранится в UTC.

Автоматика (RegistrationAutomation, проверка раз в 30 с): в момент открытия регистрация открывается, в
момент закрытия - закрывается; каждое из этих действий выполняется один раз (флаги auto_opened /
auto_closed). Ручное переключение админом сильнее автоматики: после него бот это действие не повторяет.
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

from app.repositories import settings as settings_repo
from app.services.errors import ValidationError
from app.services.tournament import clean_name
from app.utils.text import esc

log = logging.getLogger(__name__)

DB_FMT = "%Y-%m-%d %H:%M:%S"
CLOSE_BEFORE_START = timedelta(hours=24)
TEXT_MAX_LEN = 500
RULES_MAX_LEN = 3000
LIMIT_MIN, LIMIT_MAX = 2, 128

BATTLE_TYPES = {"5x5": "5×5", "2x2": "2×2", "1x1": "1×1", "mixed": "Смешанный"}
FORMATS = {
    "standard": "Стандарт: 1/16 — все матчи одновременно (1 ч), дальше по очереди по 30 мин; "
                "все матчи BO1, финал BO3",
}
FORMAT_SHORT = {"standard": "стандарт (BO1, финал BO3)"}

_DT_RE = re.compile(r"^\s*(\d{1,2})[./](\d{1,2})(?:[./](\d{2}|\d{4}))?\s*[ ,]\s*(\d{1,2})[:.](\d{2})\s*$")


# ---- time helpers ---------------------------------------------------------------------------------
def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def to_db(dt: datetime) -> str:
    return dt.strftime(DB_FMT)


def from_db(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    return datetime.strptime(str(value)[:19].replace("T", " "), DB_FMT)


def parse_local(text: str, tz_name: str, now: Optional[datetime] = None) -> datetime:
    """'20.12 18:00', '20.12.2026 18:00', '20.12.26 18:00' (местное время) -> UTC без tzinfo.
    Без года берётся текущий; если дата так уже прошла больше суток назад - следующий."""
    m = _DT_RE.match(text or "")
    if not m:
        raise ValueError("format")
    day, month, year, hour, minute = m.groups()
    tz = ZoneInfo(tz_name)
    now = now or utcnow()
    local_now = now.replace(tzinfo=timezone.utc).astimezone(tz)
    y = int(year) + (2000 if year and len(year) == 2 else 0) if year else local_now.year
    try:
        local = datetime(y, int(month), int(day), int(hour), int(minute), tzinfo=tz)
    except ValueError as e:
        raise ValueError("date") from e
    if not year and local < local_now - timedelta(days=1):
        local = local.replace(year=y + 1)
    return local.astimezone(timezone.utc).replace(tzinfo=None)


def fmt_local(value, tz_name: str) -> str:
    """UTC (строка из базы или datetime) -> '20.12 18:00' по местному времени; другой год - с годом."""
    dt = from_db(value) if isinstance(value, str) or value is None else value
    if dt is None:
        return "—"
    tz = ZoneInfo(tz_name)
    local = dt.replace(tzinfo=timezone.utc).astimezone(tz)
    this_year = utcnow().replace(tzinfo=timezone.utc).astimezone(tz).year
    return local.strftime("%d.%m %H:%M" if local.year == this_year else "%d.%m.%Y %H:%M")


def clean_text(raw: Optional[str], max_len: int = TEXT_MAX_LEN) -> Optional[str]:
    """Награды / задания / баны (до 500 символов), правила (до 3000): пустое - None."""
    text = "\n".join(" ".join(line.split()) for line in (raw or "").strip().splitlines()).strip()
    if not text:
        return None
    if len(text) > max_len:
        raise ValueError("too long")
    return text


def parse_limit(raw: str) -> int:
    raw = (raw or "").strip()
    if not raw.isascii() or not raw.isdigit() or not LIMIT_MIN <= int(raw) <= LIMIT_MAX:
        raise ValueError("limit")
    return int(raw)


# ---- the questionnaire ----------------------------------------------------------------------------
@dataclass(frozen=True)
class Setup:
    name: Optional[str] = None
    reg_open_at: Optional[str] = None     # UTC, DB_FMT
    reg_close_at: Optional[str] = None
    starts_at: Optional[str] = None
    battle_type: Optional[str] = None
    format: Optional[str] = None
    team_limit: Optional[int] = None
    rewards: Optional[str] = None
    tasks: Optional[str] = None
    hero_bans: Optional[str] = None
    rules: Optional[str] = None
    auto_mode: bool = True
    auto_opened: bool = False
    auto_closed: bool = False

    REQUIRED = ("name", "reg_open_at", "starts_at", "reg_close_at", "battle_type", "format", "team_limit")
    FIELDS = REQUIRED + ("rewards", "tasks", "hero_bans", "rules")

    @property
    def missing(self) -> list[str]:
        return [f for f in self.REQUIRED if getattr(self, f) in (None, "")]

    @property
    def complete(self) -> bool:
        return not self.missing

    def to_state(self) -> dict:
        return {f: getattr(self, f) for f in self.FIELDS}

    @classmethod
    def from_state(cls, data: dict) -> "Setup":
        return cls(**{f: data.get(f) for f in cls.FIELDS})

    @classmethod
    def from_row(cls, row) -> "Setup":
        if row is None:
            return cls()
        return cls(**{f: row[f] for f in cls.FIELDS}, auto_mode=bool(row["auto_mode"]),
                   auto_opened=bool(row["auto_opened"]), auto_closed=bool(row["auto_closed"]))


FIELD_TITLES = {
    "name": "Название", "reg_open_at": "Открытие регистрации", "starts_at": "Старт турнира",
    "reg_close_at": "Закрытие регистрации", "battle_type": "Тип боёв", "format": "Формат",
    "team_limit": "Лимит команд", "rewards": "Награды", "tasks": "Задания", "hero_bans": "Баны героев", "rules": "Правила",
}


def check_order(s: Setup) -> None:
    """Открытие < закрытие <= старт. Бросает ValidationError с понятным текстом."""
    o, c, st = from_db(s.reg_open_at), from_db(s.reg_close_at), from_db(s.starts_at)
    if o and c and o >= c:
        raise ValidationError("❌ Регистрация должна открыться раньше, чем закроется.")
    if c and st and c > st:
        raise ValidationError("❌ Регистрация должна закрыться не позже старта турнира.")


def summary(s: Setup, tz: str, teams: Optional[int] = None) -> str:
    """Сводка анкеты (HTML) - для превью и админского экрана регистрации."""
    def v(x):
        return esc(x) if x else "—"
    limit = "—" if not s.team_limit else (f"{teams}/{s.team_limit}" if teams is not None else str(s.team_limit))
    lines = [
        f"🌎 Название: <b>{v(s.name)}</b>",
        f"🦿 Тип боёв: {BATTLE_TYPES.get(s.battle_type or '', '—')}",
        f"📋 Регистрация: {fmt_local(s.reg_open_at, tz)} → {fmt_local(s.reg_close_at, tz)}",
        f"🚀 Старт: {fmt_local(s.starts_at, tz)}",
        f"🎮 Формат: {FORMAT_SHORT.get(s.format or '', '—')}",
        f"👥 Лимит команд: {limit}",
        f"🏆 Награды: {v(s.rewards)}",
        f"🎯 Задания: {v(s.tasks)}",
        f"🚫 Баны героев: {v(s.hero_bans)}",
        f"📜 Правила: {esc(s.rules[:150]) + ('…' if len(s.rules) > 150 else '') if s.rules else '—'}",
    ]
    return "\n".join(lines)


_COLS = ", ".join(Setup.FIELDS) + ", auto_mode, auto_opened, auto_closed"


class SetupService:
    def __init__(self, pool: object):
        self.pool = pool

    async def get(self, conn=None) -> Setup:
        if conn is None:
            async with self.pool.acquire() as c:
                return await self.get(c)
        return Setup.from_row(await conn.fetchrow(f"SELECT {_COLS} FROM tournaments WHERE status = 'active'"))

    async def team_count(self, conn=None) -> int:
        if conn is None:
            async with self.pool.acquire() as c:
                return await self.team_count(c)
        return await conn.fetchval(
            "SELECT count(*) FROM teams WHERE tournament_id = (SELECT id FROM tournaments WHERE status = 'active') "
            "AND waitlisted = 0"
        )

    async def save(self, new: Setup) -> Setup:
        """Записать анкету в активный турнир. Изменённое время закрытия снова «взводит» автозакрытие,
        изменённое время открытия - и автооткрытие, и автозакрытие; остальные поля флагов не трогают."""
        if new.missing:
            raise ValidationError("❌ Заполните: " + ", ".join(FIELD_TITLES[f] for f in new.missing) + ".")
        check_order(new)
        name = clean_name(new.name)
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                old = await self.get(conn)
                reopen = old.reg_open_at != new.reg_open_at
                reclose = reopen or old.reg_close_at != new.reg_close_at  # новое открытие - новый цикл
                await conn.execute(
                    """
                    UPDATE tournaments SET name = $1, reg_open_at = $2, reg_close_at = $3, starts_at = $4,
                           battle_type = $5, format = $6, team_limit = $7, rewards = $8, tasks = $9, hero_bans = $10, rules = $13,
                           auto_opened = CASE WHEN $11 THEN 0 ELSE auto_opened END,
                           auto_closed = CASE WHEN $12 THEN 0 ELSE auto_closed END
                     WHERE status = 'active'
                    """,
                    name, new.reg_open_at, new.reg_close_at, new.starts_at, new.battle_type, new.format,
                    new.team_limit, new.rewards, new.tasks, new.hero_bans, 1 if reopen else 0, 1 if reclose else 0,
                    new.rules,
                )
                if old.starts_at != new.starts_at:  # старт перенесли - чек-ин пойдёт заново по новому времени
                    await conn.execute("UPDATE tournaments SET checkin_opened = 0, checkin_done = 0, countdown_stage = 0, live_done = 0 WHERE status = 'active'")
                    await conn.execute(
                        "UPDATE teams SET checkin_stage = 0 WHERE checkin_at IS NULL "
                        "   AND tournament_id = (SELECT id FROM tournaments WHERE status = 'active')"
                    )
                return await self.get(conn)

    async def set_auto(self, enabled: bool) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE tournaments SET auto_mode = $1 WHERE status = 'active'", 1 if enabled else 0)

    async def manual_set_open(self, value: bool, now: Optional[datetime] = None) -> None:
        """Ручное открытие/закрытие. Сильнее автоматики: открыли вручную - автооткрытия не будет
        (а закрытие по времени останется, если его время ещё не прошло); закрыли вручную - бот сам
        больше не откроет и не закроет."""
        now = now or utcnow()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                s = await self.get(conn)
                close = from_db(s.reg_close_at)
                closed_flag = (not value) or (close is not None and now >= close)
                await settings_repo.set_(conn, "registration_open", "true" if value else "false")
                await conn.execute(
                    "UPDATE tournaments SET auto_opened = 1, auto_closed = $1 WHERE status = 'active'",
                    1 if closed_flag else 0,
                )

    async def tick(self, now: Optional[datetime] = None) -> Optional[str]:
        """Один шаг автоматики. Возвращает 'opened' / 'closed', если состояние регистрации поменялось."""
        now = now or utcnow()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                s = await self.get(conn)
                if not s.auto_mode or not s.complete:
                    return None
                is_open = (await settings_repo.get(conn, "registration_open", "true")) == "true"
                open_at, close_at = from_db(s.reg_open_at), from_db(s.reg_close_at)
                if not s.auto_closed and now >= close_at:
                    await settings_repo.set_(conn, "registration_open", "false")
                    await conn.execute("UPDATE tournaments SET auto_opened = 1, auto_closed = 1 WHERE status = 'active'")
                    return "closed" if is_open else None
                if not s.auto_opened and open_at <= now < close_at:
                    await settings_repo.set_(conn, "registration_open", "true")
                    await conn.execute("UPDATE tournaments SET auto_opened = 1 WHERE status = 'active'")
                    return "opened" if not is_open else None
        return None


def with_start(s: Setup, starts_at: str) -> Setup:
    """Новый старт: закрытие регистрации ставится за 24 ч до него."""
    close = to_db(from_db(starts_at) - CLOSE_BEFORE_START)
    return replace(s, starts_at=starts_at, reg_close_at=close)


class RegistrationAutomation:
    """Фоновая проверка раз в `interval` секунд: регистрация по анкете и чек-ин; пишет главному админу."""

    def __init__(self, setup: SetupService, bot: Bot, admin_id: int, tz: str, interval: float = 30.0, checkin=None,
                 schedule=None, jobs=()):
        self.setup, self.bot, self.admin_id, self.tz, self.interval = setup, bot, admin_id, tz, interval
        self.checkin = checkin  # CheckinService: идёт тем же шагом, что и регистрация
        self.schedule = schedule  # ScheduleService: напоминания о матчах
        self.jobs = list(jobs)  # прочие шаги: async job(now)
        self._task: Optional[asyncio.Task] = None

    async def run_once(self, now: Optional[datetime] = None) -> Optional[str]:
        action = await self.setup.tick(now)
        if action:
            await self._report(action)
        if self.checkin is not None:
            await self.checkin.tick(self.bot, self.admin_id, self.tz, now)
        if self.schedule is not None:
            await self.schedule.tick(self.bot, self.tz, now)
        for job in self.jobs:  # каждый шаг отдельно: ошибка в одном не останавливает остальные
            try:
                await job(now)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("automation job %s failed", getattr(job, "__qualname__", job))
        return action

    async def _report(self, action: str) -> None:
        s = await self.setup.get()
        teams = await self.setup.team_count()
        if action == "opened":
            text = (f"🤖 Регистрация на «{esc(s.name)}» <b>открыта</b> автоматически.\n"
                    f"Закроется {fmt_local(s.reg_close_at, self.tz)}, старт {fmt_local(s.starts_at, self.tz)}.")
        else:
            text = (f"🤖 Регистрация на «{esc(s.name)}» <b>закрыта</b> автоматически.\n"
                    f"👥 Команд: {teams}/{s.team_limit}. Старт {fmt_local(s.starts_at, self.tz)}.")
        try:
            await self.bot.send_message(self.admin_id, text)
        except TelegramAPIError:
            log.warning("could not report registration auto-%s to the admin", action)

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="registration-automation")

    async def _loop(self) -> None:
        while True:
            try:
                action = await self.run_once()
                if action:
                    log.info("registration auto-%s", action)
            except asyncio.CancelledError:
                raise
            except Exception:  # база занята / сеть - попробуем на следующем шаге
                log.exception("registration automation step failed")
            await asyncio.sleep(self.interval)

    async def shutdown(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
