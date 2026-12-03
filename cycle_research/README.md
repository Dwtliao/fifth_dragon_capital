# Market cycle forecast research

Can cycle forecasts identify meaningful market turning-point windows more accurately than simple benchmarks? The registry preserves what was known at forecast time so that future evaluations can answer that question. It is a research tool for monitoring SPX and other instruments.

The [project handoff](PROJECT_HANDOFF.md) tracks the next coding tasks, their verification criteria and open research evidence.

| File | Contents |
|---|---|
| [Forecast register](data/cycle_forecasts.csv) | Original targets, timing, direction, source and revision history |
| [Forecast evidence](data/cycle_forecast_evidence.csv) | Dated evidence tied to a specific forecast version and archived source |
| [Prospective provenance](data/cycle_forecast_provenance.csv) | Evidence levels, acquisition references and verified publication dates tied to frozen forecasts |
| [Outcome register](data/cycle_forecast_outcomes.csv) | Status and evaluation results by forecast and methodology version |
| [Historical observations](data/cycle_observations.csv) | Transcribed model fit inputs and reported intervals |
| [Model parameters](data/cycle_model_parameters.csv) | Analyst-reported theory and regression parameters, identified by parameter set |
| [Regression inputs](data/cycle_regression_inputs.csv) | Rows printed in the three fit spreadsheets: source row, date, increment class, printed X and Y, printed fitted value, residual and cumulative index |
| [Printed regression statistics](data/cycle_regression_reported.csv) | Constant, standard errors, R², counts and coefficient as printed on each sheet, kept at their printed precision |
| [Regression reproduction](reports/regression_reproduction.md) | Generated comparison of the reproduced fits with the printed values, projected dates and open conventions |
| [Walk-forward replay](reports/walk_forward_walk_v1.md) | Per-forecast replay of the analyst-turn cohort under protocol `walk-v1`, with frozen forecasts and scored results in [`simulations/`](simulations/) |
| [Walk-forward turn audit](reports/walk_forward_turn_audit.md) | Dates and dispositions of the analyst turns checked against the pinned Yahoo snapshot, with observed confirmation dates and what they would change in the replay, without prices |
| [Independent cohort](reports/independent_cohort_indep_v1.md) | Per-forecast replay of market-detected daily anchors under protocol `indep-v1`, with frozen forecasts, scored results, skipped issuances and anchors in [`simulations/`](simulations/) |
| [Benchmark comparison](reports/benchmark_comparison_bench_v1.md) | Paired comparison of the independent daily cohort with fixed, nominal-alternate and seeded-draw projections under identical scoring, plus separate full-cycle references |
| [SPX history verification](reports/spx_history_verification.md) | Aggregate cross-check of the privately archived SPX extracts: sidecar hashes, session calendar and source disagreements, without prices |
| [Source manifest](sources/source_manifest.csv) | Presentation details and verification gaps |

The [Stan Harley profile](analysts/stan_harley.md) links the three model descriptions. The [methodology](methodology.md) defines prospective eligibility and the initial evaluation rules. The [April](../market_events/market_events_2027-04.md), [October](../market_events/market_events_2027-10.md) and [November 2027](../market_events/market_events_2027-11.md) calendar entries record the monitoring windows.

## Validate or import forecasts

Run from the repository root with Python 3.12 or later. This workflow uses the standard library.

```bash
python scripts/update_cycle_forecasts.py
python scripts/update_cycle_forecasts.py --forecasts /path/to/batch.csv --dry-run
python scripts/update_cycle_forecasts.py --forecasts /path/to/batch.csv
python scripts/update_cycle_forecasts.py --outcomes /path/to/outcome-batch.csv
python scripts/update_cycle_forecasts.py --evidence-digest SH-001
python scripts/update_cycle_forecasts.py --evidence /path/to/evidence-batch.csv
python -m unittest discover -s tests -p 'test_cycle_forecasts.py' -v
```

Add the source to the manifest first. Copy the forecast CSV header into a batch file, fill in the new rows, and leave `forecast_recorded_at` blank. The importer sets it to the current UTC timestamp. Retries of identical rows are no-ops. Changed content under an existing ID fails validation. List a revision after its predecessor and assign it a new ID with `supersedes_forecast_id` populated. Each version can have one direct successor. The last version in the chain is current. Earlier versions and outcome snapshots remain available. The importer rejects a new recording if the system clock is behind the latest recording. Review the CSV diff and commit the source and forecast together.

`forecast_as_of_date` is the source's stated date. `forecast_published_at` holds an evidenced release date or an ISO timestamp with an offset. The latter remains blank when only a chart date is known. The US market calendar date uses New York time for chronology checks. The forecast's explicit window, when provided, uses inclusive boundaries. `projected_date` supports `YYYY-MM-DD`, `YYYY-MM` and `YYYY-Qn`. An explicit window can narrow a month or quarter label within that period. For a range-only source use `date_precision=window` and fill both explicit window bounds.

