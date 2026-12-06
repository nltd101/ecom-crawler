import sqlite3
from pathlib import Path

from ecom_crawler.models import Product

SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
    site TEXT, item_id TEXT, name TEXT, url TEXT, image_url TEXT,
    first_seen REAL, last_seen REAL,
    PRIMARY KEY (site, item_id)
);
CREATE TABLE IF NOT EXISTS price_points (
    site TEXT, item_id TEXT, price INTEGER, original_price INTEGER, seen_at REAL
);
CREATE INDEX IF NOT EXISTS price_points_item ON price_points (site, item_id, seen_at);
CREATE TABLE IF NOT EXISTS alerts (
    site TEXT, item_id TEXT, watch TEXT, price INTEGER, sent_at REAL
);
CREATE INDEX IF NOT EXISTS alerts_item ON alerts (site, item_id, watch);
CREATE TABLE IF NOT EXISTS subscriptions (
    sub_key TEXT, user_id INTEGER, name TEXT, since REAL,  -- sub_key: Target.sub_key, a category or keyword
    PRIMARY KEY (sub_key, user_id)
);
"""


class Store:
    def __init__(self, path: str | Path, read_only: bool = False):
        """read_only (for --dry-run): reads history, but saves no prices and records no alerts."""
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)
        self.read_only = read_only

    def save(self, products: list[Product], now: float) -> None:
        if self.read_only:
            return
        with self.db:
            self.db.executemany(
                """INSERT INTO products VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT (site, item_id) DO UPDATE SET
                     name = excluded.name, url = excluded.url, image_url = excluded.image_url,
                     last_seen = excluded.last_seen""",
                [(p.site, p.item_id, p.name, p.url, p.image_url, now, now) for p in products],
            )
            self.db.executemany(
                "INSERT INTO price_points VALUES (?, ?, ?, ?, ?)",
                [(p.site, p.item_id, p.price, p.original_price, now) for p in products],
            )

    def min_price(self, site: str, item_id: str, since: float, before: float) -> int | None:
        return self.db.execute(
            """SELECT MIN(price) FROM price_points
               WHERE site = ? AND item_id = ? AND seen_at >= ? AND seen_at < ?""",
            (site, item_id, since, before),
        ).fetchone()[0]

    def first_seen(self, site: str, item_id: str, before: float) -> float | None:
        return self.db.execute(
            "SELECT MIN(seen_at) FROM price_points WHERE site = ? AND item_id = ? AND seen_at < ?",
            (site, item_id, before),
        ).fetchone()[0]

    def last_alert(self, site: str, item_id: str, watch: str) -> tuple[int, float] | None:
        return self.db.execute(
            "SELECT price, sent_at FROM alerts WHERE site = ? AND item_id = ? AND watch = ? "
            "ORDER BY sent_at DESC LIMIT 1",
            (site, item_id, watch),
        ).fetchone()

    def record_alert(self, p: Product, watch: str, now: float) -> None:
        if self.read_only:
            return
        with self.db:
            self.db.execute(
                "INSERT INTO alerts VALUES (?, ?, ?, ?, ?)", (p.site, p.item_id, watch, p.price, now)
            )

    def subscribe(self, sub_key: str, user_id: int, name: str, now: float) -> bool:
        """Returns False if already subscribed (the name is updated)."""
        with self.db:
            added = self.db.execute(
                "INSERT OR IGNORE INTO subscriptions VALUES (?, ?, ?, ?)", (sub_key, user_id, name, now)
            ).rowcount
            self.db.execute(
                "UPDATE subscriptions SET name = ? WHERE sub_key = ? AND user_id = ?", (name, sub_key, user_id)
            )
        return bool(added)

    def unsubscribe(self, sub_key: str, user_id: int) -> bool:
        """Returns False if wasn't subscribed."""
        with self.db:
            return bool(
                self.db.execute(
                    "DELETE FROM subscriptions WHERE sub_key = ? AND user_id = ?", (sub_key, user_id)
                ).rowcount
            )

    def subscribers(self, sub_key: str) -> list[tuple[int, str]]:
        """(user id, name) of everyone subscribed, oldest first."""
        return self.db.execute(
            "SELECT user_id, name FROM subscriptions WHERE sub_key = ? ORDER BY since", (sub_key,)
        ).fetchall()

    def prune(self, before: float) -> None:
        if self.read_only:
            return
        with self.db:
            self.db.execute("DELETE FROM price_points WHERE seen_at < ?", (before,))
