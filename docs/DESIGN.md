# ecom-crawler: Design

Status: **Approved** (2026-12-05).

> **Changes 2026-12-05 (agreed with the user):**
> 1. v1 crawls **Lazada only**. Shopee is planned for later: its code is kept in `sites/shopee.py` but turned off.
> 2. Lazada was first tried with plain `httpx`. Lazada answered every request with its slider captcha
>    (`_____tmd_____/punish?x5secdata=...`), so Lazada now uses **Playwright** too (see section 5).
>    A captcha is never solved by the bot: `ecom-crawler unblock lazada` opens a visible browser for the user.
> 3. Watches and their rules live **only in a Google Sheet** (section 7.1), one column per rule.
>    `config.yaml` keeps sites, schedule, alerts and `watch_sheet_url`; its `watches:` and `presets:` were
>    removed, so the YAML examples in sections 6 and 7 are historical. Without a downloadable sheet or a saved
>    copy, a run checks nothing and logs it.
> 4. **The Telegram group is for customers:** only deal alerts are posted there. Warnings (captcha, login, sheet
>    mistakes) go to the admin chat (`TELEGRAM_ADMIN_CHAT_ID`, at most once a day per kind) and the log; the
>    "warning in the group" mentions below mean the admin chat.
> 5. **No config file:** `config.yaml` was removed. Sites, schedule and alerts are fixed defaults in
>    `config.py` (visible browser, 10 pages, 60-90s pause, hourly 08:00-23:00 plus 00:05, re-alert after
>    48h); the sheet links come from `.env` (`WATCH_SHEET_URL`, `PRODUCT_SHEET_URL`). YAML examples below
>    are historical.

## 1. Goal

A scheduled job that watches electrical products on **shopee.vn** and **lazada.vn**. When a product
is a real deal (large discount and a good price), it posts the product to a **Telegram group**.

### Business flow

**Setup (once)**
1. Create a Telegram bot, add it to the group.
2. Put the bot token and group chat ID in `.env`.
3. Write watches in `config.yaml` (what to buy, max price, min discount, ...).
4. (Later, when Shopee is turned on) log in to Shopee once in a visible browser.
5. Start it. From then on it runs on its own.

**Every scheduled run**
```
 ⏰ Is it time for a run? (each site has its own time windows)
    e.g. Lazada every 30 min 08:00–23:30, Shopee every 5 min 23:55–00:30
        ▼
 🔎 For each watch (e.g. "Air fryer"), search its keywords → first 2 pages of products
        ▼
 💾 Save the current price of EVERY product found → our own price history
        ▼
 ✅ Is it a real deal? Check the watch's rules:
      • discount ≥ 40%, price ≤ budget, rating ≥ 4.5, sold ≥ 50, not "cũ"/"phụ kiện"
      • AND cheaper than the last 7 days OR within 3% of the 30-day lowest
        │ no → ignore
        ▼ yes
 🔁 Already alerted?
      never alerted → send · cheaper than last alert → send
      same price and 24h passed → send · otherwise → stay quiet
        ▼
 📣 Post to the Telegram group (name, price, was, −%, rating, sold, reasons, link)
        ▼
 🛒 Group members open the link and buy
```

**When something goes wrong**

| Situation | What happens | What you do |
|---|---|---|
| Shopee login expired (later) | Shopee skipped, Lazada keeps running; one warning a day in the group | Log in to Shopee again |
| A site blocks us | That run stops early, retries next scheduled time; warning after 3 blocked runs in a row | Wait, slow the schedule, or `enabled: false` |
| First days after launch | No history yet: alerts rely on discount, price and rating; reason says "history: 2d" | Nothing; alerts get stricter as history builds |

**Changes you make day to day (no code)**: add a watch to track a new product; change
`max_price` / `min_discount`; add or change a site's schedule window; turn a site off with `enabled: false`.

## 2. Scope

**In scope (v1)**
- Search Shopee and Lazada with keywords from a config file.
- Save every product price seen, to build our own price history.
- Filter products with configurable, composable rules: discount %, max price, rating, sold count,
  keywords, and "lowest price in N days".
