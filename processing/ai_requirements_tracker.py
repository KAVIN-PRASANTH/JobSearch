"""Dedicated tracker collecting requirements and skill gaps across Applied AI & Python Developer roles."""

from __future__ import annotations

import asyncio
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from models.candidate import CandidateProfile
from models.evaluation import EvaluatedJobRecord
from models.job import JobRecord
from storage.file_manager import FileManager


_APPLIED_AI_ROLE_RE = re.compile(
    r"(?:\b(?:applied\s+ai|agentic(?:\s+ai)?|gen(?:erative)?\s*ai|llm|ai|artificial\s+intelligence|"
    r"forward\s+deployed(?:\s+ai)?)\b|\bai/)",
    re.IGNORECASE,
)
_PYTHON_DEV_ROLE_RE = re.compile(r"\bpython\b", re.IGNORECASE)
_TECH_TITLE_RE = re.compile(
    r"\b(?:engineer|developer|programmer|architect|specialist|sde|forward\s+deployed)\b",
    re.IGNORECASE,
)
_TRACKER_EXCLUDED_RE = re.compile(
    r"\b(?:computer\s+vision|robotics|hardware|mechanical|embedded|firmware|"
    r"java|golang|salesforce|sap|sales|account\s+executive|recruiter|support)\b",
    re.IGNORECASE,
)

