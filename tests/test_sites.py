import asyncio
import json
from pathlib import Path

import pytest

from ecom_crawler.models import Blocked, Product, Target
from ecom_crawler.sites import lazada, shopee

FIXTURES = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_lazada_parse():
    first, second = lazada.parse(load("lazada_search.json"))  # the item without a price is dropped
    assert first == Product(
        site="lazada",
        item_id="2345678901",
        name="Nồi chiên không dầu Philips HD9252 4.1L",
        url="https://www.lazada.vn/products/noi-chien-philips-i2345678901-s123.html",
        price=1290000,
        original_price=2490000,
        image_url="https://img.lazcdn.com/g/p/abc.jpg",
        rating=4.8235,
        sold=1200,
        is_mall=True,
        seller="Philips Official Store",
    )
    assert first.discount_pct == 48.2
    assert (second.original_price, second.rating, second.sold, second.is_mall) == (None, None, 1234, False)
    assert second.discount_pct == 0


@pytest.mark.parametrize(
    "text, n",
    [
        ("1.2K sold", 1200),
        ("Đã bán 1,2k", 1200),
        ("350 sold", 350),
        ("1.234", 1234),
        ("", None),
        (None, None),
    ],
)
def test_parse_count(text, n):
    assert lazada.parse_count(text) == n


def test_shopee_parse():
    first, second = shopee.parse(load("shopee_search.json"))
    assert first == Product(
        site="shopee",
        item_id="778899.22334455",
        name="Robot hút bụi lau nhà Xiaomi S10",
        url="https://shopee.vn/product/778899/22334455",
        price=3990000,
        original_price=7900000,
        image_url="https://down-vn.img.susercontent.com/file/vn-11134207-abc",
        rating=4.91,
        sold=1530,
        is_mall=True,
        seller="Xiaomi Official",
    )
    assert (second.price, second.original_price, second.rating, second.sold) == (100000, None, None, 3)


def test_empty_responses():
    assert lazada.parse({}) == [] and shopee.parse({"items": None}) == []


@pytest.mark.parametrize(
    "target, page_no, expected",
    [
        (Target("keyword", "nồi chiên"), 2, "https://www.lazada.vn/catalog/?q=n%E1%BB%93i+chi%C3%AAn&page=2"),
        (Target("category", "dien-thoai-di-dong"), 1, "https://www.lazada.vn/dien-thoai-di-dong/?page=1"),
    ],
)
def test_lazada_url(target, page_no, expected):
    assert lazada.listing_url(target, page_no) == expected


class FakePage:
    """Just enough of a Playwright page for lazada.search."""

    def __init__(self, status=200, url_after="", page_data=None, html="<html></html>", answers=()):
        self.url, self.status, self.url_after = lazada.HOME, status, url_after
        self.page_data, self.html, self.answers, self.visits = page_data, html, answers, []
        self.mouse, self.listeners = self, []

    def on(self, event, handler):
        self.listeners.append(handler)

    def remove_listener(self, event, handler):
        self.listeners.remove(handler)

    async def goto(self, url, wait_until=None, referer=None):
        self.visits.append((url, referer))
        self.url = self.url_after or url
        for answer in self.answers:
            for listener in self.listeners:
                listener(answer)
        return type("Resp", (), {"status": self.status})()

    async def move(self, x, y):
        pass

    async def wheel(self, dx, dy):
        pass

    async def wait_for_timeout(self, ms):
        pass

    async def wait_for_selector(self, selector, timeout=None):
        pass

    async def evaluate(self, script):
        return self.page_data

    async def content(self):
        return self.html


def search(page, page_no=1):
    return asyncio.run(lazada.search(page, Target("category", "dien-thoai-di-dong"), page_no))


def test_lazada_search_reads_the_page_and_comes_from_the_previous_one():
    page = FakePage(page_data=load("lazada_search.json"))
    assert len(search(page, 1)) == 2
    search(page, 2)
    assert page.visits == [
        ("https://www.lazada.vn/dien-thoai-di-dong/?page=1", "https://www.lazada.vn/"),
        ("https://www.lazada.vn/dien-thoai-di-dong/?page=2", "https://www.lazada.vn/dien-thoai-di-dong/?page=1"),
    ]


