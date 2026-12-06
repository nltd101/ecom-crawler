import asyncio

import httpx
import pytest

from ecom_crawler.config import parse_config
from ecom_crawler.sheet import csv_url, decimal, load_watches, parse_sheet, whole_number

HEADER = (
    "Enabled,Name,Keywords,Categories,Products,Aff_link,Max_pages,Interval_minutes,Min_discount,Min_price,Max_price,Min_rating,Min_sold,Mall_only,"
    "Include_words,Exclude_words,Lowest_in_days,Near_lowest_days,Near_lowest_pct,Notes\n"
)


def row(**cells):
    """A CSV line with the given columns filled (enabled = "x" unless given) and the rest empty."""
    cells = {"enabled": "x", **cells}
    columns = HEADER.strip().lower().split(",")
    return ",".join(f'"{cells.get(c, "")}"' for c in columns) + "\n"


def watches_of(*rows):
    return parse_sheet(HEADER + "".join(rows))


def test_rows_become_watches(make_product):
    watches, problems = watches_of(
        row(
            name="Phone",
            categories="dien-thoai-di-dong, https://www.lazada.vn/tivi/?spm=x",
            min_discount="40%",
        ),
        row(name="Fryer", keywords="nồi chiên, air fryer", max_price="1.500.000", notes="hi"),
        row(enabled="", name="Paused", keywords="x", min_discount="40"),
        row(notes="empty row"),
    )
    assert problems == []
    phone, fryer = watches
    assert phone.targets == [("category", "dien-thoai-di-dong"), ("category", "tivi")]
    assert fryer.targets == [("keyword", "nồi chiên"), ("keyword", "air fryer")]
    assert phone.evaluate(make_product(), None).passed  # 40% off
    assert not phone.evaluate(make_product(price=700), None).passed  # 30% off
    assert fryer.evaluate(make_product(price=1_500_000, original_price=None), None).passed
    assert not fryer.evaluate(make_product(price=1_500_001), None).passed


@pytest.mark.parametrize(
    "cells, product, passed",
    [
        ({"min_price": "500"}, {"price": 499}, False),
        ({"min_price": "500"}, {"price": 500}, True),
        ({"min_rating": "4,5"}, {"rating": 4.4}, False),
        ({"min_sold": "1.000"}, {"sold": 999}, False),
        ({"min_sold": "1.000"}, {"sold": 1000}, True),
        ({"mall_only": "x"}, {"is_mall": False}, False),
        ({"mall_only": "X"}, {"is_mall": True}, True),
        ({"mall_only": ""}, {"is_mall": False}, True),  # empty = no rule
        ({"include_words": "philips, tefal"}, {"name": "Tefal X"}, True),
        ({"include_words": "philips, tefal"}, {"name": "Sunhouse"}, False),
        ({"exclude_words": "cũ, ốp"}, {"name": "Máy cũ"}, False),
        ({"exclude_words": "cũ, ốp"}, {}, True),
    ],
)
def test_each_rule_column(make_product, cells, product, passed):
    # min_discount 0 always passes; it keeps the row valid when the cell under test means "no rule"
    (w,), problems = watches_of(row(name="W", keywords="x", min_discount="0", **cells))
    assert problems == [] and w.evaluate(make_product(**product), None).passed is passed


def test_history_columns(make_product):
    (both,), _ = watches_of(
        row(name="W", keywords="x", lowest_in_days="7", near_lowest_days="30", near_lowest_pct="3")
    )
    assert both.filter == {
        "all": [
            {"any": [{"below_recent_min": {"days": 7}}, {"near_lowest": {"days": 30, "tolerance_pct": 3.0}}]}
        ]
    }
    (one,), _ = watches_of(row(name="W", keywords="x", near_lowest_days="30"))
    assert one.filter == {"all": [{"near_lowest": {"days": 30, "tolerance_pct": 0}}]}


