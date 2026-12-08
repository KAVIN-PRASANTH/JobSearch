"""Deterministic Python rule-based filtering engine (Section 7)."""

from __future__ import annotations

import re
from datetime import datetime
from typing import TYPE_CHECKING, Iterable, Literal

from models.job import JobRecord
from models.preferences import FilterDecision, SearchPreferences
from processing.freshness_checker import check_freshness
from processing.normalizer import JobNormalizer

if TYPE_CHECKING:
    from models.candidate import CandidateProfile


_INDIA_REMOTE_PATTERN = re.compile(
    r"\bindia\b", re.IGNORECASE
)
_INDIA_CITY_FALLBACK_RE = re.compile(
    r"\b(?:bengaluru|bangalore|chennai|hyderabad|pune|mumbai|delhi|new\s+delhi|noida|gurugram|gurgaon|kolkata|ahmedabad|kochi|coimbatore|thiruvananthapuram|jaipur|chandigarh|indore|nagpur)\b",
    re.IGNORECASE,
)
_GLOBAL_REMOTE_WORDS_RE = re.compile(
    r"\b(?:anywhere|worldwide|global)\b", re.IGNORECASE
)
_ANY_REMOTE_WORD_RE = re.compile(r"\bremote\b", re.IGNORECASE)
_COUNTRY_RESTRICTED_REMOTE_RE = re.compile(
    r"\b(?:us|usa|u\.s\.|united\s+states|uk|u\.k\.|united\s+kingdom|canada|europe|eu|emea|latam|apac|poland|germany|france|spain|italy|netherlands|ireland|sweden|switzerland|singapore|japan|australia|new\s+zealand|south\s+korea|thailand|brazil|mexico|argentina|nordics|north\s+america)\b",
    re.IGNORECASE,
)
_INDIA_PORTAL_URL_RE = re.compile(
    r"(?:glassdoor\.co\.in|in\.indeed\.com|naukri\.com|unstop\.com)",
    re.IGNORECASE,
)
_INDIA_ONLY_SOURCES = {"jobspy_naukri", "unstop"}
_NON_TECH_ROLE_RE = re.compile(
    r"\b(?:"
    r"sales(?:\s+engineer)?|presales|pre-sales|solutions?\s+consultant|inside\s+sales|"
    r"account\s+executive|business\s+development|bde|bdr|customer\s+success|"
    r"renewal(?:\s+sales)?(?:\s+specialist)?|revenue\s+operations|revops|"
    r"recruiter|talent\s+acquisition|human\s+resources|hr|payroll|people\s+partner|"
    r"accountant|bookkeeper|audit(?:or)?|tax(?:\s+analyst)?|credit\s+risk|cost\s+analyst|economist|"
    r"order\s+fulfil?ment|procurement|supply\s+chain|logistics|operations\s+associate|fraud\s+operations|"
    r"legal\s+counsel|compliance\s+officer|"
    r"(?:customer|technical|business|application|it|production)\s+support|"
    r"support\s+(?:engineer|specialist|analyst|coordinator|systems)|escalation\s+engineer|lms\s+admin|"
    r"quality\s+(?:assurance|test)|qa(?:\s+automation)?(?:\s+(?:engineer|tester|analyst|lead|automation))?|tester|sdet|manual\s+qa|"
    r"(?:communication|graphic|interaction|visual|product|ui\s*/?\s*ux|ux|ui)\s+designer|"
    r"marketing|content\s+writer|seo|brand\s+(?:manager|specialist)|"
    r"(?:product|project|program)\s+manager|\bapm\b|system\s+administrator|platform\s+administrator|"
    r"mechanical|electrical|civil|manufacturing|hardware\s+engineer|embedded|"
    r"robot\s+data\s+collection|(?:medical|clinical)\s+(?:assistant|officer|reviewer)|nurse|teacher"
    r")\b",
    re.IGNORECASE,
)
# Compatibility alias for existing callers/tests importing _NON_CODING_ENGINEER_RE.
_NON_CODING_ENGINEER_RE = _NON_TECH_ROLE_RE

