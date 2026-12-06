import pytest

from ecom_crawler.filters import DAY, Context, build
from ecom_crawler.store import Store

NOW = 100 * DAY


def ctx_with(make_product, prices_by_days_ago):
    store = Store(":memory:")
    for days_ago, price in prices_by_days_ago:
        store.save([make_product(price=price)], NOW - days_ago * DAY)
    store.save([make_product()], NOW)  # the current run: never counted as history
    return Context(store, NOW, run_started=NOW)


def check(node, ctx, p):
    return build(node, "f").evaluate(p, ctx)


@pytest.mark.parametrize(
    "history, price, passed, reason",
    [
        ([(1, 700), (6, 650)], 600, True, ""),
        ([(1, 700), (6, 600)], 600, False, "không thấp hơn giá thấp nhất 7 ngày (600₫)"),
        ([(8, 500), (2, 700)], 600, True, ""),  # 8 days ago is outside the window
        ([], 600, True, ""),  # cold start, on_insufficient: pass
    ],
)
def test_below_recent_min(make_product, history, price, passed, reason):
    r = check({"below_recent_min": {"days": 7}}, ctx_with(make_product, history), make_product(price=price))
    assert (r.passed, r.reason) == (passed, reason)


def test_cold_start_skip_and_min_history_days(make_product):
    ctx = ctx_with(make_product, [(2, 900)])
    node = {"below_recent_min": {"days": 7, "min_history_days": 3, "on_insufficient": "skip"}}
    r = check(node, ctx, make_product(price=100))
    assert (r.passed, r.reason) == (False, "lịch sử giá: 2 ngày")
    node["below_recent_min"]["on_insufficient"] = "pass"
    assert check(node, ctx, make_product(price=10_000)).passed


@pytest.mark.parametrize(
    "price, passed, reason",
    [
        (1000, True, ""),
        (1030, True, ""),
        (1031, False, "cao hơn 3% so với giá thấp nhất 30 ngày"),
        (900, True, ""),
    ],
)
def test_near_lowest(make_product, price, passed, reason):
    ctx = ctx_with(make_product, [(29, 1000), (10, 1200), (31, 500)])
    r = check({"near_lowest": {"days": 30, "tolerance_pct": 3}}, ctx, make_product(price=price))
    assert (r.passed, r.reason) == (passed, reason)


def test_prune(make_product):
    ctx = ctx_with(make_product, [(70, 1), (5, 900)])
    ctx.store.prune(NOW - 60 * DAY)
    assert ctx.store.first_seen("lazada", "1", NOW) == NOW - 5 * DAY