@pytest.mark.parametrize(
    "cells, problem",
    [
        ({"keywords": "x", "max_price": "abc"}, "max_price 'abc' không phải là số"),
        ({"keywords": "x", "min_rating": "good"}, "min_rating 'good' không phải là số"),
        ({"keywords": "x", "mall_only": "TRUE"}, "mall_only 'TRUE': điền x hoặc để trống"),
        ({"keywords": "x", "min_discount": "40", "enabled": "yes"}, "enabled 'yes': điền x hoặc để trống"),
        ({"keywords": "x", "near_lowest_pct": "3"}, "near_lowest_pct cần có near_lowest_days"),
        ({"keywords": "x"}, "cần ít nhất một điều kiện"),
        ({"min_discount": "40"}, "keywords, categories"),
        ({"categories": "../x", "min_discount": "40"}, "not a category slug"),
    ],
)
def test_bad_rows_are_skipped_with_a_reason(cells, problem):
    watches, problems = watches_of(row(name="Good", keywords="x", min_discount="40"), row(name="A", **cells))
    assert [w.name for w in watches] == ["Good"]
    assert len(problems) == 1 and problems[0].startswith("dòng 3: ") and problem in problems[0]


def test_max_pages_column():
    watches, problems = watches_of(
        row(name="A", keywords="x", min_discount="40", max_pages="5"), row(name="B", keywords="x", min_discount="40")
    )
    assert [w.max_pages for w in watches] == [5, None] and problems == []
    watches, _ = watches_of(row(name="I", keywords="x", min_discount="40", interval_minutes="120"))
    assert watches[0].interval_minutes == 120
    _, problems = watches_of(row(name="C", keywords="x", min_discount="40", max_pages="0"))
    assert len(problems) == 1 and "greater than 0" in problems[0]


def test_category_with_ampersand():
    watches, problems = watches_of(
        row(name="Loa", categories="shop-portable-speakers-&-boomboxes", min_discount="30", max_pages="2")
    )
    assert problems == [] and watches[0].categories == ["shop-portable-speakers-&-boomboxes"]


def test_product_rows():
    link = "https://www.lazada.vn/products/loa-jbl-go-3-i2345678-s9876.html?spm=a2o4n.searchlist"
    watches, problems = watches_of(row(name="JBL", products=link, max_price="600.000"))
    assert problems == [] and [str(t) for t in watches[0].targets] == [
        "product 'https://www.lazada.vn/products/loa-jbl-go-3-i2345678-s9876.html'"
    ]
    _, problems = watches_of(row(name="Bad", products="https://shopee.vn/x", max_price="1"))
    assert len(problems) == 1 and "not a Lazada product link" in problems[0]


def test_aff_link_column():
    a, b = "https://www.lazada.vn/products/a-i1-s1.html", "https://www.lazada.vn/products/b-i2-s2.html"
    watches, problems = watches_of(
        row(name="OK", products=f"{a}, {b}", aff_link="https://s.lazada.vn/A, https://s.lazada.vn/B", max_price="1")
    )
    assert problems == [] and watches[0].aff_links == ["https://s.lazada.vn/A", "https://s.lazada.vn/B"]
    _, problems = watches_of(row(name="Bad", products=f"{a}, {b}", aff_link="https://s.lazada.vn/A", max_price="1"))
    assert len(problems) == 1 and "aff_link: cần 2 link" in problems[0]


def test_duplicate_name_is_skipped():
    _, problems = watches_of(
        row(name="A", keywords="x", min_discount="40"), row(name="A", keywords="y", min_sold="1")
    )
    assert problems == ["dòng 3: tên 'A' bị trùng"]


def test_example_csv_is_valid():
    from pathlib import Path

    text = (Path(__file__).parent.parent / "watches.example.csv").read_text(encoding="utf-8")
    watches, problems = parse_sheet(text)
    assert problems == [] and [w.name for w in watches] == ["Phone", "Gaming keyboard", "Mousepad"]


