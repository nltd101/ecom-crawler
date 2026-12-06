"""Shopee: OFF for now (not in sites.SITES). Kept for later.

Shopee's search API needs headers its own page script signs, and usually a logged-in session, so it
needs a real browser. To turn it on: add "shopee": shopee to SITES and a "shopee" entry to Config.sites (config.py),
then run `ecom-crawler unblock shopee` and log in.
"""

from pathlib import Path
from urllib.parse import quote

from ecom_crawler.models import Blocked, LoginRequired, Product, Target
from ecom_crawler.sites.browser import open_page, wait_for_user

PRICE_UNIT = 100000  # Shopee API prices are VND × 100000
SEARCH_API = "/api/v4/search/search_items"
IMAGE_BASE = "https://down-vn.img.susercontent.com/file/"


def new_session(data_dir: Path, headless: bool = True):
    return open_page(data_dir / "browser" / "shopee", headless)


async def unblock(data_dir: Path) -> None:
    async with new_session(data_dir, headless=False) as page:
        await wait_for_user(page, "https://shopee.vn/buyer/login", "Log in to Shopee.")


def parse(data: dict) -> list[Product]:
    products = []
    for item in data.get("items") or []:
        it = item.get("item_basic") or item
        price = it.get("price") or it.get("price_min")
        if not price or not it.get("itemid"):
            continue
        shop_id, item_id = it.get("shopid"), it["itemid"]
        before = it.get("price_before_discount") or 0
        sold = it.get("historical_sold", it.get("sold"))
        rating = (it.get("item_rating") or {}).get("rating_star")
        products.append(
            Product(
                site="shopee",
                item_id=f"{shop_id}.{item_id}",
                name=it.get("name") or "",
                url=f"https://shopee.vn/product/{shop_id}/{item_id}",
                price=price // PRICE_UNIT,
                original_price=before // PRICE_UNIT if before else None,
                image_url=f"{IMAGE_BASE}{it['image']}" if it.get("image") else None,
                rating=float(rating) if rating else None,
                sold=int(sold) if sold is not None else None,
                is_mall=bool(it.get("is_official_shop")),
                seller=it.get("shop_name"),
            )
        )
    return products


async def search(page, target: Target, page_no: int) -> list[Product]:
    from playwright.async_api import TimeoutError as PlaywrightTimeout

    if target.kind != "keyword":
        raise NotImplementedError("shopee: only keyword search for now")
    keyword = target.value

    # the page signs its own API request; we read the JSON it gets back
    url = f"https://shopee.vn/search?keyword={quote(keyword)}&page={page_no - 1}"
    try:
        async with page.expect_response(lambda r: SEARCH_API in r.url, timeout=30000) as info:
            await page.goto(url, wait_until="domcontentloaded")
        resp = await info.value
    except PlaywrightTimeout:
        if "login" in page.url:
            raise LoginRequired(page.url) from None
        raise Blocked(f"no search response, url {page.url}") from None
    if "login" in page.url:
        raise LoginRequired(page.url)
    data = await resp.json()
    if resp.status != 200 or data.get("error"):
        raise Blocked(f"status {resp.status}, error {data.get('error')}")
    return parse(data)
