"""Data normalization engine converting raw payloads into unified JobRecord items."""

from __future__ import annotations

import hashlib
import html
import re
from datetime import datetime, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from dateutil import parser as dateutil_parser

from models.job import JobRecord, RawJob


_SKILL_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Python", re.compile(r"\bpython\b", re.IGNORECASE)),
    ("FastAPI", re.compile(r"\bfastapi\b", re.IGNORECASE)),
    ("Django", re.compile(r"\bdjango\b", re.IGNORECASE)),
    ("Flask", re.compile(r"\bflask\b", re.IGNORECASE)),
    ("Pydantic", re.compile(r"\bpydantic\b", re.IGNORECASE)),
    ("asyncio", re.compile(r"\basyncio\b", re.IGNORECASE)),
    ("SQL", re.compile(r"\bsql\b", re.IGNORECASE)),
    ("PostgreSQL", re.compile(r"\bpostgre(?:s|sql)\b", re.IGNORECASE)),
    ("Redis", re.compile(r"\bredis\b", re.IGNORECASE)),
    ("MongoDB", re.compile(r"\bmongodb\b", re.IGNORECASE)),
    ("Docker", re.compile(r"\bdocker\b", re.IGNORECASE)),
    ("Kubernetes", re.compile(r"\bkubernetes|\bk8s\b", re.IGNORECASE)),
    ("AWS", re.compile(r"\baws\b|amazon web services", re.IGNORECASE)),
    ("GCP", re.compile(r"\bgcp\b|google cloud", re.IGNORECASE)),
    ("Azure", re.compile(r"\bazure\b", re.IGNORECASE)),
    ("PyTorch", re.compile(r"\bpytorch\b", re.IGNORECASE)),
    ("TensorFlow", re.compile(r"\btensorflow\b", re.IGNORECASE)),
    ("Hugging Face", re.compile(r"\bhugging\s*face\b", re.IGNORECASE)),
    ("LangChain", re.compile(r"\blangchain\b", re.IGNORECASE)),
    ("LangGraph", re.compile(r"\blanggraph\b", re.IGNORECASE)),
    ("LlamaIndex", re.compile(r"\bllamaindex\b", re.IGNORECASE)),
    ("RAG", re.compile(r"\brag\b|retrieval[- ]augmented generation", re.IGNORECASE)),
    ("LLM", re.compile(r"\bllms?\b|large language models?", re.IGNORECASE)),
    ("Generative AI", re.compile(r"\bgen(?:erative)?\s*ai\b", re.IGNORECASE)),
    ("AI Agents", re.compile(r"\bagentic\s*ai\b|\bai\s+agents?\b", re.IGNORECASE)),
    ("OpenAI", re.compile(r"\bopenai\b", re.IGNORECASE)),
    ("Playwright", re.compile(r"\bplaywright\b", re.IGNORECASE)),
    ("REST API", re.compile(r"\brest(?:ful)?\s*apis?\b", re.IGNORECASE)),
    ("GraphQL", re.compile(r"\bgraphql\b", re.IGNORECASE)),
    ("Git", re.compile(r"\bgit\b", re.IGNORECASE)),
    ("CI/CD", re.compile(r"\bci/cd\b", re.IGNORECASE)),
    ("TypeScript", re.compile(r"\btypescript\b", re.IGNORECASE)),
    ("React", re.compile(r"\breact(?:\.js)?\b", re.IGNORECASE)),
]

