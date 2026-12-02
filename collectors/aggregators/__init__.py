"""Aggregated job API collectors package."""

from collectors.aggregators.adzuna import AdzunaCollector
from collectors.aggregators.coding_challenges import CodingChallengesCollector
from collectors.aggregators.hasjob import HasJobCollector
from collectors.aggregators.himalayas import HimalayasCollector
from collectors.aggregators.hn_hiring import HNHiringCollector
from collectors.aggregators.jobicy import JobicyCollector
from collectors.aggregators.jooble import JoobleCollector
from collectors.aggregators.python_org import PythonOrgCollector
from collectors.aggregators.remoteok import RemoteOKCollector
from collectors.aggregators.remotive import RemotiveCollector
from collectors.aggregators.unstop import UnstopCollector
from collectors.aggregators.weworkremotely import WeWorkRemotelyCollector
from collectors.aggregators.workingnomads import WorkingNomadsCollector

__all__ = [
    "AdzunaCollector",
    "CodingChallengesCollector",
    "HasJobCollector",
    "HimalayasCollector",
    "HNHiringCollector",
    "JobicyCollector",
    "JoobleCollector",
    "PythonOrgCollector",
    "RemoteOKCollector",
    "RemotiveCollector",
    "UnstopCollector",
    "WeWorkRemotelyCollector",
    "WorkingNomadsCollector",
]

