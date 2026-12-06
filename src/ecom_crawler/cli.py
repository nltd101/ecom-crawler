import argparse
import asyncio
import logging
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.robotparser import RobotFileParser

import httpx

from ecom_crawler.config import load_config, load_env
from ecom_crawler.filters import ConfigError
from ecom_crawler.runner import Runner
from ecom_crawler.scheduler import site_loop
from ecom_crawler.sheet import load_watches
from ecom_crawler.sites import SITES
from ecom_crawler.store import Store
from ecom_crawler.telegram import Printer, Telegram

log = logging.getLogger("ecom_crawler")

ROBOTS = {"lazada": ("https://www.lazada.vn/robots.txt", "https://www.lazada.vn/catalog/?q=x")}


def notifiers(dry_run: bool):
    """(customer group for deals, admin chat for warnings or None)."""
    if dry_run:
        return Printer(), Printer()
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        sys.exit("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be set (see .env.example), or use --dry-run")
    admin = os.environ.get("TELEGRAM_ADMIN_CHAT_ID")
    return Telegram(token, chat), Telegram(token, admin) if admin else None


async def run_once(args, cfg) -> None:
    watches, problems = await load_watches(cfg, args.data)
    names = [w.name for w in watches]
    if args.watch and args.watch not in names:
        sys.exit(f"no watch named {args.watch!r} (have: {', '.join(names)})")
    if args.site and args.site not in cfg.sites:
        sys.exit(f"unknown site {args.site!r}")
    # --site runs that site even if it is disabled; without it, every enabled site runs
    sites = [args.site] if args.site else [s for s, sc in cfg.sites.items() if sc.enabled]

    store = Store(
        args.data / "ecom.db", read_only=args.dry_run
    )  # a dry run must not change what real runs see
    group, admin = notifiers(args.dry_run)
    runner = Runner(cfg, store, group, admin=admin)
    if problems:
        await runner.warn("sheet", "Google Sheet:\n" + "\n".join(problems))
    if not watches:
        sys.exit("no watches to check (see the warnings above)")
    for site in sites:
        async with SITES[site].new_session(args.data, cfg.sites[site].headless) as session:
            await runner.run(site, session, watches, args.watch)


async def start(args, cfg) -> None:
    sites = [s for s, sc in cfg.sites.items() if sc.enabled]
    if not sites:
        sys.exit("no site is enabled")

    for site in sites:
        robots_url, sample_url = ROBOTS[site]
        try:
            # httpx, not RobotFileParser.read(): urllib can't verify HTTPS with python.org's Python on macOS
            async with httpx.AsyncClient(timeout=30, follow_redirects=True) as http:
                resp = await http.get(robots_url)
            rp = RobotFileParser()
            rp.parse(resp.text.splitlines())
            allowed = rp.can_fetch("*", sample_url)
            level = logging.INFO if allowed else logging.WARNING
            log.log(level, "%s: robots.txt allows search: %s", site, allowed)
        except Exception as e:
            log.warning("%s: robots.txt not checked: %s", site, e)

    group, admin = notifiers(False)
    store = Store(args.data / "ecom.db")
    runner = Runner(cfg, store, group, admin=admin)

    async def run(site) -> datetime | None:
        """One scheduled run; returns the time the site is paused until, if a captcha paused it."""
        watches, problems = await load_watches(
            cfg, args.data
        )  # every run, so sheet edits apply without a restart
        if problems:
            await runner.warn("sheet", "Google Sheet:\n" + "\n".join(problems))  # admin chat only
        if not watches:
            return None  # nothing to check: no browser, no requests
        async with SITES[site].new_session(args.data, cfg.sites[site].headless) as session:
            await runner.run(site, session, watches)
        paused_until = runner.paused_until.get(site, 0)
        return datetime.fromtimestamp(paused_until, cfg.tz) if paused_until > time.time() else None

    await asyncio.gather(
        group.listen(store),  # customers' clicks on "🔔 Theo dõi" (subscribe)
        *(site_loop(site, cfg.sites[site].schedule.windows, cfg.tz, run, args.now) for site in sites),
    )


def main() -> None:
    ap = argparse.ArgumentParser(prog="ecom-crawler")
    ap.add_argument("--data", type=Path, default=Path("data"), help="database and browser profiles folder")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    start_cmd = sub.add_parser("start", help="run on the schedule until stopped")
    start_cmd.add_argument("--now", action="store_true", help="run once right away, then follow the schedule")
    once = sub.add_parser("run-once", help="run now and exit")
    once.add_argument("--site", choices=list(SITES))
    once.add_argument("--watch", help="only this watch name")
    once.add_argument("--dry-run", action="store_true", help="print alerts instead of sending them")
    ub = sub.add_parser("unblock", help="open a visible browser to solve a captcha (or log in) by hand")
    ub.add_argument("unblock_site", choices=list(SITES))
    sub.add_parser("check-config", help="check the Google Sheet and exit")
    args = ap.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its INFO lines contain the bot token
    logging.getLogger("httpcore").setLevel(logging.INFO)
    load_env()

    if args.cmd == "unblock":
        return asyncio.run(SITES[args.unblock_site].unblock(args.data))
    try:
        cfg = load_config()
    except ConfigError as e:
        sys.exit(f"config error: {e}")
    if args.cmd == "check-config":
        watches, problems = asyncio.run(load_watches(cfg, args.data))
        print("watches from the Google Sheet:")
        for w in watches:
            print(f"  ok   {w.name}: {', '.join(str(t) for t in w.targets)}")
        for p in problems:
            print(f"  skip {p}")
        return
    try:
        asyncio.run(start(args, cfg) if args.cmd == "start" else run_once(args, cfg))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
