"""WhatsApp message formatting for job alerts, digests, and interactive commands."""

from __future__ import annotations

from models.evaluation import ApplicationRecord, EvaluatedJobRecord
from models.job import JobRecord


def format_experience(job: JobRecord | None) -> str:
    if job is None:
        return "Check listing"
    if job.experience_min is not None and job.experience_max is not None:
        return f"{job.experience_min}–{job.experience_max} years"
    if job.experience_min is not None:
        return f"{job.experience_min}+ years"
    return "Unspecified"


def build_instant_alert(
    evaluated: EvaluatedJobRecord,
    job: JobRecord | None = None,
) -> str:
    """Format an immediate WhatsApp alert for a high-scoring job opening."""
    ev = evaluated.evaluation
    badge = "EXCELLENT MATCH" if ev.match_score >= 90 else "HIGH MATCH"
    location = evaluated.location or (job.location if job else None) or "Unspecified"
    work_mode = job.work_mode if job and job.work_mode else "Unspecified"
    emp_type = job.employment_type if job and job.employment_type else "Full-time"

    matched = ", ".join(ev.matched_skills[:6]) or "None listed"
    missing = ", ".join(ev.missing_skills[:5]) or "None"
    apply_link = evaluated.apply_url or evaluated.job_url
    short_id = evaluated.job_id[:8]

    lines = [
        f"*{badge} ({ev.match_score}%)*",
        f"*{evaluated.title}*",
        f"{evaluated.company}",
        f"{location} · {work_mode} · {emp_type}",
        "",
        f"*Experience:* {format_experience(job)}",
        f"*Matched:* {matched}",
        f"*Missing:* {missing}",
        f"*Source:* {evaluated.source}",
        f"*Why:* {ev.reason}",
        "",
        f"*Apply:* {apply_link}",
        "",
        f"_Reply:_ `SAVE {short_id}` | `APPLIED {short_id}` | `ANSWERS {short_id}` | `IGNORE {short_id}`",
    ]
    return "\n".join(lines)


def build_daily_summary(records: list[EvaluatedJobRecord]) -> str:
    """Format a daily WhatsApp summary for medium-match (65-79%) jobs."""
    if not records:
        return "*Job Hunter Daily Summary*\nNo new medium-match roles queued today."

    lines = [
        f"*Job Hunter Daily Summary ({len(records)} roles)*",
        "",
    ]
    for idx, rec in enumerate(records[:15], start=1):
        link = rec.apply_url or rec.job_url
        lines.append(
            f"{idx}. *{rec.title}* — {rec.company} ({rec.evaluation.match_score}%)\n"
            f"   {rec.location or 'Unspecified'} | `{rec.job_id[:8]}`\n"
            f"   {link}"
        )
    if len(records) > 15:
        lines.append(f"\n...and {len(records) - 15} more on your local dashboard.")
    return "\n".join(lines)


def build_status_reply(
    *,
    paused: bool,
    companies_count: int,
    total_jobs: int,
    evaluated_count: int,
    applied_count: int,
) -> str:
    state = "PAUSED" if paused else "RUNNING"
    return (
        f"*Job Hunter Status:* {state}\n"
        f"• Companies monitored: {companies_count}\n"
        f"• Unique jobs tracked: {total_jobs}\n"
        f"• AI-evaluated jobs: {evaluated_count}\n"
        f"• Applications marked applied: {applied_count}\n\n"
        "_Commands:_ `/jobs`, `/today`, `/applied`, `/pause`, `/resume`"
    )


def build_jobs_list_reply(
    records: list[EvaluatedJobRecord], heading: str = "Top Matching Jobs"
) -> str:
    if not records:
        return f"*{heading}*\nNo evaluated matches found yet."
    lines = [f"*{heading}*", ""]
    for idx, rec in enumerate(records[:8], start=1):
        lines.append(
            f"{idx}. *{rec.title}* ({rec.company}) — {rec.evaluation.match_score}%\n"
            f"   `{rec.job_id[:8]}` · {rec.apply_url or rec.job_url}"
        )
    return "\n".join(lines)


def build_applied_reply(applications: list[ApplicationRecord]) -> str:
    applied = [a for a in applications if a.status == "applied"]
    if not applied:
        return "*Applied Jobs*\nNo applications recorded yet."
    lines = [f"*Applied Jobs ({len(applied)})*", ""]
    for idx, app in enumerate(applied[:10], start=1):
        lines.append(
            f"{idx}. *{app.title}* — {app.company} ({app.updated_at.strftime('%Y-%m-%d')})"
        )
    return "\n".join(lines)