# Extended AI/ML/Backend technical skills catalog for market requirement extraction.
_AI_SKILL_CATALOG: list[tuple[str, re.Pattern[str]]] = [
    ("Python", re.compile(r"\bpython\b", re.IGNORECASE)),
    ("FastAPI", re.compile(r"\bfastapi\b", re.IGNORECASE)),
    ("Django", re.compile(r"\bdjango\b", re.IGNORECASE)),
    ("Flask", re.compile(r"\bflask\b", re.IGNORECASE)),
    ("Pydantic", re.compile(r"\bpydantic\b", re.IGNORECASE)),
    ("asyncio", re.compile(r"\basyncio\b", re.IGNORECASE)),
    ("TypeScript", re.compile(r"\btypescript\b", re.IGNORECASE)),
    ("Java", re.compile(r"\bjava\b", re.IGNORECASE)),
    ("Go", re.compile(r"\bgolang\b|\bgo\s+programming\b", re.IGNORECASE)),
    ("C++", re.compile(r"\bc\+\+\b", re.IGNORECASE)),
    ("SQL", re.compile(r"\bsql\b", re.IGNORECASE)),
    ("PostgreSQL", re.compile(r"\bpostgre(?:s|sql)\b", re.IGNORECASE)),
    ("MySQL", re.compile(r"\bmysql\b", re.IGNORECASE)),
    ("MongoDB", re.compile(r"\bmongodb\b", re.IGNORECASE)),
    ("Redis", re.compile(r"\bredis\b", re.IGNORECASE)),
    ("PyTorch", re.compile(r"\bpytorch\b", re.IGNORECASE)),
    ("TensorFlow", re.compile(r"\btensorflow\b", re.IGNORECASE)),
    ("JAX", re.compile(r"\bjax\b", re.IGNORECASE)),
    ("Scikit-learn", re.compile(r"\bscikit[- ]?learn\b|\bsklearn\b", re.IGNORECASE)),
    ("Transformers", re.compile(r"\btransformers\b", re.IGNORECASE)),
    ("Hugging Face", re.compile(r"\bhugging\s*face\b", re.IGNORECASE)),
    ("LLM", re.compile(r"\bllms?\b|large language models?", re.IGNORECASE)),
    ("Generative AI", re.compile(r"\bgen(?:erative)?\s*ai\b", re.IGNORECASE)),
    ("NLP", re.compile(r"\bnlp\b|natural language processing", re.IGNORECASE)),
    ("Computer Vision", re.compile(r"\bcomputer vision\b|\bopencv\b", re.IGNORECASE)),
    ("RAG", re.compile(r"\brag\b|retrieval[- ]augmented generation", re.IGNORECASE)),
    ("AI Agents", re.compile(r"\bagentic\s*ai\b|\bai\s+agents?\b|\bmulti[- ]?agent\b", re.IGNORECASE)),
    ("LangChain", re.compile(r"\blangchain\b", re.IGNORECASE)),
    ("LangGraph", re.compile(r"\blanggraph\b", re.IGNORECASE)),
    ("LlamaIndex", re.compile(r"\bllamaindex\b", re.IGNORECASE)),
    ("CrewAI", re.compile(r"\bcrewai\b", re.IGNORECASE)),
    ("AutoGen", re.compile(r"\bautogen\b", re.IGNORECASE)),
    ("DSPy", re.compile(r"\bdspy\b", re.IGNORECASE)),
    ("MCP", re.compile(r"\bmodel context protocol\b|\bmcp\b", re.IGNORECASE)),
    ("Prompt Engineering", re.compile(r"\bprompt\s+engineering\b", re.IGNORECASE)),
    ("LLM Evaluation", re.compile(r"\b(?:llm|model|ai)\s+eval(?:uation|s)?\b|\bragas\b|\bdeepeval\b", re.IGNORECASE)),
    ("SQLAlchemy", re.compile(r"\bsqlalchemy\b", re.IGNORECASE)),
    ("Server-Sent Events (SSE)", re.compile(r"\bsse\b|server[- ]sent events", re.IGNORECASE)),
    ("pytest", re.compile(r"\bpytest\b", re.IGNORECASE)),
    ("Fine-tuning", re.compile(r"\bfine[- ]?tun(?:e|ing)\b|\blora\b|\bqlora\b|\bpeft\b", re.IGNORECASE)),
    ("vLLM", re.compile(r"\bvllm\b|\bsglang\b|\btensorrt\b|\bonnx\b|\btriton\b", re.IGNORECASE)),
    ("Vector Databases", re.compile(r"\bvector\s*(?:db|database|search|store)s?\b|\bpinecone\b|\bqdrant\b|\bweaviate\b|\bmilvus\b|\bchroma(?:db)?\b|\bpgvector\b|\bfaiss\b", re.IGNORECASE)),
    ("Embeddings & Reranking", re.compile(r"\bembeddings?\b|\brerank(?:ing|er)?\b|\bhybrid search\b|\bbm25\b", re.IGNORECASE)),
    ("Observability (LangSmith/Langfuse)", re.compile(r"\blangsmith\b|\blangfuse\b|\bweights\s*&?\s*biases\b|\bw&b\b|\bmlflow\b|\barize\b", re.IGNORECASE)),
    ("Guardrails", re.compile(r"\bguardrails?\b", re.IGNORECASE)),
    ("OpenAI / Anthropic APIs", re.compile(r"\bopenai\b|\banthropic\b|\bclaude\b|\bgemini\b|\bgpt[- ]?4\b", re.IGNORECASE)),
    ("Docker", re.compile(r"\bdocker\b", re.IGNORECASE)),
    ("Kubernetes", re.compile(r"\bkubernetes\b|\bk8s\b", re.IGNORECASE)),
    ("AWS", re.compile(r"\baws\b|amazon web services|\bbedrock\b|\bsagemaker\b", re.IGNORECASE)),
    ("GCP / Vertex AI", re.compile(r"\bgcp\b|google cloud|\bvertex\s*ai\b", re.IGNORECASE)),
    ("Azure OpenAI", re.compile(r"\bazure\b", re.IGNORECASE)),
    ("Kafka", re.compile(r"\bkafka\b", re.IGNORECASE)),
    ("Spark / Ray", re.compile(r"\bpyspark\b|\bapache spark\b|\bray\b", re.IGNORECASE)),
    ("REST API", re.compile(r"\brest(?:ful)?\s*apis?\b", re.IGNORECASE)),
    ("Git", re.compile(r"\bgit\b", re.IGNORECASE)),
    ("CI/CD", re.compile(r"\bci/cd\b|\bgithub actions\b", re.IGNORECASE)),
]

_REQ_CUE_RE = re.compile(
    r"\b(?:require[sd]?|must have|experience (?:with|in)|proficiency|proficient|hands[- ]on|"
    r"knowledge of|familiar(?:ity)? with|strong (?:background|understanding|skills)|"
    r"build(?:ing)?|design(?:ing)?|deploy(?:ing)?|years?\s+(?:of\s+)?experience)\b",
    re.IGNORECASE,
)
_BOILERPLATE_RE = re.compile(
    r"\b(?:equal opportunity|eeo|accommodation|veteran|gender|race|religion|sexual orientation)\b",
    re.IGNORECASE,
)


def is_ai_engineer_role(title: str) -> bool:
    """Return True when title targets Applied AI/GenAI/LLM/Agentic AI or Python Developer roles."""
    if not title or _TRACKER_EXCLUDED_RE.search(title):
        return False
    low = title.lower()
    if "ai product engineer" in low or "forward deployed" in low:
        return True
    has_tech = bool(_TECH_TITLE_RE.search(title))
    return has_tech and bool(
        _APPLIED_AI_ROLE_RE.search(title) or _PYTHON_DEV_ROLE_RE.search(title)
    )


