"""Source health and company configuration endpoints."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from typing import Any

from fastapi import APIRouter, Request

from core.engine import JobHunterEngine, load_companies
from models.company import CompanyConfig


router = APIRouter()


@router.get("")
async def get_sources_health(request: Request) -> dict[str, Any]:
    engine: JobHunterEngine = request.app.state.engine
    raw_states = engine.state_manager.get_all()
    companies = await asyncio.to_thread(load_companies, engine.settings.companies_file)

    grouped: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"active": 0, "degraded": 0, "failing": 0, "jobs_fetched": 0}
    )
    for key, info in raw_states.items():
        platform = key.split(":", 1)[0]
        status = info.get("status", "active")
        grouped[platform][status] = grouped[platform].get(status, 0) + 1
        grouped[platform]["jobs_fetched"] += int(info.get("jobs_fetched") or 0)

    platform_health = []
    for platform, counts in sorted(grouped.items()):
        overall = (
            "Rate limited / Failing"
            if counts["failing"] > 0
            else ("Degraded" if counts["degraded"] > 0 else "Active")
        )
        platform_health.append(
            {
                "platform": platform,
                "status": overall,
                "targets_active": counts["active"],
                "targets_degraded": counts["degraded"],
                "targets_failing": counts["failing"],
                "jobs_fetched": counts["jobs_fetched"],
            }
        )

    platform_health.append(
        {
            "platform": "nvidia_api",
            "status": "Active" if engine.nvidia_client.is_configured else "Unconfigured",
            "targets_active": 1 if engine.nvidia_client.is_configured else 0,
            "targets_degraded": 0,
            "targets_failing": 0,
            "jobs_fetched": 0,
        }
    )
    platform_health.append(
        {
            "platform": f"whatsapp_{engine.settings.whatsapp_provider}",
            "status": "Active" if engine.whatsapp_client.is_configured else "Unconfigured",
            "targets_active": 1 if engine.whatsapp_client.is_configured else 0,
            "targets_degraded": 0,
            "targets_failing": 0,
            "jobs_fetched": 0,
        }
    )

    return {
        "platforms": platform_health,
        "companies_count": len(companies),
        "companies": [c.model_dump(mode="json") for c in companies],
    }


@router.post("/companies")
async def add_company(company: CompanyConfig, request: Request) -> dict[str, Any]:
    engine: JobHunterEngine = request.app.state.engine
    companies = await asyncio.to_thread(load_companies, engine.settings.companies_file)
    companies = [
        c
        for c in companies
        if not (c.ats == company.ats and c.board_token.lower() == company.board_token.lower())
    ]
    companies.append(company)
    await engine.file_manager.write_json_atomic(
        engine.settings.companies_file,
        [c.model_dump(mode="json", exclude_none=True) for c in companies],
    )
    return {"total_companies": len(companies), "added": company.model_dump(mode="json")}

