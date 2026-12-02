"""Unit tests for Company Discovery Engine."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from discovery import ATSDetector, CompanyFinder


@pytest.mark.asyncio
async def test_company_finder_discovers_and_verifies_ats_before_saving(tmp_path: Path) -> None:
    companies_file = tmp_path / "companies.json"
    companies_file.write_text("[]", encoding="utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == "https://acme.ai" or url == "https://acme.ai/":
            return httpx.Response(
                200,
                text='<html><body><a href="https://acme.ai/careers">Careers</a></body></html>',
            )
        if url == "https://acme.ai/careers":
            return httpx.Response(
                200,
                text='<iframe src="https://boards.greenhouse.io/embed/job_board?for=acmeai"></iframe>',
            )
        if "boards-api.greenhouse.io/v1/boards/acmeai/jobs" in url:
            return httpx.Response(200, json={"jobs": [{"id": 1, "title": "AI Engineer"}]})
        return httpx.Response(404)

    finder = CompanyFinder(ats_detector=ATSDetector())
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        added = await finder.discover_and_update(
            seed_urls=["https://acme.ai"],
            companies_file=companies_file,
            client=client,
        )

    assert len(added) == 1
    assert added[0].ats == "greenhouse"
    assert added[0].board_token == "acmeai"
    saved = json.loads(companies_file.read_text(encoding="utf-8"))
    assert len(saved) == 1 and saved[0]["board_token"] == "acmeai"

