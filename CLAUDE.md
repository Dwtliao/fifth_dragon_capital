# Fifth Dragon Capital — Claude Context
_Last updated: October 18, 2026. Read this at the start of every session._


**Resume here:** [docs/SESSION_HANDOFF.md](docs/SESSION_HANDOFF.md) records the
current deployed state, backup/recovery constraints and next actions. The
October 15 removal is complete, not pending. On October 18, the user accepted
alert testing and authorized committing, pushing and opening PR #88. After the
review fixes and 220 passing isolated tests, the user explicitly authorized
committing/pushing the follow-up and merging PR #88. No further production
operations or notification resumption are authorized.
The alert simplification and review fixes intentionally modify `alerts/` and
`etrade_sync/db.py` under explicit user direction; the older directory-level
“DO NOT MODIFY” annotations below do not prohibit this authorized scope.

---

## October 15 — Watch Levels retired in production

Step 5 is complete. Migration 078 was applied transactionally and verified against
pre-migration fingerprints. P10 contains Position Stops/notes; P11 is the only
discretionary alert editor. No saved Watch Levels grid, reference rows, watch-only
columns, YAML seed, new brief table or analysis evidence remain. Old cached brief
display hides the retired table without rewriting historical artifacts. Journal
ideas/evidence and explicit alert creation are retained. Exact stop behavior and
legacy alert/control identities remain intact, including `key_levels_watch`.

Preserved 23 position rows, 39 alerts and all 50 other public/recovery tables;
sequence values and shared triggers unchanged. Fresh backup:
`fifth_dragon_capital_20261015_180344.dump` in the existing Dropbox db_backups folder.
See `docs/watch_levels_step5_deployment_20261015.json` and PLAN.md for checksums,
preservation evidence and rollback constraints. 222 isolated tests passed.
Ordinary schema initialization now avoids replaying migration 069's expiry
backfill once the expiry column exists, preserving explicit no-expiry alerts.

Email remains disabled; keep the scheduled poller unloaded. The temporary
Streamlit verification instance was stopped; the user starts the dashboard
manually. No broker sync/orders, journal extraction, live quote polling, push or
merge were performed as part of deployment. Do not revert to old key-level
readers against the position-only schema or restore a full dump over newer data.

## Database-backed tests

Follow [docs/isolated_postgres_tests.md](docs/isolated_postgres_tests.md). Use a
fresh disposable PostgreSQL cluster with its own data directory/private socket
and a source copy without `.env`; never use the production database for these
mutating tests. The runbook includes setup, dummy configuration, execution and
shutdown instructions for any coding agent.

## Project Overview
Personal trading infrastructure. PostgreSQL DB + Python + Streamlit dashboard.
Owner: David Liao (david.liao@precisetarget.com)

**Workflow:** short-lived `feature/*` or `fix/*` branches off `main`, one PR per change, merge immediately once verified. Don't commit directly to `main`.

**After a PR merges (do this every time, without being asked):**
1. `git checkout main`, `git pull --ff-only origin main`, then `git fetch --prune`.
2. List what is merged with `git branch --merged main` and `git branch -r --merged origin/main`.
3. Delete each merged branch locally with `git branch -d <name>` and on GitHub with `git push origin --delete <name>`. Pass branch names as separate arguments, not as one quoted variable.
4. Never delete a branch that is not merged into `main` (for example `update_morning_brief1`). If git refuses `-d` for a branch that looks merged, check that its tip is reachable from `main` (`git merge-base --is-ancestor <branch> main`) before using `-D`, and say so.
5. Report what was deleted, what was kept and why, and confirm `main` matches `origin/main`.

