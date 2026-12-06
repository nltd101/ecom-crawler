import os
import re
from datetime import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    ValidationError,
    field_validator,
    model_validator,
)

from ecom_crawler.filters import ConfigError, Filter, build
from ecom_crawler.models import Target
from ecom_crawler.sites import SITES


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Window(Strict):
    start: time
    end: time
    interval_minutes: int = Field(gt=0)

    @field_validator("start", "end", mode="before")
    @classmethod
    def quoted(cls, v):
        if not isinstance(v, str):
            raise ValueError('write times in quotes, e.g. "08:00"')
        return f"0{v}" if re.fullmatch(r"\d:\d\d", v) else v  # "8:00" -> "08:00"


class Schedule(Strict):
    windows: list[Window] = Field(min_length=1)


# The settings below are fixed defaults (there is no config file): only the sheet links come from .env.
DEFAULT_WINDOWS = [
    {"start": "08:00", "end": "23:00", "interval_minutes": 60},  # 08:00, 09:00 ... 23:00
    {"start": "00:05", "end": "00:05", "interval_minutes": 60},  # once, just after the 0h flash sales start
]


class SiteConfig(Strict):
    enabled: bool = True
    headless: bool = False  # a visible browser window: a headless one is easy for Lazada to spot
    max_pages: int = Field(10, gt=0)  # pages per keyword/category when the sheet row leaves max_pages empty
    delay_seconds: tuple[float, float] = (60, 90)  # random pause before each page request: [min, max]
    pause_after_block_minutes: int = Field(60, ge=0)  # after a captcha, skip runs for this long
    schedule: Schedule = Field(default_factory=lambda: Schedule(windows=DEFAULT_WINDOWS))

    @field_validator("delay_seconds")
    @classmethod
    def min_max(cls, v):
        if not 0 <= v[0] <= v[1]:
            raise ValueError("expected [min, max] with 0 <= min <= max, e.g. [8, 20]")
        return v


class Alerts(Strict):
    realert_on_price_drop: bool = True
    realert_after_hours: float = Field(48, ge=0)  # alert again at the same price after this long; 0 = never


class Watch(Strict):
    """One row of the watch sheet: what to fetch and the rules a product must pass."""

    name: str
    keywords: list[str] = []
    categories: list[str] = []  # category slug ("dien-thoai-di-dong") or a category link
    products: list[str] = []  # links of single products (https://www.lazada.vn/products/...-i123-s456.html)
    aff_links: list[str] = []  # affiliate links shown instead of the product links, in the same order
    filter: Any  # filter tree, e.g. {"all": [{"min_discount": {"percent": 40}}]}
    max_pages: int | None = Field(None, gt=0)  # pages per keyword/category; None = the site's max_pages
    interval_minutes: int | None = Field(None, gt=0)  # check this row at most this often; None = every run
    _filter: Filter = PrivateAttr()

    @field_validator("categories")
    @classmethod
    def to_slugs(cls, categories):
        # "https://www.lazada.vn/dien-thoai-di-dong/?spm=..." -> "dien-thoai-di-dong"
        slugs = []
        for c in categories:
            slug = urlparse(c).path.strip("/").split("/")[0] if "/" in c else c
            if not re.fullmatch(r"[a-z0-9&-]+", slug):  # e.g. shop-portable-speakers-&-boomboxes
                raise ValueError(f"{c!r} is not a category slug like dien-thoai-di-dong")
            slugs.append(slug)
        return slugs

    @field_validator("products")
    @classmethod
    def product_links(cls, links):
        # drop ?spm=... tracking; the item id (-i123) is what identifies the product
        clean = [link.split("?")[0].split("#")[0] for link in links]
        for link in clean:
            if not re.match(r"https://(www\.)?lazada\.vn/products/.*-i\d+", link):
                raise ValueError(f"{link!r} is not a Lazada product link like https://www.lazada.vn/products/...-i123.html")
        return clean

    @model_validator(mode="after")
    def has_target_and_filter(self):
        if not self.keywords and not self.categories and not self.products:
            raise ValueError("give keywords, categories or products")
        if self.aff_links and len(self.aff_links) != len(self.products):
            raise ValueError(f"aff_link: cần {len(self.products)} link, theo thứ tự của products")
        if not all(link.startswith("https://") for link in self.aff_links):
            raise ValueError("aff_link phải bắt đầu bằng https://")
        self._filter = build(self.filter, "filter")
        return self

    @property
    def targets(self) -> list[Target]:
        keywords = [Target("keyword", k) for k in self.keywords]
        categories = [Target("category", c) for c in self.categories]
        return keywords + categories + [Target("product", link) for link in self.products]

    def aff_link(self, target: Target) -> str | None:
        """The affiliate link for a product target, if the row gives one."""
        links = dict(zip(self.products, self.aff_links))
        return links.get(target.value) if target.kind == "product" else None

    def evaluate(self, p, ctx):
        return self._filter.evaluate(p, ctx)


class Config(Strict):
    timezone: str = "Asia/Ho_Chi_Minh"
    sites: dict[str, SiteConfig] = Field(default_factory=lambda: {"lazada": SiteConfig()})
    alerts: Alerts = Alerts()
    watch_sheet_url: str  # the Google Sheet with the watches, shared "Anyone with the link"; see sheet.py
    product_sheet_url: str | None = None  # the tab with single products (its own link, with its gid)

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


def parse_config(data: dict) -> Config:
    try:
        cfg = Config(**data)
    except ValidationError as e:
        raise ConfigError(str(e)) from None
    for site in cfg.sites:
        if site not in SITES:
            raise ConfigError(f"sites.{site}: unknown or turned-off site (available: {', '.join(SITES)})")
    return cfg


def load_config() -> Config:
    """The defaults above plus the sheet links from the environment (.env)."""
    url = os.environ.get("WATCH_SHEET_URL")
    if not url:
        raise ConfigError("WATCH_SHEET_URL must be set in .env (the Google Sheet's link, see .env.example)")
    return parse_config({"watch_sheet_url": url, "product_sheet_url": os.environ.get("PRODUCT_SHEET_URL") or None})


def load_env(path: str | Path = ".env") -> None:
    """Read KEY=VALUE lines into the environment. Values already set win."""
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("'\""))
