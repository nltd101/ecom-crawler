"""Watches from a Google Sheet.

The link can be the sheet's normal link (.../spreadsheets/d/<id>/edit#gid=0), shared as "Anyone with the link:
Viewer", or a "Publish to web" CSV link. A normal link is turned into its CSV download link.

One row = one watch. Header names in any order, case ignored; unknown columns (e.g. notes) are ignored.
An empty cell means "no rule" for that column. A product must pass every rule that is set.

  enabled            x = on, empty = paused (without this column every row is on)
  name               required, unique
  keywords           comma separated search words
  categories         comma separated category slugs or Lazada category links
  products           comma separated links of single products (usually in the product tab)
  aff_link           affiliate links shown instead of the products' links, in the same order (optional)
  max_pages          pages to browse per keyword/category, e.g. 5 (empty = 10)
  interval_minutes   check this row at most every N minutes, e.g. 120 (empty = every scheduled run)
  min_discount       e.g. 40 or 40%
  min_price          e.g. 500000 or 500.000
  max_price          e.g. 1500000 or 1.500.000
  min_rating         e.g. 4.5
  min_sold           e.g. 50
  mall_only          x = LazMall / Shopee Mall only
  include_words      comma separated: the name must contain one of them
  exclude_words      comma separated: the name must contain none of them
  lowest_in_days     e.g. 7: cheaper than every price seen in the last 7 days
  near_lowest_days   e.g. 30: at most near_lowest_pct above the lowest price of the last 30 days
  near_lowest_pct    e.g. 3 (empty = 0)

When both lowest_in_days and near_lowest_days are set, either one is enough (like `any:` in YAML).
"""

import csv
import io
import logging
import re
from pathlib import Path

import httpx
from pydantic import ValidationError

from ecom_crawler.config import Config, Watch
from ecom_crawler.filters import ConfigError

log = logging.getLogger(__name__)


def words(cell: str, column: str = "") -> list[str] | None:
    """'cũ, phụ kiện' -> ['cũ', 'phụ kiện']. Empty -> None."""
    return [part.strip() for part in cell.split(",") if part.strip()] or None


def whole_number(cell: str, column: str = "") -> int | None:
    """'1.500.000' / '1,500,000₫' -> 1500000 (dots and commas are thousands separators). Empty -> None."""
    digits = re.sub(r"[.,\s₫đ]", "", cell)
    if not digits:
        return None
    if not digits.isdigit():
        raise ConfigError(f"{column} {cell!r} không phải là số")
    return int(digits)


def decimal(cell: str, column: str = "") -> float | None:
    """'40' / '40%' / '40,5%' / '4.5' -> 40 / 40 / 40.5 / 4.5. Empty -> None."""
    text = cell.strip().rstrip("%").strip().replace(",", ".")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        raise ConfigError(f"{column} {cell!r} không phải là số") from None


def flag(cell: str, column: str = "") -> bool | None:
    """'x' -> True. Empty -> None (no rule)."""
    value = cell.strip().lower()
    if value == "x":
        return True
    if not value:
        return None
    raise ConfigError(f"{column} {cell!r}: điền x hoặc để trống")


# column -> (how to read the cell, the filter it adds). To support a new column, add one line here.
RULES = {
    "min_discount": (decimal, lambda v: {"min_discount": {"percent": v}}),
    "min_price": (whole_number, lambda v: {"min_price": {"value": v}}),
    "max_price": (whole_number, lambda v: {"max_price": {"value": v}}),
    "min_rating": (decimal, lambda v: {"min_rating": {"value": v}}),
    "min_sold": (whole_number, lambda v: {"min_sold": {"count": v}}),
    "mall_only": (flag, lambda v: {"mall_only": {}}),
    "include_words": (words, lambda v: {"include_keywords": {"words": v}}),
    "exclude_words": (words, lambda v: {"exclude_keywords": {"words": v}}),
}


def row_filter(row: dict[str, str]) -> list:
    """The filters a row asks for: one per filled rule column, then the price-history rules."""
    parts: list = []
    for column, (read, make) in RULES.items():
        if (value := read(row.get(column, ""), column)) is not None:
            parts.append(make(value))

    history = []
    if (days := whole_number(row.get("lowest_in_days", ""), "lowest_in_days")) is not None:
        history.append({"below_recent_min": {"days": days}})
    near_pct = decimal(row.get("near_lowest_pct", ""), "near_lowest_pct")
    if (days := whole_number(row.get("near_lowest_days", ""), "near_lowest_days")) is not None:
        history.append({"near_lowest": {"days": days, "tolerance_pct": near_pct or 0}})
    elif near_pct is not None:
        raise ConfigError("near_lowest_pct cần có near_lowest_days")
    if history:
        parts.append(history[0] if len(history) == 1 else {"any": history})
    return parts


