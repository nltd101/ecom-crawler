import asyncio
import logging
import random
import re
import time
from collections import Counter
from datetime import datetime

from ecom_crawler.config import Config, Watch
from ecom_crawler.filters import DAY, Context
from ecom_crawler.models import Blocked, LoginRequired, Product
from ecom_crawler.sites import SITES
from ecom_crawler.store import Store

log = logging.getLogger(__name__)

MAX_BLOCKED_RUNS = 3  # in a row, then the admin is warned
KEEP_DAYS = 60
INTERVAL_SLACK = 5 * 60  # a row with interval 120 is due again at a run 1h55m+ later: run times drift a little


class Runner:
    def __init__(
        self, cfg: Config, store: Store, notifier, searchers=None, clock=time.time, sleep=asyncio.sleep, admin=None
    ):
        # notifier: the customer group, deals only. admin: the admin chat for warnings (None = log only)
        self.cfg, self.store, self.notifier, self.admin = cfg, store, notifier, admin
        self.searchers = searchers or {name: site.search for name, site in SITES.items()}
        self.clock, self.sleep = clock, sleep
        self.blocked_runs: dict[str, int] = {}  # site -> blocked runs in a row
        self.paused_until: dict[str, float] = {}  # site -> no runs before this time (after a block)
        self.warned_on: dict[str, str] = {}  # warning kind -> date it was last sent to the admin
        self.checked_at: dict[str, float] = {}  # watch name -> start of the last run that checked it fully

    async def run(self, site: str, session, watches: list[Watch], watch: str | None = None) -> int:
        """One run of one site, using the site's session (see sites/). Returns the number of alerts sent.

        watches: the watch list for this run (from the sheet). watch: only the watch with this name.
        """
        search = self.searchers[site]
        if self.clock() < self.paused_until.get(site, 0):
            until = datetime.fromtimestamp(self.paused_until[site], self.cfg.tz).strftime("%H:%M")
            log.info("%s: paused after a captcha until %s, skipping this run", site, until)
            return 0
        started = self.clock()
        self.store.prune(started - KEEP_DAYS * DAY)
        saved, alerted = set(), set()  # product keys whose price was saved / alert was sent in this run
        sent = 0
        delay = self.cfg.sites[site].delay_seconds
        log.info("%s: run started", site)

        for w in watches:
            if watch and w.name != watch:
                continue
            last = self.checked_at.get(w.name)
            if w.interval_minutes and last and started - last < w.interval_minutes * 60 - INTERVAL_SLACK:
                log.info("%s: [%s] checked %d min ago, every %d min: skipped", site, w.name,
                         (started - last) // 60, w.interval_minutes)
                continue
            for target in w.targets:
                pages = 1 if target.kind == "product" else w.max_pages or self.cfg.sites[site].max_pages
                for page_no in range(1, pages + 1):
                    # pause before every request, the first too: right after the home page, a person
                    # wouldn't open a listing instantly either
                    await self.sleep(random.uniform(*delay))
                    try:
                        products = await search(session, target, page_no)
                    except LoginRequired:
                        log.error("%s: login required; run `ecom-crawler unblock %s`", site, site)
                        await self.warn(site, f"{site}: cần đăng nhập. Chạy `ecom-crawler unblock {site}`.")
                        return sent
                    except Blocked as e:
                        # stop at once: more requests after a captcha only make the block last longer
                        log.warning("%s: blocked on %s page %d: %s", site, target, page_no, e)
                        await self.end_blocked_run(site)
                        return sent
                    except Exception:
                        log.exception("%s: %s page %d failed", site, target, page_no)
                        break
                    log.info("%s: %s page %d: %d products", site, target, page_no, len(products))
                    if not products:
                        break

                    now = self.clock()
                    new = [p for p in products if p.key not in saved]
                    self.store.save(new, now)  # every product seen goes into the price history
                    saved.update(p.key for p in new)
                    ctx = Context(self.store, now, run_started=started)
                    sent += await self.alert_deals(w, site, target, page_no, products, ctx, alerted)
            self.checked_at[w.name] = started  # not reached after a captcha: that returns above

        self.blocked_runs[site] = 0
        log.info("%s: run done, %d products, %d alerts", site, len(saved), sent)
        return sent

    async def alert_deals(self, w: Watch, site, target, page_no, products, ctx: Context, alerted: set) -> int:
        """Send one message per product of this page that passes the watch's filter and isn't a repeat.
        Returns the number of messages sent."""
        deals, skipped = [], Counter()  # skipped: why the other products were not sent
        for p in products:
            if p.key in alerted:
                continue
            result = w.evaluate(p, ctx)
            if not result.passed:
                skipped[re.sub(r"\d[\d.,]*", "N", result.reason)] += 1  # "đã bán 3 < 6" -> "đã bán N < N"
            elif self.is_repeat(p, w, ctx.now):
                skipped["đã gửi rồi"] += 1
            else:
                deals.append((p, result.reason))
        log.info("%s: [%s] %s page %d: %d deals; not sent: %s", site, w.name, target, page_no, len(deals),
                 ", ".join(f"{reason} ×{n}" for reason, n in skipped.most_common()) or "none")
        sent = 0
        subscribers = self.store.subscribers(target.sub_key(site)) if deals else []  # customers to tag
        link = w.aff_link(target)  # affiliate link from the sheet, else the product link
        for p, reason in deals:
            try:
                # the lowest price saved before this run (kept KEEP_DAYS), None for a new product
                lowest = ctx.min_price(p, KEEP_DAYS)
                await self.notifier.send_deal(w.name, site, target, p, reason, lowest, subscribers, link)
            except Exception:
                log.exception("%s: alert for %s failed", site, p.item_id)
                continue  # not recorded: it is sent again next run
            self.store.record_alert(p, w.name, ctx.now)
            alerted.add(p.key)
            sent += 1
        return sent

    def is_repeat(self, p: Product, w: Watch, now: float) -> bool:
        """True if this product was alerted before and is neither cheaper nor past the cooldown."""
        last = self.store.last_alert(p.site, p.item_id, w.name)
        if last is None:
            return False
        last_price, last_sent_at = last
        rules = self.cfg.alerts
        cheaper = rules.realert_on_price_drop and p.price < last_price
        cooled_down = rules.realert_after_hours > 0 and now - last_sent_at >= rules.realert_after_hours * 3600
        return not (cheaper or cooled_down)

    async def end_blocked_run(self, site: str) -> None:
        """Stop the site for pause_after_block_minutes; after a few blocked runs in a row, warn the admin."""
        self.blocked_runs[site] = self.blocked_runs.get(site, 0) + 1
        runs = self.blocked_runs[site]
        self.paused_until[site] = self.clock() + self.cfg.sites[site].pause_after_block_minutes * 60
        until = datetime.fromtimestamp(self.paused_until[site], self.cfg.tz).strftime("%H:%M")
        log.warning("%s: captcha, stopping this run and pausing until %s", site, until)
        if runs >= MAX_BLOCKED_RUNS:
            log.error("%s: blocked %d runs in a row; run `ecom-crawler unblock %s`", site, runs, site)
            await self.warn(
                site, f"{site}: bị chặn {runs} lần chạy liên tiếp. Chạy `ecom-crawler unblock {site}` để mở khóa."
            )

    async def warn(self, kind: str, text: str) -> None:
        """Send a warning to the admin chat (never to the customer group), at most once a day per kind."""
        today = datetime.fromtimestamp(self.clock(), self.cfg.tz).date().isoformat()
        if self.admin is None or self.warned_on.get(kind) == today:
            return
        try:
            await self.admin.send_text("⚠️ " + text)
            self.warned_on[kind] = today
        except Exception:
            log.exception("warning to the admin not sent")