class FakeAnswer:
    def __init__(self, url, body, content_type="application/json"):
        self.url, self.body, self.headers = url, body, {"content-type": content_type}

    async def json(self):
        return self.body


def test_lazada_search_reads_the_list_the_page_loads():
    page = FakePage(
        answers=[
            FakeAnswer("https://www.lazada.vn/logo.png", None, "image/png"),
            FakeAnswer("https://acs.lazada.vn/other", {"ok": True}),
            FakeAnswer("https://www.lazada.vn/dien-thoai-di-dong/?ajax=true&page=1", load("lazada_search.json")),
        ]
    )
    assert len(search(page)) == 2
    assert page.listeners == []


def test_lazada_no_list_names_the_json_the_page_loaded():
    page = FakePage(answers=[FakeAnswer("https://acs.lazada.vn/h5/mtop.x/1.0/?a=1", {"ok": True})])
    with pytest.raises(ValueError, match="acs.lazada.vn/h5/mtop.x/1.0/$"):
        search(page)


@pytest.mark.parametrize(
    "page",
    [
        FakePage(answers=[FakeAnswer("https://acs.lazada.vn/x", {"ret": ["RGV587_ERROR::SM"]})]),
        FakePage(url_after="https://www.lazada.vn//_____tmd_____/punish?x5secdata=1"),
        FakePage(status=429),
        FakePage(html='<script>var url = "//www.lazada.vn//_____tmd_____/punish?x5secdata=1"</script>'),
    ],
)
def test_lazada_captcha_is_blocked(page):
    with pytest.raises(Blocked):
        search(page)


@pytest.mark.parametrize("page", [FakePage(status=404), FakePage()])
def test_lazada_other_bad_answers_are_not_blocks(page):
    with pytest.raises(ValueError):
        search(page)


def test_deal_message_follows_the_template(make_product):
    from ecom_crawler.telegram import format_deal

    p = make_product(
        name="Tai nghe mở FIIL GS LINKS", price=475000, original_price=750000, rating=4.8, sold=1234,
        brand="fiil", url="https://www.lazada.vn/p",
    )
    assert format_deal("Tai nghe Bluetooth", p, lowest=470000) == (
        "⚡️ Nổ Kèo: fiil | Tai nghe Bluetooth\n"
        "📌 Tai nghe mở FIIL GS LINKS\n"
        "💰 Giá : 475.000 đ (-37%)\n"
        "🏷️ Giá gốc: 750.000 đ\n"
        "📉 Giá thấp nhất: 470.000 đ\n"
        "⭐ 4.8 | 🛒 Đã bán 1,2k\n"
        "🔗 Húp Ngay: https://www.lazada.vn/p"
    )
    assert format_deal("W", p, link="https://s.lazada.vn/x").endswith("🔗 Húp Ngay: https://s.lazada.vn/x")
    # no brand, no discount, no rating or sold count (a product page), new product
    bare = make_product(brand=None, original_price=None, rating=None, sold=None)
    text = format_deal("Tai nghe", bare)
    assert text.startswith("⚡️ Nổ Kèo: Tai nghe\n")
    assert "(-" not in text and "Giá gốc" not in text and "⭐" not in text and "Đã bán" not in text
    assert "Giá thấp nhất" not in text


def test_sold_count():
    from ecom_crawler.telegram import sold_count

    assert [sold_count(n) for n in (56, 1000, 1234, 15600)] == ["56", "1k", "1,2k", "15,6k"]


def test_deal_message_tags_subscribers(make_product):
    from ecom_crawler.telegram import format_deal

    text = format_deal("W", make_product(), subscribers=[(7, "Lan <3")])
    assert text.endswith('🔔 <a href="tg://user?id=7">Lan &lt;3</a>')


