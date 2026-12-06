import asyncio
import json
import logging
import time
from html import escape

import httpx

from ecom_crawler.models import Product, Target

log = logging.getLogger(__name__)

SEND_GAP_SECONDS = 3  # Telegram allows about 20 messages a minute in a group
MAX_TAGS = 50  # customers tagged per message, so it stays well under Telegram's 4096 characters


def dong(n: int) -> str:
    """448125 -> "448.125 đ" (the template's way of writing prices)."""
    return f"{n:,}".replace(",", ".") + " đ"


def sold_count(n: int) -> str:
    """1234 -> "1,2k", 56 -> "56"."""
    return f"{n / 1000:.1f}k".replace(".", ",").replace(",0k", "k") if n >= 1000 else str(n)


def format_deal(watch: str, p: Product, lowest: int | None = None, subscribers=(), link: str | None = None) -> str:
    """One message for one product, in the group's template:

    ⚡️ Nổ Kèo: <brand> | <sheet row name>
    📌 <product name>
    💰 Giá : <price> (-<discount>%)
    🏷️ Giá gốc: <original price>
    📉 Giá thấp nhất: <lowest price the bot saw before, if any>
    ⭐ <rating> | 🛒 Đã bán <sold>
    (a line or part the site doesn't give is left out)
    🔗 Húp Ngay: <the affiliate link from the sheet, else the product link>
    🔔 <subscribers to tag>
    """
    lines = [
        "⚡️ Nổ Kèo: " + escape(" | ".join(filter(None, [p.brand, watch]))),
        "📌 " + escape(p.name[:200]),
        f"💰 Giá : {dong(p.price)}" + (f" (-{p.discount_pct:.0f}%)" if p.discount_pct >= 1 else ""),
        f"🏷️ Giá gốc: {dong(p.original_price)}" if p.discount_pct >= 1 else "",
        f"📉 Giá thấp nhất: {dong(lowest)}" if lowest else "",
        " | ".join(
            filter(None, [f"⭐ {p.rating:.1f}" if p.rating else "", f"🛒 Đã bán {sold_count(p.sold)}" if p.sold else ""])
        ),
        "🔗 Húp Ngay: " + escape(link or p.url),
        # a mention by user id notifies the customer, with or without a @username
        "🔔 " + ", ".join(f'<a href="tg://user?id={uid}">{escape(name)}</a>' for uid, name in subscribers[:MAX_TAGS])
        if subscribers
        else "",
    ]
    return "\n".join(line for line in lines if line)


def subscribe_button(site: str, target: Target) -> str:
    """Two buttons under each deal: subscribe and unsubscribe (the same for everyone in the group)."""
    key = target.sub_key(site)
    buttons = [
        {"text": "🔔 Theo dõi", "callback_data": "sub:" + key},
        {"text": "🔕 Bỏ theo dõi", "callback_data": "uns:" + key},
    ]
    return json.dumps({"inline_keyboard": [buttons]})


def handle_click(update: dict, store, now: float) -> tuple[str, str] | None:
    """A click on a subscribe button: (callback query id, the answer to show the customer); None for anything else."""
    click = update.get("callback_query") or {}
    action, _, key = (click.get("data") or "").partition(":")
    user = click.get("from") or {}
    if action == "sub":
        name = " ".join(filter(None, [user.get("first_name"), user.get("last_name")])) or user.get("username") or "bạn"
        if store.subscribe(key, user["id"], name, now):
            return click["id"], "🔔 Đã theo dõi! Bạn sẽ được tag khi có ưu đãi mới."
        return click["id"], "✅ Bạn đang theo dõi rồi."
    if action == "uns":
        if store.unsubscribe(key, user["id"]):
            return click["id"], "🔕 Đã bỏ theo dõi."
        return click["id"], "Bạn chưa theo dõi mục này."
    return None


class Telegram:
    def __init__(self, token: str, chat_id: str, client: httpx.AsyncClient | None = None):
        self.base = f"https://api.telegram.org/bot{token}/"
        self.chat_id = chat_id
        self.client = client or httpx.AsyncClient(timeout=30)

    async def call(self, method: str, data: dict):
        for attempt in range(4):
            resp = await self.client.post(self.base + method, data=data)
            if resp.status_code != 429 or attempt == 3:
                break
            wait = (resp.json().get("parameters") or {}).get("retry_after", 5)
            log.warning("telegram rate limited, retrying in %ss", wait)
            await asyncio.sleep(wait)
        if resp.status_code != 200:
            # resp.request.url holds the bot token: log only the method and Telegram's description
            raise RuntimeError(f"telegram {method}: {resp.status_code} {resp.text[:200]}")
        return resp.json().get("result")

    async def send_deal(
        self, watch: str, site: str, target: Target, p: Product, reason: str, lowest=None, subscribers=(), link=None
    ) -> None:
        text = format_deal(watch, p, lowest, subscribers, link)
        # Telegram's card for the product page (also under an affiliate link): title, a short description and a
        # small photo, all taken by Telegram from the page
        preview = json.dumps({"url": p.url, "prefer_small_media": True})
        await self.call(
            "sendMessage",
            {
                "chat_id": self.chat_id,
                "text": text,
                "parse_mode": "HTML",
                "link_preview_options": preview,
                "reply_markup": subscribe_button(site, target),
            },
        )
        await asyncio.sleep(SEND_GAP_SECONDS)


    async def send_text(self, text: str) -> None:
        await self.call("sendMessage", {"chat_id": self.chat_id, "text": text})

    async def listen(self, store, clock=time.time) -> None:
        """Forever: take customers' clicks on the subscribe buttons (long polling getUpdates)."""
        offset = 0
        while True:
            try:
                updates = await self.call(
                    "getUpdates",
                    {"offset": offset, "timeout": 20, "allowed_updates": json.dumps(["callback_query"])},
                )
                for update in updates:
                    offset = update["update_id"] + 1
                    if answer := handle_click(update, store, clock()):
                        await self.call("answerCallbackQuery", {"callback_query_id": answer[0], "text": answer[1]})
            except httpx.HTTPError as e:  # network hiccup or timeout: no traceback, just retry
                log.warning("telegram: reading button clicks failed (%s: %s), retrying in 10s", type(e).__name__, e)
                await asyncio.sleep(10)
            except Exception:
                log.exception("telegram: reading button clicks failed, retrying in 10s")
                await asyncio.sleep(10)


class Printer:
    """Prints instead of sending, for --dry-run."""

    async def send_deal(
        self, watch: str, site: str, target: Target, p: Product, reason: str, lowest=None, subscribers=(), link=None
    ) -> None:
        print(f"[{watch}] {target} ✅ {reason}", format_deal(watch, p, lowest, subscribers, link), sep="\n", end="\n\n")

    async def send_text(self, text: str) -> None:
        print(f"[admin] {text}\n")