- Send matching products to one Telegram group, without repeating the same deal.
- Run on a per-site schedule made of time windows and intervals.
- Run locally or in Docker.

**Out of scope (v1)**
- Product detail pages, reviews, and seller pages. Only search results are used.
- Re-checking products that drop out of search results ("tracked list"). This is phase 2 (section 13).
- CAPTCHA solving, proxy rotation, or any anti-bot evasion.
- A web UI or REST API.
- Several Telegram groups or per-user subscriptions.

## 3. Terms

| Term | Meaning |
|---|---|
| **Watch** | A saved search plus alert rules: name, keywords and/or categories, optional sites, and a filter. One entry in `watches:`. |
| **Run** | One scheduled pass over one site: every watch's keywords are searched on that site. |
| **Filter** | A rule that checks one product and returns pass/fail with a reason. Filters are combined with `all` / `any` / `not`. |
| **Preset** | A named filter defined once and reused in watches as `$name`. |
| **Price history** | Our own record of every price seen for each product. The sites don't publish one. |

## 4. How it works

```
scheduler (one loop per site, from its time windows)
   │  fires a run for site S
   ▼
runner
   for each watch that includes S:
     for each keyword:
       site adapter S ── Playwright ──► search/category page ──► [Product]
     store: save a price point for every product        (price history)
     filter tree: evaluate(product, ctx)                (ctx can read history)
     store: skip products already alerted (de-dup rules, section 8)
     telegram: send alert; store: record the alert
```