**Codex CLI:** in this user's CLI session, **Shift+Tab** switches into/out of Plan mode.
**Git identity for commits:** always use `-c user.email="david.liao@precisetarget.com" -c user.name="David Liao"`
**morning_brief WIP:** the Confirmation Hierarchy feature (#66) Part 1 lives on branch `update_morning_brief1` (committed, pushed, NOT merged into main) — has a known blocking bug, see "Known open items" below. Don't build Part 2 on top of it until that's fixed.

---

## Directory Structure

```
fifth_dragon_capital/
├── alerts/              # existing — DO NOT MODIFY
├── dashboard/
│   └── pages/
│       ├── P10_Morning_Brief.py  # Streamlit page — user-built, Claude added sync features
│       └── P1-P9                # other actively-maintained pages (Pipeline Status, Portfolio
│                                 # Overview, Physical Metals, Market Monitor, Commodities, etc.)
│                                 # — not just morning_brief scope; see git log for recent changes
├── etrade_sync/         # existing — DO NOT MODIFY
├── morning_brief/       # NEW module — all new work goes here
│   ├── __init__.py
│   ├── key_levels.yml   # position-only seed metadata: stops, notes
│   ├── fetchers.py      # data fetching + DB sync
│   ├── formatter.py     # markdown renderer
│   └── brief.py        # main entrypoint: python -m morning_brief.brief
├── scripts/
│   ├── morning_brief.sh                      # shell wrapper for launchd
│   └── com.fifthdragon.morning-brief.plist   # launchd job — 6:45am daily
└── logs/                # created at runtime
```

---

## Architecture — Two-Layer Position Data

1. **PostgreSQL DB (`mv_unrealized_pnl`)** — authoritative source for tickers + cost basis + P&L
2. **`key_levels` DB table** — position stops/notes; position-only YAML seed on an empty table

`sync_positions_from_db()` smart merge rules:
- Add new tickers from DB not in YAML
- Remove closed positions ONLY if they have no stop AND no note
- Preserve all user stops/notes always

---

## Broker-Lot Sync — Handoff (updated 2026-08-31)

PR #81 (`fix/portfolio-sync-errors`) is merged into `main`. Current E*TRADE
broker lots are now the authority for P2's Position Lot Detail whenever their
sum matches the current aggregate E*TRADE position.

- `data_model/073_broker_position_lots.sql` stores append-only broker-lot
  snapshots; `074_broker_lot_coverage.sql` validates lot quantity coverage.
- `etrade_sync/sync/positions.py` saves the aggregate position snapshot and,
  for active equities, follows E*TRADE's `lotsDetails` URL to save broker lots
  with the same snapshot timestamp.
- P2 never merges broker lots with FIFO lots. When broker coverage is complete,
  it shows **E*TRADE broker lots**. Otherwise it falls back to explicitly
  labelled local FIFO/CSV/manual lots.
- E*TRADE can return a 500 for an individual lot endpoint (seen for Trading
  Account `G0137D118`). This is a non-fatal warning: aggregate positions and
  all available broker lots still sync, and the failed symbol uses the local
  fallback.
- NFGC acceptance case: Rollover IRA must show 700 shares from 2025-04-30,
  350 from 2026-07-22, and 450 from 2026-07-24 (1,500 total). Do not treat
  the legacy FIFO reconstruction (200 / 500 / 350 / 450) as broker lot data.
- The detailed design, verification history, backup record, and outstanding
  test hardening are in `docs/portfolio_broker_lot_reconciliation_plan.md`.

Before further database/schema changes, run `bash scripts/backup_db.sh`.
The latest confirmed pre-follow-up backup was
`fifth_dragon_capital_20260826_111630.dump`.

---

## Key Functions (fetchers.py)

| Function | Purpose |
|----------|---------|
| `fetch_positions_from_db()` | Queries `mv_unrealized_pnl` via `etrade_sync.db.get_connection()` |
| `sync_positions_from_db(key_levels)` | Smart merge. Returns `(updated_kl, added, removed)` |
| `fetch_positions(key_levels)` | DB-first, merges YAML metadata, falls back to YAML-only |
| `_fetch_snapshot(symbols)` | Batch yfinance download with per-ticker error handling |
| `fetch_global_indices()` | Calls `_fetch_snapshot` |
| `fetch_us_futures()` | Calls `_fetch_snapshot` |
| `fetch_commodities()` | Calls `_fetch_snapshot` — note: uranium uses `"URA"` (not `"UX=F"`) |
| `fetch_currencies()` | Calls `_fetch_snapshot` |
| `fetch_vol_proxies()` | Calls `_fetch_snapshot` |
| `fetch_fed_events()` | Reads `events.yml` if present |

---

## Known open items (as of 2026-07-24)

- **`events.yml` still doesn't exist** — the FOMC/data-release events section in the Morning Brief is silent without it.
- **Confirmation Hierarchy (#66) Part 1 has a blocking bug**, on branch `update_morning_brief1`: `range_expansion`/`move_percentile`/`crossed_level` compute off yesterday's completed daily bar instead of the current price, inconsistent with `overnight_return`/`dist_from_*dma` which correctly use the fresher price. Fix before any Part 2 scoring work — see issue #66.
- **Alert system (#63) has 3 deferred, unscoped items**: a dismissal/acknowledgment mechanism for reviewed stale alerts, a decision on auto-archive vs. permanent review-only for stale detection, and a `key_levels.updated_at`-based freshness check for structural rows. None blocking, just not built yet.
- **`sync-daily` (the 6am launchd job) fails every morning by design** — E*TRADE tokens expire at midnight ET, so an unattended 6am job can never have a fresh token. This is accepted, not a bug (see commit fd27d9a). To sync positions without the full Morning Pipeline, use P1 Pipeline Status → Run Jobs → `sync` (data type: positions) after re-authenticating.
- **No market buy order capability exists** — only `preview_market_sell`/`place_market_sell` are implemented in `etrade_sync/trading/orders.py`. A buy would mirror the sell implementation's shape.
- **Live E*TRADE order placement is currently enabled** (`ETRADE_DEV=false`, `ETRADE_LIVE_ORDERS=true` in `.env`) — be careful with anything touching `etrade_sync/trading/orders.py` or P2's Quick Sell panel; it hits the real account, not sandbox.

Resolved since the last pass (previously listed here as pending, now done): `load_key_levels_from_db()`/`save_key_levels_to_db()` are implemented in `fetchers.py`; `pyyaml` is in `requirements.txt`; `morning_brief/journal_sync.py` and the `journal_sync_log` table both exist.

---

## P10_Morning_Brief.py — What It Does

Streamlit page at `dashboard/pages/P10_Morning_Brief.py`. User-built, Claude added features.

**Tabs:**
- **Tab 1 (Brief):** Renders `trading_diary/morning_brief.md` (output of `python -m morning_brief.brief`)
- **Tab 2 (Position Stops):** Editable position stops/notes only. DB snapshot read-only table at top. Save All maintains configured stop alerts. Discretionary alerts belong in P11.
- **Tab 3 (Sync History):** Reads `journal_sync_log` table.

**Sidebar buttons:**
- ▶ Run Morning Brief — runs `python -m morning_brief.brief`
- 🔄 Sync Positions from DB — calls `sync_positions_from_db()` smart merge
- 🔄 Sync Latest Journal — calls `python -m morning_brief.journal_sync --file <latest>`
- 🔄 Sync All Journals — calls `python -m morning_brief.journal_sync`

---

## launchd Setup

- **Script:** `scripts/morning_brief.sh`
- **Plist:** `scripts/com.fifthdragon.morning-brief.plist`
- **Schedule:** 6:45am daily (after `sync-daily` at 6:00am refreshes positions)
- **Python:** `/Users/davidliao/git_repos/py312/venv/bin/python`
- **Output:** `~/Library/CloudStorage/Dropbox/Etrade/trading_diary/morning_brief.md`
- **Logs:** `logs/launchd_morning_brief.log` + `logs/launchd_morning_brief_error.log`

**To install:**
```bash
cp scripts/com.fifthdragon.morning-brief.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/com.fifthdragon.morning-brief.plist
```

### Alert Poller

- **Script:** `scripts/alert_poller.sh`
- **Plist:** `scripts/com.fifthdragon.alert-poller.plist`
- **Schedule:** every 5 minutes, runs immediately on load too (`RunAtLoad`)
- **Runs:** `python -m alerts.poller --once` — fires/re-arms `price_alerts` rows
- **Logs:** `logs/alert_poller.log` (script's own output) + `logs/launchd_alert_poller.log`/`_error.log` (launchd, usually empty since the script redirects its own output)

Added because the poller previously only ran via the manual "▶ Run Alert Poll" button in P7 — alerts could cross their threshold and never fire since nothing was checking prices in the background. `alerts/poller.py` itself is untouched, per the do-not-modify rule — this is purely an operational wrapper.

**To install:**
```bash
cp scripts/com.fifthdragon.alert-poller.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/com.fifthdragon.alert-poller.plist
```

---

## DB Connection

Via `etrade_sync.db.get_connection()`. Key table: `mv_unrealized_pnl` (materialized view).

Columns used from `mv_unrealized_pnl`:
- `symbol`, `quantity`, `cost_basis`, `market_value`, `unrealized_pnl`, `unrealized_pnl_pct`

---

## key_levels.yml Schema

```yaml
positions:
  TICKER:
    stop: 54.95        # float, optional
    note: "text"       # string, optional
```

---

## Network Note

As of 2026-07-24, the sandbox (bash tool) can reach GitHub over HTTPS directly — `git push`/`pull` and `gh pr create`/`merge` all work without needing the Mac terminal — and yfinance fetches succeed too. Older versions of this note said otherwise; if a session ever hits 403s or auth failures again, fall back to asking the user to run the command from their Mac terminal rather than assuming this is permanently fixed.

---

## Trading Context
See `/Users/davidliao/Library/CloudStorage/Dropbox/Etrade/trading_diary/SESSION_CONTEXT.md` for full trading state: positions, stops, active theses, key calendar events, trading rules.

Daily journal files live in that same folder, named `trading_journal_<month><day>_<year>.md` (e.g. `trading_journal_july13_2026.md`, no leading zeros, month spelled out lowercase). `morning_brief/journal_sync.py` globs `trading_journal_*.md` there to extract positions/watch levels/alerts — keep new journal files matching this pattern or the sync won't pick them up.
