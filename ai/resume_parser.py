"""Resume PDF extraction, PII redaction, and structured profile generation."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from pathlib import Path

import pymupdf

from ai.nvidia_client import NvidiaAIClient
from models.candidate import CandidateProfile
from storage.file_manager import FileManager


logger = logging.getLogger("job_hunter.ai.resume_parser")

_PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{3,5}\)?[\s.-]?)?\d{3,5}[\s.-]?\d{4,5}(?!\d)"
)


def redact_pii(text: str) -> str:
    """Remove personal contact info (emails and phone numbers) before external AI calls."""
    cleaned = _EMAIL_RE.sub("[REDACTED_EMAIL]", text)
    cleaned = _PHONE_RE.sub("[REDACTED_PHONE]", cleaned)
    return cleaned


def extract_text_from_pdf(pdf_path: Path) -> str:
    """Extract plain text from all pages of a PDF resume using PyMuPDF."""
    if not pdf_path.exists():
        raise FileNotFoundError(f"Resume PDF not found: {pdf_path}")
    chunks: list[str] = []
    with pymupdf.open(pdf_path) as doc:
        for page in doc:
            chunks.append(page.get_text("text"))
    return "\n".join(chunks).strip()


class ResumeParser:
    """Extracts PII-redacted candidate profile from PDF and caches it locally."""

    def __init__(
        self,
        *,
        nvidia_client: NvidiaAIClient,
        file_manager: FileManager | None = None,
    ) -> None:
        self.nvidia_client = nvidia_client
        self.file_manager = file_manager or FileManager()

    def load_cached_profile(self, profile_path: Path) -> CandidateProfile | None:
        """Load previously parsed candidate_profile.json if present."""
        data = self.file_manager.read_json(profile_path, default=None)
        if not isinstance(data, dict):
            return None
        try:
            return CandidateProfile.model_validate(data)
        except Exception as exc:
            logger.warning("Invalid cached candidate profile at %s: %s", profile_path, exc)
            return None

    async def parse_and_save(
        self,
        *,
        pdf_path: Path,
        output_path: Path,
        force: bool = False,
    ) -> CandidateProfile:
        """Parse resume PDF once (or on force=True), redact PII, and persist profile."""
        if not force:
            cached = self.load_cached_profile(output_path)
            if cached is not None:
                return cached

        raw_text = extract_text_from_pdf(pdf_path)
        redacted_text = redact_pii(raw_text)

        prompt_path = _PROMPTS_DIR / "resume_parser.txt"
        system_prompt = prompt_path.read_text(encoding="utf-8")

        profile = await self.nvidia_client.complete_json(
            system_prompt=system_prompt,
            user_prompt=f"Resume text:\n\n{redacted_text}",
            response_model=CandidateProfile,
            temperature=0.0,
            max_tokens=2000,
        )
        profile.pii_redacted = True
        profile.source_resume = pdf_path.name
        profile.extracted_at = datetime.now(timezone.utc)

        await self.file_manager.write_json_atomic(
            output_path, profile.model_dump(mode="json")
        )
        logger.info("Saved structured candidate profile to %s", output_path)
        return profile