def parse_sheet(text: str) -> tuple[list[Watch], list[str]]:
    """Watches from the CSV text, plus one problem message per skipped row."""
    watches, problems, names = [], [], set()
    for row_no, raw in enumerate(csv.DictReader(io.StringIO(text)), start=2):  # row 1 is the header
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
        if not row.get("name"):
            continue
        try:
            if "enabled" in row and not flag(row["enabled"], "enabled"):
                continue
            if row["name"] in names:
                raise ConfigError(f"tên {row['name']!r} bị trùng")
            parts = row_filter(row)
            if not parts:
                raise ConfigError("cần ít nhất một điều kiện lọc (ví dụ min_discount)")
            try:
                w = Watch(
                    name=row["name"],
                    keywords=words(row.get("keywords", "")) or [],
                    categories=words(row.get("categories", "")) or [],
                    products=words(row.get("products", "")) or [],
                    aff_links=words(row.get("aff_link", "")) or [],
                    max_pages=whole_number(row.get("max_pages", ""), "max_pages"),
                    interval_minutes=whole_number(row.get("interval_minutes", ""), "interval_minutes"),
                    filter={"all": parts},
                )
            except ValidationError as e:
                raise ConfigError("; ".join(err["msg"] for err in e.errors())) from None
        except ConfigError as e:
            problems.append(f"dòng {row_no}: {e}")
            continue
        names.add(w.name)
        watches.append(w)
    return watches, problems


def csv_url(url: str) -> str:
    """The CSV download link of a sheet's normal link; other links are returned as they are."""
    sheet = re.search(r"/spreadsheets/d/([\w-]{20,})", url)  # not a published link (/d/e/...)
    if not sheet or "output=csv" in url or "format=csv" in url:
        return url
    gid = re.search(r"gid=(\d+)", url)
    return f"https://docs.google.com/spreadsheets/d/{sheet[1]}/export?format=csv&gid={gid[1] if gid else 0}"


async def download(http: httpx.AsyncClient, url: str, cache: Path) -> tuple[str | None, str | None]:
    """(CSV text, problem). If the sheet can't be downloaded, the last copy that downloaded fine is used."""
    try:
        resp = await http.get(csv_url(url))
        if resp.status_code != 200 or "csv" not in resp.headers.get("content-type", ""):
            # a sheet that isn't shared answers with Google's sign-in page
            kind = resp.headers.get("content-type")
            raise RuntimeError(f"status {resp.status_code}, {kind} (is it shared as 'Anyone with the link'?)")
        text = resp.content.decode("utf-8-sig")
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(text, encoding="utf-8")
        return text, None
    except Exception as e:
        if cache.exists():
            log.warning("sheet not downloaded (%s): using the copy from %s", e, cache)
            return cache.read_text(encoding="utf-8"), None
        log.error("sheet not downloaded (%s) and no saved copy", e)
        return None, f"không tải được Google Sheet ({e}) và chưa có bản lưu"


async def load_watches(cfg: Config, data_dir: Path, client: httpx.AsyncClient | None = None):
    """The watches for this run (the watch tab, then the product tab if set), plus problems to report.

    Without a sheet or a saved copy, there are no watches from it and the run checks nothing from it.
    """
    tabs = [("", cfg.watch_sheet_url, "watches.csv")]
    if cfg.product_sheet_url:
        tabs.append(("sản phẩm ", cfg.product_sheet_url, "products.csv"))  # "product tab, row 3: ..."
    watches, problems = [], []
    async with client or httpx.AsyncClient(timeout=30, follow_redirects=True) as http:
        for label, url, cache in tabs:
            text, problem = await download(http, url, data_dir / cache)
            if problem:
                problems.append(label + problem)
                continue
            tab_watches, tab_problems = parse_sheet(text)
            watches += tab_watches
            problems += [label + p for p in tab_problems]
    for p in problems:
        log.warning("watch sheet %s (row skipped)", p)
    log.info("watch sheet: %d watches", len(watches))
    return watches, problems
