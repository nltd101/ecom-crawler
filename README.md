# ecom-crawler

Watches Lazada (Vietnam) for deals on the products you list, and posts the good ones
to a Telegram group. Shopee is planned (code kept, turned off: see `src/ecom_crawler/sites/shopee.py`).
Design: [docs/DESIGN.md](docs/DESIGN.md). How to write filters: [docs/FILTERS.md](docs/FILTERS.md).

## Setup

```sh
python3 -m venv .venv && source .venv/bin/activate      # or: uv sync --extra dev
pip install -e '.[dev]'
playwright install chromium

cp .env.example .env     # the sheet link(s), the bot token, the group and admin chat ids
ecom-crawler check-config
```

**Telegram**: create a bot with @BotFather, add it to the group, send a message in the group, then open
`https://api.telegram.org/bot<TOKEN>/getUpdates` and copy `chat.id` (a negative number for groups).

**Subscribe button**: each deal message in the group has `🔔 Theo dõi` / `🔕 Bỏ theo dõi` buttons. A customer who
clicks 🔔 is tagged in later deal messages for that category, keyword or product; 🔕 unsubscribes.
Clicks are read while `ecom-crawler start` runs (clicks made while it is stopped are picked up when it
starts, up to 24 hours later). Subscriptions live in `data/ecom.db`.

**Captcha**: Lazada sometimes answers with a slider captcha. The bot never solves it: it logs `blocked`,
backs off, and after 3 blocked runs in a row warns the admin chat (`TELEGRAM_ADMIN_CHAT_ID` in `.env`;
without it, only the log). Nothing but deals is ever posted to the customer group. Then run
```sh
ecom-crawler unblock lazada   # drag the slider in the window, then close it
```
The cookies are kept in `data/browser/lazada/`. On a captcha the run stops at once and the site is paused
for an hour. If it keeps happening, lower `max_pages` or raise `interval_minutes` in the sheet.

## Watch list: a Google Sheet

1. Create a Google Sheet and import `watches.example.csv` (File → Import), or type the same header row.
2. Share → General access → **Anyone with the link** → **Viewer**.
3. Put the sheet's link (as in the address bar) in `.env` as `WATCH_SHEET_URL=...` and run
   `ecom-crawler check-config`. The bot reads the tab the link points to (`gid=`).

The sheet is the only configuration: there is no config file. Everything else is a fixed default:

| Setting | Default |
|---|---|
| Schedule | every hour 08:00–23:00, and 00:05 (rows can be checked less often with `interval_minutes`) |
| Pages per keyword/category | 10 (sheet column `max_pages`) |
| Pause before each page | 60–90 s, random |
| After a captcha | Lazada paused for 1 hour |
| Browser | visible window (on a server: `xvfb-run -a ecom-crawler start`) |
| Repeat alert | when cheaper than the last alert, or after 48 hours |

It is read at the start of every run. If it can't be downloaded, the last good copy (`data/watches.csv`) is
used; without one, the run checks nothing and warns the admin chat. Full guide: [docs/FILTERS.md](docs/FILTERS.md).

An **empty cell means no rule** for that column; a product must pass every rule that is set.

| Column | Example | Rule |
|---|---|---|
| `enabled` | x | x = on, empty = paused |
| `name` | Phone | required, unique |
| `keywords` | nồi chiên, air fryer | search words, comma separated |
| `categories` | dien-thoai-di-dong | category slugs or links, comma separated |
| `min_discount` | 40% | at least this discount |
| `min_price` / `max_price` | 500.000 / 1.500.000 | price range |
| `min_rating` | 4.5 | at least this rating |
| `min_sold` | 50 | at least this many sold |
| `mall_only` | x | LazMall only (empty = no rule) |
| `include_words` | philips, tefal | name contains one of them |
| `exclude_words` | cũ, phụ kiện | name contains none of them |
| `lowest_in_days` | 7 | cheaper than every price of the last 7 days |
| `near_lowest_days` / `near_lowest_pct` | 30 / 3 | at most 3% above the 30-day low |

If both `lowest_in_days` and `near_lowest_days` are set, either is enough.
Other columns (e.g. `notes`) are ignored. Rows with mistakes are
skipped and listed in the log, by `check-config` and once a day in the admin chat (never in the customer group). Anyone with the link can read the sheet,
so keep only the watch list in it.

## Run

```sh
ecom-crawler run-once --dry-run                 # search now, print alerts instead of sending
ecom-crawler run-once --site lazada --watch "Air fryer" --dry-run
ecom-crawler start                              # run on the schedule until stopped
ecom-crawler start --now                        # run once right away, then on the schedule
```

Docker (the browser window runs on a virtual screen; do `unblock` on your machine, `data/browser/` is shared):
```sh
docker build -t ecom-crawler .
docker run -d --name ecom-crawler --env-file .env -v "$PWD/data:/app/data" ecom-crawler
```

## Add a filter

1. One class in `src/ecom_crawler/filters/basic.py` plus a test:
   ```python
   @register("max_reviews")
   class MaxReviews(FilterParams):
       value: int

       def evaluate(self, p, ctx):
           return Result(..., "lý do hiển thị trong cảnh báo")
   ```
2. One line in `RULES` in `src/ecom_crawler/sheet.py`, which makes it a sheet column:
   ```python
   "max_reviews": (whole_number, lambda v: {"max_reviews": {"value": v}}),
   ```

## Test

```sh
pytest
ruff check .
```
