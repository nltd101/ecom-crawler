from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from ecom_crawler.config import Window
from ecom_crawler.scheduler import next_run

TZ = ZoneInfo("Asia/Ho_Chi_Minh")


def at(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=TZ)


DAYTIME = Window(start="08:00", end="23:30", interval_minutes=30)
MIDNIGHT = Window(start="23:55", end="00:30", interval_minutes=5)
EARLY = Window(start="00:00", end="01:00", interval_minutes=60)


@pytest.mark.parametrize(
    "windows, after, expected",
    [
        ([DAYTIME], "2026-12-05 07:00", "2026-12-05 08:00"),
        ([DAYTIME], "2026-12-05 08:00", "2026-12-05 08:30"),  # strictly after
        ([DAYTIME], "2026-12-05 08:10", "2026-12-05 08:30"),
        ([DAYTIME], "2026-12-05 23:30", "2026-12-06 08:00"),  # end is included, then next day
        ([MIDNIGHT], "2026-12-05 23:58", "2026-12-06 00:00"),  # crosses midnight
        ([MIDNIGHT], "2026-12-06 00:12", "2026-12-06 00:15"),  # window started the day before
        ([MIDNIGHT], "2026-12-06 00:30", "2026-12-06 23:55"),
        ([DAYTIME, MIDNIGHT], "2026-12-05 23:30", "2026-12-05 23:55"),  # union of windows
        ([MIDNIGHT, EARLY], "2026-12-05 23:59", "2026-12-06 00:00"),  # overlap: one run time
        ([MIDNIGHT, EARLY], "2026-12-06 00:30", "2026-12-06 01:00"),
        ([Window(start="12:00", end="12:00", interval_minutes=5)], "2026-12-05 12:00", "2026-12-06 12:00"),
    ],
)
def test_next_run(windows, after, expected):
    assert next_run(windows, at(after), TZ) == at(expected)


def test_single_digit_hour_is_accepted():
    assert Window(start="8:00", end="9:30", interval_minutes=30).start.hour == 8


def test_next_run_after_a_pause():
    # paused until 18:53 after a captcha at 17:53: the 18:00 and 18:30 runs are skipped
    paused_until = at("2026-12-05 18:53")
    assert next_run([DAYTIME], max(at("2026-12-05 17:53"), paused_until), TZ) == at("2026-12-05 19:00")


def test_site_loop_waits_for_the_pause(monkeypatch):
    """The loop's next run comes after the pause the run returns, not at the next run time."""
    import asyncio
    from datetime import timedelta

    from ecom_crawler import scheduler

    now = [at("2026-12-05 17:52")]
    logged, runs = [], []

    class Clock:
        @staticmethod
        def now(tz):
            return now[0]

    async def fake_sleep(seconds):
        now[0] += timedelta(seconds=seconds)

    async def run(site):
        runs.append(now[0])
        if len(runs) == 2:
            raise asyncio.CancelledError  # stop the endless loop
        return now[0] + timedelta(hours=1)  # paused for an hour

    monkeypatch.setattr(scheduler, "datetime", type("D", (), {"now": Clock.now, "combine": datetime.combine}))
    monkeypatch.setattr(scheduler.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(scheduler.log, "info", lambda msg, *a: logged.append(msg % a))
    try:
        asyncio.run(scheduler.site_loop("lazada", [DAYTIME], TZ, run, run_now=True))
    except asyncio.CancelledError:
        pass
    assert runs == [at("2026-12-05 17:52"), at("2026-12-05 19:00")]
    assert logged[-1] == "lazada: next run at 2026-12-05 19:00"
