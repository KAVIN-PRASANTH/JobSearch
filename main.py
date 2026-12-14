"""Job Hunter — Unified CLI, Continuous Scheduler, and Local Dashboard Runner."""

from __future__ import annotations

import argparse
import asyncio
import logging
import socket
import sys
from typing import Any

import uvicorn
from rich.panel import Panel
from rich.table import Table

from api import create_app
from config.settings import Settings, get_settings
from core.engine import JobHunterEngine, load_companies, load_preferences
from core.logging_setup import get_console, setup_logging
from core.scheduler import JobHunterScheduler


logger = logging.getLogger("job_hunter.main")


async def run_pipeline(
    *,
    settings: Settings,
    ats_only: bool = False,
    jobspy_only: bool = False,
    company_filter: str | None = None,
    limit: int | None = None,
    strict_freshness: bool | None = None,
    dry_run: bool = False,
    run_ai: bool = True,
    send_notifications: bool = True,
) -> dict[str, Any]:
    """Execute one full collection, dedup, filtering, AI & WhatsApp cycle."""
    console = get_console()
    engine = JobHunterEngine(settings)

    console.print(
        Panel.fit(
            f"[bold cyan]{settings.app_name} v{settings.version}[/bold cyan]\n"
            f"[dim]Automated Job Discovery, AI Matching & WhatsApp Alerts[/dim]",
            border_style="cyan",
        )
    )

    stats = await engine.run_cycle(
        ats_only=ats_only,
        jobspy_only=jobspy_only,
        company_filter=company_filter,
        limit=limit,
        strict_freshness=strict_freshness,
        run_ai=run_ai,
        send_notifications=send_notifications,
        dry_run=dry_run,
    )
    _render_summary(console=console, stats=stats, dry_run=dry_run, settings=settings)
    return stats


def _render_summary(
    *,
    console: Any,
    stats: dict[str, Any],
    dry_run: bool,
    settings: Settings,
) -> None:
    summary_table = Table(title="Collection Cycle Summary", show_header=True)
    summary_table.add_column("Metric", style="bold")
    summary_table.add_column("Value", justify="right")

    summary_table.add_row(
        "Targets succeeded / failed",
        f"[green]{stats['targets_succeeded']}[/green] / [red]{stats['targets_failed']}[/red]",
    )
    summary_table.add_row("Total raw jobs collected", str(stats["raw_collected"]))
    summary_table.add_row("Duplicates removed", str(stats["duplicates_skipped"]))
    summary_table.add_row("Official ATS URL upgrades", str(stats["official_upgrades"]))
    summary_table.add_row(
        "New unique jobs saved", f"[bold cyan]{stats['new_unique']}[/bold cyan]"
    )
    summary_table.add_row(
        "Relevant jobs (rule-filtered)",
        f"[bold green]{stats['relevant_count']}[/bold green]",
    )
    summary_table.add_row("AI evaluated (NVIDIA)", str(stats.get("ai_evaluated_count", 0)))
    summary_table.add_row("WhatsApp alerts sent", str(stats.get("whatsapp_sent", 0)))

    for src, count in sorted(stats.get("source_counts", {}).items()):
        summary_table.add_row(f"  Source: {src}", str(count))

    for reason, count in sorted(stats.get("rejection_counts", {}).items()):
        summary_table.add_row(f"  Filtered out ({reason})", str(count))

    console.print(summary_table)

    relevant_records = stats.get("relevant_records") or []
    if relevant_records:
        matches_table = Table(
            title="Top Newly Discovered Relevant Jobs", show_header=True
        )
        matches_table.add_column("Title", style="bold cyan", max_width=34)
        matches_table.add_column("Company", max_width=20)
        matches_table.add_column("Location", max_width=24)
        matches_table.add_column("Exp", justify="center", max_width=10)
        matches_table.add_column("Source", max_width=14)
        matches_table.add_column("Skills", max_width=28)

        for rec in relevant_records[:15]:
            job = rec.job
            if job.experience_min is not None and job.experience_max is not None:
                exp_str = f"{job.experience_min}-{job.experience_max}y"
            elif job.experience_min is not None:
                exp_str = f"{job.experience_min}+y"
            else:
                exp_str = "-"
            matches_table.add_row(
                job.title,
                job.company,
                job.location or "-",
                exp_str,
                job.source,
                ", ".join(job.skills[:4]) or "-",
            )
        console.print(matches_table)

    if dry_run:
        console.print("[yellow]Dry run complete — no files were written.[/yellow]")
    else:
        console.print(
            f"[green]Saved[/green] normalized jobs to [bold]{settings.jobs_file}[/bold] "
            f"and relevant matches to [bold]{settings.relevant_jobs_file}[/bold]"
        )


async def run_headless_daemon(settings: Settings) -> None:
    """Run continuous APScheduler background monitoring without HTTP dashboard."""
    console = get_console()
    engine = JobHunterEngine(settings)
    scheduler = JobHunterScheduler(engine)
    _print_startup_banner(console, engine, settings)
    scheduler.start(run_immediately=True)
    try:
        while True:
            await asyncio.sleep(3600)
    except (KeyboardInterrupt, asyncio.CancelledError):
        scheduler.stop()