Record new evidence without editing the original forecast. Use `--provenance-digest SH-001` to bind the entry to the forecast and manifest reference. A provenance entry includes an evidence level and type, its recording timestamp, a durable reference and the verified publication value when available. For E3, link the archive and relevant page or timecode showing the same forecast terms. Use `--provenance /path/to/batch.csv --dry-run` to validate a batch and omit `--dry-run` to append it. The separate `--evidence` command remains available for the original source-verification register.

`private-archive:/` paths resolve relative to the owner's private cycle-research archive outside Git. Verify the referenced file against `artifact_sha256` in the manifest. The E1 reference includes the same SHA-256. Public Git history contains only the artifact identifiers and source metadata while redistribution permission is unconfirmed.

Use `--outcomes` for administrative snapshots. The market-data evaluator appends dated evaluation results directly after checking the required sessions. Running the same evaluation twice preserves the first retrieval timestamp and appends zero duplicate snapshots.

SH-001 is an E1 candidate. SH-002 is a retrospective claim in the registry. SH-003 and SH-004 qualify for E2 through the December 2 merge record. SH-005 through SH-007 are mutually exclusive scenarios for the same monthly cycle anchor. The [performance report](reports/forecast_performance.md) shows the publication and market-data statuses independently.

## Evaluate and report

```bash
python scripts/evaluate_cycle_forecasts.py --instrument SPX --as-of 2026-12-02
python scripts/generate_cycle_report.py --as-of 2026-12-02 --horizon-days 365
python -m unittest discover -s tests -p 'test_cycle*.py' -v
```

The evaluator defaults to Yahoo Finance `^GSPC` through yfinance. For a reproducible local run, pass `--ohlc-csv /path/to/spx.csv --market-data-source 'Provider, https://example.com/spx'`. The header is `instrument,date,open,high,low,close`. Use SPX cash index prices and New York session dates. Add `--retrieved-at` with the original timezone-qualified retrieval timestamp if available. `--dry-run` prints outcomes without appending. The report accepts `--output-dir` or `--dry-run` to print Markdown. Keep raw market extracts outside Git unless licensed for that use.

The first evaluation used completed December 1 and earlier SPX bars from ChartExchange, with the November 20 figure cross-checked at Odin. The quote provider was accessed from its history page because the shell could not reach Yahoo Finance. The ledger preserves the inputs' source and digest and the session cutoff. [ChartExchange SPX history](https://chartexchange.com/symbol/index-spx/historical/) · [Odin SPX history](https://www.odin500.com/historical-data/spx)

## Reproduce the regression fits

```bash
python scripts/reproduce_cycle_regressions.py          # rewrite the report
python scripts/reproduce_cycle_regressions.py --check  # fail if the report is stale or a printed statistic does not reproduce
python -m unittest discover -s tests -p 'test_cycle_regression.py' -v
```

`SH-FIT-001` is the November 18 five-observation daily fit, `SH-FIT-002` the December 2 ten-observation fractional daily fit and `SH-FIT-003` the weekly primary fit. Each input row records its printed values as displayed. `increment_class` (`start`, `unit`, `short`, `long`) defines the cumulative X used in the reconstruction. The five-observation fit uses unit increments. Both fractional fits reproduce with unrounded 1/φ and 1 − 1/φ increments. Displayed X also reproduces every checked printed value for the fractional daily fit, but misses eight row comparisons for the weekly fit. Printed statistics are compared at their printed precision, with residuals as predicted minus actual. Projection rows leave `y_printed` blank, and the fit uses fitted rows only. The reproduction does not change the forecast, outcome or provenance registers.

## Walk-forward replay

```bash
python scripts/run_walk_forward.py          # replay and rewrite the simulation CSVs and report
python scripts/run_walk_forward.py --check  # fail if any committed output is stale
python -m unittest discover -s tests -p 'test_cycle_walk_forward.py' -v

python scripts/audit_walk_forward_turns.py          # audit the analyst turns against the pinned Yahoo snapshot
python scripts/audit_walk_forward_turns.py --check  # fail if the committed audit is stale
python -m unittest discover -s tests -p 'test_cycle_turn_audit.py' -v
```

