"""
Weekly SDR pipeline scheduler.

Registers one APScheduler job per active customer on startup.
Each job calls run_pipeline(customer_id) on a weekly interval.
"""
import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.graph.pipeline import run_pipeline

logger = logging.getLogger(__name__)

_scheduler: AsyncIOScheduler | None = None


async def start_scheduler(customer_ids: list[str]) -> None:
    """Register weekly pipeline jobs for each customer and start the scheduler."""
    global _scheduler
    _scheduler = AsyncIOScheduler()

    for customer_id in customer_ids:
        _scheduler.add_job(
            run_pipeline,
            trigger="interval",
            weeks=1,
            args=[customer_id],
            id=f"sdr_pipeline_{customer_id}",
            replace_existing=True,
            misfire_grace_time=3600,
        )
        logger.info("Scheduled weekly pipeline for customer %s", customer_id[:8])

    _scheduler.start()
    logger.info("Scheduler started with %d job(s)", len(customer_ids))


async def stop_scheduler() -> None:
    """Gracefully shut down the scheduler."""
    global _scheduler
    if _scheduler and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info("Scheduler stopped")
