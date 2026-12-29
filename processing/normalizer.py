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

_YR_UNIT = r"(?:years?\s*\(s\)|years?|yrs?\s*\(s\)|yrs?|\byoe\b)"
_EXP_RANGE_RE = re.compile(
    rf"(?<!\d)(\d{{1,2}}(?:\.\d+)?)\s*\+?\s*(?:-|to|–|—)\s*(\d{{1,2}}(?:\.\d+)?)\s*\+?\s*{_YR_UNIT}(?!\w)"
    r"|(?:(?:relevant|work|total)?\s*exp(?:erience)?(?:\s+required)?\s*[:\-]\s*)(\d{1,2}(?:\.\d+)?)\s*(?:-|to|–|—)\s*(\d{1,2}(?:\.\d+)?)",
    re.IGNORECASE,
)
_URL_EXP_RANGE_RE = re.compile(
    r"(?:^|[-_/])(\d{1,2}(?:\.\d+)?)[-–_](?:to[-–_])?(\d{1,2}(?:\.\d+)?)[-–_](?:years?|yrs?)(?:[-_/]|$)",
    re.IGNORECASE,
)
_EXP_MIN_CONTEXT_RE = re.compile(
    rf"(?:(?:minimum(?:\s+of)?|min\.?|at\s+least|requires?|required|more\s+than|above|>=?)\s*(?:years?\s+of\s+)?(?:experience|exp)?\s*(?:of|in|is|are|:|-)?\s*"
    rf"|(?:relevant\s+|work\s+|total\s+)?exp(?:erience)?(?:\s+(?:of|in|required|level))?\s*[:\-]\s*)"
    rf"(\d{{1,2}}(?:\.\d+)?)\s*\+?\s*(?:or\s+more\s+)?{_YR_UNIT}(?!\w)"
    rf"|(?<!\d)(\d{{1,2}}(?:\.\d+)?)\s*\+\s*(?:or\s+more\s+)?{_YR_UNIT}(?:'s?|’)?(?!\w)"
    rf"|(?<!\d)(\d{{1,2}}(?:\.\d+)?)\s*\+?\s*{_YR_UNIT}(?:'s?|’)?\s+(?:of\s+|in\s+|as\s+|with\s+)?"
    r"(?:[a-z0-9/-]+\s+){0,4}?(?:experience|exp)\b"
    r"|(?:relevant\s+|work\s+|total\s+)?exp(?:erience)?(?:\s+(?:required|level))?\s*[:\-]\s*(\d{1,2}(?:\.\d+)?)\s*\+(?!\d)",
    re.IGNORECASE,
)
_EXP_TITLE_PLUS_RE = re.compile(
    rf"(?<!\d)(\d{{1,2}}(?:\.\d+)?)\s*\+\s*{_YR_UNIT}(?!\w)",
    re.IGNORECASE,
)
_PREFERRED_CUE_RE = re.compile(
    r"\b(?:preferred|nice to have|good to have|bonus|plus|desired|desirable)\b",
    re.IGNORECASE,
)
_MANDATORY_CUE_RE = re.compile(
    r"\b(?:minimum|min\.?|at\s+least|must\s+have|required|requires|non[- ]?internship)\b",
    re.IGNORECASE,
)
_NON_EXP_CLAUSE_RE = re.compile(
    r"\b(?:full[- ]?time\s+education|schooling|formal\s+education|academic\s+study|company\s+growth|savings\s+plan|warranty|lock[- ]?in)\b"
    r"|\bfounded\s+\d+\s*\+?\s*(?:years?|yrs?)\b"
    r"|\b\d+\s*\+?\s*(?:years?|yrs?)\s+(?:ago|old|in\s+business|of\s+(?:innovation|excellence|heritage|legacy|growth|service))\b"
    r"|\b(?:heritage|legacy|history|innovating|innovation|celebrating|averaging)\b[^.;\n]{0,60}\b\d+\s*\+?\s*(?:years?|yrs?)\b"
    r"|\b(?:brings?|backed\s+by|for|with|over|nearly)\s+(?:nearly\s+|over\s+|more\s+than\s+)?\d+\s*\+?\s*(?:years?|yrs?)\s+(?:of\s+)?(?:innovation|heritage|legacy|trusted|experience\s+delivering|we'?ve|we\s+have|to\s+create|as\s+an\s+engineering)\b"
    r"|\bin\s+\d+\s*(?:-|to|–|—)\s*\d+\s*(?:years?|yrs?)\b",
    re.IGNORECASE,
)
_EXCLUDED_TRACK_LINE_RE = re.compile(
    r"(?:^\s*(?:senior|sr\.?|staff|principal|lead|manager|director|architect)\s+(?:software|ml|ai|python|data|backend|frontend|full[- ]?stack)?\s*(?:engineer|developer|scientist)\s*[:\-–—]\s*\d+\s*[\+\-]"
    r"|^\s*\d+\s*(?:-|to|–|—|\+)\s*(?:\d+\s*)?(?:years?|yrs?)\s*[–—\-:]+\s*(?:senior|sr\.?|staff|principal|lead|manager|director|architect)\b)",
    re.IGNORECASE,
)
_WORKDAY_DAYS_AGO_RE = re.compile(r"posted\s+(\d+)\+?\s+days?\s+ago", re.IGNORECASE)
_DIGIT_RE = re.compile(r"\d")
_CLAUSE_SPLIT_RE = re.compile(r"(?<=[.;])\s+")
_MD_STRIP_RE = re.compile(r"[*_`]+")
_GLUED_EXP_LABEL_RE = re.compile(
    r"([a-z\)])(?=(?:experience|required|qualification|position|category)\b)",
    re.IGNORECASE,
)
_WS_COLLAPSE_RE = re.compile(r"\s+")
_SECTION_HEADER_CANDIDATE_TOKENS = (
    "qualif",
    "require",
    "nice",
    "good",
    "bonus",
    "must",
    "bring",
    "looking",
    "need",
    "eligib",
)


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
            if _MANDATORY_CUE_RE.search(line):
                return False
            return bool(_PREFERRED_CUE_RE.search(line))

        def _clean_exp_clause(text: str) -> str:
            # Strip markdown markers and split glued section labels like 'DeveloperExperience: 1 to 4'
            cleaned = _MD_STRIP_RE.sub(" ", text)
            cleaned = _GLUED_EXP_LABEL_RE.sub(r"\1 ", cleaned)
            return _WS_COLLAPSE_RE.sub(" ", cleaned).strip()

        def _update_section_state(low_line: str, cur: bool) -> bool:
            if any(
                hdr in low_line
                for hdr in (
                    "preferred qualifications",
                    "nice to have",
                    "good to have",
                    "bonus qualifications",
                )
            ):
                return True
            if any(
                hdr in low_line
                for hdr in (
                    "minimum qualifications",
                    "basic qualifications",
                    "required qualifications",
                    "core requirements",
                    "key qualifications",
                    "requirements",
                    "must have",
                    "what you'll bring",
                    "what we're looking for",
                    "what you need",
                    "eligibility",
                    "qualifications",
                )
            ):
                return False
            return cur

        # Scan sentence/clause-by-sentence so preferred clauses don't mask mandatory bounds.
        mand_min_candidates: list[int | float] = []
        if description:
            in_preferred_section = False
            for raw_line in description.splitlines():
                stripped_line = raw_line.strip()
                if not stripped_line:
                    continue
                if not _DIGIT_RE.search(stripped_line):
                    low_raw = _MD_STRIP_RE.sub(" ", stripped_line).lower()
                    if any(tok in low_raw for tok in _SECTION_HEADER_CANDIDATE_TOKENS):
                        in_preferred_section = _update_section_state(
                            _WS_COLLAPSE_RE.sub(" ", low_raw).strip(),
                            in_preferred_section,
                        )
                    continue

                for clause in _CLAUSE_SPLIT_RE.split(stripped_line):
                    if not clause:
                        continue
                    if not _DIGIT_RE.search(clause):
                        low_c = _MD_STRIP_RE.sub(" ", clause).lower()
                        if any(tok in low_c for tok in _SECTION_HEADER_CANDIDATE_TOKENS):
                            in_preferred_section = _update_section_state(
                                _WS_COLLAPSE_RE.sub(" ", low_c).strip(),
                                in_preferred_section,
                            )
                        continue
                    line = _clean_exp_clause(clause)
                    if not line:
                        continue
                    if _EXCLUDED_TRACK_LINE_RE.search(line):
                        continue
                    in_preferred_section = _update_section_state(
                        line.lower(), in_preferred_section
                    )

                    if _NON_EXP_CLAUSE_RE.search(line):
                        continue

                    has_mandatory_cue = bool(_MANDATORY_CUE_RE.search(line))
                    is_pref = False if has_mandatory_cue else (in_preferred_section or _is_preferred_line(line))

                    range_m = _EXP_RANGE_RE.search(line)
                    if range_m:
                        lo_s = range_m.group(1) or range_m.group(3)
                        hi_s = range_m.group(2) or range_m.group(4)
                        if lo_s is not None and hi_s is not None:
                            lo, hi = _num(lo_s), _num(hi_s)
                            if 0 <= float(lo) <= float(hi) <= 20:
                                if is_pref and pref_min is None:
                                    pref_min, pref_max = lo, hi
                                elif not is_pref:
                                    mand_min_candidates.append(lo)
                                    if mand_min is None:
                                        mand_min, mand_max = lo, hi
                                continue

                    ctx_m = _EXP_MIN_CONTEXT_RE.search(line)
                    if ctx_m:
                        val_str = ctx_m.group(1) or ctx_m.group(2) or ctx_m.group(3) or ctx_m.group(4)
                        if val_str is not None:
                            lo = _num(val_str)
                            if 0 <= float(lo) <= 20:
                                if is_pref and pref_min is None:
                                    pref_min = lo
                                elif not is_pref:
                                    mand_min_candidates.append(lo)
                                    if mand_min is None:
                                        mand_min = lo

        if mand_min_candidates:
            strictest_min = max(mand_min_candidates, key=float)
            mand_min = strictest_min
            if mand_max is not None and float(mand_max) < float(strictest_min):
                mand_max = None

        if title:
            clean_title = _clean_exp_clause(title)
            for match in _EXP_RANGE_RE.finditer(clean_title):
                lo_s = match.group(1) or match.group(3)
                hi_s = match.group(2) or match.group(4)
                if lo_s is not None and hi_s is not None:
                    lo, hi = _num(lo_s), _num(hi_s)
                    if 0 <= float(lo) <= float(hi) <= 20:
                        if mand_min is None or float(lo) > float(mand_min):
                            mand_min, mand_max = lo, hi
                        break
            else:
                title_match = _EXP_TITLE_PLUS_RE.search(clean_title)
                if title_match:
                    lo = _num(title_match.group(1))
                    if 0 <= float(lo) <= 20 and (mand_min is None or float(lo) > float(mand_min)):
                        mand_min = lo

        if job_url:
            url_m = _URL_EXP_RANGE_RE.search(job_url)
            if url_m:
                lo, hi = _num(url_m.group(1)), _num(url_m.group(2))
                if 0 <= float(lo) <= float(hi) <= 25 and (mand_min is None or float(lo) > float(mand_min)):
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