def _is_port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


def run_with_dashboard(settings: Settings) -> int:
    """Start continuous scheduler + FastAPI/React local dashboard server."""
    console = get_console()
    if _is_port_in_use(settings.dashboard_host, settings.dashboard_port):
        msg = (
            f"Dashboard port {settings.dashboard_port} on {settings.dashboard_host} is already in use. "
            f"Stop the existing main.py process first or open http://{settings.dashboard_host}:{settings.dashboard_port}"
        )
        logger.error(msg)
        console.print(f"[bold red]Error:[/bold red] {msg}")
        return 1

    engine = JobHunterEngine(settings)
    scheduler = JobHunterScheduler(engine)
    _print_startup_banner(console, engine, settings)
    console.print(
        f"[bold green]Dashboard URL:[/bold green] http://{settings.dashboard_host}:{settings.dashboard_port}"
    )

    app = create_app(engine, scheduler=scheduler, manage_scheduler_lifespan=True)
    uvicorn.run(
        app,
        host=settings.dashboard_host,
        port=settings.dashboard_port,
        log_level=settings.log_level.lower(),
    )
    return 0


def _print_startup_banner(
    console: Any, engine: JobHunterEngine, settings: Settings
) -> None:
    companies = load_companies(settings.companies_file)
    load_preferences(settings.preferences_file)
    profile = engine.load_candidate_profile()

    console.print(
        Panel.fit(
            f"[bold cyan]{settings.app_name} v{settings.version}[/bold cyan]\n"
            f"[green][OK][/green] {len([c for c in companies if c.enabled])} enabled companies loaded\n"
            f"[{'green' if profile else 'yellow'}][{'OK' if profile else 'PENDING'}][/{'green' if profile else 'yellow'}] Candidate profile\n"
            f"[{'green' if engine.nvidia_client.is_configured else 'yellow'}][{'OK' if engine.nvidia_client.is_configured else 'PENDING'}][/{'green' if engine.nvidia_client.is_configured else 'yellow'}] NVIDIA API\n"
            f"[{'green' if engine.whatsapp_client.is_configured else 'yellow'}][{'OK' if engine.whatsapp_client.is_configured else 'PENDING'}][/{'green' if engine.whatsapp_client.is_configured else 'yellow'}] WhatsApp ({settings.whatsapp_provider})",
            border_style="cyan",
        )
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Job Hunter — Local AI Job Discovery, Matching & WhatsApp Alerts"
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single collection/evaluation cycle and exit",
    )
    parser.add_argument(
        "--no-dashboard",
        action="store_true",
        help="Run continuous scheduler without starting the local FastAPI web UI",
    )
    parser.add_argument(
        "--parse-resume",
        action="store_true",
        help="Extract resumes/resume.pdf into PII-redacted candidate_profile.json via NVIDIA",
    )
    parser.add_argument(
        "--discover",
        action="store_true",
        help="Run Company Discovery Engine on seed URLs in config/sources.json",
    )
    parser.add_argument(
        "--ats-only",
        "--no-jobspy",
        action="store_true",
        dest="ats_only",
        help="Collect only from company ATS APIs",
    )
    parser.add_argument(
        "--jobspy-only",
        action="store_true",
        help="Collect only from JobSpy portals",
    )
    parser.add_argument(
        "--company",
        type=str,
        default=None,
        help="Filter ATS collection to companies matching substring",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Limit number of enabled ATS companies queried in --once mode",
    )
    parser.add_argument(
        "--strict-freshness",
        action="store_true",
        default=None,
        help="Enforce configured freshness limits strictly (default from preferences.json)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run --once without persisting files to data/",
    )
    parser.add_argument(
        "--log-level",
        type=str,
        default=None,
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Override configured log level",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    settings = get_settings()
    setup_logging(settings.logs_dir, level=args.log_level or settings.log_level)

    if args.ats_only and args.jobspy_only:
        logger.error("Cannot pass both --ats-only and --jobspy-only")
        return 2

    if args.parse_resume:
        engine = JobHunterEngine(settings)
        profile = asyncio.run(engine.ensure_candidate_profile(force=True))
        if profile is None:
            logger.error(
                "Ensure resumes/resume.pdf exists and NVIDIA_API_KEY is set in .env"
            )
            return 1
        get_console().print(
            f"[green]Parsed resume into[/green] {settings.candidate_profile_file}"
        )
        return 0

    if args.discover:
        engine = JobHunterEngine(settings)
        discovered = asyncio.run(engine.run_discovery())
        get_console().print(
            f"[green]Discovered and verified {len(discovered)} new company board(s).[/green]"
        )
        return 0

    if args.once or args.dry_run or args.ats_only or args.jobspy_only or args.company or args.limit:
        asyncio.run(
            run_pipeline(
                settings=settings,
                ats_only=args.ats_only,
                jobspy_only=args.jobspy_only,
                company_filter=args.company,
                limit=args.limit,
                strict_freshness=args.strict_freshness,
                dry_run=args.dry_run,
            )
        )
        return 0

    if args.no_dashboard:
        asyncio.run(run_headless_daemon(settings))
        return 0

    return run_with_dashboard(settings)


if __name__ == "__main__":
    sys.exit(main())
