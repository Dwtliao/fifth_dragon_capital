# Fifth Dragon Capital — E*TRADE Data Pipeline

A Python CLI that syncs E*TRADE account data to a local Postgres database and builds a personal finance analytics layer on top of it. Pulls accounts, balances, positions, transactions, and orders; constructs a normalized ledger; runs FIFO cost basis matching; and exposes everything through a Streamlit dashboard.

[Market cycle research](cycle_research/README.md) tracks dated forecasts, source evidence and outcomes for prospective validation.

---

## Prerequisites

- Python 3.12+
- PostgreSQL running locally
- E*TRADE API credentials ([developer.etrade.com](https://developer.etrade.com))
- `terminal-notifier` for macOS background notifications: `brew install terminal-notifier`

---

## Setup

```bash
# 1. Clone and enter the project
git clone https://github.com/Dwtliao/fifth_dragon_capital.git
cd fifth_dragon_capital

# 2. Create and activate a virtual environment
python3 -m venv venv
source venv/bin/activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Configure environment
cp .env.example .env
# Edit .env and fill in your credentials:
#   ETRADE_CONSUMER_KEY=...
#   ETRADE_CONSUMER_SECRET=...
#   ETRADE_DEV=true                     # false for production
#   DATABASE_URL=postgresql://postgres@localhost:5432/yourdb
#
# Alert email is disabled; review price conditions in P11.
```

---

## First Run

```bash
# Step 1: Authenticate with E*TRADE (opens browser)
python -m etrade_sync auth
```

This opens your browser to the E*TRADE authorization page. After approving, paste the verifier code into the terminal. Your OAuth tokens are saved to `~/.config/etrade/tokens.json` (mode 600).

Tokens expire daily at midnight ET. Re-run `auth` when you see a 401 error.

```bash
# Step 2: Sync all data and build the analytics layer
python -m etrade_sync sync

# Step 3: Seed reference tables (one-time, re-run when new symbols appear)
python -m etrade_sync seed-symbols   # sector/industry metadata via yfinance
python -m etrade_sync seed-dates     # calendar + NYSE trading day spine

# Step 4: Launch the dashboard
streamlit run dashboard/app.py
```

A full `sync` automatically runs the ledger rebuild, FIFO realized P/L matching, materialized view refresh, and position reconciliation after pulling data from E*TRADE.

---

## Usage

### Sync

```bash
# Sync everything (incremental, uses watermarks in sync_state)
python -m etrade_sync sync

# Sync a single account
python -m etrade_sync sync --account <account_id_key>

# Sync only one data type
python -m etrade_sync sync --only accounts
python -m etrade_sync sync --only balances
python -m etrade_sync sync --only positions
python -m etrade_sync sync --only transactions
python -m etrade_sync sync --only orders

# Historical range options (mutually exclusive; apply to transactions + orders only)
python -m etrade_sync sync --days 30            # last N days
python -m etrade_sync sync --from-beginning     # full 2-year history
python -m etrade_sync sync --from 2025-01-01    # from a specific date
python -m etrade_sync sync --from 2025-01-01 --to 2025-06-30
```

### Analytics layer

These run automatically after every full sync. Run manually after schema changes or to force a rebuild:

```bash
# Rebuild normalized ledger from transactions (incremental upsert)
python -m etrade_sync build-ledger

# Full rebuild — truncates ledger and dependent tables before repopulating
python -m etrade_sync build-ledger --full-rebuild

# FIFO cost basis matching — rebuilds realized_gains table
python -m etrade_sync build-realized-pnl

# Refresh all materialized views
python -m etrade_sync refresh-views

# Apply schema changes — drop + recreate all materialized views, re-run all SQL files
# Run this after any data_model/*.sql change. Table data is preserved.
python -m etrade_sync migrate

# Compare ledger reconstructed positions to latest API snapshot
python -m etrade_sync reconcile

# Collapse duplicate transaction_ingest_audit rows (safe to run anytime)
python -m etrade_sync cleanup-audit           # deletes duplicates
python -m etrade_sync cleanup-audit --dry-run # preview blast radius without deleting

# Seed symbol metadata (sector, industry, asset class) via yfinance
python -m etrade_sync seed-symbols

# Seed SPY benchmark price history via yfinance
python -m etrade_sync seed-prices

# Generate date spine (calendar + NYSE trading day flags)
python -m etrade_sync seed-dates
```

---

## Database Schema

All tables are created automatically on first sync. Schema definitions live in `data_model/` as numbered SQL files executed in order.

### Raw sync tables — `data_model/001_*.sql` – `007_*.sql`

| Table | Strategy | Key |
|---|---|---|
| `accounts` | Upsert | `account_id_key` |
| `balances` | Append (point-in-time snapshots) | — |
| `positions` | Append (point-in-time snapshots) | — |
| `transactions` | Upsert | `transaction_id` |
| `orders` | Upsert header + replace legs | `order_id` |
| `order_details` | Replaced on each order update | FK → `order_id` |
| `sync_state` | Watermarks per `(account_id_key, data_type)` | — |

### Pipeline monitoring — `data_model/008_*.sql` – `009_*.sql`

| Table | Description |
|---|---|
| `sync_log` | One row per pipeline run — job name, status, duration, row counts, triggered_by |
| `reconciliation_log` | Per-position comparison of ledger qty vs latest API snapshot |

### Ledger — `data_model/010_*.sql`

| Table | Description |
|---|---|
| `ledger` | Normalized event log — one row per financial event, signed quantities (positive=acquired, negative=disposed). Grain extended with `source_line_id` for future multi-leg order fan-out. |

### Dimension tables — `data_model/011_*.sql` – `020_*.sql`

| Table | Description |
|---|---|
| `dim_symbols` | Ticker metadata: CUSIP, sector, industry, asset class, vehicle_type, exchange (via yfinance) |
| `dim_sectors` | Canonical sector list with sort order — source of truth for the sector dropdown in the dashboard |
| `dim_symbol_overrides` | Manual sector / asset_class / vehicle_type overrides per symbol — takes precedence over yfinance in all views |
| `dim_dates` | Date spine 2013–2027: ISO week/year, NYSE trading day flag, fiscal period |
| `dim_accounts` | SCD Type 2 account history: `account_sk` surrogate, `effective_from/to`, `is_current`. `dim_accounts_current` view for current-state queries. |
| `symbol_exposure_tags` | Many-to-many thematic tags per symbol (Uranium, Precious Metals, Gold, Copper, etc.). A symbol can have multiple tags; values overlap intentionally. |

### Fact tables — `data_model/030_*.sql` – `032_*.sql`

| Table | Description |
|---|---|
| `fact_transactions` | One row per financial event keyed to dims |
| `fact_positions` | Point-in-time position snapshots, grain on `(account_id_key, symbol, fetched_at)` |
| `fact_cashflows` | Cash-only events: deposits, withdrawals, dividends, interest, fees |

### Analytics tables — `data_model/050_*.sql` – `058_*.sql`

| Table/View | Description |
|---|---|
| `mv_unrealized_pnl` | Materialized view: unrealized P/L from latest positions snapshot |
| `realized_gains` | FIFO-matched buy/sell lots with split-adjusted cost basis, proceeds, realized P/L, short/long term |
| `mv_portfolio_timeseries` | Daily portfolio value, returns, rolling metrics, drawdown — aggregated across all accounts |
| `mv_allocations` | Current sector / asset_class / vehicle_type breakdown with override priority: `dim_symbol_overrides` > yfinance. Includes `exposure_tags` array from `symbol_exposure_tags`. |
| `market_prices` | SPY daily close prices via yfinance — used for benchmark comparison |
| `mv_benchmark_comparison` | Portfolio return vs SPY: cumulative, rolling 30d, alpha — all-accounts |
| `mv_portfolio_timeseries_by_account` | Same as `mv_portfolio_timeseries` but with `account_id_key` as a dimension |
| `mv_attribution_timeseries` | Daily sector + asset class market value and P/L per account — used for attribution drill-downs |
| `mv_benchmark_comparison_by_account` | Portfolio vs SPY cumulative/rolling comparison per account |

### Physical metals tables — `data_model/064_*.sql`

| Table | Description |
|---|---|
| `physical_holdings_pm` | Physical precious metals lots: account_name, location, metal, weight_oz, purchase_price, purchase_date, description. No FK to E*TRADE schema. |
| `physical_prices_pm` | Manual daily spot closes per metal (gold, silver, platinum, palladium) — pre-filled from yfinance on P6 load. |

### Alerts table — `data_model/065_*.sql`

| Table | Description |
|---|---|
| `price_alerts` | User-defined price level alerts: ticker (yfinance format), condition (above/below), threshold, enabled, triggered state, last_fired_at. Managed via P7 dashboard UI. |

---

## Sync Behavior

| Data type | Strategy | Notes |
|---|---|---|
| Accounts | Upsert | Re-run safe; `updated_at` tracks changes |
| Balances | Append | Each run adds a snapshot for trend tracking |
| Positions | Append | Each run adds a snapshot; query by `MAX(fetched_at)` for current |
| Transactions | Incremental | Watermark in `sync_state`; 2-year lookback on first run |
| Orders | Incremental | Header upsert + legs replaced on each sync |
| Ledger | Upsert from transactions | Auto-runs after every full sync |
| Realized P/L | Full rebuild | FIFO-matched; auto-runs after ledger rebuild |
| Materialized views | `REFRESH CONCURRENTLY` | Auto-runs after full sync |
| Reconciliation | Full rebuild | Compares ledger qty to API positions; auto-runs after full sync |

Orders HTTP failures retain the response body alongside the exception and
status in console output and `sync_log.error_msg` (P1's Error details). This
captures E*TRADE's own error code/message on a 404 or 500. An unsuccessful
account does not advance its orders watermark. A 404 remains an error until
its meaning is understood; it is not automatically treated as an empty list.

---

## Dashboard

```bash
streamlit run dashboard/app.py
```

| Page | Description |
|---|---|
| P1 Pipeline Status | Token freshness alert, job run history, table health, last sync times. **Run Jobs** panel covers all batch commands (sync, migrate, refresh-views, build-ledger, build-realized-pnl, seed-symbols, seed-prices, seed-dates, reconcile, cleanup-audit) with live output streaming. |
| P2 Portfolio Overview | Total account value, cash, invested capital, unrealized P/L. **Live Quotes** button fetches real-time prices from E*TRADE API (overrides snapshot market values for the session). Account filter + position filters (symbol, sector, asset class). Three-column donut layout: Sector, Asset Class, Vehicle Type. Theme exposure bar chart. Full positions table with color-coded P/L columns. Lot detail expander for multi-lot positions. |
| P3 Performance | Equity curve vs SPY, drawdown, rolling 30d returns, rolling volatility. Account + Period + SPY toggle filters. Attribution drill-downs by Account, Sector, and Asset Class. Realized P/L by year with lot detail table. |
| P4 Trading History | Monthly P/L heatmap, cash flow and income charts. Trades tab: KPI strip, Return % vs Holding Days scatter, Return % vs Trade Date scatter, closed trades table, trade tagging form. Ledger tab: full event log with type and period filters. |
| P5 Risk & Exposure | Concentration risk (sector + asset class bar charts, thematic exposure callout). Position sizing with configurable overweight/concentrated thresholds. Unrealized loss watch. Realized P/L summary with by-year chart. Holding period risk bucketed by days held. |
| P6 Physical Metals | Physical precious metals tracker — fully separate from E*TRADE data. Spot prices auto-fetched via yfinance (GC=F, SI=F, PL=F, PA=F) with manual override. Holdings table with live spot value and unrealized G/L. Add/delete holdings form. Stores to `physical_holdings_pm` and `physical_prices_pm`. |
| P7 Market Monitor | Intraday candlestick + volume charts for US indices, global indices, ETFs, volatility/rates/bond futures, and defensive sectors. Auto-refresh via `st.fragment(run_every=...)`. Current eligible alert overlays and a compact link to P11; no alert-ranking quote fetches or management dropdowns. |
| P8 Commodities | Candlestick + volume charts with period selector (Intraday / 5D / 1M / 3M / 6M) for precious metals futures, energy futures, metals & miners, uranium, copper, and agriculture. Auto-refresh on intraday only. |
| P9 Symbol Admin | Three tabs: **Symbol Overrides** — set sector, asset class, and vehicle type per symbol; **Exposure Tags** — manage thematic tags per symbol via multiselect; **Manage Sectors** — add custom sectors. All saves auto-refresh `mv_allocations`. |
| P10 Morning Brief | Runs E*TRADE sync, stages latest journal ideas, then generates the brief. Preserves results and warns after failed/skipped sync. Shows brief, editable key levels, sync history, and Journal Review approval. |
| P11 Alerts | Search/filter/select alerts, inspect quote distance and delivery state, edit manual levels, preview confirmed bulk controls, and load hygiene reports on demand. No charts or implicit quote requests. |

### Morning brief market context

Each brief downloads six months of Yahoo Finance daily history in a single
batched `yfinance.download` invocation, covering global equity indices, US
equity futures, Treasury yields and bond futures/ETFs, energy, metals,
agriculture, uranium equity ETFs, currencies, volatility, and equity/credit
proxies. Each instrument shows its latest daily bar, 1/5/20-session changes,
position relative to its 20/50-session moving averages, a 20-session close
range, and the bar date. Yield levels are percentages and yield changes are
basis points; futures and ETF prices are not yields.

Cross-market comparisons include Treasury yield gaps, Brent–WTI, gold/silver,
equal weight versus S&P 500, small caps, Nasdaq and semiconductor leadership,
and high-yield versus investment-grade bond ETFs. Comparisons align dates
between both histories. HYG/LQD is an ETF performance proxy, not a credit
spread; uranium ETFs are not spot uranium. Yahoo front-contract futures can
be affected by contract rolls. Daily bars may be in progress and should not
be treated as guaranteed live pre-market quotes. Missing symbols are shown
as unavailable; bars older than four calendar days are marked with a warning.

History is fetched when a brief is generated and kept in memory. No new
database tables or raw-history archive are created. Displayed metrics are
saved with the existing `morning_brief.md` and dated
`briefs/morning_brief_YYYYMMDD.md` archive; regenerating on the same date
overwrites that day's archive. The calculations do not make an LLM call.
Brief generation then makes one Claude call to produce **What matters this
morning** above the tables: key developments, implications for current
DB-backed holdings when enabled, and conditions to watch. It uses the same calculated
snapshot, requires valid evidence references, and does not
change alerts. Failed analysis leaves the tables available. No web news is fetched.
By default, analysis sends only public market context to Anthropic. Set
`CLAUDE_BRIEF_INCLUDE_PORTFOLIO=true` to opt in to sending current holdings and
saved levels for personalized commentary.

### Morning brief analysis V1.0 and journal extraction with Claude

`python -m morning_brief.journal_sync` uses the existing Anthropic integration
(`ANTHROPIC_API_KEY`) to extract stops, notes, watch levels and conditional
ideas from new or modified `trading_journal_*.md` files. Extraction only stages evidence;
it no longer writes live key levels, creates alerts, moves thresholds or renews expiries.
An unchanged file is skipped using `journal_sync_log`; extraction-schema upgrades are
processed once even when the file is unchanged. Sync is limited to the five most recently
modified files by default; P10's **Sync Last 5 Journals** uses `--recent 5`. This is five
files, not necessarily five trading days. Unchanged files are skipped, not replaced by
older files outside the selection. `--file` targets one file; `--force` reprocesses only
the selected file(s). The unbounded `--all` option has been removed. Market
context generation works even when there is no new journal.

### Journal approval workflow (October 11)

Apply the additive migration after backup: `python -m alerts.migrate --journal-review`.
Restart Streamlit, then use **P10 → Sync Latest Journal → Journal Review**. Existing alerts
and saved levels remain unchanged by migration/sync; historical SMH alerts are not deleted.

- Mentions/commentary are context only. Technical levels/headings such as "Alerts" or
  "HIGH" priority are watch ideas, not notification instructions. Explicit "alert me",
  "notify me", or "set an alert" wording becomes a pending candidate. Holding stops
  also require approval. Exact excerpts/instrument/level are validated locally.
- Watch ideas must be deliberately prepared before approval. Daily/weekly close, sustained,
  ranges and unspecified timing require explicit choice of a simple displayed price
  crossing; these are not implemented as confirmed-close or sustained rules. Missing or
  inconsistent evidence must be corrected in the journal, not silently approved.
- Select specific items (unchecked by default), choose add/replace/keep-existing, preview,
  and confirm. New watch alerts are operator-owned manual alerts with no expiry. Replace targets must be same-symbol manual alerts; existing
  exact alerts may be linked with Keep existing without changes. Stops update only their
  own source field/managed alert and require an actual holding snapshot within 4 calendar
  days. Lookups failing, stale targets, conflicting batches, and purged managed stops block
  acceptance. Pause/snooze/archive state is preserved; changed conditions rearm deliberately.
- Approval itself sends no email or trade. Alert email is disabled and background polling
  is paused; P11 Refresh quotes shows satisfied conditions. Refresh quotes explicitly to see already-met warnings; quotes
  may be delayed/missing, and evidence/notification timing requires acknowledgment.
- Accepted/rejected conditions do not return merely because wording/file/sync time changes.
  Material levels/timeframes require new review; repeats never extend alert expiry.
  Recurrence no longer automatically promotes journal alerts into permanent managed alerts.
- The brief displays watch ideas and pending counts separately from active alert attention.
  Sync output separates extracted/pending/blocked/repeated counts and explicitly reports
  zero live activations/replacements; review decisions and alert changes retain audit trails.

Discretionary alert labels, directions and levels are editable directly in P11.
Position stops remain editable in P10. Do not revert to automatic journal activation as a rollback.

The default model is `claude-sonnet-5-5` with `low` journal effort. Set
`CLAUDE_MODEL` and `CLAUDE_JOURNAL_EFFORT` in `.env` to override them; accepted
effort values are `low`, `medium`, and `high`. Logs show the returned model,
effort, and input/output token usage. Thinking blocks are excluded from the
parsed answer, and truncated responses fail before extraction is applied.

Test an existing journal without reading or writing the database (unchanged
files are also processed in this mode):

```bash
python -m morning_brief.journal_sync --file /path/to/journal.md --dry-run
python -m morning_brief.journal_sync --file /path/to/journal.md --dry-run --model claude-sonnet-4-6 --effort low
```

Run two small API calls using synthetic data to check extraction at low effort
and market interpretation at medium effort:

```bash
python -m morning_brief.llm_smoke
```

This test prints answers and token usage and does not change journals, briefs,
levels, alerts or the database. `CLAUDE_BRIEF_EFFORT` controls the interpretation
test and real brief analysis (default `medium`). Set `CLAUDE_BRIEF_ANALYSIS=false`
to generate tables without interpretation. **P10 → Brief only** refreshes
market data and analysis; **Sync Latest Journal** only extracts journal levels
and skips unchanged files. No new journal is needed for brief analysis.

---

## Price Alerts

Alert email is disabled, even with saved SMTP credentials. Background polling is paused.
Use P11 Refresh quotes to see on-page notices from fresh Yahoo snapshots. Eligible conditions use
strict `above`/`below` comparisons: an already satisfied condition can notify without a
witnessed crossing. An alert re-arms after its condition becomes false. Yahoo quotes may
be delayed; this is not a real-time trading execution system.

### Manage alerts
Use **P11 Alerts** in the sidebar, or **P7 Market Monitor → Open Alerts workspace**.
No additional migration is needed for Task 2 if the Task 1 migration is already installed.

The workspace provides **All alerts**, **Needs attention**, and **History**, with ticker/label/ID
search and source/status/condition filters. Edit Label, Condition or Level directly in the
table, then click Save changes. Select rows only for bulk controls or history. The table shows price, level, percentage distance, quote retrieval time,
source, lifecycle, expiry, delivery outcome, and attention reasons. Quote retrieval time is
not an exchange trade timestamp; quotes may be delayed or from a closed market.

Click **Refresh quotes** explicitly to populate/reload prices. Filtering, selecting, editing,
and pausing do not refetch quotes or render P7 charts. The running indicator can still appear
briefly for the workspace's database/UI rerun. **Refresh alert status** rereads database state
without refreshing quotes. Quote snapshots older than ten minutes are flagged.

Bulk actions require **Preview selected action → confirmation checkbox → Apply confirmed
action**. Preview lists exact IDs and restrictions. Cancel is read-only. No hidden rows or
automatically selected filtered rows are included. Selection resets if filters/displayed IDs
change. Changed configuration/lifecycle or a missing target rejects the entire operation;
ineligible mixed-source selections are never silently partially applied.

- **Pause** suppresses notifications indefinitely. **Snooze** suppresses for the selected
  duration. Both survive brief/journal refreshes, managed-row recreation, and journal
  promotion. They do not edit the source level.
- **Resume / Restore** clears suppression and re-arms the selected alert after confirmation;
  it may notify on the next poll if its condition is already met. Expired alerts cannot
  resume; update their source or create a new alert. Managed archived alerts require a
  source refresh first.
- Snooze expiry resumes eligibility without repeating an already delivered, continuously
  satisfied condition. A pending failed notification cancelled by suppression can create
  a new notification after snooze expiry if the condition still holds.
- Discretionary labels, directions and thresholds are editable directly in the table,
  including legacy watch/journal rows; IDs, source identities and controls are preserved.
  Position stops must be edited in P10. **Delete selected alerts** uses the existing scoped
  preview/confirmation and audit snapshots. Only position-stop deletion creates new purge
  blocks. Historical blocks and journal approval guards remain intact. Source refresh no
  longer creates, rewrites, reactivates or retires discretionary watches.
- **Inactive** distinguishes Paused, Snoozed, Archived, Expired, and Disabled. Condition
  state is separate from delivery status. Old alerts without notification events have no
  recorded delivery outcome; their historical trigger flag is not proof of email delivery.
- **Check Alerts — No Emails** is a read-only diagnostic under Poll health and diagnostics.
  Email is disabled and the scheduled poller remains paused.

New alerts have **no expiry**: keep them until you pause or delete them. Existing expirations
are preserved unless you check **Remove expiry** and save. No timestamp entry is required.
Creation/editing validates symbols, conditions and finite positive levels. Exact duplicate
levels require explicit opt-in. Changing a condition/threshold rearms the edited alert without
clearing Pause/Snooze/Archive. Inline saves are atomic and reject stale targets.

Hygiene reports load only on request. Aging manual alerts remain review-only with the existing
90-day cutoff. Exact manual/journal + structural pairs can be previewed and consolidated after
confirmation: only the non-structural duplicate is archived and durably suppressed, with an
audit record. Both targets are locked/rechecked; the structural row/history is untouched.
Nearby levels and ambiguous/multiple-row clusters remain review-only. No automatic cleanup
is performed. Permanent deletion is available only through the confirmed bulk Purge action.
Use **Minimum distance (%)** to find far-away levels; distance is relative to the quoted
price (a $900 level against a $100 quote is 800%). Refresh quotes before reviewing outliers.
Refresh report snapshots after maintenance changes.

Before using Purge, back up the database and run `python -m alerts.migrate --purge`
to apply the additive `076_alert_purge.sql` migration. Explicitly created manual alerts remain
allowed after purging; purged managed identities and matching journal ideas stay suppressed.

### Saved Watch Levels retirement

Migration `078_retire_saved_watch_levels.sql` removes saved watch rows and the
`support`, `resistance`, `alert_above` columns from shared `key_levels`, restricting
it to position metadata. The P10 Watch Levels editor, watch YAML seed, saved-watch
brief table and analysis evidence are removed. Position stops/notes, existing P11
alerts, operator controls, journal ideas and recovery/history tables are retained.
No reference levels are automatically converted to alerts. Old source identities
remain compatible. The migration is transactional/repeatable, uses bounded locks,
and aborts on unexpected position data or dependencies instead of using CASCADE.

Deployed October 15, 2026 after isolated restore/migration tests. Production
verification preserved all 23 position rows and 39 alerts, with other data and
recovery history unchanged. See PLAN.md and
`docs/watch_levels_step5_deployment_20261015.json` for the fresh backup and report.
Old cached briefs hide the retired table without rewriting their saved files.
Schema refresh retains explicit no-expiry rules instead of replaying the legacy
expiry backfill. Keep the background poller unloaded; alert email remains disabled.

The new code works against either schema, but older code requires retired columns.
A post-migration rollback needs a compatible schema/code plan; do not simply revert
code or restore an old full dump over current trading data.

### Alert-controls migration

P11's **Hygiene reports → Review alert exceptions — refresh data** provides an on-demand,
journal-independent check. Local rules flag expired ideas, invalid levels, old recorded
evidence (default 90 days), and large price gaps (default 25%). Archived rows are excluded
unless requested. Quotes refresh only on request; distant equity levels get a two-year
split-history check. Possible split mismatches are heuristic, not confirmed errors or
proposed replacement prices. Futures/index levels are not checked as stock splits.
No LLM calls, emails, alert changes, or trades occur. Reports remain session snapshots;
refresh after actions/settings changes. Use the reported ID in the main table to review.
Routine compiler refresh does not prove the trading level is fresh, and age does not
prove it is stale. A persistent review queue is not yet built.

The Morning Brief now starts with a read-only **What needs my attention?** snapshot:
**Protect holdings**, **Watch opportunities**, and **Resolve ambiguity**, capped at five
items per group with total counts. Old position-stop alerts without a holding are flagged
for an explicit re-entry-watch/update/retire decision, not presented as buy signals.
Displayed daily-bar condition, last-poll flag, lifecycle, and delivery outcome are separate.
Archived rows are omitted; suppressed/expired alerts cannot appear as active opportunities.
The snapshot uses Yahoo daily bars (possibly forming/delayed), not live quotes; bars older
than four calendar days are not used to claim a current condition. Missing holdings or
alert data produces an unavailable notice instead of silently classifying symbols as unheld.
No alert/source writes, emails, trades, or additional LLM calls occur; these local alert
details are not added to the existing LLM payload. Regenerate the brief to refresh this
saved snapshot. Use P11 for discretionary alert edits and P10 for position stops/notes.
Attention items label the Alert threshold and Price snapshot separately. Red marks a held
stop breach, green an active unheld watch crossing (not a buy signal), amber review/near-stop
items, and gray unmet/unknown/inactive conditions. Poll/delivery details are on a quieter
second line; the section includes its retrieval timestamp. Status colors do not change rules.

Source reconciliation maintains position-stop alerts only. Existing discretionary
alerts stay unchanged when holdings or reference data change; it does not create,
reactivate, rewrite or archive them. Holdings lookup failures abort stop reconciliation.
P10 contains position stops/notes only; discretionary monitoring belongs on P11.
Journal extraction still stages ideas for explicit approval, not saved Watch Levels.

The brief's Positions section lists actual holdings only; saved stop/note metadata no
longer adds closed positions. An empty portfolio stays empty, and lookup errors do not
fall back to presenting old saved tickers as holdings. Internal broker symbols RBL/RPI
are excluded from the brief's equity display and quotes; broker history is retained.
User-requested BR is also excluded. The single brief exclusion list is
`BRIEF_POSITION_EXCLUSIONS` in `morning_brief/fetchers.py` (not a database table).

Before first use, back up the database and apply only the targeted migration:

```bash
bash scripts/backup_db.sh --no-prune
python -m alerts.migrate
```

This creates controls, action history, notification events, poll history, and an identity
transfer trigger. It preserves original alert rows and backfills durable suppression for
legacy disabled/archived records. Reapplying is safe. Do not use the general `migrate`
command for this rollout: older backfills have side effects and it rebuilds unrelated views.
Restart Streamlit after updating the imported alert modules.

Concurrent new pollers skip instead of double-claiming notifications. Coordinate migration
with any older, continuously running poller; it cannot respect these controls. Do not roll
back to legacy polling code while suppressed alerts exist without stopping notifications
or providing a compatible fallback. No destructive schema rollback is needed.

### Delivery behavior and diagnostics

`sent`, `failed`, `not_configured`, and `unknown` are separate outcomes. `last_fired_at` is
updated only after successful email delivery. Failed deliveries retry at most three attempts
per condition episode, waiting five minutes after the first failure and ten after the
second, and only while the alert remains eligible and its condition holds. Incomplete email
configuration is recorded without repeated attempts until configuration becomes available.

A worker interrupted during SMTP delivery leaves an `unknown` outcome on the next poll:
review before explicitly rearming because mail may already have been accepted. SMTP and
database commits cannot guarantee exactly-once delivery. Rearm can send another email;
it is not merely an acknowledgment. Latest poll health, summary, quote failures, and per-alert
  delivery outcomes are visible in P11; detailed events/actions remain in the database and
  selected-row history. P7 retains current eligible chart overlays.

### Run the poller

```bash
# Legacy command reference only: background polling is paused; do not restart without direction
python -m alerts.poller

# Single poll and exit (for cron)
python -m alerts.poller --once

# Read-only diagnostic: no emails, trigger updates, or poll-history writes
python -m alerts.poller --dry-run

# Custom interval (seconds)
python -m alerts.poller --interval 180
```

Automated verification: `python -m unittest discover -s tests -q`. PostgreSQL integration
tests additionally require `ALERT_TEST_DATABASE_URL` pointing at an isolated test database;
they create/remove only uniquely named fixture schemas and mock SMTP and quotes. Do not
point them at production. They cover compiler reconciliation/promotion, expiry, retries,
concurrency, read-only checks, migration preservation, and Streamlit Pause/Resume controls.

### Email notifications

Disabled by operator policy. SMTP credentials do not enable alert email. Use **P11 →
Refresh quotes** for on-page notices; the page does not monitor prices when closed.

---

## Live Quotes (E*TRADE API)

P2 Portfolio Overview supports real-time price quotes fetched directly from E*TRADE. Click **Fetch Live Quotes** in the P2 sidebar to override snapshot market values with live prices for your session. Results are stored in session state — no automatic polling.

Requires a valid OAuth token (`python -m etrade_sync auth`). Tokens expire at midnight ET.

---

## Automated Sync (macOS launchd)

**Status: installed and active** (all three agents loaded via `launchctl`, plists in `~/Library/LaunchAgents/` confirmed identical to the versions in this repo as of 2026-07-20). If you edit a `.plist` file, `cp` the updated version over the installed one and `launchctl unload` + `launchctl load` it again — copying alone doesn't refresh an already-loaded agent. Editing a `.sh` script doesn't require a reload; the agents invoke the script by path and always run whatever's currently on disk.

| Job | Schedule | Script | Log |
|---|---|---|---|
| Daily (+ Sunday DB backup) | 6:00 AM every day | `scripts/sync_daily.sh` | `logs/sync_daily.log` |
| Weekly | 7:00 AM every Sunday | `scripts/sync_weekly.sh` | `logs/sync_weekly.log` |
| Auth reminder | 10:00 PM every day | `scripts/auth_reminder.sh` | — |

The daily job runs a full sync (all data types + ledger rebuild + realized P/L + view refresh + reconcile). The weekly job does a full 30-day history refresh.

The DB backup (`scripts/backup_db.sh`) is **not** independently scheduled — it's called in-process as the literal first step of `sync_daily.sh`, gated to Sundays only. Two separately-scheduled launchd agents have no guaranteed relative order (launchd can coalesce missed `StartCalendarInterval` runs after sleep/wake in either order), so a real backup-before-sync guarantee requires a sequential call from whichever job is scheduled first, not a second independent schedule that merely runs earlier on paper.

### Install the launchd agents

```bash
cp scripts/com.fifthdragon.sync-daily.plist ~/Library/LaunchAgents/
cp scripts/com.fifthdragon.sync-weekly.plist ~/Library/LaunchAgents/
cp scripts/com.fifthdragon.auth-reminder.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/com.fifthdragon.sync-daily.plist
launchctl load ~/Library/LaunchAgents/com.fifthdragon.sync-weekly.plist
launchctl load ~/Library/LaunchAgents/com.fifthdragon.auth-reminder.plist
```

### Uninstall

```bash
launchctl unload ~/Library/LaunchAgents/com.fifthdragon.sync-daily.plist
launchctl unload ~/Library/LaunchAgents/com.fifthdragon.sync-weekly.plist
launchctl unload ~/Library/LaunchAgents/com.fifthdragon.auth-reminder.plist
```

### Weekly DB backup

`scripts/backup_db.sh` runs a full `pg_dump` (custom format, `-Fc`), stored in `~/Library/CloudStorage/Dropbox/Etrade/db_backups/` — the same Dropbox tree `morning_brief.md` already writes to, so backups sync off-machine automatically with no extra setup. Filenames are timestamped (`fifth_dragon_capital_YYYYMMDD_HHMMSS.dump`); anything older than 8 weeks is pruned on each run.

To restore from a backup:

```bash
# Create a fresh, empty database first if restoring to a new instance
/Applications/Postgres.app/Contents/Versions/18/bin/pg_restore \
  --dbname="$DATABASE_URL" --clean --if-exists \
  ~/Library/CloudStorage/Dropbox/Etrade/db_backups/fifth_dragon_capital_YYYYMMDD_HHMMSS.dump
```

Run manually any time with `bash scripts/backup_db.sh` — safe to run ad hoc regardless of the day of week, it doesn't interfere with the Sunday auto-run inside `sync_daily.sh`.

### Token renewal (required daily)

**E*TRADE OAuth tokens expire every day at midnight Eastern Time.**

At **10:00 PM** each night, the auth reminder job checks if your token is stale. If it is, you'll get a macOS notification. Re-authenticate before midnight so the 6 AM sync runs cleanly:

```bash
python -m etrade_sync auth
```

This opens your browser to the E*TRADE authorization page. After approving, paste the verifier code. The new token is saved to `~/.config/etrade/tokens.json` (mode 600). If the sync scripts detect a stale or missing token at runtime, they send a notification and exit cleanly instead of hitting 401 errors.

### Recovering from a multi-day sync outage

If `daily_sync` fails for more than a day or two (stale token missed for several nights in a row, e.g. while traveling), no `positions` snapshots get recorded for those dates, and `mv_portfolio_timeseries`/`mv_portfolio_timeseries_by_account` will show a gap — P3's equity curve, drawdown, and rolling-return charts jump across it instead of showing a continuous line. See issue #67 for the incident this was built for.

`scripts/backfill_portfolio_history.py` reconstructs the missing days by repricing/flat-carrying the last real snapshot forward — it does **not** replay the ledger. Before it writes anything, it automatically checks the ledger for the gap window and aborts if it finds any real quantity change (buy/sell/split/transfer/redemption — anything with a non-null, non-zero `quantity`), since carrying forward stale holdings across an actual trade would silently misstate the backfill. If that guard fires, this script isn't safe to use as-is for that window — it would need a ledger-replay enhancement first (out of scope as of #67; hasn't been needed yet since no trades occurred during the one outage this has handled so far).

```bash
# 1. Once the daily sync is catching up again, run the backfill for the gap window
#    (replace with your actual gap dates — first/last dates with NO positions snapshot):
python scripts/backfill_portfolio_history.py --start 2026-07-01 --end 2026-07-19 --dry-run
python scripts/backfill_portfolio_history.py --start 2026-07-01 --end 2026-07-19

# 2. Rebuild just the affected views (targeted — does NOT use `migrate()`,
#    which would drop/recreate every materialized view in the project):
python scripts/rebuild_portfolio_views.py
```

Then restart Streamlit (imported modules, not page scripts, need a restart to pick up code changes — though this specific recovery flow only touches data, not code) and check P3.

Never touches `positions` or anything in `etrade_sync/` — writes only to the new `portfolio_value_backfill` table (`data_model/051b_portfolio_value_backfill.sql`).

---

## Sandbox vs Production

Set `ETRADE_DEV=true` in `.env` for the sandbox (`apisb.etrade.com`). Switch to `ETRADE_DEV=false` for production (`api.etrade.com`). Re-run `python -m etrade_sync auth` whenever you change environments.

Note: the E*TRADE sandbox orders endpoint is unreliable by design (intended for order placement testing only). Orders sync is fully verified against production.

---

## Verification

### Validate a full pipeline rebuild

Run this sequence from the **Pipeline Status → Run Jobs** panel (or CLI) after any schema change, CSV import, or code update to confirm the analytics layer is clean end-to-end:

| Step | Job | Option | Expected output |
|---|---|---|---|
| 1 | `cleanup-audit` | Dry run ✓ | `duplicate_groups: 0` — no audit rows to collapse |
| 2 | `build-ledger` | — | `backfilled provenance for 0 row(s)` · `upserted 899 row(s)` (or your count) |
| 3 | `build-realized-pnl` | — | FIFO lots matched, open lots saved |
| 4 | `refresh-views` | — | All materialized views refresh without error |
| 5 | `reconcile` | — | No unexpected discrepancies between ledger and API snapshot |

If `build-ledger` reports `backfilled provenance for N row(s)` with N > 0, new legacy rows were found and fixed automatically — normal after importing old CSV data.

If you run `build-ledger` without following it with `build-realized-pnl`, you will see:
```
ledger: cleared open_lots + realized_gains (run build_realized_pnl to restore)
```
This is expected — `open_lots` and `realized_gains` are intentionally cleared before the ledger is repopulated and must be rebuilt explicitly.

### SQL spot checks

```sql
-- Check for duplicate ledger rows (should always be 0)
SELECT account_id_key, event_timestamp, event_type, symbol, quantity, COUNT(*)
FROM ledger
WHERE source_table = 'transactions'
GROUP BY 1,2,3,4,5
HAVING COUNT(*) > 1;

-- Row counts across all tables
SELECT 'accounts'       AS tbl, count(*) FROM accounts
UNION ALL SELECT 'transactions', count(*) FROM transactions
UNION ALL SELECT 'ledger',       count(*) FROM ledger
UNION ALL SELECT 'realized_gains', count(*) FROM realized_gains;

-- Current unrealized P/L
SELECT symbol, quantity, cost_basis, market_value, unrealized_pnl, unrealized_pnl_pct
FROM mv_unrealized_pnl
ORDER BY unrealized_pnl DESC;

-- Realized gains/losses this year
SELECT symbol, buy_date, sell_date, quantity, cost_basis, proceeds, realized_pnl, term
FROM realized_gains
WHERE sell_date >= date_trunc('year', current_date)
ORDER BY sell_date;

-- Recent pipeline runs
SELECT job_name, status, started_at, duration_s, triggered_by
FROM sync_log
ORDER BY started_at DESC
LIMIT 10;
```
