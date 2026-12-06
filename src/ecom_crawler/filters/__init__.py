"""Filter registry and the all/any/not tree built from config."""

from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, ValidationError

from ecom_crawler.models import Product, Result

DAY = 86400


@dataclass
class Context:
    store: Any  # ecom_crawler.store.Store
    now: float
    run_started: float  # price points from the current run are excluded from history

    def min_price(self, p: Product, days: int) -> int | None:
        return self.store.min_price(p.site, p.item_id, self.now - days * DAY, self.run_started)

    def history_days(self, p: Product) -> int:
        first = self.store.first_seen(p.site, p.item_id, self.run_started)
        return 0 if first is None else int((self.now - first) // DAY)


class Filter(Protocol):
    def evaluate(self, p: Product, ctx: Context) -> Result: ...


class FilterParams(BaseModel):
    model_config = ConfigDict(extra="forbid")


REGISTRY: dict[str, type[FilterParams]] = {}


def register(name: str):
    def deco(cls):
        REGISTRY[name] = cls
        return cls

    return deco


class ConfigError(ValueError):
    pass


@dataclass
class AllOf:
    children: list[Filter]

    def evaluate(self, p, ctx):
        reasons = []
        for c in self.children:
            r = c.evaluate(p, ctx)
            if not r.passed:
                return r
            if r.reason:
                reasons.append(r.reason)
        return Result(True, " · ".join(reasons))


@dataclass
class AnyOf:
    children: list[Filter]

    def evaluate(self, p, ctx):
        fails = []
        for c in self.children:
            r = c.evaluate(p, ctx)
            if r.passed:
                return r
            fails.append(r.reason)
        return Result(False, " / ".join(f for f in fails if f))


@dataclass
class Not:
    child: Filter

    def evaluate(self, p, ctx):
        r = self.child.evaluate(p, ctx)
        return Result(not r.passed, f"không ({r.reason})" if r.reason else "")


def build(node: Any, path: str) -> Filter:
    """Turn a filter node like {"all": [{"min_discount": {"percent": 40}}]} into a filter tree.
    Errors name the path inside the node."""
    from ecom_crawler.filters import basic, history  # noqa: F401  (fills REGISTRY)

    if not isinstance(node, dict) or len(node) != 1:
        raise ConfigError(f"{path}: expected one filter like {{min_discount: {{percent: 40}}}}, got {node!r}")

    key, value = next(iter(node.items()))
    if key in ("all", "any"):
        if not isinstance(value, list) or not value:
            raise ConfigError(f"{path}.{key}: expected a non-empty list")
        children = [build(v, f"{path}.{key}[{i}]") for i, v in enumerate(value)]
        return AllOf(children) if key == "all" else AnyOf(children)
    if key == "not":
        return Not(build(value, f"{path}.not"))
    if key not in REGISTRY:
        raise ConfigError(f"{path}: unknown filter {key!r} (known: {', '.join(sorted(REGISTRY))})")
    try:
        return REGISTRY[key](**(value or {}))
    except (ValidationError, TypeError) as e:
        raise ConfigError(f"{path}.{key}: {e}") from None
