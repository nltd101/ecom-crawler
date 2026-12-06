# Filters: deciding which deals get alerted

Each row of the Google Sheet is one **watch**: what to look for on Lazada, and the **rules** a product must
pass before the bot posts it to Telegram.

On each run, for every product found by a row's keywords or categories:

```
product ──► passes every rule of the row? ──no──► ignored (its price is still saved to the history)
                    │ yes
                    ▼
            posted before? ──yes, and not cheaper, and less than 24h ago──► quiet
                    │ no
                    ▼
            posted to Telegram: one message per product, with the lowest price seen
```

---

## 1. Columns

**An empty cell means no rule.** A product must pass **every** rule that is filled in.
A row needs at least one rule; a row with none would alert every product, so it is skipped.

| Column | Example | The product passes when… |
|---|---|---|
| `enabled` | `x` | (not a rule) `x` = row is on, empty = row is paused |
| `name` | `Phone` | (not a rule) shown in the alert: `🔥 [Phone]`. Must be unique |
| `keywords` | `nồi chiên, air fryer` | (not a rule) what to search, comma separated |
| `categories` | `dien-thoai-di-dong` | (not a rule) category slugs or links, comma separated |
| `products` | `https://www.lazada.vn/products/...-i123.html` | (not a rule) links of single products, comma separated (see below) |
| `aff_link` | `https://s.lazada.vn/s.Z2Xamy?sub_id1=…` | (not a rule) your affiliate links, shown as "🔗 Húp Ngay" instead of the product links: one per link in `products`, same order. Empty = the product link |
| `interval_minutes` | `120` | (not a rule) check this row at most every 120 minutes; empty = every scheduled run (see below) |
| `max_pages` | `5` | (not a rule) pages to browse per keyword and category; empty = 10 |
| `min_discount` | `40%` | discount ≥ 40% |
| `min_price` | `500.000` | price ≥ 500.000₫ |
| `max_price` | `1.500.000` | price ≤ 1.500.000₫ |
| `min_rating` | `4.5` | rating ≥ 4.5 (products without a rating fail) |
| `min_sold` | `50` | sold ≥ 50 (products without a sold count fail) |
| `mall_only` | `x` | the seller is LazMall |
| `include_words` | `philips, tefal` | the name contains **at least one** of the words |
| `exclude_words` | `cũ, phụ kiện` | the name contains **none** of the words |
| `lowest_in_days` | `7` | the price is lower than every price seen in the last 7 days |
| `near_lowest_days` | `30` | the price is close to the lowest of the last 30 days… |
| `near_lowest_pct` | `3` | …at most 3% above it (empty = must be at or below it) |
| anything else | `notes` | ignored: use it for your own notes |

**One exception to "every rule":** if both `lowest_in_days` and `near_lowest_days` are filled, **either
one** is enough. Together they mean "a good price compared to recent history".

### The product tab: single products