def test_product_example_csv_is_valid():
    from pathlib import Path

    text = (Path(__file__).parent.parent / "products.example.csv").read_text(encoding="utf-8")
    watches, problems = parse_sheet(text)
    assert problems == [] and [w.name for w in watches] == ["JBL Go 3", "Robot hút bụi", "Tai nghe"]
    assert len(watches[1].products) == 2


def config():
    window = {"start": "08:00", "end": "09:00", "interval_minutes": 30}
    return parse_config(
        {"sites": {"lazada": {"schedule": {"windows": [window]}}}, "watch_sheet_url": "https://sheet"}
    )


def load(tmp_path, handler):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return asyncio.run(load_watches(config(), tmp_path, client))


def csv_response(text):
    return httpx.Response(200, text=text, headers={"content-type": "text/csv"})


def test_sheet_then_saved_copy(tmp_path):
    def down(request):
        raise httpx.ConnectError("offline")

    watches, problems = load(tmp_path, down)  # no saved copy yet: nothing to check
    assert watches == [] and "không tải được" in problems[0]

    watches, _ = load(
        tmp_path, lambda r: csv_response(HEADER + row(name="From sheet", keywords="x", min_discount="40"))
    )
    assert [w.name for w in watches] == ["From sheet"]

    watches, problems = load(tmp_path, down)  # uses the copy saved above
    assert [w.name for w in watches] == ["From sheet"] and problems == []


def test_unpublished_sheet_is_not_used(tmp_path):
    html = httpx.Response(200, text="<html>Sign in</html>", headers={"content-type": "text/html"})
    watches, problems = load(tmp_path, lambda r: html)
    assert watches == [] and "Anyone with the link" in problems[0]


@pytest.mark.parametrize("cell, value", [("40", 40), ("40%", 40), ("40,5%", 40.5), ("4.5", 4.5), ("", None)])
def test_decimal(cell, value):
    assert decimal(cell, "c") == value


@pytest.mark.parametrize(
    "cell, value", [("1500000", 1500000), ("1.500.000", 1500000), ("1,500,000₫", 1500000), ("", None)]
)
def test_whole_number(cell, value):
    assert whole_number(cell, "c") == value


def test_sheet_without_enabled_column_runs_every_row():
    watches, problems = parse_sheet("name,keywords,min_discount\nA,x,40\nB,y,40\n")
    assert problems == [] and [w.name for w in watches] == ["A", "B"]


SHEET_ID = "11xfouDenUK1c-XlANDWVpsPJshdmiRyGXPHKATsDSpk"


@pytest.mark.parametrize(
    "link, expected",
    [
        (
            f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/edit?gid=0#gid=0",
            f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/export?format=csv&gid=0",
        ),
        (
            f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/edit#gid=123",
            f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/export?format=csv&gid=123",
        ),
        (
            f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/edit",
            f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/export?format=csv&gid=0",
        ),
        (
            "https://docs.google.com/spreadsheets/d/e/2PACX-abc/pub?gid=0&single=true&output=csv",
            "https://docs.google.com/spreadsheets/d/e/2PACX-abc/pub?gid=0&single=true&output=csv",
        ),
    ],
)
def test_csv_url(link, expected):
    assert csv_url(link) == expected


def test_product_tab_is_read_too(tmp_path):
    cfg = config().model_copy(update={"product_sheet_url": "https://products"})
    link = "https://www.lazada.vn/products/loa-i1-s2.html"
    tabs = {
        "sheet": HEADER + row(name="Phone", categories="dien-thoai-di-dong", min_discount="40"),
        "products": HEADER + row(name="JBL", products=link, max_price="600000") + row(name="Bad", max_price="x"),
    }
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: csv_response(tabs[r.url.host])))
    watches, problems = asyncio.run(load_watches(cfg, tmp_path, client))
    assert [w.name for w in watches] == ["Phone", "JBL"]
    assert len(problems) == 1 and problems[0].startswith("sản phẩm dòng 3: ")
    assert (tmp_path / "products.csv").exists()