def extract_ai_skills(text: str) -> list[str]:
    """Extract canonical AI/ML/Backend skills mentioned in text."""
    if not text:
        return []
    found: list[str] = []
    for label, pattern in _AI_SKILL_CATALOG:
        if pattern.search(text):
            found.append(label)
    return found


def extract_resume_skill_set(profile: CandidateProfile | None) -> set[str]:
    """Map candidate profile skills, experience, and projects to canonical AI skills."""
    if profile is None:
        return set()
    corpus = "\n".join(
        [
            profile.headline,
            profile.summary,
            *profile.skills,
            *profile.domains,
            *(h for exp in profile.experience for h in exp.highlights),
            *(
                f"{p.name} {p.description or ''} {' '.join(p.tech_stack)}"
                for p in profile.projects
            ),
            *profile.certifications,
        ]
    )
    return set(extract_ai_skills(corpus))


def extract_requirement_lines(description: str, limit: int = 8) -> list[str]:
    """Extract concise technical requirement sentences/bullets from job description."""
    if not description:
        return []
    lines: list[str] = []
    seen: set[str] = set()
    for raw in re.split(r"[\r\n]+|(?<=[.;])\s+", description):
        cleaned = re.sub(r"^[\s•*\-–—]+", "", raw).strip()
        if len(cleaned) < 20 or len(cleaned) > 260:
            continue
        if _BOILERPLATE_RE.search(cleaned):
            continue
        if _REQ_CUE_RE.search(cleaned) or extract_ai_skills(cleaned):
            norm = cleaned.lower()
            if norm not in seen:
                seen.add(norm)
                lines.append(cleaned)
                if len(lines) >= limit:
                    break
    return lines


