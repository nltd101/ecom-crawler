"""Lazada, through a real browser (Playwright).

Plain HTTP requests get Lazada's slider captcha: its bot check needs cookies that only its own scripts create.
"""

import json
import logging
import random
import re
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlencode

from playwright.async_api import Error as PlaywrightError

from ecom_crawler.models import Blocked, LoginRequired, Product, Target
from ecom_crawler.sites.browser import open_page, wait_for_user

log = logging.getLogger(__name__)

HOME = "https://www.lazada.vn/"
DEBUG_DIR: Path | None = None  # set by new_session: product pages that can't be read are saved here


@asynccontextmanager
async def new_session(data_dir: Path, headless: bool = True):
    global DEBUG_DIR
    DEBUG_DIR = data_dir / "debug"
    async with open_page(data_dir / "browser" / "lazada", headless) as page:
        await page.goto(HOME, wait_until="domcontentloaded")  # lets Lazada's scripts set their cookies
        yield page


async def unblock(data_dir: Path) -> None:
    async with new_session(data_dir, headless=False) as page:
        await wait_for_user(
            page,
            listing_url(Target("keyword", "dien thoai"), 1),
            "If a slider shows, drag it until the product list shows.",
        )


def listing_url(target: Target, page_no: int) -> str:
    """The page a person would open: a keyword search, a category page, or the product link itself."""
    if target.kind == "product":
        return target.value
    if target.kind == "category":
        return f"{HOME}{target.value}/?" + urlencode({"page": page_no})
    return f"{HOME}catalog/?" + urlencode({"q": target.value, "page": page_no})


def is_bot_check(url_or_text: str) -> bool:
    """Lazada's bot check: a captcha page (".../_____tmd_____/punish?x5secdata=...") or {"ret": ["RGV587_ERROR..."]}."""
    return any(mark in url_or_text for mark in ("punish", "x5secdata", "RGV587"))


def parse_count(text: str | None) -> int | None:
    """'1.2K sold' / 'Đã bán 1,2k' / '1.234 sold' -> 1200 / 1200 / 1234."""
    m = re.search(r"(\d+(?:[.,]\d+)*)\s*([kK])?", text or "")
    if not m:
        return None
    if m.group(2):
        return int(float(m.group(1).replace(",", ".")) * 1000)
    return int(re.sub(r"[.,]", "", m.group(1)))


def parse(data: dict) -> list[Product]:
    products = []
    for it in (data.get("mods") or {}).get("listItems") or []:
        if not it.get("price") or not it.get("itemId"):
            continue
        item_url = it.get("itemUrl") or ""
        price = int(float(it["price"]))
        original = int(float(it["originalPrice"])) if it.get("originalPrice") else None
        products.append(
            Product(
                site="lazada",
                item_id=str(it["itemId"]),
                name=it.get("name") or "",
                url=("https:" + item_url) if item_url.startswith("//") else item_url,
                price=price,
                original_price=original,
                image_url=it.get("image"),
                rating=float(it["ratingScore"]) if it.get("ratingScore") else None,
                sold=parse_count(it.get("itemSoldCntShow")),
                is_mall="lazmall" in json.dumps(it.get("icons") or []).lower(),
                seller=it.get("sellerName"),
                brand=it.get("brandName") if it.get("brandName") not in (None, "", "No Brand") else None,
            )
        )
    return products


# a product page's structured data (schema.org Product), the same for search engines
READ_LD_JSON = """() => [...document.querySelectorAll('script[type="application/ld+json"]')].flatMap(s => {
  try { const d = JSON.parse(s.textContent); return Array.isArray(d) ? d : (d['@graph'] || [d]) } catch (e) { return [] }
})"""

# where a product page shows its prices: JSON in its scripts (a number like 1290000.00), or on screen (text
# like "475,000" or "₫ 750,000") in the 2025 design (pdp-v2-...) or the older one (pdp-price_type_...)
SALE_PRICE = [
    ("json", r'"salePrice"\s*:\s*\{[^{}]*?"value"\s*:\s*"?(\d+(?:\.\d+)?)'),
    ("screen", r'salePrice-amount[^>]*>([^<]+)<'),
    ("screen", r'pdp-price_type_normal[^>]*>([^<]+)<'),
]
ORIGINAL_PRICE = [
    ("json", r'"originalPrice"\s*:\s*\{[^{}]*?"value"\s*:\s*"?(\d+(?:\.\d+)?)'),
    ("screen", r'originalPrice-amount[^>]*>([^<]+)<'),
    ("screen", r'pdp-price_type_deleted[^>]*>([^<]+)<'),
]
PRICE_ON_SCREEN = '[class*="salePrice-amount"], .pdp-price_type_normal'  # what to wait for


def money(html: str, patterns: list[tuple[str, str]]) -> int | None:
    for kind, pattern in patterns:
        if m := re.search(pattern, html):
            text = m.group(1)
            return int(float(text)) if kind == "json" else int(re.sub(r"\D", "", text) or 0) or None
    return None