_EXP_RANGE_RE = re.compile(
    r"(?<!\d)(\d{1,2}(?:\.\d+)?)\s*(?:-|to|–|—)\s*(\d{1,2}(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)(?!\w)"
    r"|(?:exp(?:erience)?\s*[:\-]\s*)(\d{1,2}(?:\.\d+)?)\s*(?:-|to|–|—)\s*(\d{1,2}(?:\.\d+)?)",
    re.IGNORECASE,
)
_URL_EXP_RANGE_RE = re.compile(
    r"(?:^|[-_/])(\d{1,2}(?:\.\d+)?)[-–_](?:to[-–_])?(\d{1,2}(?:\.\d+)?)[-–_](?:years?|yrs?)(?:[-_/]|$)",
    re.IGNORECASE,
)
_EXP_MIN_CONTEXT_RE = re.compile(
    r"(?:experience(?:\s+(?:of|in|required))?|exp|minimum(?:\s+of)?|min\.?|at\s+least|requires?|required)\s*[:\-]?\s*"
    r"(\d{1,2}(?:\.\d+)?)\s*\+?\s*(?:or\s+more\s+)?(?:years?|yrs?)(?!\w)"
    r"|(?<!\d)(\d{1,2}(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)\s+(?:of\s+|in\s+|as\s+|with\s+)?"
    r"(?:[a-z-]+\s+){0,3}?(?:experience|exp)\b"
    r"|(?<!\d)(\d{1,2}(?:\.\d+)?)\s*\+\s*(?:years?|yrs?)\s+(?:of\s+|in\s+|as\s+|with\s+)?"
    r"(?:[a-z-]+\s+){0,4}?(?:engineering|development|software|programming|python|ml|ai|sre|devops|platform|infrastructure|backend|frontend|data|building|hands-on|working|industry|professional|production|role|related|field|preferred|desired)\b",
    re.IGNORECASE,
)
_EXP_TITLE_PLUS_RE = re.compile(
    r"(?<!\d)(\d{1,2}(?:\.\d+)?)\s*\+\s*(?:years?|yrs?)(?!\w)",
    re.IGNORECASE,
)
_PREFERRED_CUE_RE = re.compile(
    r"\b(?:preferred|nice to have|good to have|bonus|plus|desired|desirable)\b",
    re.IGNORECASE,
)
_WORKDAY_DAYS_AGO_RE = re.compile(r"posted\s+(\d+)\+?\s+days?\s+ago", re.IGNORECASE)


