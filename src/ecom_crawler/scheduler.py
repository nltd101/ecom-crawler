import asyncio
import logging
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from ecom_crawler.config import Window

log = logging.getLogger(__name__)


def run_times(windows: list[Window], day: date, tz: ZoneInfo) -> list[datetime]:
    """Run times of the windows that start on `day`.

    A window whose end is before its start ends the next day (e.g. 23:55–00:30).
    """
    times = set()
    for w in windows:
        t = datetime.combine(day, w.start, tz)
        end = datetime.combine(day + timedelta(days=w.end < w.start), w.end, tz)
        while t <= end:
            times.add(t)
            t += timedelta(minutes=w.interval_minutes)
    return sorted(times)


def next_run(windows: list[Window], after: datetime, tz: ZoneInfo) -> datetime:
    day = after.astimezone(tz).date()
    return min(
        t
        for d in (day - timedelta(days=1), day, day + timedelta(days=1))
        for t in run_times(windows, d, tz)
        if t > after
    )


async def site_loop(site: str, windows: list[Window], tz: ZoneInfo, run, run_now: bool = False) -> None:
    """Run `run(site)` at each run time (and once right away with run_now).

    `run` returns the time the site is paused until (after a captcha), or None. The next run is the first
    run time after both now and that pause. Run times missed while a run was going are skipped.
    """
    due = datetime.now(tz) if run_now else next_run(windows, datetime.now(tz), tz)
    while True:
        log.info("%s: next run at %s", site, due.strftime("%Y-%m-%d %H:%M"))
        await asyncio.sleep(max(0.0, (due - datetime.now(tz)).total_seconds()))
        paused_until = None
        try:
            paused_until = await run(site)
        except Exception:
            log.exception("%s: run failed", site)
        now = datetime.now(tz)
        skipped = next_run(windows, due, tz)
        if skipped <= now:
            log.warning("%s: previous run overran; skipped runs from %s", site, skipped.strftime("%H:%M"))
        # a run time equal to the end of the pause is fine, hence the second before it
        due = next_run(windows, max(now, paused_until - timedelta(seconds=1)) if paused_until else now, tz)
