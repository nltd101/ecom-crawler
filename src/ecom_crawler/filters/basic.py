import re
import unicodedata

from ecom_crawler.filters import FilterParams, register
from ecom_crawler.models import Result, vnd


def find_word(words: list[str], text: str) -> str | None:
    """The first of `words` found in `text` as a whole word, ignoring case.
    Accents count: "cũ" (used) must not match "cụ" in "dụng cụ"."""
    text = unicodedata.normalize("NFC", text).lower()
    for w in words:
        if re.search(rf"(?<!\w){re.escape(unicodedata.normalize('NFC', w).lower())}(?!\w)", text):
            return w
    return None


@register("min_discount")
class MinDiscount(FilterParams):
    percent: float

    def evaluate(self, p, ctx):
        return Result(p.discount_pct >= self.percent, f"-{p.discount_pct:.0f}%")


@register("min_price")
class MinPrice(FilterParams):
    value: int

    def evaluate(self, p, ctx):
        ok = p.price >= self.value
        return Result(ok, "" if ok else f"giá {vnd(p.price)} < {vnd(self.value)}")


@register("max_price")
class MaxPrice(FilterParams):
    value: int

    def evaluate(self, p, ctx):
        ok = p.price <= self.value
        return Result(ok, "" if ok else f"giá {vnd(p.price)} > {vnd(self.value)}")


@register("price_range")
class PriceRange(FilterParams):
    min: int = 0
    max: int

    def evaluate(self, p, ctx):
        ok = self.min <= p.price <= self.max
        return Result(ok, "" if ok else f"giá {vnd(p.price)} ngoài khoảng {vnd(self.min)}–{vnd(self.max)}")


@register("min_rating")
class MinRating(FilterParams):
    value: float

    def evaluate(self, p, ctx):
        if p.rating is None:
            return Result(False, "chưa có đánh giá")
        return Result(p.rating >= self.value, f"⭐{p.rating:.1f}")


@register("min_sold")
class MinSold(FilterParams):
    count: int

    def evaluate(self, p, ctx):
        if p.sold is None:
            return Result(False, "chưa rõ số đã bán")
        return Result(p.sold >= self.count, "" if p.sold >= self.count else f"đã bán {p.sold} < {self.count}")


@register("mall_only")
class MallOnly(FilterParams):
    def evaluate(self, p, ctx):
        return Result(bool(p.is_mall), "Mall" if p.is_mall else "không phải Mall")


@register("include_keywords")
class IncludeKeywords(FilterParams):
    words: list[str]

    def evaluate(self, p, ctx):
        hit = find_word(self.words, p.name)
        return Result(hit is not None, "" if hit else "không có từ khóa cần có")


@register("exclude_keywords")
class ExcludeKeywords(FilterParams):
    words: list[str]

    def evaluate(self, p, ctx):
        hit = find_word(self.words, p.name)
        return Result(hit is None, f'có từ "{hit}"' if hit else "")
