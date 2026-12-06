import asyncio

from ecom_crawler.config import Watch, parse_config
from ecom_crawler.models import Blocked, LoginRequired
from ecom_crawler.runner import Runner
from ecom_crawler.store import Store

HOUR = 3600
WINDOW = {"start": "08:00", "end": "09:00", "interval_minutes": 5}
DISCOUNT_40 = {"min_discount": {"percent": 40}}


class FakeNotifier:
    def __init__(self):
        self.alerts, self.messages, self.texts = [], [], []

    async def send_deal(self, watch, site, target, p, reason, lowest=None, subscribers=(), link=None):
        self.tagged, self.link = list(subscribers), link
        self.messages.append((watch, target.value, p.item_id))
        self.alerts.append((watch, p.item_id, p.price, reason))

    async def send_text(self, text):
        self.texts.append(text)


class Clock:
    """Fake time: sleep() moves the clock instead of waiting, and records each pause."""

    def __init__(self):
        self.t = 1_000_000.0
        self.pauses = []

    def __call__(self):
        return self.t

    async def sleep(self, seconds):
        self.pauses.append(seconds)
        self.t += seconds


def setup(search, watches=None, store=None, **alerts):
    cfg = parse_config(
        {
            "sites": {"lazada": {"max_pages": 2, "delay_seconds": [5, 9], "schedule": {"windows": [WINDOW]}}},
            "alerts": alerts,
            "watch_sheet_url": "https://sheet",
        }
    )
    notifier, clock = FakeNotifier(), Clock()
    store = store or Store(":memory:")
    runner = Runner(cfg, store, notifier, {"lazada": search}, clock=clock, sleep=clock.sleep, admin=FakeNotifier())
    # the watches a sheet would give, kept on the runner for run() below
    runner.watches = [
        Watch(**w) for w in watches or [{"name": "Fryer", "keywords": ["a", "b"], "filter": DISCOUNT_40}]
    ]
    return runner, notifier, clock


def run(runner):
    return asyncio.run(runner.run("lazada", session=None, watches=runner.watches))


def test_alerts_once_then_on_price_drop_then_after_cooldown(make_product):
    prices = {"1": 600}

    async def search(session, target, page_no):
        return [make_product(item_id=i, price=p) for i, p in prices.items()] if page_no == 1 else []

    runner, notifier, clock = setup(search)
    assert run(runner) == 1  # found by both keywords, alerted once
    clock.t += HOUR
    assert run(runner) == 0  # same price: quiet
    prices["1"] = 550
    clock.t += HOUR
    assert run(runner) == 1  # cheaper than the last alert
    clock.t += 24 * HOUR
    assert run(runner) == 1  # cooldown passed
    assert [a[2] for a in notifier.alerts] == [600, 550, 550]


def test_no_realert_when_disabled(make_product):
    async def search(session, target, page_no):
        return [make_product()]

    runner, notifier, clock = setup(search, realert_on_price_drop=False, realert_after_hours=0)
    run(runner)
    clock.t += 100 * HOUR
    assert run(runner) == 0


def test_one_alert_per_product_across_watches(make_product):
    async def search(session, target, page_no):
        return [make_product()]

    watches = [
        {"name": "A", "keywords": ["a"], "filter": {"mall_only": {}}},
        {"name": "B", "keywords": ["b"], "filter": {"mall_only": {}}},
    ]
    runner, notifier, _ = setup(search, watches)
    assert run(runner) == 1 and notifier.alerts[0][0] == "A"


def test_history_excludes_current_run(make_product):
    async def search(session, target, page_no):
        return [make_product()]

    below_7d = {"below_recent_min": {"days": 7, "on_insufficient": "skip"}}
    watch = [{"name": "W", "keywords": ["a"], "filter": below_7d}]
    runner, notifier, clock = setup(search, watch)
    assert run(runner) == 0  # first run: no history
    clock.t += HOUR
    assert run(runner) == 0  # same price as before: not below


def test_captcha_stops_the_run_pauses_the_site_and_warns_the_admin_after_three(make_product):
    calls = []

    async def search(session, target, page_no):
        calls.append(target.value)
        raise Blocked("captcha")

    watches = [{"name": "W", "keywords": ["a", "b", "c"], "filter": {"mall_only": {}}}]
    runner, notifier, clock = setup(search, watches)  # pause_after_block_minutes: default 60
    run(runner)
    assert calls == ["a"]  # stopped at the first captcha
    clock.t += 30 * 60
    run(runner)
    assert calls == ["a"]  # still paused: no request at all
    for _ in range(2):
        clock.t += 61 * 60
        run(runner)
    assert calls == ["a", "a", "a"]
    assert len(runner.admin.texts) == 1 and "bị chặn 3 lần chạy" in runner.admin.texts[0]
    assert notifier.texts == []  # never in the customer group


def test_a_good_run_resets_the_blocked_count(make_product):
    blocked = [True]

    async def search(session, target, page_no):
        if blocked[0]:
            raise Blocked("captcha")
        return []

    runner, _, clock = setup(search)
    run(runner)
    blocked[0] = False
    clock.t += 61 * 60
    run(runner)
    assert runner.blocked_runs["lazada"] == 0


def test_login_required_warns_the_admin_once_a_day(make_product):
    async def search(session, target, page_no):
        raise LoginRequired("https://x/login")

    runner, notifier, clock = setup(search)
    run(runner)
    run(runner)
    assert len(runner.admin.texts) == 1 and "cần đăng nhập" in runner.admin.texts[0]
    clock.t += 24 * HOUR
    run(runner)
    assert len(runner.admin.texts) == 2 and notifier.texts == []


