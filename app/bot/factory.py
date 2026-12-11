from __future__ import annotations

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.base import BaseStorage
from aiogram.fsm.storage.memory import MemoryStorage, SimpleEventIsolation

from app.bot.context import Services
from app.config import Config
from app.handlers import (
    admin_broadcast,
    admin_checks,
    admin_deputies,
    admin_history,
    admin_notify,
    admin_panel,
    admin_setup,
    checkin,
    schedule,
    results,
    logo,
    profile,
    season as season_h,
    mvp,
    predictions,
    shop,
    waitlist,
    agents,
    hall,
    cards as cards_h,
    banner,
    events as events_h,
    streamer,
    support,
    audit,
    contact,
    fallback,
    registration,
    reply_menu,
    reviews,
    start,
    team,
)
from app.middlewares.access import AccessMiddleware
from app.middlewares.core import GroupActivityMiddleware, GroupCommandMiddleware, StaffAuditMiddleware, UserTrackMiddleware
from app.middlewares.throttle import ThrottleMiddleware
from app.services.admin import AdminService
from app.services.broadcast import BroadcastService
from app.services.deputy import DeputyService
from app.services.participant_check import ParticipantCheckService
from app.services.player_archive import PlayerArchive, archive_path_for
from app.services.registration import RegistrationService
from app.services.result_notify import ResultNotifyService
from app.services.roles import RoleService
from app.services.series import SeriesService
from app.services.subscription import SubscriptionService
from app.services.team import TeamService
from app.services.tournament import TournamentService
from app.services.tournament_setup import SetupService
from app.services.checkin import CheckinService
from app.services.schedule import ScheduleService
from app.services.results import ResultsService
from app.services.logos import LogoService
from app.services.stats import StatsService
from app.services.season import SeasonService
from app.services.mvp import MvpService
from app.services.coins import CoinService
from app.services.predictions import PredictionService
from app.services.shop import ShopService
from app.services.waitlist import WaitlistService
from app.services.agents import AgentService
from app.services.hall import HallService
from app.services.countdown import CountdownService
from app.services.events import EventsService
from app.services.summary import SummaryService
from app.services.support import SupportService
from app.services.audit import AuditService


def build_bot(cfg: Config) -> Bot:
    return Bot(cfg.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True))


def build_services(cfg: Config, pool: object, bot: Bot) -> Services:
    sub = SubscriptionService(bot, cfg.channel_id, cfg.chat_id)
    admin, setup = AdminService(pool), SetupService(pool)
    season = SeasonService(archive_path_for(cfg.database_url), pool, cfg.timezone)
    schedule, coins = ScheduleService(pool, setup), CoinService(pool, cfg.timezone)
    team, reg = TeamService(pool), RegistrationService(pool)
    roles = RoleService(pool, cfg)
    return Services(
        cfg=cfg,
        reg=reg,
        admin=admin,
        sub=sub,
        bc=BroadcastService(pool, bot),
        team=team,
        bot=bot,
        series=SeriesService(pool, bot),
        tournaments=TournamentService(pool),
        deputies=DeputyService(pool),
        result_notify=ResultNotifyService(pool, bot),
        roles=roles,
        archive=PlayerArchive(archive_path_for(cfg.database_url)),
        check=ParticipantCheckService(pool, bot, sub),
        setup=setup,
        checkin=CheckinService(pool, setup, admin, season),
        schedule=schedule,
        results=ResultsService(pool, setup, cfg.timezone),
        logos=LogoService(pool),
        stats=StatsService(archive_path_for(cfg.database_url), pool),
        season=season,
        mvp=MvpService(pool, season),
        coins=coins,
        predictions=PredictionService(pool, schedule, coins),
        shop=ShopService(pool, coins, cfg.timezone),
        waitlist=WaitlistService(pool, team),
        agents=AgentService(pool),
        countdown=CountdownService(pool, setup, schedule, reg, cfg.timezone),
        events=EventsService(pool, setup, reg),
        summary=SummaryService(pool, archive_path_for(cfg.database_url)),
        support=SupportService(pool),
        audit=AuditService(pool, roles, cfg),
        hall=HallService(archive_path_for(cfg.database_url), pool, cfg.timezone),
    )


def build_dispatcher(svc: Services, pool: object, storage: BaseStorage | None = None) -> Dispatcher:
    # SimpleEventIsolation serialises updates per (chat, user) *before* the FSM state is read, so a
    # double-tap on "confirm" can never run two handlers against the same state.
    dp = Dispatcher(storage=storage or MemoryStorage(), events_isolation=SimpleEventIsolation(), svc=svc)
    # registered after aiogram's own UserContext/FSM middlewares, so event_from_user is available
    # The access gate goes first: nothing below it (DB tracking, filters, handlers) runs for a denied user.
    dp.update.outer_middleware(GroupActivityMiddleware(svc.shop, svc.cfg))  # до доступа: группы бот только считает
    dp.update.outer_middleware(GroupCommandMiddleware())  # /bind_support в группе
    dp.update.outer_middleware(AccessMiddleware(svc.cfg))
    dp.update.outer_middleware(ThrottleMiddleware(svc.roles))  # flood limit before any DB write
    dp.update.outer_middleware(UserTrackMiddleware(pool))
    dp.update.outer_middleware(StaffAuditMiddleware(svc.audit))  # журнал действий персонала
    # order matters: deep-link /start (team) before plain /start & menu, admin routers gate themselves
    # (IsStaff, or IsAdmin for deputy management), fallback last
    for r in (
        reply_menu.router, mvp.router, shop.router, team.router, start.router, reviews.router, checkin.router, schedule.router, results.router, logo.router, profile.router, season_h.router, predictions.router, agents.router, hall.router, cards_h.router, banner.router, events_h.router, streamer.router, support.router, audit.router, waitlist.router, admin_setup.router, admin_panel.router, admin_notify.router,
        admin_deputies.router, admin_history.router, admin_broadcast.router, admin_checks.router, contact.router, registration.router, fallback.router,
    ):
        dp.include_router(r)
    return dp