def product_from(url: str, ld_json: list, html: str) -> Product:
    """The product on its own page: structured data first, then the prices in the page."""
    item = re.search(r"-i(\d+)", url)
    info = next((d for d in ld_json if isinstance(d, dict) and d.get("@type") == "Product"), {})
    offers = info.get("offers") or {}
    offers = (offers[0] if offers else {}) if isinstance(offers, list) else offers
    price = offers.get("lowPrice") or offers.get("price")
    price = int(float(price)) if price else money(html, SALE_PRICE)
    if not item or not price:
        raise ValueError(f"no price found on {url[:120]}")
    title = re.search(r'<meta property="og:title" content="([^"]*)"', html)
    image = info.get("image")
    rating = (info.get("aggregateRating") or {}).get("ratingValue")
    brand = info.get("brand")
    brand = brand.get("name") if isinstance(brand, dict) else brand
    return Product(
        site="lazada",
        item_id=item.group(1),
        name=info.get("name") or (title.group(1) if title else ""),
        url=url,
        price=price,
        original_price=money(html, ORIGINAL_PRICE),
        image_url=image[0] if isinstance(image, list) and image else image or None,
        rating=float(rating) if rating else None,
        sold=None,  # not on the product page
        is_mall=False,  # not reliable on the product page (every page links to LazMall): mall_only fails
        seller=None,
        brand=brand if brand not in (None, "", "No Brand") else None,
    )


# any object of the page's own scripts that holds the product list (it was window.pageData)
FIND_LIST = """() => {
  for (const key of Object.keys(window)) {
    try { if (window[key]?.mods?.listItems) return window[key] } catch (e) {}
  }
  return null
}"""


async def search(page, target: Target, page_no: int) -> list[Product]:
    """Open the listing page like a person (coming from the previous page, then scrolling through it) and read
    the products: from the page's scripts, or from the JSON the page loads in the background."""
    answers = []  # every response the page gets while we are on it

    def collect(response):  # a Python function: Playwright can't take a builtin like answers.append
        answers.append(response)

    page.on("response", collect)
    try:
        resp = await page.goto(listing_url(target, page_no), wait_until="domcontentloaded", referer=page.url)
        if "login" in page.url:
            raise LoginRequired(page.url)
        if is_bot_check(page.url) or (resp is not None and resp.status in (403, 429)):
            raise Blocked(f"captcha: {page.url[:120]}")
        if resp is None or resp.status != 200:
            # e.g. a category slug that doesn't exist: skip it, but don't pause the site
            raise ValueError(f"unexpected answer: status {resp.status if resp else None}, url {page.url[:120]}")
        try:
            for _ in range(random.randint(3, 6)):  # read down the list
                await page.mouse.move(random.randint(200, 1000), random.randint(200, 700))
                await page.mouse.wheel(0, random.randint(300, 900))
                await page.wait_for_timeout(random.randint(800, 2500))
            if target.kind == "product":
                try:  # the price is filled in by the page's scripts, after the page itself has loaded
                    await page.wait_for_selector(PRICE_ON_SCREEN, timeout=15_000)
                except PlaywrightError:
                    pass  # read what is there; product_from says if there is no price
                ld_json, html = await page.evaluate(READ_LD_JSON), await page.content()
                try:
                    return [product_from(target.value, ld_json, html)]
                except ValueError:
                    if is_bot_check(page.url) or is_bot_check(html):
                        raise Blocked(f"captcha: {page.url[:120]}") from None
                    if DEBUG_DIR:  # keep the page, so the reader can be fixed
                        DEBUG_DIR.mkdir(parents=True, exist_ok=True)
                        saved = DEBUG_DIR / f"product-{re.sub(r'[^0-9]', '', target.value)[-12:]}.html"
                        saved.write_text(html, encoding="utf-8")
                        log.warning("product page saved to %s", saved)
                    raise
            data = await page.evaluate(FIND_LIST)
            html = "" if data else await page.content()
        except PlaywrightError:
            # the page sent the browser on while we were on it, usually to the captcha
            if is_bot_check(page.url):
                raise Blocked(f"redirected to the captcha: {page.url[:120]}") from None
            raise ValueError(f"redirected to {page.url[:120]}") from None
    finally:
        page.remove_listener("response", collect)

    json_answers = [r for r in answers if "json" in r.headers.get("content-type", "")]
    for r in [] if data else json_answers:
        try:
            body = await r.json()
        except Exception:  # body gone (redirect) or not JSON after all
            continue
        if is_bot_check(json.dumps(body)[:500]):
            raise Blocked(f"captcha answer from {r.url[:120]}")
        if isinstance(body, dict) and (body.get("mods") or {}).get("listItems"):
            data = body
            break
    if not data:
        if is_bot_check(page.url) or is_bot_check(html):
            raise Blocked(f"captcha: {page.url[:120]}")
        urls = ", ".join(r.url.split("?")[0][:80] for r in json_answers[:8]) or "none"
        raise ValueError(f"no product list on {page.url[:120]}; JSON the page loaded: {urls}")
    return parse(data)