- One run per site at a time. If a run is still going when the next one is due, the next one is skipped and logged.
- If a keyword search fails or the site blocks us, the error is logged, that keyword is skipped, and the run continues.
  When 3 searches in a row are blocked, the rest of that run is stopped (back off, don't push).

## 5. Sites

**Lazada (v1)** uses **Playwright** with a saved profile (`data/browser/lazada/`). Each run opens the home
page (so Lazada's scripts set their cookies), then browses like a person: it opens each search or category
page coming from the previous one, scrolls down it in a few steps with short pauses and mouse moves, and reads
the product list from the page's scripts or from the JSON the page loads in the background. A redirect to the captcha page counts as blocked. The user can clear a
captcha with `ecom-crawler unblock lazada`; the cookie is kept in the profile. `headless: false` in the site
config shows the window during runs.

**Shopee (later)** needs **Playwright (Chromium, headless)**: it opens the normal search page and reads
the JSON the page itself requests, so we don't rebuild request signatures.

Pace: one request at a time per site, with a random pause before every page request (the first one too,
after the home page). The pause is `delay_seconds: [min, max]` per site, default 8–20 s.

| | Lazada | Shopee |
|---|---|---|
| Request | keyword: `https://www.lazada.vn/catalog/?q=<kw>&page=<n>`; category: `https://www.lazada.vn/<slug>/?page=<n>`, opened in the browser like a person: from the previous page, then scrolled | `https://shopee.vn/search?keyword=<kw>&page=<n-1>` |
| JSON read | the list the page holds or loads (`mods.listItems[]`) | `api/v4/search/search_items` → `items[].item_basic` |
| Price unit | VND string | VND × 100000 (integer) |
| Login | Not needed | **Usually needed.** Shopee sends visitors without a login to a login page. See below. |
| Risk | Low to medium | High: changes often, strong bot detection |

**Shopee login (later).** `shopee.login()` opens a **visible** browser using a saved profile in
`data/browser/shopee/`. You log in yourself; the tool never sees or stores your password, and only
the browser profile (cookies) is kept on disk. Runs reuse that profile. If the session expires, runs
log `shopee: login required` and send one Telegram warning per day. Use a secondary account, because
automated use can get the account restricted.

**Product model** (the same for both sites):

```python
Product(
    site,
    item_id,
    name,
    url,
    image_url,
    price,
    original_price,
    discount_pct,  # computed by us: (original - price) / original. Site text isn't trusted.
    rating,
    sold,
    is_mall,
    seller,
)
```

Each adapter maps its JSON to `Product`. A field missing from the JSON becomes `None`. A filter that
needs a missing field fails, with the reason `"<field> unknown"`.

Pages per keyword: `max_pages` in the site config, default 2 (about 80–120 products).

## 6. Filters (scalable design)

### 6.1 Contract

```python
class Filter(Protocol):
    def evaluate(self, p: Product, ctx: Context) -> Result: ...  # Result(passed: bool, reason: str)


@register("min_discount")  # the name used in YAML
class MinDiscount(BaseModel):  # pydantic: YAML params are validated at startup
    percent: float

    def evaluate(self, p, ctx):
        return Result(p.discount_pct >= self.percent, f"-{p.discount_pct:.0f}%")
```

- `@register` adds the class to a registry dict. The config loader turns
  `{min_discount: {percent: 40}}` into `MinDiscount(percent=40)`.
- An unknown filter name or bad params fails at startup with the config path, for example
  `watches[0].filter.all[2]: unknown filter "min_discont"`.
- `Context` gives filters read-only access to the price history: `ctx.min_price(days)`,
  `ctx.history_days()`, and `ctx.now`.
- **Adding a filter = one class with `@register` in `filters/`, plus a test.** No other code changes.

### 6.2 Combinators

| YAML | Passes when |
|---|---|
| `all: [ ... ]` | every child passes (stops at the first fail) |
| `any: [ ... ]` | at least one child passes |
| `not: { ... }` | the child fails |
| `$name` | the preset `name` passes |

Combinators nest to any depth. The alert shows the reasons from the passing filters.

### 6.3 Built-in filters (v1)

| Name | Params | Passes when |
|---|---|---|
| `min_discount` | `percent` | `discount_pct >= percent` |
| `min_price` | `value` | `price >= value` |
| `max_price` | `value` | `price <= value` |
| `price_range` | `min`, `max` | `min <= price <= max` |
| `min_rating` | `value` | `rating >= value` |
| `min_sold` | `count` | `sold >= count` |
| `mall_only` | (none) | the seller is Shopee Mall or LazMall |
| `include_keywords` | `words` | the name contains at least one of the words (whole words, case-insensitive; accents count so `cũ` ≠ `cụ`) |
| `exclude_keywords` | `words` | the name contains none of the words (same matching) |
| `below_recent_min` | `days`, `min_history_days`, `on_insufficient` | `price` < lowest price in the last `days` days (current run excluded) |
| `near_lowest` | `days`, `tolerance_pct`, `min_history_days`, `on_insufficient` | `price` <= lowest in `days` days × (1 + tolerance_pct/100) |

**History filters and cold start.** For the first days there is little history. If the product's
history is shorter than `min_history_days`, `on_insufficient` decides the result:
- `pass` (default): don't block. The reason says `history: 2d`.
- `skip`: fail.

## 7. Config

`config.yaml` (example in `config.example.yaml`). Secrets come only from the environment or `.env`.

```yaml
timezone: Asia/Ho_Chi_Minh

sites:
  lazada:
    enabled: true
    max_pages: 2
    schedule:
      windows:
        - { start: "08:00", end: "23:30", interval_minutes: 30 }
  shopee:
    enabled: true
    max_pages: 2
    schedule:
      windows:
        - { start: "08:00", end: "23:30", interval_minutes: 45 }
        - { start: "23:55", end: "00:30", interval_minutes: 5 }   # crosses midnight

presets:
  base:
    all:
      - min_discount: { percent: 40 }
      - min_rating: { value: 4.5 }
      - min_sold: { count: 50 }
      - exclude_keywords: { words: ["cũ", "phụ kiện", "ốp", "linh kiện"] }
  good_price_history:
    any:
      - below_recent_min: { days: 7, min_history_days: 3, on_insufficient: pass }
      - near_lowest: { days: 30, tolerance_pct: 3, min_history_days: 7, on_insufficient: pass }

alerts:
  realert_on_price_drop: true     # alert again when the price is lower than the last alert
  realert_after_hours: 24         # alert again at the same price after this long; 0 = never

watches:
  - name: Air fryer
    keywords: ["nồi chiên không dầu"]
    filter:
      all: [ $base, $good_price_history, { max_price: { value: 1500000 } } ]

  - name: Phone
    categories: ["dien-thoai-di-dong"]   # slug, or the full category link (only the slug is kept)
    filter:
      all: [ $base, $good_price_history, { max_price: { value: 8000000 } } ]

  - name: Robot vacuum
    keywords: ["robot hút bụi", "robot lau nhà"]
    sites: [shopee]               # optional, default: every enabled site
    filter:
      all: [ $base, $good_price_history, { max_price: { value: 5000000 } } ]
```

`.env`:
```
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=
```

### 7.1 Watch list from a Google Sheet

`watch_sheet_url` (required) points to the Google Sheet, shared "Anyone with the link: Viewer". One row is one watch, with one
column per rule: `enabled, name, keywords, categories, min_discount, min_price, max_price, min_rating,
min_sold, mall_only, include_words, exclude_words, lowest_in_days, near_lowest_days, near_lowest_pct`.
An empty cell means no rule; other columns are ignored. Supporting a new
column is one line in `sheet.RULES`. The sheet is downloaded at the start of every run. A row with a mistake is skipped and reported
(log and `check-config` only; the Telegram group is for customers). If the download fails, the last good copy
(`data/watches.csv`) is used; without one, the run checks nothing. Publishing makes the sheet
readable by anyone with the link (agreed with the user; a service account is the private alternative).

## 8. Alerts (Telegram)

- Sent as text with the Bot API `sendMessage`, using `parse_mode=HTML`, with Telegram's link preview of the product
  page (title, short description, small photo; Telegram reads them from the page).
- One message per product (3 s apart: Telegram allows about 20 a minute in a group):
  ```
  ⚡️ Nổ Kèo: Philips | Nồi chiên
  📌 Philips HD9252 Air Fryer 4.1L
  💰 Giá : 1.290.000 đ (-48%)
  🏷️ Giá gốc: 2.490.000 đ
  📉 Giá thấp nhất: 1.250.000 đ
  ⭐ 4.8 | 🛒 Đã bán 1,2k
  🔗 Húp Ngay: https://www.lazada.vn/products/...
  ```
- "Giá thấp nhất" (lowest price) is the lowest price the bot saved for the product before this run (60 days);
  the line is left out for a product seen for the first time. The first line is the brand (left out for
  "No Brand") and the sheet row's name. The rules that passed are shown only in a dry run, not to customers.
- **Subscribe buttons**: every deal message has `🔔 Theo dõi` and `🔕 Bỏ theo dõi`.
  🔔 subscribes the customer to that category, keyword or product on that site; 🔕 unsubscribes.
  `start` reads the clicks (long polling `getUpdates`, callback queries only) and stores them in the
  `subscriptions` table (Telegram user id and name). Later deal messages for that category end with
  `🔔 <mentions>` (by user id, up to 50), which notifies the subscribers.
- **De-dup**: a product is alerted again for the same watch only if
  - its price is lower than at the last alert (`realert_on_price_drop`), or
  - `realert_after_hours` have passed since the last alert.
- If one product matches several watches in the same run, only the first matching watch alerts.
- Telegram rate limit (HTTP 429): wait `retry_after`, retry up to 3 times, then log and skip.
- Warnings sent to the group (at most one per site per day): login required, or blocked 3 runs in a row.

## 9. Schedule

- Each site has its own list of windows `{start, end, interval_minutes}` in the global `timezone`.
- Run times in a window are `start, start + interval, ...` up to and including `end`.
  If `end` is earlier than `start`, the window crosses midnight.
- Overlapping windows: the union of their run times. Two run times closer than 1 minute become one.
- Implementation: one `asyncio` task per site that sleeps until the next run time. No scheduler library.
- `ecom-crawler run-once [--site lazada] [--watch "Air fryer"] [--dry-run]` runs immediately, for
  testing. `--dry-run` prints alerts instead of sending them.

## 10. Storage (SQLite, `data/ecom.db`)

```sql
products     (site, item_id, name, url, image_url, first_seen, last_seen,
              PRIMARY KEY (site, item_id))
price_points (site, item_id, price, original_price, seen_at)      -- INDEX (site, item_id, seen_at)
alerts       (site, item_id, watch, price, sent_at)               -- INDEX (site, item_id, watch)
```

- One price point is saved per product per run, even when the price hasn't changed (cheap, and it keeps
  `history_days` simple).
- Retention: price points older than 60 days are deleted once a day.

## 11. Project layout

```
ecom-crawler/
  pyproject.toml          # uv; Python 3.12
  config.example.yaml
  .env.example
  Dockerfile              # python:3.12-slim + Playwright Chromium
  docs/DESIGN.md
  src/ecom_crawler/
    cli.py                # commands: start | run-once | unblock | check-config
    config.py             # pydantic models, YAML + .env loading, building the filter tree
    models.py             # Product, Result
    store.py              # SQLite: save prices, history queries, alerts
    sheet.py              # watch list from a Google Sheet (CSV), with fallbacks
    telegram.py           # send alerts (group) and warnings (admin chat)
    runner.py             # one run for one site (section 4)
    scheduler.py          # windows → next run time; one loop per site
    sites/
      __init__.py         # site registry (Shopee commented out)
      browser.py          # Playwright page with a saved profile; wait for the user
      lazada.py
      shopee.py           # off for now
    filters/
      __init__.py         # registry, @register, all/any/not, presets
      basic.py            # discount, price, rating, sold, mall, keywords
      history.py          # below_recent_min, near_lowest
  tests/
    fixtures/             # saved JSON responses from Lazada and Shopee
    test_filters.py  test_history.py  test_scheduler.py  test_sites.py  test_runner.py
```

**Dependencies**: `playwright`, `httpx` (Telegram), `pydantic`, `pyyaml`. Dev: `pytest`, `ruff`.

Adding a new site later means one file in `sites/` that maps its JSON to `Product`, plus a site
entry in the config.

## 12. Testing

- No network in unit tests. Site adapters are tested against saved JSON fixtures.
- Filters: table-driven tests for each filter, the combinators, presets, and config errors.
- History filters: an in-memory SQLite database with known price points, covering cold start
  (`pass` and `skip`) and the 7-day and 30-day edges.
- Scheduler: next-run calculation for normal windows, windows that cross midnight, and overlapping windows.
- Runner: fake site and fake Telegram, covering de-dup, re-alert on price drop, and re-alert after the cooldown.
- Manual check: `run-once --dry-run` against the real sites, with the output pasted in the
  implementation notes.

## 13. Risks and later work

| Risk | Mitigation |
|---|---|
| Shopee blocks us or needs login | Manual login profile, slow pace, stop after 3 blocked searches, daily warning. Shopee can be turned off with `enabled: false`. |
| The JSON format changes | Fixture tests show the expected shape. Parse errors are logged with the site, keyword and field. |
| Fake "original price" discounts | History filters (`below_recent_min`, `near_lowest`) |
| History has gaps (a product leaves search results) | Accepted in v1. **Phase 2:** a tracked list that re-checks products which passed the non-history filters. |
| Site terms of service | Personal, low-volume use. robots.txt is checked at startup and logged. Respect requests to stop. |

## 14. Implementation plan (after approval)

1. Scaffold: `pyproject`, config models and loader, `check-config`, models.
2. Filters: registry, combinators, presets, basic filters, and tests.
3. Store, history filters, and tests.
4. Lazada adapter with fixtures. `run-once --dry-run` works end to end.
5. Telegram notifier, de-dup, runner tests.
6. Scheduler and tests. `start` command.
7. Shopee adapter and fixtures (written, turned off; turning it on is a later step).
8. Dockerfile and README (setup, `.env`, running).

Each step is one commit, with tests passing before the next step.
