"""Application history and search preference endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from applications import ApplicationTracker
from core.engine import JobHunterEngine, load_preferences
from models.preferences import SearchPreferences


router = APIRouter()


@router.get("")
async def list_applications(request: Request) -> dict[str, Any]:
    engine: JobHunterEngine = request.app.state.engine
    tracker = ApplicationTracker(engine.repository)
    items = [r.model_dump(mode="json") for r in tracker.list_all()]
    return {"total": len(items), "items": items}


@router.get("/preferences")
async def get_preferences(request: Request) -> dict[str, Any]:
    engine: JobHunterEngine = request.app.state.engine
    prefs = load_preferences(engine.settings.preferences_file)
    return prefs.model_dump(mode="json")


@router.put("/preferences")
async def update_preferences(
    prefs: SearchPreferences, request: Request
) -> dict[str, Any]:
    engine: JobHunterEngine = request.app.state.engine
    await engine.file_manager.write_json_atomic(
        engine.settings.preferences_file, prefs.model_dump(mode="json")
    )
    return prefs.model_dump(mode="json")