To watch **specific products** instead of a whole category, put their links in a second tab of the same
sheet, with the same columns (`products` instead of `keywords`/`categories`), and paste that tab's link as
`PRODUCT_SHEET_URL` in `.env` (open the tab, copy the address: it ends with that tab's `gid=`).

| enabled | name | products | max_price | min_discount | lowest_in_days |
|---|---|---|---|---|---|
| x | JBL Go 3 | https://www.lazada.vn/products/loa-jbl-go-3-i2345678-s9876.html | 600.000 | | |
| x | Robot S8 | https://www.lazada.vn/products/...-i111.html, https://www.lazada.vn/products/...-i222.html | | 30% | 7 |

A ready-made example is `products.example.csv` (in Google Sheets: File → Import → Upload, "Insert new sheet").

With `aff_link`, the message shows your affiliate link; the bot still opens the product link in `products`
to read the price. Two products need two affiliate links, comma separated, in the same order (or leave
`aff_link` empty for that row).

Each link is opened on its own (one page, `max_pages` doesn't apply). A product page has no sold count and
no reliable LazMall badge, so `min_sold` and `mall_only` always fail there: leave them empty. Mistakes in this
tab are reported as `sản phẩm dòng N: ...` (product tab, row N).

### How often a row is checked

The schedule decides when runs happen: every hour from 08:00 to 23:00, and at 00:05. `interval_minutes` makes a row sit out
runs until that long has passed since it was last checked: with hourly runs, `120` checks the row every
2 hours, `240` every 4. It can't be more often than the schedule: `30` with hourly runs is still hourly.
A row stopped by a captcha is checked again at the next run. After a restart every row is checked once.

### Writing values

- Numbers: `1500000`, `1.500.000` and `1,500,000₫` are the same price. `40`, `40%` and `40,5%` work for
  percentages; `4.5` or `4,5` for ratings.
- Lists: separate with commas: `cũ, phụ kiện, ốp`.
- `enabled` and `mall_only`: `x` or empty. Anything else (`TRUE`, `yes`) is a mistake.
- Words match **whole words**, upper or lower case, and **accents count**: `cũ` (used) does not match
  `dụng cụ` (tools), and `ốp` does not match `hộp`.
- Categories: the part after `lazada.vn/` in the category page's link, e.g. `dien-thoai-di-dong`. Pasting the
  whole link works too.

### Example rows

| enabled | name | categories | min_discount | max_price | min_rating | min_sold | exclude_words | lowest_in_days | near_lowest_days | near_lowest_pct |
|---|---|---|---|---|---|---|---|---|---|---|
| x | Phone | dien-thoai-di-dong | 40% | | 4.5 | 50 | cũ, phụ kiện, ốp | 7 | 30 | 3 |
| x | Gaming keyboard | ban-phim-danh-cho-choi-game | 40% | 1.500.000 | 4.5 | 50 | cũ | 7 | 30 | 3 |
| | Air fryer | | 50% | 1.500.000 | | | | | | |

Row 1 reads: *alert a phone that is at least 40% off, rated 4.5+, sold 50+, isn't used or an accessory,
and is either the cheapest in 7 days or within 3% of the 30-day low.* Row 3 is paused.

### Mistakes

A mistake skips only that row; the other rows still run. Skipped rows are listed by
`ecom-crawler check-config`, in the log and once a day in the admin chat (never in the customer group), for example:

```
dòng 4: min_rating 'good' không phải là số       (row 4: … is not a number)
dòng 6: mall_only 'TRUE': điền x hoặc để trống    (row 6: … fill in x or leave it empty)
dòng 7: tên 'Phone' bị trùng                     (row 7: the name 'Phone' is used twice)
```

Edits take effect at the next run; no restart needed.

---

## 2. What each rule looks at

| Rule | Looks at | Notes |
|---|---|---|
| discount | price and original price | Computed by the bot: (original − price) / original. The site's "−50%" label is not trusted. No original price = 0% |
| price | current price | in ₫ |
| rating | the star rating | missing = fails |
| sold | the "sold" count | missing = fails. "1,2k sold" counts as 1200 |
| mall | the LazMall badge | |
| words | the product name | whole words, case ignored, accents count |
| price history | prices the bot saved on earlier runs | see below |

### Price-history rules

Lazada doesn't publish price history, so the bot builds its own: **every product it sees on every run is
saved with its price** (kept for 60 days). `lowest_in_days` and `near_lowest_*` compare today's price
with that.

They protect against **fake discounts**: a seller who raises the "original price" and shows "−60%" still
fails, because the price isn't lower than last week.

| Columns | Passes when | Example (lowest saved price = 1.000.000₫) |
|---|---|---|
| `lowest_in_days` 7 | price **<** lowest of the last 7 days | 990.000 ✅ · 1.000.000 ❌ (equal is not lower) |
| `near_lowest_days` 30, `near_lowest_pct` 3 | price **≤** lowest of 30 days + 3% | 1.030.000 ✅ · 1.031.000 ❌ |

**New products and the first days.** With no saved price yet there is nothing to compare, so these rules
**pass**. They get stricter as history
builds up: about a week for 7-day rules, a month for 30-day rules.

The price seen in the current run is never part of the history it is compared with.

---

## 3. Recipes

| I want… | Fill in |
|---|---|
| Only real deals, not fake discounts | `min_discount` 40%, `lowest_in_days` 7, `near_lowest_days` 30, `near_lowest_pct` 3 |
| Only trusted sellers | `mall_only` x, or `min_rating` 4.8 and `min_sold` 500 |
| No used items or accessories | `exclude_words` cũ, phụ kiện, ốp, linh kiện, like new |
| Only some brands | `include_words` logitech, razer, akko |
| A price band | `min_price` 500.000, `max_price` 2.000.000 (the floor also drops cheap accessories) |
| Only new lows (that the bot has seen) | `lowest_in_days` 30, leave `near_lowest_*` empty |

**Too many alerts?** Raise `min_discount`, add `min_sold`, add words to `exclude_words`, or empty
`near_lowest_*` so only new lows pass.

**Too few?** Lower `min_discount`, or empty `min_rating` / `min_sold` (products without a rating or sold
count fail those rules). To see what passes without posting, run `ecom-crawler run-once --dry-run`.
