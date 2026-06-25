"""Orchestrator Agent — schedules and coordinates the pipeline agents."""

import argparse
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

import yaml

logger = logging.getLogger(__name__)

SCHEDULE_PATH = Path(__file__).resolve().parent.parent / "config" / "schedule.yaml"
DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def load_schedule() -> dict:
    with open(SCHEDULE_PATH) as f:
        return yaml.safe_load(f)


def run_pipeline() -> None:
    """Execute the full pipeline: crawl -> ingest -> analyze -> report."""
    from agents.crawler import crawl
    from agents.ingestion import ingest
    from agents.analysis import analyze_batch
    from agents.reporting import generate_report

    logger.info("Pipeline started at %s", datetime.now(timezone.utc).isoformat())

    logger.info("Step 1/4: Crawling sources...")
    new_docs = crawl()
    if not new_docs:
        logger.info("No new documents found. Pipeline complete.")
        return

    logger.info("Step 2/4: Ingesting %d documents...", len(new_docs))
    ingested = ingest(new_docs)

    logger.info("Step 3/4: Analyzing %d documents...", len(ingested))
    analyses = analyze_batch(ingested)

    logger.info("Step 4/4: Generating report...")
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    generate_report(analyses, start_date="(auto)", end_date=today)

    logger.info("Pipeline complete. %d documents processed.", len(analyses))


def run_scheduled() -> None:
    """Start the APScheduler-based scheduled execution."""
    from apscheduler.schedulers.blocking import BlockingScheduler
    from apscheduler.triggers.cron import CronTrigger

    config = load_schedule()
    tz = config.get("settings", {}).get("timezone", "UTC")

    scheduler = BlockingScheduler(timezone=tz)

    cron_expr = config["pipeline"]["reporting"]["cron"]
    parts = cron_expr.split()
    scheduler.add_job(
        run_pipeline,
        CronTrigger(
            minute=parts[0],
            hour=parts[1],
            day=parts[2],
            month=parts[3],
            day_of_week=parts[4],
            timezone=tz,
        ),
        id="weekly_pipeline",
        name="Weekly Document Pipeline",
    )

    logger.info("Scheduler started. Next run based on cron: %s", cron_expr)
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("Scheduler stopped.")


def show_status() -> None:
    """Print a structured status summary of all pipeline stages."""
    from agents.crawler import pipeline_status as crawler_status

    print("\n=== Document Monitoring Pipeline — Status ===\n")

    # Crawler
    cs = crawler_status()
    print(f"[Crawler]")
    print(f"  Documents seen (all-time): {cs['total_seen']}")
    print(f"  Last crawl:               {cs['last_crawl'] or 'never'}")
    print(f"  Crawl manifests on disk:  {cs['manifests']}")

    # Ingestion
    ingested_files = sorted((DATA_DIR / "processed").glob("ingested_*.json"), reverse=True)
    if ingested_files:
        with open(ingested_files[0]) as f:
            latest_ingested = json.load(f)
        updates = sum(1 for d in latest_ingested if d.get("is_update"))
        diffs = sum(1 for d in latest_ingested if d.get("change_diff"))
        print(f"\n[Ingestion]  (latest batch: {ingested_files[0].name})")
        print(f"  Documents in batch:   {len(latest_ingested)}")
        print(f"  Updates detected:     {updates}")
        print(f"  Diffs computed:       {diffs}")
    else:
        print("\n[Ingestion]  no ingestion output found")

    # Analysis
    analysis_files = sorted((DATA_DIR / "processed").glob("analysis_*.json"), reverse=True)
    if analysis_files:
        with open(analysis_files[0]) as f:
            latest_analyses = json.load(f)
        sigs = {"high": 0, "medium": 0, "low": 0}
        for a in latest_analyses:
            sig = str(a.get("analysis", {}).get("significance", "")).lower()
            for level in sigs:
                if level in sig:
                    sigs[level] += 1
                    break
        print(f"\n[Analysis]   (latest batch: {analysis_files[0].name})")
        print(f"  Documents analyzed:   {len(latest_analyses)}")
        print(f"  High significance:    {sigs['high']}")
        print(f"  Medium significance:  {sigs['medium']}")
        print(f"  Low significance:     {sigs['low']}")
    else:
        print("\n[Analysis]   no analysis output found")

    # Reports
    report_files = sorted((DATA_DIR / "reports").glob("digest_*.md"), reverse=True)
    print(f"\n[Reporting]")
    print(f"  Reports generated:    {len(report_files)}")
    if report_files:
        print(f"  Latest report:        {report_files[0].name}")

    print()


def main() -> None:
    parser = argparse.ArgumentParser(description="Document Monitoring Pipeline Orchestrator")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--run-now", action="store_true", help="Run the full pipeline immediately")
    group.add_argument("--schedule", action="store_true", help="Start the scheduler")
    group.add_argument("--status", action="store_true", help="Show pipeline status summary")
    args = parser.parse_args()

    if args.run_now:
        run_pipeline()
    elif args.schedule:
        run_scheduled()
    elif args.status:
        show_status()


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    )
    main()
