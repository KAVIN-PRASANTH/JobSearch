"""Company ATS collectors package."""

from collectors.ats.ashby import AshbyCollector
from collectors.ats.dover import DoverCollector
from collectors.ats.greenhouse import GreenhouseCollector
from collectors.ats.lever import LeverCollector
from collectors.ats.portal_ats import PortalATSCollector
from collectors.ats.recruitee import RecruiteeCollector
from collectors.ats.rippling import RipplingCollector
from collectors.ats.smartrecruiters import SmartRecruitersCollector
from collectors.ats.teamtailor import TeamtailorCollector
from collectors.ats.workable import WorkableCollector
from collectors.ats.workday import WorkdayCollector

__all__ = [
    "AshbyCollector",
    "DoverCollector",
    "GreenhouseCollector",
    "LeverCollector",
    "PortalATSCollector",
    "RecruiteeCollector",
    "RipplingCollector",
    "SmartRecruitersCollector",
    "TeamtailorCollector",
    "WorkableCollector",
    "WorkdayCollector",
]