_EXCLUDED_SENIORITY_RE = re.compile(
    r"(?:\b(?:distinguished|fellow|engineering\s+leader|hackathon)\b"
    r"|\b(?:sde|mts|swe)[-\s]*(?:ii|iii|iv|v|2|3|4|5)\b"
    r"|\b(?:engineer|developer|scientist|analyst|programmer|researcher|specialist|consultant)\b[\s,\-\(\[]*(?:ii|iii|iv|v|2|3|4|5|4a)\b(?!\s*(?:years?|yrs?|[-–—]|to\b))"
    r"|(?<!\w)(?:p[3-6]|l[5-8])(?!\w))",
    re.IGNORECASE,
)

_GENERIC_SKILL_MATCH_EXCLUDE = {
    "api",
    "apis",
    "git",
    "github",
    "agile",
    "scrum",
    "agile/scrum",
    "code review",
    "testing",
    "rest apis",
    "rest api",
}
_UNSUPPORTED_TITLE_STACKS: tuple[tuple[str, tuple[str, ...], re.Pattern[str]], ...] = (
    ("Go/Golang", ("go", "golang"), re.compile(r"(?<!\w)(?:go|golang)(?!\w)", re.IGNORECASE)),
    ("Java", ("java",), re.compile(r"\bjava\b", re.IGNORECASE)),
    ("Ruby/Rails", ("ruby", "rails", "ruby on rails"), re.compile(r"\b(?:ruby|rails)\b", re.IGNORECASE)),
    ("Rust", ("rust",), re.compile(r"\brust\b", re.IGNORECASE)),
    ("C++", ("c++", "cpp"), re.compile(r"(?<!\w)c\+\+(?!\w)", re.IGNORECASE)),
    ("C#/.NET", ("c#", "csharp", ".net", "dotnet", "asp.net"), re.compile(r"(?<!\w)(?:c#|csharp|\.net|dotnet|asp\.net)(?!\w)", re.IGNORECASE)),
    ("PHP/Laravel", ("php", "laravel", "symfony"), re.compile(r"\b(?:php|laravel|symfony)\b", re.IGNORECASE)),
    ("iOS/Swift", ("ios", "swift"), re.compile(r"\b(?:ios|swift)\b", re.IGNORECASE)),
    ("Android/Kotlin", ("android", "kotlin"), re.compile(r"\b(?:android|kotlin)\b", re.IGNORECASE)),
    ("Frontend React/Angular/Vue", ("react", "angular", "vue", "frontend"), re.compile(r"\b(?:frontend|front-end|react|angular|vue(?:\.js)?)\b", re.IGNORECASE)),
    ("Scala/Elixir", ("scala", "elixir"), re.compile(r"\b(?:scala|elixir)\b", re.IGNORECASE)),
    ("SAP/Salesforce/Pega", ("sap", "abap", "salesforce", "apex", "pega"), re.compile(r"\b(?:sap|abap|salesforce|apex|pega)\b", re.IGNORECASE)),
)
_CANDIDATE_CORE_TITLE_STACKS: tuple[tuple[tuple[str, ...], re.Pattern[str]], ...] = (
    (("python",), re.compile(r"\bpython\b", re.IGNORECASE)),
    (("fastapi",), re.compile(r"\bfastapi\b", re.IGNORECASE)),
    (("node", "node.js", "nodejs", "express", "express.js"), re.compile(r"\b(?:node(?:\.js)?|express(?:\.js)?)\b", re.IGNORECASE)),
    (("sql", "mysql", "sqlalchemy"), re.compile(r"\b(?:sql|mysql|sqlalchemy)\b", re.IGNORECASE)),
)