class JobNormalizer:
    """Normalizes raw jobs from ATS APIs and portals into unified JobRecord items."""

    def __init__(self, timezone_name: str = "Asia/Kolkata") -> None:
        self.tz = ZoneInfo(timezone_name)

    def normalize(
        self, raw: RawJob, *, seen_at: datetime | None = None
    ) -> JobRecord:
        """Convert a RawJob into a validated unified JobRecord."""
        now = (
            seen_at.astimezone(self.tz)
            if seen_at and seen_at.tzinfo
            else (seen_at.replace(tzinfo=self.tz) if seen_at else datetime.now(self.tz))
        )

        description = self.clean_description(raw.description or "")
        exp_min, exp_max, pref_min, pref_max = self.extract_experience_details(
            description,
            raw.experience_min,
            raw.experience_max,
            raw.preferred_experience_min,
            raw.preferred_experience_max,
            title=raw.title,
            job_url=raw.job_url,
        )
        posted_at = self.parse_datetime(raw.posted_at, reference_time=now)
        updated_at = self.parse_datetime(raw.updated_at, reference_time=now)
        work_mode = self.normalize_work_mode(raw.work_mode, raw.location, raw.title)
        employment_type = self.normalize_employment_type(
            raw.employment_type, raw.title
        )
        skills = self.extract_skills(description, raw.title, raw.skills)
        job_id = self.generate_job_id(
            raw.source, raw.external_id, raw.company, raw.title
        )
        date_confidence = "posted_at" if posted_at is not None else "unknown"

        return JobRecord(
            job_id=job_id,
            external_id=raw.external_id,
            title=raw.title.strip(),
            company=raw.company.strip(),
            location=raw.location.strip() if raw.location else None,
            work_mode=work_mode,
            employment_type=employment_type,
            description=description,
            experience_min=exp_min,
            experience_max=exp_max,
            preferred_experience_min=pref_min,
            preferred_experience_max=pref_max,
            skills=skills,
            salary=raw.salary,
            source=raw.source,
            job_url=raw.job_url.strip(),
            apply_url=(raw.apply_url or raw.job_url).strip(),
            posted_at=posted_at,
            updated_at=updated_at,
            first_seen_at=now,
            last_seen_at=now,
            date_confidence=date_confidence,
            status="active",
            requisition_id=raw.requisition_id.strip() if raw.requisition_id else None,
            search_query=raw.search_query,
        )

    @staticmethod
    def clean_description(raw_text: str) -> str:
        """Unescape HTML entities, strip tags cleanly, and normalize whitespace."""
        if not raw_text:
            return ""
        unescaped = html.unescape(raw_text)
        if "<" in unescaped and ">" in unescaped:
            soup = BeautifulSoup(unescaped, "html.parser")
            for tag in soup(["script", "style"]):
                tag.decompose()
            text = soup.get_text(separator="\n")
        else:
            text = unescaped

        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
        compact = "\n".join(lines)
        return re.sub(r"\n{3,}", "\n\n", compact).strip()

    @staticmethod
    def normalize_work_mode(
        raw_work_mode: str | None, location: str | None, title: str
    ) -> Literal["Remote", "Hybrid", "Onsite"] | None:
        combined = " ".join(
            part for part in (raw_work_mode, location, title) if part
        ).lower()
        if not combined:
            return None
        if "hybrid" in combined:
            return "Hybrid"
        if re.search(r"\bremote\b|\bwork from home\b|\bwfh\b", combined):
            return "Remote"
        if re.search(r"\bon[- ]?site\b|\bin[- ]?office\b", combined):
            return "Onsite"
        return None

    @staticmethod
    def normalize_employment_type(
        raw_type: str | None, title: str
    ) -> Literal["Full-time", "Part-time", "Contract", "Internship", "Temporary"] | None:
        text = (raw_type or "").lower()
        if text:
            if any(k in text for k in ("full-time", "full time", "fulltime", "permanent", "regular")):
                return "Full-time"
            if any(k in text for k in ("part-time", "part time", "parttime")):
                return "Part-time"
            if any(k in text for k in ("intern", "internship", "co-op")):
                return "Internship"
            if any(k in text for k in ("contract", "contractor", "freelance")):
                return "Contract"
            if "temp" in text:
                return "Temporary"

        lower_title = title.lower()
        if re.search(r"\bintern(?:ship)?\b", lower_title):
            return "Internship"
        if re.search(r"\bcontract(?:or)?\b", lower_title):
            return "Contract"
        return None

    @classmethod
    def extract_experience_range(
        cls,
        description: str,
        explicit_min: float | None = None,
        explicit_max: float | None = None,
        *,
        title: str = "",
        job_url: str = "",
    ) -> tuple[int | float | None, int | float | None]:
        """Backward-compatible wrapper returning mandatory (min, max) experience."""
        exp_min, exp_max, _, _ = cls.extract_experience_details(
            description, explicit_min, explicit_max, title=title, job_url=job_url
        )
        return exp_min, exp_max

    @staticmethod
    def extract_experience_details(
        description: str,
        explicit_min: float | None = None,
        explicit_max: float | None = None,
        explicit_pref_min: float | None = None,
        explicit_pref_max: float | None = None,
        *,
        title: str = "",
        job_url: str = "",
    ) -> tuple[
        int | float | None,
        int | float | None,
        int | float | None,
        int | float | None,
    ]:
        """Extract mandatory vs preferred years-of-experience bounds conservatively."""
        mand_min: int | float | None = explicit_min
        mand_max: int | float | None = explicit_max
        pref_min: int | float | None = explicit_pref_min
        pref_max: int | float | None = explicit_pref_max

        if mand_min is not None or mand_max is not None:
            return mand_min, mand_max, pref_min, pref_max

        def _num(val: str) -> int | float:
            f = float(val)
            return int(f) if f.is_integer() else f

        def _is_preferred_line(line: str) -> bool:
            return bool(_PREFERRED_CUE_RE.search(line))

        # Scan sentence/clause-by-sentence so preferred clauses don't mask mandatory bounds.
        if description:
            in_preferred_section = False
            for raw_line in description.splitlines():
                for clause in re.split(r"(?<=[.;])\s+", raw_line.strip()):
                    line = clause.strip()
                    if not line:
                        continue
                    low_line = line.lower()
                    if any(
                        hdr in low_line
                        for hdr in (
                            "preferred qualifications",
                            "nice to have",
                            "good to have",
                            "bonus qualifications",
                        )
                    ):
                        in_preferred_section = True
                    elif any(
                        hdr in low_line
                        for hdr in (
                            "minimum qualifications",
                            "required qualifications",
                            "requirements",
                            "must have",
                            "what you'll bring",
                            "what we're looking for",
                        )
                    ):
                        in_preferred_section = False

                    is_pref = in_preferred_section or _is_preferred_line(line)

                    range_m = _EXP_RANGE_RE.search(line)
                    if range_m:
                        lo_s = range_m.group(1) or range_m.group(3)
                        hi_s = range_m.group(2) or range_m.group(4)
                        if lo_s is not None and hi_s is not None:
                            lo, hi = _num(lo_s), _num(hi_s)
                            if 0 <= float(lo) <= float(hi) <= 20:
                                if is_pref and pref_min is None:
                                    pref_min, pref_max = lo, hi
                                elif not is_pref and mand_min is None:
                                    mand_min, mand_max = lo, hi
                                continue

                    ctx_m = _EXP_MIN_CONTEXT_RE.search(line)
                    if ctx_m:
                        val_str = ctx_m.group(1) or ctx_m.group(2) or ctx_m.group(3)
                        if val_str is not None:
                            lo = _num(val_str)
                            if 0 <= float(lo) <= 20:
                                if is_pref and pref_min is None:
                                    pref_min = lo
                                elif not is_pref and mand_min is None:
                                    mand_min = lo

        if mand_min is None and title:
            for match in _EXP_RANGE_RE.finditer(title):
                lo_s = match.group(1) or match.group(3)
                hi_s = match.group(2) or match.group(4)
                if lo_s is not None and hi_s is not None:
                    lo, hi = _num(lo_s), _num(hi_s)
                    if 0 <= float(lo) <= float(hi) <= 20:
                        mand_min, mand_max = lo, hi
                        break
            if mand_min is None:
                title_match = _EXP_TITLE_PLUS_RE.search(title)
                if title_match:
                    lo = _num(title_match.group(1))
                    if 0 <= float(lo) <= 20:
                        mand_min = lo

        if mand_min is None and job_url:
            url_m = _URL_EXP_RANGE_RE.search(job_url)
            if url_m:
                lo, hi = _num(url_m.group(1)), _num(url_m.group(2))
                if 0 <= float(lo) <= float(hi) <= 25:
                    mand_min, mand_max = lo, hi

        return mand_min, mand_max, pref_min, pref_max

    @staticmethod
    def extract_skills(
        description: str, title: str, existing: list[str] | None = None
    ) -> list[str]:
        """Detect explicit technical skills mentioned in title/description."""
        found: list[str] = []
        seen: set[str] = set()
        for skill in existing or []:
            clean = skill.strip()
            if clean and clean.lower() not in seen:
                seen.add(clean.lower())
                found.append(clean)

        corpus = f"{title}\n{description}"
        for label, pattern in _SKILL_PATTERNS:
            if label.lower() not in seen and pattern.search(corpus):
                seen.add(label.lower())
                found.append(label)
        return found

    def parse_datetime(
        self, value: str | datetime | None, *, reference_time: datetime | None = None
    ) -> datetime | None:
        """Parse ISO, date, or Workday relative timestamps into target timezone."""
        if value is None:
            return None
        if isinstance(value, datetime):
            dt = value
        else:
            raw_str = str(value).strip()
            if not raw_str:
                return None
            low = raw_str.lower()
            ref = reference_time or datetime.now(self.tz)
            if "posted today" in low or low == "today":
                return ref
            if "posted yesterday" in low or low == "yesterday":
                return ref - timedelta(days=1)
            rel_match = _WORKDAY_DAYS_AGO_RE.search(low)
            if rel_match:
                days = int(rel_match.group(1))
                if "+" in low:
                    days += 1
                return ref - timedelta(days=days)
            try:
                dt = dateutil_parser.parse(raw_str)
            except (ValueError, TypeError, OverflowError):
                return None

        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(self.tz)

    @staticmethod
    def generate_job_id(
        source: str, external_id: str, company: str, title: str
    ) -> str:
        """Generate a deterministic internal job ID."""
        seed = f"{source.lower()}|{external_id}|{company.lower().strip()}|{title.lower().strip()}"
        return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]