class AIRequirementsTracker:
    """Maintains data/ai_engineer_requirements.json with aggregated missing-skill insights."""

    def __init__(self, file_manager: FileManager, output_file: Path) -> None:
        self.file_manager = file_manager
        self.output_file = output_file
        self._jobs_by_id: dict[str, dict[str, Any]] = {}
        self._synced_once = False
        self._last_resume_skills: set[str] | None = None
        self._cached_report: dict[str, Any] | None = None
        self._load_existing()

    def _load_existing(self) -> None:
        raw = self.file_manager.read_json(self.output_file, default={})
        if isinstance(raw, dict) and isinstance(raw.get("jobs"), list):
            for entry in raw["jobs"]:
                if isinstance(entry, dict) and entry.get("job_id"):
                    self._jobs_by_id[str(entry["job_id"])] = entry

    def get_report(self) -> dict[str, Any]:
        """Return currently saved requirements report."""
        loaded = self.file_manager.read_json(self.output_file, default={})
        return loaded if isinstance(loaded, dict) else {}

    async def update(
        self,
        *,
        jobs: list[JobRecord],
        evaluations: dict[str, EvaluatedJobRecord] | list[EvaluatedJobRecord] | None = None,
        profile: CandidateProfile | None = None,
        tz_name: str = "Asia/Kolkata",
    ) -> dict[str, Any]:
        """Ingest AI Engineer jobs + evaluations, recompute skill gaps, and persist JSON."""
        from zoneinfo import ZoneInfo

        tz = ZoneInfo(tz_name)
        eval_map: dict[str, EvaluatedJobRecord] = {}
        if isinstance(evaluations, dict):
            eval_map = evaluations
        elif isinstance(evaluations, list):
            eval_map = {e.job_id: e for e in evaluations}

        resume_skills = extract_resume_skill_set(profile)
        changed = (
            not self._synced_once
            or not self.output_file.exists()
            or resume_skills != self._last_resume_skills
        )

        for job in jobs:
            if not is_ai_engineer_role(job.title):
                continue
            changed = True
            corpus = f"{job.title}\n{job.description or ''}"
            asked_skills = extract_ai_skills(corpus)
            # Preserve any extra normalized skills detected on the record itself.
            for sk in job.skills:
                if sk not in asked_skills and any(
                    sk.lower() == cat.lower() for cat, _ in _AI_SKILL_CATALOG
                ):
                    asked_skills.append(sk)

            missing = [sk for sk in asked_skills if sk not in resume_skills]
            ev = eval_map.get(job.job_id)
            prev = self._jobs_by_id.get(job.job_id, {})

            disc_date = job.first_seen_at.astimezone(tz).date().isoformat()
            self._jobs_by_id[job.job_id] = {
                "job_id": job.job_id,
                "title": job.title,
                "company": job.company,
                "location": job.location,
                "discovered_date": disc_date,
                "source": job.source,
                "job_url": job.job_url,
                "experience_min": job.experience_min,
                "experience_max": job.experience_max,
                "preferred_experience_min": job.preferred_experience_min,
                "skills_asked": asked_skills,
                "missing_from_resume": missing,
                "key_requirements": extract_requirement_lines(job.description or ""),
                "ai_match_score": (
                    ev.evaluation.match_score if ev else prev.get("ai_match_score")
                ),
                "ai_missing_skills": (
                    ev.evaluation.missing_skills
                    if ev
                    else prev.get("ai_missing_skills", [])
                ),
                "ai_reason": ev.evaluation.reason if ev else prev.get("ai_reason"),
            }

        # Keep persisted entries strictly focused on Applied AI & Python Developer titles,
        # and recompute missing_from_resume against the latest resume_skills & evaluations.
        prev_count = len(self._jobs_by_id)
        self._jobs_by_id = {
            jid: entry
            for jid, entry in self._jobs_by_id.items()
            if is_ai_engineer_role(str(entry.get("title") or ""))
        }
        if len(self._jobs_by_id) != prev_count:
            changed = True
        for jid, entry in self._jobs_by_id.items():
            corpus = f"{entry.get('title') or ''}\n" + " ".join(entry.get("skills_asked") or [])
            asked = entry.get("skills_asked") or extract_ai_skills(corpus)
            if resume_skills:
                new_missing = [sk for sk in asked if sk not in resume_skills]
                if new_missing != entry.get("missing_from_resume"):
                    entry["missing_from_resume"] = new_missing
                    changed = True
            if jid in eval_map:
                ev = eval_map[jid]
                if (
                    entry.get("ai_match_score") != ev.evaluation.match_score
                    or entry.get("ai_missing_skills") != ev.evaluation.missing_skills
                    or entry.get("ai_reason") != ev.evaluation.reason
                ):
                    entry["ai_match_score"] = ev.evaluation.match_score
                    entry["ai_missing_skills"] = ev.evaluation.missing_skills
                    entry["ai_reason"] = ev.evaluation.reason
                    changed = True

        if not changed and self._cached_report is not None:
            return self._cached_report

        report = await asyncio.to_thread(
            self._build_report, resume_skills=resume_skills
        )
        await self.file_manager.write_json_atomic(
            self.output_file, report, indent=None
        )
        self._synced_once = True
        self._last_resume_skills = set(resume_skills)
        self._cached_report = report
        return report

    def _build_report(self, *, resume_skills: set[str]) -> dict[str, Any]:
        entries = sorted(
            self._jobs_by_id.values(),
            key=lambda x: (
                str(x.get("discovered_date") or ""),
                x.get("ai_match_score") if x.get("ai_match_score") is not None else -1,
            ),
            reverse=True,
        )
        total = len(entries)

        skill_counts: Counter[str] = Counter()
        skill_samples: dict[str, list[str]] = defaultdict(list)
        exp_buckets: Counter[str] = Counter()
        ai_missing_counter: Counter[str] = Counter()

        for row in entries:
            for sk in row.get("skills_asked") or []:
                skill_counts[sk] += 1
                comp = f"{row.get('company')} ({row.get('title')})"
                if len(skill_samples[sk]) < 4 and comp not in skill_samples[sk]:
                    skill_samples[sk].append(comp)

            for am in row.get("ai_missing_skills") or []:
                if am and str(am).strip():
                    ai_missing_counter[str(am).strip()] += 1

            exp_min = row.get("experience_min")
            if exp_min is None:
                exp_buckets["unspecified"] += 1
            elif exp_min <= 2.5:
                exp_buckets["0-2.5y"] += 1
            elif exp_min <= 4.5:
                exp_buckets["2.5-4.5y"] += 1
            else:
                exp_buckets["5+y"] += 1

        top_all_requested = [
            {
                "skill": sk,
                "jobs_requiring": cnt,
                "pct_of_ai_jobs": round((cnt / max(1, total)) * 100.0, 1),
                "in_resume": sk in resume_skills,
            }
            for sk, cnt in skill_counts.most_common()
        ]

        top_missing = [
            {
                "skill": sk,
                "jobs_requiring": cnt,
                "pct_of_ai_jobs": round((cnt / max(1, total)) * 100.0, 1),
                "sample_roles": skill_samples[sk],
            }
            for sk, cnt in skill_counts.most_common()
            if sk not in resume_skills
        ]

        return {
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "total_ai_jobs_analyzed": total,
            "resume_skills_detected": sorted(resume_skills),
            "experience_distribution": dict(exp_buckets),
            "top_missing_skills_to_learn": top_missing,
            "top_all_requested_skills": top_all_requested,
            "ai_evaluated_missing_skills": [
                {"skill": sk, "count": cnt}
                for sk, cnt in ai_missing_counter.most_common(30)
            ],
            "jobs": entries,
        }