def extract_candidate_skill_tokens(profile: "CandidateProfile | None") -> set[str]:
    """Collect normalized lowercase technical skills from a parsed CandidateProfile."""
    if profile is None:
        return set()
    raw_items: list[str] = list(profile.skills)
    for proj in profile.projects:
        raw_items.extend(proj.tech_stack)
    tokens: set[str] = set()
    for item in raw_items:
        low = item.strip().lower()
        if not low:
            continue
        tokens.add(low)
        for part in re.split(r"[,/()]+", low):
            p = part.strip()
            if p:
                tokens.add(p)
        if "node" in low:
            tokens.update({"node", "nodejs", "node.js"})
        if "express" in low:
            tokens.update({"express", "express.js"})
    return tokens
_CAREER_PAGE_SOURCES = {
    "greenhouse",
    "lever",
    "ashby",
    "smartrecruiters",
    "recruitee",
    "workable",
    "workday",
    "rippling",
    "zohorecruit",
    "pyjamahr",
    "darwinbox",
    "custom_html",
    "custom_browser",
}


class RuleFilter:
    """Eliminates clearly irrelevant jobs before future AI evaluation."""

    def __init__(
        self,
        preferences: SearchPreferences,
        *,
        enforce_freshness: bool | None = None,
        require_posted_at: bool | None = None,
        region: Literal["india", "abroad"] = "india",
        candidate_skills: Iterable[str] | None = None,
    ) -> None:
        self.preferences = preferences
        self.enforce_freshness = (
            preferences.enforce_freshness
            if enforce_freshness is None
            else enforce_freshness
        )
        self.require_posted_at = require_posted_at
        self.region = region
        self.candidate_skills: set[str] = (
            {s.strip().lower() for s in candidate_skills if s and s.strip()}
            if candidate_skills
            else set()
        )
        self._excluded_patterns = [
            re.compile(rf"(?<!\w){re.escape(kw.strip())}(?!\w)", re.IGNORECASE)
            for kw in preferences.excluded_title_keywords
            if kw.strip()
        ]
        self._target_patterns = [
            re.compile(rf"(?<!\w){re.escape(role.strip())}(?!\w)", re.IGNORECASE)
            for role in preferences.target_roles
            if role.strip()
        ]
        matchable_skills = sorted(
            {
                s
                for s in self.candidate_skills
                if len(s) >= 3 and s not in _GENERIC_SKILL_MATCH_EXCLUDE
            },
            key=len,
            reverse=True,
        )
        self._skill_match_re = (
            re.compile(
                r"(?<!\w)(?:"
                + "|".join(re.escape(tok) for tok in matchable_skills)
                + r")(?!\w)",
                re.IGNORECASE,
            )
            if matchable_skills
            else None
        )

    def evaluate(
        self, job: JobRecord, *, reference_time: datetime | None = None
    ) -> FilterDecision:
        """Apply location, employment type, role, experience, and optional freshness rules."""
        reasons: list[str] = []
        warnings: list[str] = []

        # 1. Employment type filter (unspecified stays eligible).
        if job.employment_type and self.preferences.employment_types:
            allowed_types = {t.lower() for t in self.preferences.employment_types}
            if job.employment_type.lower() not in allowed_types:
                return FilterDecision(
                    passed=False,
                    rejected_by="employment_type",
                    reasons=[f"Employment type '{job.employment_type}' excluded"],
                )
            reasons.append(f"Employment type: {job.employment_type}")

        # 2. Seniority / excluded title keywords & level suffixes.
        for pattern in self._excluded_patterns:
            if pattern.search(job.title):
                return FilterDecision(
                    passed=False,
                    rejected_by="excluded_title",
                    reasons=[f"Title matched excluded keyword ({pattern.pattern})"],
                )
        sen_m = _EXCLUDED_SENIORITY_RE.search(job.title or "")
        if sen_m:
            return FilterDecision(
                passed=False,
                rejected_by="excluded_title",
                reasons=[f"Title indicates senior/mid level ({sen_m.group(0).strip()})"],
            )

        # 3. Unfetched portal descriptions cannot validate experience or skills.
        if (
            (job.source or "").strip().lower().startswith("jobspy_")
            and not (job.description or "").strip()
            and not job.skills
            and job.experience_min is None
            and job.experience_max is None
        ):
            return FilterDecision(
                passed=False,
                rejected_by="missing_description",
                reasons=["Missing portal job description (cannot validate experience or skills)"],
            )

        # 4. Experience validation BEFORE skill matching (keep unspecified only when JD exists).
        exp_ok, exp_reason, exp_warning = self._matches_experience(job)
        if not exp_ok:
            return FilterDecision(
                passed=False,
                rejected_by="experience",
                reasons=[exp_reason],
            )
        reasons.append(exp_reason)
        if exp_warning:
            warnings.append(exp_warning)

        # 5. Role relevance + resume primary-stack alignment check (skill-first).
        role_match = self._matches_target_role(job)
        if not role_match:
            return FilterDecision(
                passed=False,
                rejected_by="role_relevance",
                reasons=[f"Title '{job.title}' outside technical/skill-aligned scope"],
            )
        reasons.append(f"Role match: {role_match}")

        stack_ok, stack_reason = self._matches_resume_stack(job)
        if not stack_ok:
            return FilterDecision(
                passed=False,
                rejected_by="resume_skill_mismatch",
                reasons=[stack_reason or "Title stack misaligned with resume skills"],
            )

        # 6. Location & remote India check.
        loc_ok, loc_reason = self._matches_location(job)
        if not loc_ok:
            return FilterDecision(
                passed=False,
                rejected_by="location",
                reasons=[loc_reason],
            )
        reasons.append(loc_reason)

        # 7. Freshness check (24h default for portals, up to 72h for career pages).
        is_career_page = job.source.lower() in _CAREER_PAGE_SOURCES
        max_age_hours = (
            self.preferences.freshness_hours_career_pages
            if is_career_page
            else self.preferences.freshness_hours
        )
        require_ts = (
            self.require_posted_at
            if self.require_posted_at is not None
            else (
                self.preferences.require_posted_at_for_career_pages
                if is_career_page
                else self.preferences.require_posted_at_for_portals
            )
        )
        freshness = check_freshness(
            job,
            max_age_hours=max_age_hours,
            reference_time=reference_time,
            require_posted_at=self.enforce_freshness and require_ts,
        )
        if not freshness.is_fresh:
            if self.enforce_freshness:
                reason_msg = (
                    f"Publication timestamp missing (strict {max_age_hours}h filter)"
                    if freshness.age_hours is None
                    else f"Posted {freshness.age_hours}h ago (limit {max_age_hours}h)"
                )
                return FilterDecision(
                    passed=False,
                    rejected_by="freshness",
                    reasons=[reason_msg],
                )
            warnings.append(
                f"Older posting ({freshness.age_hours}h ago)"
            )

        if self.preferences.primary_language.lower() in {
            s.lower() for s in job.skills
        }:
            reasons.append(f"Skill detected: {self.preferences.primary_language}")

        return FilterDecision(passed=True, reasons=reasons, warnings=warnings)

    def _matches_target_role(self, job_or_title: JobRecord | str) -> str | None:
        job = job_or_title if isinstance(job_or_title, JobRecord) else None
        title = job.title if job is not None else str(job_or_title)
        if _NON_TECH_ROLE_RE.search(title):
            return None
        for role, pattern in zip(self.preferences.target_roles, self._target_patterns):
            if pattern.search(title):
                return role

        lower = title.lower()
        if re.search(r"\b(?:forward\s+deployed|member\s+of\s+technical\s+staff|\bmts\b)\b", lower):
            return "Forward Deployed / Technical Staff"
        if re.search(r"\bsde[- ]?(?:1|i)?\b", lower):
            return "SDE role pattern"
        if "graduate engineer trainee" in lower or (
            re.search(r"\bget\b", lower) and "engineer" in lower
        ):
            return "Graduate Engineer Trainee"
        if re.search(
            r"\b(?:ai|artificial\s+intelligence|ml|genai|generative\s+ai|llm|nlp|rag|agentic|deep\s+learning|"
            r"forward\s+deployed|solutions|python|backend|back-end|software|full[- ]?stack|platform|"
            r"founding|automation|product|data|research|systems|gtm|analytics|devops|cloud|"
            r"site\s+reliability|sre|development|applied|associate)\b",
            lower,
        ) and re.search(
            r"\b(?:engineer|engineering|developer|sde|programmer|scientist|researcher|technologist)\b",
            lower,
        ):
            return "Engineering/AI title pattern"

        # Skill-first fallback for unusual engineering/specialist titles aligning with >= 2 resume skills.
        if job is not None and self._skill_match_re is not None:
            corpus = f"{job.title or ''}\n{job.description or ''}\n{' '.join(job.skills or [])}"
            hits = sorted({m.lower() for m in self._skill_match_re.findall(corpus)})
            if len(hits) >= 2:
                return f"Skill-aligned match ({', '.join(hits[:4])})"
        return None

    def _matches_resume_stack(self, job: JobRecord) -> tuple[bool, str | None]:
        """Reject explicit non-resume programming languages in titles when profile skills exist."""
        if not self.candidate_skills:
            return True, None
        title = job.title or ""
        has_candidate_core_in_title = any(
            any(tok in self.candidate_skills for tok in cand_tokens) and pat.search(title)
            for cand_tokens, pat in _CANDIDATE_CORE_TITLE_STACKS
        )
        if has_candidate_core_in_title:
            return True, None
        for label, req_tokens, pat in _UNSUPPORTED_TITLE_STACKS:
            if pat.search(title) and not any(tok in self.candidate_skills for tok in req_tokens):
                return (
                    False,
                    f"Requires {label} (not in candidate resume skills)",
                )
        return True, None

    def _is_india_location(self, job: JobRecord) -> str | None:
        loc = (job.location or "").strip()
        src = (job.source or "").lower()
        if loc:
            lower_loc = loc.lower()
            for city in self.preferences.primary_locations:
                city_low = city.strip().lower()
                if not city_low or city_low == "remote":
                    continue
                if city_low in lower_loc:
                    return f"Primary location match: {city}"

            for extra in self.preferences.additional_locations:
                extra_low = extra.strip().lower()
                if not extra_low or extra_low == "remote":
                    continue
                if extra_low in lower_loc:
                    return f"Additional location match: {extra}"

            if (
                lower_loc == "india"
                or _INDIA_REMOTE_PATTERN.search(loc)
                or _INDIA_CITY_FALLBACK_RE.search(loc)
            ):
                return "Country-wide India location match"

        # Domestic Indian portals with unspecified location belong to India, not Abroad.
        if (src in _INDIA_ONLY_SOURCES or _INDIA_PORTAL_URL_RE.search(job.job_url or "")) and not (
            loc and (_GLOBAL_REMOTE_WORDS_RE.search(loc) or _COUNTRY_RESTRICTED_REMOTE_RE.search(loc))
        ):
            return "India portal match"
        return None

    def _matches_location(self, job: JobRecord) -> tuple[bool, str]:
        loc = (job.location or "").strip()

        if self.region == "abroad":
            india_reason = self._is_india_location(job)
            if india_reason is not None:
                return False, "India location belongs in India tab"
            if job.work_mode in {"Onsite", "Hybrid"}:
                return False, f"Abroad tab requires Remote role (found {job.work_mode})"
            if not loc:
                if job.work_mode == "Remote":
                    return True, "Abroad: Global Remote"
                return False, "Location unspecified"
            lower_loc = loc.lower()
            if lower_loc in {"unknown", "unspecified", "n/a", "-"}:
                return False, "Location unspecified"
            has_global_word = bool(_GLOBAL_REMOTE_WORDS_RE.search(loc))
            is_remote = (
                job.work_mode == "Remote"
                or bool(_ANY_REMOTE_WORD_RE.search(loc))
                or has_global_word
            )
            if not is_remote:
                return False, f"Abroad tab requires Remote role (non-remote '{loc}')"
            if has_global_word or not _COUNTRY_RESTRICTED_REMOTE_RE.search(loc):
                return True, "Abroad: Global Remote"
            return True, f"Abroad: Country Remote ({loc})"

        if not loc:
            if job.work_mode == "Remote" and _INDIA_PORTAL_URL_RE.search(job.job_url or ""):
                return True, "Remote India portal match"
            if self.preferences.keep_unspecified_location:
                return True, "Location unspecified (kept)"
            if job.work_mode == "Remote" and self.preferences.accept_global_remote:
                return True, "Global remote accepted"
            return False, "Location unspecified"

        lower_loc = loc.lower()
        for city in self.preferences.primary_locations:
            if city.lower() in lower_loc:
                return True, f"Primary location match: {city}"

        for extra in self.preferences.additional_locations:
            if extra.lower() in lower_loc:
                return True, f"Additional location match: {extra}"

        if lower_loc == "india":
            return True, "Country-wide India location match"

        if job.work_mode == "Remote":
            if _INDIA_REMOTE_PATTERN.search(loc):
                return True, "Remote India match"
            if self.preferences.accept_global_remote:
                return True, "Global remote match"

        return False, f"Location '{loc}' outside target regions"

    def _matches_experience(
        self, job: JobRecord
    ) -> tuple[bool, str, str | None]:
        exp_min = job.experience_min
        exp_max = job.experience_max
        eff_pref_min = job.preferred_experience_min
        eff_pref_max = job.preferred_experience_max
        if job.description or job.title or job.job_url:
            ext_min, ext_max, ext_pref_min, ext_pref_max = JobNormalizer.extract_experience_details(
                job.description or "",
                title=job.title or "",
                job_url=job.job_url or "",
            )
            if ext_min is not None and (exp_min is None or float(ext_min) > float(exp_min)):
                exp_min = ext_min
            if exp_max is None and ext_max is not None:
                exp_max = ext_max
            if exp_min is not None and exp_max is not None and float(exp_max) < float(exp_min):
                exp_max = None
            if eff_pref_min is None and ext_pref_min is not None:
                eff_pref_min = ext_pref_min
            if eff_pref_max is None and ext_pref_max is not None:
                eff_pref_max = ext_pref_max

        # When NO mandatory range exists anywhere in the JD, validate the only stated experience bar even if under a "Preferred" section.
        if exp_min is None and exp_max is None and eff_pref_min is not None:
            exp_min = eff_pref_min
            exp_max = eff_pref_max

        if exp_min is None and exp_max is None:
            if self.preferences.keep_unspecified_experience:
                return True, "Experience unspecified (kept for AI review)", None
            return False, "Experience unspecified", None

        pref_min = self.preferences.experience_min_years
        pref_max = self.preferences.experience_max_years

        if exp_min is not None and exp_min > pref_max:
            return (
                False,
                f"Requires at least {exp_min} yrs (max preference {pref_max} yrs)",
                None,
            )

        if exp_max is not None and exp_max < pref_min:
            return (
                False,
                f"Max experience {exp_max} yrs below {pref_min} yrs",
                None,
            )

        warning: str | None = None
        if exp_max is not None and exp_max > pref_max:
            warning = f"Upper experience bound {exp_max} yrs exceeds {pref_max} yrs"

        span = (
            f"{exp_min}-{exp_max} yrs"
            if exp_min is not None and exp_max is not None
            else f"{exp_min}+ yrs"
        )
        return True, f"Experience {span} compatible", warning

