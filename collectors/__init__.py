"""Job collectors package."""

from collectors.aggregators import (
    AdzunaCollector,
    CodingChallengesCollector,
    HasJobCollector,
    HimalayasCollector,
    JobicyCollector,
    JoobleCollector,
    RemoteOKCollector,
    RemotiveCollector,
    UnstopCollector,
    WeWorkRemotelyCollector,
)
from collectors.ats import (
    AshbyCollector,
    GreenhouseCollector,
    LeverCollector,
    PortalATSCollector,
    RecruiteeCollector,
    RipplingCollector,
    SmartRecruitersCollector,
    WorkableCollector,
    WorkdayCollector,
)
from collectors.base import BaseCollector, CollectionOutcome
from collectors.custom import HTMLCareerScraper, PlaywrightCareerScraper
from collectors.portals import EmailAlertCollector, JobSpyCollector, TelegramChannelsCollector

__all__ = [
    "AdzunaCollector",
    "AshbyCollector",
    "BaseCollector",
    "CodingChallengesCollector",
    "CollectionOutcome",
    "EmailAlertCollector",
    "GreenhouseCollector",
    "HTMLCareerScraper",
    "HasJobCollector",
    "HimalayasCollector",
    "JobSpyCollector",
    "JobicyCollector",
    "JoobleCollector",
    "LeverCollector",
    "PlaywrightCareerScraper",
    "PortalATSCollector",
    "RecruiteeCollector",
    "RemoteOKCollector",
    "RemotiveCollector",
    "RipplingCollector",
    "SmartRecruitersCollector",
    "TelegramChannelsCollector",
    "UnstopCollector",
    "WeWorkRemotelyCollector",
    "WorkableCollector",
    "WorkdayCollector",
]
