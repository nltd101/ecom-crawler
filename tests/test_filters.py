import pytest

from pydantic import ValidationError

from ecom_crawler.config import Watch, parse_config
from ecom_crawler.filters import ConfigError, build


def run(node, p):
    return build(node, "f").evaluate(p, None)


@pytest.mark.parametrize(
    "node, changes, passed",
    [
        ({"min_discount": {"percent": 40}}, {}, True),  # 40% off
        ({"min_discount": {"percent": 41}}, {}, False),
        ({"min_discount": {"percent": 1}}, {"original_price": None}, False),
        ({"max_price": {"value": 600}}, {}, True),
        ({"max_price": {"value": 599}}, {}, False),
        ({"price_range": {"min": 500, "max": 700}}, {}, True),
        ({"price_range": {"min": 700, "max": 900}}, {}, False),
        ({"min_rating": {"value": 4.5}}, {}, True),
        ({"min_rating": {"value": 4.5}}, {"rating": None}, False),
        ({"min_sold": {"count": 200}}, {}, True),
        ({"min_sold": {"count": 201}}, {}, False),
        ({"min_sold": {"count": 1}}, {"sold": None}, False),
        ({"mall_only": None}, {}, True),
        ({"mall_only": {}}, {"is_mall": False}, False),
        ({"include_keywords": {"words": ["philips", "tefal"]}}, {}, True),
        ({"include_keywords": {"words": ["tefal"]}}, {}, False),
        ({"exclude_keywords": {"words": ["cũ"]}}, {"name": "Nồi chiên CŨ 95%"}, False),
        ({"exclude_keywords": {"words": ["cũ"]}}, {"name": "Bộ dụng cụ"}, True),  # accents count
        ({"exclude_keywords": {"words": ["ốp"]}}, {"name": "Máy xay sinh tố đa năng"}, True),  # whole words
        ({"exclude_keywords": {"words": ["phụ kiện"]}}, {}, True),
        ({"include_keywords": {"words": ["nồi chiên"]}}, {}, True),
    ],
)
def test_basic_filters(make_product, node, changes, passed):
    assert run(node, make_product(**changes)).passed is passed


def test_combinators_and_reasons(make_product):
    p = make_product()
    r = run({"all": [{"min_discount": {"percent": 40}}, {"min_rating": {"value": 4}}]}, p)
    assert r.passed and r.reason == "-40% · ⭐4.8"
    assert run({"any": [{"max_price": {"value": 1}}, {"min_sold": {"count": 1}}]}, p).passed
    assert not run({"any": [{"max_price": {"value": 1}}, {"min_sold": {"count": 999}}]}, p).passed
    assert not run({"not": {"mall_only": {}}}, p).passed
    r = run({"all": [{"mall_only": {}}, {"max_price": {"value": 1}}]}, p)
    assert not r.passed and r.reason.startswith("giá")


@pytest.mark.parametrize(
    "node, message",
    [
        ({"min_discont": {"percent": 1}}, "f: unknown filter"),
        ({"min_discount": {"pct": 1}}, "f.min_discount"),
        ({"min_discount": 40}, "f.min_discount"),
        ({"all": []}, "non-empty list"),
        ({"all": [{"x": 1}]}, "f.all[0]: unknown filter"),
        ({"a": 1, "b": 2}, "expected one filter"),
    ],
)
def test_filter_errors_name_the_path(node, message):
    with pytest.raises(ConfigError, match=message.replace("[", r"\[").replace("]", r"\]")):
        build(node, "f")


WINDOW = {"start": "08:00", "end": "09:00", "interval_minutes": 30}
SHEET = "https://docs.google.com/spreadsheets/d/11xfouDenUK1c-XlANDWVpsPJshdmiRyGXPHKATsDSpk/edit#gid=0"


def config(**over):
    return {"sites": {"lazada": {"schedule": {"windows": [WINDOW]}}}, "watch_sheet_url": SHEET, **over}


@pytest.mark.parametrize("delay", [[20, 8], [-1, 5]])
def test_delay_must_be_min_max(delay):
    site = {"delay_seconds": delay, "schedule": {"windows": [WINDOW]}}
    with pytest.raises(ConfigError, match="min <= max"):
        parse_config(config(sites={"lazada": site}))


def test_parse_config():
    cfg = parse_config(config())
    assert cfg.watch_sheet_url == SHEET
    assert cfg.alerts.realert_after_hours == 48


@pytest.mark.parametrize(
    "over, message",
    [
        ({"sites": {"shopee": {"schedule": {"windows": [WINDOW]}}}}, "turned-off site"),
        ({"sites": {"lazada": {"schedule": {"windows": [{**WINDOW, "start": 480}]}}}}, "quotes"),
        ({"watch_sheet_url": None}, "watch_sheet_url"),
        ({"watches": []}, "watches"),  # watches live in the sheet now
        ({"presets": {}}, "presets"),
    ],
)
def test_config_errors(over, message):
    with pytest.raises(ConfigError, match=message):
        parse_config(config(**over))


def test_categories_accept_slug_or_link():
    link = (
        "https://www.lazada.vn/dien-thoai-di-dong/?up_id=1&q=mobiles&params=%7B%22a%22%7D"
        "&spm=a2o4n.homepage.categoriesPC.d_5_4518"
    )
    w = Watch(name="w", categories=["tivi", link], filter={"mall_only": {}})
    assert w.targets == [("category", "tivi"), ("category", "dien-thoai-di-dong")]


@pytest.mark.parametrize(
    "watch, message",
    [
        ({"name": "w", "filter": {"mall_only": {}}}, "keywords, categories or both"),
        ({"name": "w", "categories": ["../admin"], "filter": {"mall_only": {}}}, "not a category slug"),
        ({"name": "w", "keywords": ["k"], "filter": {"bad": {}}}, "unknown filter 'bad'"),
    ],
)
def test_watch_errors(watch, message):
    with pytest.raises(ValidationError, match=message):
        Watch(**watch)


def test_config_is_defaults_plus_sheet_links(monkeypatch):
    from ecom_crawler.config import load_config

    monkeypatch.setenv("WATCH_SHEET_URL", "https://docs.google.com/spreadsheets/d/x/edit#gid=0")
    monkeypatch.delenv("PRODUCT_SHEET_URL", raising=False)
    cfg = load_config()
    lazada = cfg.sites["lazada"]
    assert (lazada.headless, lazada.max_pages, lazada.delay_seconds) == (False, 10, (60, 90))
    assert len(lazada.schedule.windows) == 2 and cfg.alerts.realert_after_hours == 48
    assert cfg.product_sheet_url is None

    monkeypatch.delenv("WATCH_SHEET_URL")
    with pytest.raises(ConfigError, match="WATCH_SHEET_URL"):
        load_config()
