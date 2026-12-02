"""Permitted ATS application form autofill helper (always pauses before submit)."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path


logger = logging.getLogger("job_hunter.applications.form_filler")


@dataclass
class ApplicantContactDetails:
    """User-supplied local contact details used only for permitted form autofill."""

    full_name: str
    email: str
    phone: str = ""
    linkedin_url: str = ""
    github_url: str = ""
    portfolio_url: str = ""
    location: str = "Bengaluru, India"


@dataclass
class AutofillResult:
    """Summary of what fields were prefilled and what requires human review."""

    opened_url: str
    filled_fields: list[str] = field(default_factory=list)
    resume_uploaded: bool = False
    captcha_detected: bool = False
    requires_human_review: bool = True
    error: str | None = None


class PermittedFormFiller:
    """Opens supported official ATS apply forms and pre-populates basic fields.

    Safety policy (Section 12):
    - Never bypasses CAPTCHAs or anti-bot gates.
    - Never checks legal declarations or submits applications automatically.
    - Leaves the browser open (or exits cleanly in headless tests) for human review.
    """

    SUPPORTED_ATS_HOSTS = (
        "boards.greenhouse.io",
        "job-boards.greenhouse.io",
        "jobs.lever.co",
        "jobs.ashbyhq.com",
        "jobs.smartrecruiters.com",
    )

    def is_supported_url(self, url: str) -> bool:
        low = url.lower()
        return any(host in low for host in self.SUPPORTED_ATS_HOSTS)

    async def prefill(
        self,
        *,
        apply_url: str,
        contact: ApplicantContactDetails,
        resume_path: Path | None = None,
        headless: bool = False,
        keep_open_seconds: float = 0.0,
    ) -> AutofillResult:
        """Open a supported ATS apply form, prefill contact/resume, and pause for human review."""
        if not self.is_supported_url(apply_url):
            return AutofillResult(
                opened_url=apply_url,
                error="URL is not a supported official ATS form for autofill.",
            )

        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            return AutofillResult(
                opened_url=apply_url,
                error=f"Playwright unavailable: {exc}",
            )

        filled: list[str] = []
        resume_uploaded = False
        captcha_detected = False

        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=headless)
                page = await browser.new_page()
                await page.goto(apply_url, wait_until="domcontentloaded", timeout=30000)

                html_lower = (await page.content()).lower()
                if any(
                    marker in html_lower
                    for marker in ("recaptcha", "hcaptcha", "turnstile", "g-recaptcha")
                ):
                    captcha_detected = True
                    return AutofillResult(
                        opened_url=apply_url,
                        captcha_detected=True,
                        error="CAPTCHA detected; manual completion required.",
                    )

                first_name, *rest = contact.full_name.strip().split()
                last_name = " ".join(rest)

                field_candidates: list[tuple[str, str, str]] = [
                    ("full_name", 'input[name="name"], input[autocomplete="name"]', contact.full_name),
                    ("first_name", 'input[name*="first_name" i], input[id*="first_name" i]', first_name),
                    ("last_name", 'input[name*="last_name" i], input[id*="last_name" i]', last_name),
                    ("email", 'input[type="email"], input[name*="email" i]', contact.email),
                    ("phone", 'input[type="tel"], input[name*="phone" i]', contact.phone),
                    ("linkedin", 'input[name*="linkedin" i], input[placeholder*="linkedin" i]', contact.linkedin_url),
                    ("github", 'input[name*="github" i], input[placeholder*="github" i]', contact.github_url),
                ]

                for label, selector, val in field_candidates:
                    if not val:
                        continue
                    locator = page.locator(selector).first
                    if await locator.count() > 0 and await locator.is_visible():
                        await locator.fill(val)
                        filled.append(label)

                if resume_path and resume_path.exists():
                    file_input = page.locator('input[type="file"]').first
                    if await file_input.count() > 0:
                        await file_input.set_input_files(str(resume_path))
                        resume_uploaded = True

                if keep_open_seconds > 0 and not headless:
                    await page.wait_for_timeout(int(keep_open_seconds * 1000))

                await browser.close()
        except Exception as exc:
            logger.warning("Form autofill stopped for %s: %s", apply_url, exc)
            return AutofillResult(
                opened_url=apply_url,
                filled_fields=filled,
                resume_uploaded=resume_uploaded,
                captcha_detected=captcha_detected,
                error=str(exc),
            )

        return AutofillResult(
            opened_url=apply_url,
            filled_fields=filled,
            resume_uploaded=resume_uploaded,
            captcha_detected=captcha_detected,
            requires_human_review=True,
        )