def test_no_admin_chat_means_log_only(make_product):
    async def search(session, target, page_no):
        raise LoginRequired("https://x/login")

    runner, notifier, _ = setup(search)
    runner.admin = None
    run(runner)
    assert notifier.texts == []


def test_search_error_skips_keyword_and_continues(make_product):
    async def search(session, target, page_no):
        if target.value == "a":
            raise ValueError("bad json")
        return [make_product()] if page_no == 1 else []

    runner, notifier, _ = setup(search)
    assert run(runner) == 1


def test_categories_are_fetched_after_keywords(make_product):
    calls = []

    async def search(session, target, page_no):
        calls.append((target, page_no))
        return []

    watches = [
        {
            "name": "Phone",
            "keywords": ["iphone"],
            "categories": ["dien-thoai-di-dong"],
            "filter": {"mall_only": {}},
        }
    ]
    runner, _, _ = setup(search, watches)
    run(runner)
    assert calls == [(("keyword", "iphone"), 1), (("category", "dien-thoai-di-dong"), 1)]


def test_failed_alert_is_not_recorded(make_product):
    async def search(session, target, page_no):
        return [make_product()]

    runner, notifier, _ = setup(search)

    async def fail(*a):
        raise RuntimeError("telegram down")

    notifier.send_deal = fail
    assert run(runner) == 0
    assert runner.store.last_alert("lazada", "1", "Fryer") is None


def test_random_pause_before_every_request(make_product):
    async def search(session, target, page_no):
        return [make_product()]  # never empty: both pages of both keywords are fetched

    runner, _, clock = setup(search)
    run(runner)
    assert len(clock.pauses) == 4 and all(5 <= s <= 9 for s in clock.pauses)


def test_dry_run_leaves_no_trace_for_the_real_run(make_product):
    async def search(session, target, page_no):
        return [make_product()]

    below_7d = {"below_recent_min": {"days": 7}}  # cold start passes
    watch = [{"name": "W", "keywords": ["a"], "filter": below_7d}]
    store = Store(":memory:")
    store.read_only = True
    dry, dry_notifier, clock = setup(search, watch, store)
    assert run(dry) == 1

    store.read_only = False
    real, real_notifier, _ = setup(search, watch, store)
    assert run(real) == 1  # not a repeat, and no dry-run price in the history


def test_max_pages_of_the_sheet_row_wins(make_product):
    pages = []

    async def search(session, target, page_no):
        pages.append(page_no)
        return [make_product(item_id=str(page_no))]

    watches = [{"name": "W", "keywords": ["a"], "filter": DISCOUNT_40, "max_pages": 3}]
    runner, _, _ = setup(search, watches)  # the site's max_pages is 2
    run(runner)
    assert pages == [1, 2, 3]


def test_one_message_per_product(make_product):
    async def search(session, target, page_no):
        if page_no == 1:
            return [make_product(item_id="1"), make_product(item_id="2"), make_product(item_id="3", price=900)]
        if page_no == 2:
            return [make_product(item_id="4")]
        return []

    watches = [{"name": "W", "keywords": ["a"], "filter": DISCOUNT_40}]
    runner, notifier, _ = setup(search, watches)
    assert run(runner) == 3  # item 3 is only 10% off
    assert notifier.messages == [("W", "a", "1"), ("W", "a", "2"), ("W", "a", "4")]


def test_subscribers_of_the_category_are_tagged(make_product):
    from ecom_crawler.models import Target

    async def search(session, target, page_no):
        return [make_product()] if page_no == 1 else []

    runner, notifier, _ = setup(search, [{"name": "W", "categories": ["loa"], "filter": DISCOUNT_40}])
    runner.store.subscribe(Target("category", "loa").sub_key("lazada"), 7, "Lan", 1.0)
    runner.store.subscribe(Target("category", "tivi").sub_key("lazada"), 8, "Minh", 1.0)  # other one
    assert run(runner) == 1
    assert notifier.tagged == [(7, "Lan")]


def test_a_product_link_is_one_page(make_product):
    pages = []

    async def search(session, target, page_no):
        pages.append((target.kind, page_no))
        return [make_product()]

    link = "https://www.lazada.vn/products/x-i1-s2.html"
    runner, notifier, _ = setup(search, [{"name": "W", "products": [link], "filter": DISCOUNT_40}])
    assert run(runner) == 1
    assert pages == [("product", 1)]  # the site's max_pages (2) is for listings only


def test_the_affiliate_link_of_the_product_is_used(make_product):
    async def search(session, target, page_no):
        return [make_product(item_id=target.value[-6])]

    a, b = "https://www.lazada.vn/products/a-i1-s1.html", "https://www.lazada.vn/products/b-i2-s2.html"
    watch = {"name": "W", "products": [a, b], "aff_links": ["https://s.lazada.vn/A", "https://s.lazada.vn/B"]}
    runner, notifier, _ = setup(search, [{**watch, "filter": DISCOUNT_40}])
    links = []
    send = notifier.send_deal

    async def record(*args):
        await send(*args)
        links.append(notifier.link)

    notifier.send_deal = record
    assert run(runner) == 2
    assert links == ["https://s.lazada.vn/A", "https://s.lazada.vn/B"]


def test_interval_minutes_of_a_row(make_product):
    checked = []

    async def search(session, target, page_no):
        checked.append(target.value)
        return []

    watches = [
        {"name": "Hourly", "keywords": ["h"], "filter": DISCOUNT_40},
        {"name": "Every 2h", "keywords": ["two"], "filter": DISCOUNT_40, "interval_minutes": 120},
    ]
    runner, _, clock = setup(search, watches)
    for _ in range(3):  # runs at 0h, 1h, 2h (minus a little drift)
        run(runner)
        clock.t += HOUR - 30
    assert checked == ["h", "two", "h", "h", "two"]
