from typing import Literal

from pydantic import Field

from ecom_crawler.filters import FilterParams, register
from ecom_crawler.models import Result, vnd


class HistoryParams(FilterParams):
    days: int = Field(gt=0)
    min_history_days: int = 0
    on_insufficient: Literal["pass", "skip"] = "pass"

    def lowest(self, p, ctx) -> int | Result:
        """The lowest earlier price, or the cold-start Result when there isn't enough history."""
        have = ctx.history_days(p)
        low = ctx.min_price(p, self.days)
        if low is None or have < self.min_history_days:
            ok = self.on_insufficient == "pass"
            return Result(ok, "" if ok else f"lịch sử giá: {have} ngày")
        return low


@register("below_recent_min")
class BelowRecentMin(HistoryParams):
    def evaluate(self, p, ctx):
        low = self.lowest(p, ctx)
        if isinstance(low, Result):
            return low
        ok = p.price < low
        return Result(ok, "" if ok else f"không thấp hơn giá thấp nhất {self.days} ngày ({vnd(low)})")


@register("near_lowest")
class NearLowest(HistoryParams):
    tolerance_pct: float = 0

    def evaluate(self, p, ctx):
        low = self.lowest(p, ctx)
        if isinstance(low, Result):
            return low
        above = (p.price / low - 1) * 100
        if p.price * 100 > low * (100 + self.tolerance_pct):  # not `above`: float error at the edge
            return Result(False, f"cao hơn {above:.0f}% so với giá thấp nhất {self.days} ngày")
        return Result(True)  # passing history rules say nothing in the alert; it shows the lowest price