def test_subscribe_buttons_and_clicks():
    from ecom_crawler.store import Store
    from ecom_crawler.telegram import handle_click, subscribe_button

    target = Target("category", "shop-portable-speakers-&-boomboxes")
    sub, uns = json.loads(subscribe_button("lazada", target))["inline_keyboard"][0]
    assert (sub["text"], uns["text"]) == ("🔔 Theo dõi", "🔕 Bỏ theo dõi")
    assert all(len(b["callback_data"].encode()) <= 64 for b in (sub, uns))

    store, key = Store(":memory:"), target.sub_key("lazada")

    def click(button, at):
        update = {"callback_query": {"id": "q", "data": button["callback_data"], "from": {"id": 7, "first_name": "Lan"}}}
        return handle_click(update, store, at)[1]

    assert click(sub, 1.0).startswith("🔔 Đã theo dõi") and store.subscribers(key) == [(7, "Lan")]
    assert click(sub, 2.0) == "✅ Bạn đang theo dõi rồi." and store.subscribers(key) == [(7, "Lan")]
    assert click(uns, 3.0) == "🔕 Đã bỏ theo dõi." and store.subscribers(key) == []
    assert click(uns, 4.0) == "Bạn chưa theo dõi mục này."
    assert handle_click({"message": {}}, store, 5.0) is None



PRODUCT_LINK = "https://www.lazada.vn/products/loa-jbl-go-3-i2345678-s9876.html"


def test_product_page_from_structured_data():
    ld_json = [
        {"@type": "BreadcrumbList"},
        {
            "@type": "Product",
            "name": "Loa JBL Go 3",
            "brand": {"@type": "Brand", "name": "JBL"},
            "image": ["https://img/1.jpg"],
            "offers": {"@type": "AggregateOffer", "lowPrice": "590000.00"},
            "aggregateRating": {"ratingValue": "4.9"},
        },
    ]
    html = '<span class="pdp-price pdp-price_type_deleted">₫1.190.000</span>'
    p = lazada.product_from(PRODUCT_LINK, ld_json, html)
    assert (p.item_id, p.name, p.price, p.original_price, p.rating) == ("2345678", "Loa JBL Go 3", 590000, 1190000, 4.9)
    assert p.brand == "JBL"
    assert round(p.discount_pct) == 50 and p.sold is None


def test_product_page_from_its_scripts_and_screen():
    html = (
        '<meta property="og:title" content="Loa JBL Go 3">'
        '"skuInfos":{"0":{"price":{"salePrice":{"text":"590.000 ₫","value":590000},'
        '"originalPrice":{"text":"1.190.000 ₫","value":1190000}}}}'
    )
    p = lazada.product_from(PRODUCT_LINK, [], html)
    assert (p.name, p.price, p.original_price) == ("Loa JBL Go 3", 590000, 1190000)
    on_screen = '<span class="pdp-price pdp-price_type_normal">₫590.000</span>'
    assert lazada.product_from(PRODUCT_LINK, [], on_screen).price == 590000


def test_product_page_2025_design():
    # from a real page (data/debug/product-117210919109.html): no price in the structured data
    html = (
        '<div class="pdp-v2-product-price-content-salePrice"><span class="pdp-v2-product-price-content-salePrice-sign">'
        '₫</span><span class="pdp-v2-product-price-content-salePrice-amount">475,000</span></div>'
        '<div class="pdp-v2-product-price-content-originalPrice"><span class="pdp-v2-product-price-content-'
        'originalPrice-amount">₫ 750,000</span><span class="pdp-v2-product-price-content-originalPrice-discount">'
        "-37%</span></div>"
    )
    ld_json = [{"@type": "Product", "name": "Gutek Gt230", "brand": {"@type": "Brand", "name": "GUTEK"}}]
    p = lazada.product_from(PRODUCT_LINK, ld_json, html)
    assert (p.price, p.original_price, round(p.discount_pct), p.brand) == (475000, 750000, 37, "GUTEK")


def test_product_page_without_a_price():
    with pytest.raises(ValueError, match="no price"):
        lazada.product_from(PRODUCT_LINK, [], "<html></html>")


def test_product_target_opens_the_link_and_reads_one_product():
    page = FakePage(page_data=[{"@type": "Product", "name": "Loa", "offers": {"price": 590000}}])
    products = asyncio.run(lazada.search(page, Target("product", PRODUCT_LINK), 1))
    assert [p.item_id for p in products] == ["2345678"] and page.visits[0][0] == PRODUCT_LINK
