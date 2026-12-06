import hashlib
from dataclasses import dataclass
from typing import Literal, NamedTuple


def vnd(n: int) -> str:
    """1290000 -> "1.290.000₫" """
    return f"{n:,}".replace(",", ".") + "₫"


class Target(NamedTuple):
    """What a watch fetches: a keyword search, a category listing, or one product page."""

    kind: Literal["keyword", "category", "product"]
    value: str  # the keyword text, the category slug (e.g. "dien-thoai-di-dong"), or the product link

    def __str__(self) -> str:
        return f"{self.kind} {self.value!r}"

    def sub_key(self, site: str) -> str:
        """Short id of this category/keyword on a site, for the subscribe button (Telegram allows 64 bytes)."""
        return hashlib.sha1(f"{site}:{self}".encode()).hexdigest()[:16]


@dataclass
class Product:
    site: str
    item_id: str
    name: str
    url: str
    price: int
    original_price: int | None = None
    image_url: str | None = None
    rating: float | None = None
    sold: int | None = None
    is_mall: bool | None = None
    seller: str | None = None
    brand: str | None = None  # None when the site says "No Brand"

    @property
    def key(self) -> tuple[str, str]:
        return self.site, self.item_id

    @property
    def discount_pct(self) -> float:
        # computed from prices: the site's own discount label isn't trusted
        if not self.original_price or self.original_price <= self.price:
            return 0.0
        return round((self.original_price - self.price) / self.original_price * 100, 1)


@dataclass
class Result:
    passed: bool
    reason: str = ""


class Blocked(Exception):
    """The site refused or challenged the request (captcha, error JSON, no response)."""


class LoginRequired(Exception):
    """The site sent us to its login page."""
