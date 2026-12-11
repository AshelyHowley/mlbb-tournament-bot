from __future__ import annotations

from dataclasses import dataclass

from aiogram import Bot

from app.config import Config
from app.services.admin import AdminService
from app.services.broadcast import BroadcastService
from app.services.deputy import DeputyService
from app.services.participant_check import ParticipantCheckService
from app.services.player_archive import PlayerArchive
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


@dataclass
class Services:
    cfg: Config
    reg: RegistrationService
    admin: AdminService
    sub: SubscriptionService
    bc: BroadcastService
    team: TeamService
    bot: Bot
    series: SeriesService
    tournaments: TournamentService
    deputies: DeputyService
    result_notify: ResultNotifyService
    roles: RoleService
    archive: PlayerArchive
    check: ParticipantCheckService
    setup: SetupService
    checkin: CheckinService
    schedule: ScheduleService
    results: ResultsService
    logos: LogoService
    stats: StatsService
    season: SeasonService
    mvp: MvpService
    coins: CoinService
    predictions: PredictionService
    shop: ShopService
    waitlist: WaitlistService
    agents: AgentService
    hall: HallService
    countdown: CountdownService
    events: EventsService
    summary: SummaryService
    support: SupportService
    audit: AuditService

    async def invite_link(self, token: str) -> str:
        me = await self.bot.me()  # cached by aiogram after the first call
        return f"https://t.me/{me.username}?start=team_{token}"

    async def captain_link(self, token: str) -> str:
        me = await self.bot.me()
        return f"https://t.me/{me.username}?start=captain_{token}"