The [protocol](methodology.md#walk-forward-protocol-for-analyst-turns-walk-v1) and [configuration](simulations/walk_v1_config.json) were frozen before any result was computed. Each forecast is fitted only on turns confirmed on or before its issuance date. Simulated forecasts and results stay under `simulations/` and never enter the production registers or the E2 and E3 aggregates. The cohort uses the analyst's hindsight-selected turns with rule-assumed confirmation dates, so aggregate rates are withheld until the benchmarks in Task 4 exist. The [turn audit](reports/walk_forward_turn_audit.md) checks every transcribed date and the assumed confirmation against the pinned December 2, 2026 Yahoo snapshot and the `turn-v1` rule. It needs the private archive, uses a versioned research session schedule instead of the production evaluator calendar, and leaves the committed replay as the original baseline.

## Independent market-turn cohort

```bash
python scripts/run_independent_cohort.py          # replay and rewrite the simulation CSVs and report
python scripts/run_independent_cohort.py --check  # fail if any committed output is stale
python -m unittest discover -s tests -p 'test_cycle_independent.py' -v
```

The [protocol](methodology.md#independent-market-turn-protocol-for-the-daily-cycle-indep-v1) and [configuration](simulations/indep_v1_config.json) were frozen on December 3, 2026 before any implementation or scoring. Anchors are unique five-session lows detected from the pinned Yahoo snapshot with a past-only 25-session spacing rule. Each forecast is frozen from the bars through its issuance session and scored against market turns under `turn-v1`. The replay needs the private archive. It is a retrospective holdout, never pooled with the analyst-turn replay, and aggregate rates are withheld until the Task 4 benchmarks exist.

## Benchmark comparison

```bash
python scripts/run_benchmarks.py          # score the benchmarks and rewrite the CSVs and report
python scripts/run_benchmarks.py --check  # fail if any committed output is stale
python -m unittest discover -s tests -p 'test_cycle_benchmarks.py' -v
```

The [protocol](methodology.md#benchmark-protocol-for-the-independent-daily-cohort-bench-v1) and [configuration](simulations/bench_v1_config.json) were frozen on December 3, 2026 before any benchmark was implemented. Each benchmark projects from the same last accepted anchor and issuance as the `indep-v1` forecast and is scored by the same function. The primary comparison is the paired hit-rate difference against 1,000 seeded draws, on exactly the issuances finalized for both. The 80- and 82-session references are reported separately and never paired. The run needs the private archive.

## Archive and verify SPX history

Reuse archived Yahoo Finance (`^GSPC`) OHLC for cycle research. Refresh on demand after a forecast’s confirmation window closes or when a study needs later coverage. One complete SPX snapshot is enough for an evaluation. The commands below are available for archiving and optional provider comparisons.

```bash
python scripts/archive_spx_history.py   # fetch Yahoo OHLC and FRED closes into the private archive, with hash sidecars
python scripts/check_spx_history.py     # verify the archive and rewrite the aggregate-only report (--check compares)
```

The archive lives outside the repository (`.private/fifth_dragon_capital/cycle_research/market_data/` beside it), and the script rejects any destination inside the checkout. Files are created owner-only and published atomically. If a write is interrupted, the next run moves the half-published file aside as `*.incomplete` and proceeds. The command is safe to re-run after a partial failure: a provider whose archive is complete, hash-verified and was made for the same requested window is reused as is, and only the missing providers are fetched. An archive for a different window, or one that fails its hash, stops the run and is never modified.

If a provider returns an incomplete snapshot and later backfills it, a plain re-run reuses the old extract. Run `python scripts/archive_spx_history.py --new-retrieval` to fetch again into new extracts, or `--new-retrieval TAG` to name the retrieval (1 to 32 letters or digits). A bare flag generates a tag from the retrieval time plus a random suffix, so two bare runs never share one. An explicit tag is a retry: re-running with the same tag continues that retrieval after a partial failure. Earlier extracts are never modified, and `scripts/check_spx_history.py` uses the newest extract by the last session actually present, then retrieval time (the requested window is for validation only, so an extract that asked for more than the provider returned cannot displace a complete one). Sidecars must carry a timezone offset on `retrieved_at`., listing the older ones as superseded in the report. The scripts need no provider credentials. FRED is fetched through `curl` because the bundled Python lacks CA roots here. The verification report can only be regenerated where the archive exists, so tests use synthetic extracts.

## Normalize a TradingView export

```bash
python scripts/normalize_tradingview_export.py --input ~/Downloads/SP_DLY_SPX_1D_tradingview.csv
```

Archives the manual TradingView chart download byte-for-byte and writes a normalized `instrument,date,open,high,low,close` extract, both owner-only in the private archive with provenance sidecars. Only the `time`, `open`, `high`, `low` and `close` columns are read, so repeated indicator headers such as `EMA` are ignored. Dates are the ISO day labels used directly as session dates, prices keep their printed precision, and sessions must match the holiday rules (known closures excepted) with the last bar reaching the last session completed at retrieval. That session is always derived from the retrieval time, and `--through` may name an earlier expected last session but is rejected if it is later, so an unfinished bar cannot be admitted. Pass `--retrieved-at` with `--retrieved-evidence` when the real download time is known. Otherwise the file modification time is used and labeled as an estimate. The export is kept for reconciliation only. It must not feed scripted research outcomes unless TradingView's terms are confirmed to allow it. `scripts/check_spx_history.py` adds a second-source section to the verification report when a normalized extract is present.
