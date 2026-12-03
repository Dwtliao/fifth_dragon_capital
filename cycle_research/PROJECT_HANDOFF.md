# Market cycle research project handoff

Last updated December 3, 2026. Keep this file current as work is reviewed and merged. Record the relevant commit or PR and the verification result when closing an item. Use the [methodology](methodology.md) for scoring rules and the [forecast register](data/cycle_forecasts.csv) for original forecast terms.

## Current state

| Work | Status | Reference |
|---|---|---|
| Phase 1 forecast registry and source manifest | Merged | PR #99 |
| Phase 2 SPX evaluator, evidence levels and reporting | Merged | PR #100, `dcec88d` |
| E2 provenance for SH-008 and SH-009 | Merged | PR #101, `315854a` |
| SH-001 two-source market verification | Wait for the completed December 7, 2026 session | [Task 1](#task-1--complete-the-sh-001-market-check-after-december-7) |
| Phase 3 regression reproduction | Merged: PR #102, `61ab2ed` | [Task 2](#task-2--reproduce-the-three-harley-regressions) |
| Phase 3 walk-forward validation | `walk-v1` analyst-turn replay merged in PR #103, `6b04a29`. OHLC-verified confirmation dates and the independent cohort remain open | [Task 3](#task-3--build-expanding-window-validation) |
| Historical SPX data sourcing | Started December 2, 2026: Yahoo OHLC and FRED closes archived privately for 2019 onward and cross-checked. A second full OHLC source and the calendar decision remain open | [Historical data sourcing](#historical-data-sourcing) |
| Phase 3 benchmarks | Not started | [Task 4](#task-4--compare-against-benchmarks) |

**Next.** Task 2 is merged. The analyst-turn replay for Task 3 is merged (PR #103, full suite 262 passed, 78 skipped). Run Task 1 as a separate data update when the completed December 7 bars become available. It validates the two-source workflow for SH-001 only. Verifying Task 3's training turns separately needs historical SPX bars and session calendars from 2019 onward. Start new work from updated `main` on a feature branch, following the repository's [development conventions](../CLAUDE.md).

Keep forecasts, outcomes, provenance and research outputs distinct. Use the importer for forecast and provenance additions. Leave frozen terms intact and append a revision when a forecast changes. Keep the five source screenshots and raw provider extracts in the private archive. The public repository carries the filenames, hashes, acquisition dates and source notes. [Source manifest](sources/source_manifest.csv)

## Task 1 — Complete the SH-001 market check after December 7

- [ ] Retrieve completed, unadjusted SPX index OHLC for every required exchange session from **November 12 through December 7, 2026**. Use ChartExchange and YCharts as specified in the [methodology](methodology.md). Extend the original ChartExchange extract with completed bars and compare its overlapping rows with the archived snapshot. Investigate any historical provider revisions before finalizing.
- [ ] Save both exact input CSVs privately with provider, source URL, retrieval timestamp with offset, covered session dates, and file SHA-256. Record the archive references and the comparison result in the research record.
- [ ] Compare all four OHLC fields session by session at `0.01` SPX index-point precision. Verify exchange holiday handling and coverage before comparing prices. Record missing sessions or price discrepancies with the affected dates and fields. Leave the two-source check pending if the disagreement affects the result or the required coverage is incomplete.
- [ ] Dry-run `scripts/evaluate_cycle_forecasts.py` for `SH-001` using each verified CSV. Compare the `turn-v1` outcome, turning-point date and price, confirmation date, timing errors and available forward returns. The November 20 local low of `6882.66` and its five-session return of `6.29%` are reconciliation points from the provisional run. The broader sensitivity methods keep their own completion dates.
- [ ] Append the verified primary outcome through the evaluator and regenerate the [performance report](reports/forecast_performance.md) with the documented as-of date. Confirm a repeat evaluation appends zero duplicate rows. Record the two-source check separately from publication verification. SH-001 remains E1 and stays outside prospective aggregates until independent E3 evidence establishes prior publication.

**Done when** the primary window has complete coverage from both providers, discrepancies are resolved or clearly documented, the verified output is reproducible from the archived files, and the report preserves SH-001's E1 eligibility.

## Historical data sourcing

Needed to verify the walk-forward confirmation dates and to build the independent turn cohort. Tooling: `scripts/archive_spx_history.py` and `scripts/check_spx_history.py`. Results: [verification report](reports/spx_history_verification.md). The extracts stay in the private archive.

- [x] Archive daily SPX OHLC (Yahoo, 1,991 sessions, 2019-01-02 to 2026-12-02) and an independent close series (FRED, 1,990 sessions) with hash sidecars. Bars pass OHLC bounds checks.
- [x] Compare the observed session set with the repository holiday rules over 2019 to 2026. Zero unexplained differences, and the 2025-01-09 closure is confirmed by the data.
- [x] Cross-check closes. Yahoo and FRED disagree by at least 0.01 on 8 sessions (2019 to 2021, largest 5.29). The ChartExchange sample disagrees with Yahoo on 2 fields, including one 22-point close on 2026-10-27. Neither falls in the SH-001 window, where Yahoo and ChartExchange match to the cent on all 13 shared sessions.
- [x] Validate each extract against the window its sidecar recorded as requested. This caught FRED omitting the latest requested session (2026-12-02), which a first-to-last-bar check missed. The check script now refuses a primary extract that is short or has a bar on a closure.
- [ ] Source a second full OHLC series for 2019 onward. FRED is close-only, so highs and lows are single-sourced. This is required before any turn is detected from the history.
- [ ] Settle the 8 close disagreements with a third source if closes matter to a result. Turn detection uses highs and lows, so only forward returns are affected.
- [ ] Decide whether to extend the verified schedule backward. The data supports it, but it changes the calendar version that outcome rows record, so it is a deliberate, separate change.
- [ ] Obtain YCharts access for the SH-001 second-source check, or record the replacement source.
- [ ] Re-run the archive after the December 7 close and add the new sessions as a new immutable extract. Re-running the same command after a transient provider failure reuses the verified extracts and fetches only what is missing. If a provider returns an incomplete snapshot and later backfills it, run it with `--new-retrieval` to save the corrected data as a new immutable extract. The older one stays and is listed as superseded.

## Task 2 — Reproduce the three Harley regressions

### 2A. Capture the fitted spreadsheet inputs

Use the privately archived screenshots resolved through the [source manifest](sources/source_manifest.csv). Verify file hashes before transcribing. Preserve the displayed inputs separately from the existing [historical observations](data/cycle_observations.csv) and [reported parameters](data/cycle_model_parameters.csv). Add an inspectable CSV for regression inputs and document its schema. Each fitted row should carry the source ID, model version, source row number, date, turning-point label, increment, cumulative X, original Y, and any reported fitted value or residual that can be read reliably. Preserve displayed precision and mark uncertain cells.

| Source | Fit to reproduce | First comparison targets |
|---|---|---|
| `SH-SRC-001` | November 18 five-observation daily fit | 82.10 sessions, intercept 8333.20, residual standard error 2.3875, R² 0.999746 |
| `SH-SRC-005` | December 2 ten-observation fractional daily fit | 82.19 sessions and the printed residuals and statistics. The February 5 and March 23, 2027 projections are SH-008 and SH-009. |
| `SH-SRC-004` | December 2 thirteen-observation weekly fit | 52.9543 weeks, intercept 3664.68, residual standard error 2.122, R² 0.99961 |

- [x] Transcribe the five-observation sheet first and compare its dates and intervals with SH-H-001 through SH-H-005. Capture source index values and retain the original row order.
- [x] Transcribe the fractional daily fit as a separate version. Preserve its actual increment sequence and historical turning points. Keep future projection rows separate from fitted rows.
- [x] Transcribe the weekly worksheet's actual increment sequence, including repeated short or long increments. Keep `2024-04-14` as printed and flagged. Record any uncertainty about whether its index refers to the date, a labeled week, or another convention.
- [x] Compare the screenshots with the Phase 1 parameter transcription. Record disagreements with source references. Keep theoretical cycle lengths, empirical averages and fitted coefficients identifiable in every output.

### 2B. Fit and compare

- [x] Implement deterministic ordinary least squares with an intercept for `Y = intercept + coefficient × cumulative X`. Fit the exact source X/Y series first. If a centered index is also used, report the origin and the offset required to compare intercepts.
- [x] Return observation count, residual degrees of freedom, coefficient, intercept, coefficient standard error, residual standard error, R², adjusted R², fitted values and per-row residuals. Label the residual sign convention. Where the sheet uses fitted minus actual, compare in that convention.
- [x] Compute prediction intervals for an individual new observation at declared projection X values. Record the confidence level, residual degrees of freedom and model assumptions. Keep those intervals distinct from confidence intervals for the fitted mean and from the analyst's reported residual standard error.
- [x] Compare each reproduced quantity at the precision printed in the source. Report input rounding, uncertainty and material discrepancies explicitly. Use a tolerance based on source precision and explain cases where rounded X inputs constrain reproduction.
- [x] Add a repeatable local entry point, following the existing `scripts/` convention, and a Markdown comparison under `cycle_research/reports/`. The report should show source and reproduced values, residual comparisons and unresolved differences. Retain generated results separately from analyst-reported values.

### 2C. Validate projection dates and session coverage

- [x] Compare Excel-style or absolute source index candidates against the independently observed differences between turning dates. Show which conventions reproduce differences and which origin or rounding choices remain unresolved. Result: gaps reproduce under exchange-session counts (daily) and a Sunday-start week index (weekly). Absolute origins are unresolved.
- [x] For daily projections, document the starting session, session counting convention and conversion of fractional projected indexes to dates. For weekly projections, document the week anchor and how a projected week maps to the sheet's dated target.
- [x] Compare computed dates with those printed in each sheet. Label unmatched dates as discrepancies and preserve the published register. Any alternate convention belongs in the reproduction report.
- [x] Inspect the current calendar's coverage before mapping dates. The Phase 2 evaluation schedule covers 2025–2028, while weekly source observations begin in 2020. Reproduce source X/Y values without expanding calendar scope first. Add a separately sourced historical schedule and tests if date validation or walk-forward requires earlier coverage.
- [x] Test known-coefficient fixtures, insufficient sample and constant-X cases, expected residuals, prediction intervals, all three transcribed fits, holiday-aware projections and the unresolved Sunday. Run the cycle suite and regenerate the comparison twice to verify deterministic output.

**Result (December 3, 2026).** All three fits reproduce every printed statistic, fitted value, residual, cumulative index and projected date at printed precision. See the [reproduction report](reports/regression_reproduction.md). The reconstruction uses unit increments for the five-observation fit and unrounded fractional increments for the other two. Displayed X also reproduces every checked printed value for the fractional daily fit. It misses eight row comparisons for the weekly fit. Prediction intervals are conditional on the fitted model and omit model-selection uncertainty. Projected dates reproduce with nearest-offset rounding from the first turning point (exchange sessions for the daily fits, the Friday of a Sunday-start week for the weekly fit). The Sunday-start week index reproduces every printed weekly gap including 14-Apr-24, while a Monday-start index misses the two gaps around it. That is consistent with a week label but does not establish the analyst's meaning, so the date is kept as printed. The Phase 1 parameter register agrees with the reproduction. The five-observation sheet prints no coefficient standard error, so SH-P-005 (0.75) has no printed source and matches the reproduced 0.7550. Still open: the absolute daily and weekly index origins, which need a separately sourced historical calendar.

**Done when** a reviewer can rerun all three fits from versioned input rows, compare all reported statistics, trace or flag the projected dates, and verify that reproduction leaves the frozen forecast and outcome ledgers intact. The report should state that the fits use selected historical turning points and cumulative time, so in-sample R² alone supplies no evidence of predictive skill.

## Task 3 — Build expanding-window validation

- [x] Define the historical cohort, minimum training count, initial forecast date, timing tolerances, and versioned evaluation protocol before examining scores. Preserve the source-series and independently detected turning-point experiments as distinct cohorts if both are tested. Done as `walk-v1`: analyst-turn cohort first (`SH-FIT-002`, `SH-FIT-003`), minimum five turns. The independently detected cohort is not built and stays separate.
- [x] Attach a confirmation date to each historical training input using the documented market-data rule or contemporaneous evidence. For hindsight-selected or unresolved observations, record the limitation and keep them outside any cohort that claims prospective availability. Done with rule-assumed dates (fifth session after the turn). **Open:** verify against archived SPX OHLC and a historical calendar before reporting any aggregate.
- [x] At each simulated issuance date, fit only inputs already confirmed. Store the training cutoff, eligible observation IDs, model parameters, source or methodology version, next cycle rule and frozen target. Score the frozen target using only market information available as of each evaluation date. Done for the analyst-turn cohort. Scoring uses the analyst's next listed turn, so no market data is involved yet.
- [x] Declare how to choose the upcoming short or long weekly increment before looking at the next turn. If the analyst's choice is unknown, use a fixed declared rule or score the unconditional choice as a separate benchmark. Done: `alternate`. The unconditional short or long choice remains a Task 4 benchmark.
- [x] Reuse the Phase 2 turning-point, window, return and confirmation calculations where they implement the same methodology. Keep simulated forecasts and outcomes outside production registers and E2/E3 aggregates. Done for windows, tolerances and the date mapping. Returns and confirmation from OHLC apply to the later independent cohort.
- [x] Test leakage explicitly. Alter or remove bars after a simulated issuance date and verify the training set and frozen target remain identical. Verify that a turning point enters training only after its confirmation date, and that insufficient coverage stays visible. Done for turn alteration, removal, confirmation timing and insufficient training. **Open:** altering or removing OHLC bars applies to the independent cohort.

**Status (December 3, 2026).** `walk-v1` replays 5 daily and 8 weekly forecasts. See the [replay report](reports/walk_forward_walk_v1.md). Aggregate rates are withheld. Items marked open above remain, and Task 3 is complete only when they close.

**Done when** the simulation can be replayed from a fixed configuration and archived inputs, every target can be traced to information available at issuance, and prospective forecasts and simulated results are clearly distinguished.

## Task 4 — Compare against benchmarks

- [ ] Implement fixed 80- and 82-session schedules, fixed 20- and 32-week schedules, unconditional short/long selection, a predeclared price-pullback rule, and seeded eligible-date draws. Match forecast counts and evaluation periods where the design allows. Explain any unavoidable difference in coverage or cadence.
- [ ] Apply the same scoring rules, data coverage requirements, tolerances and direction assumptions to every comparable candidate. Run randomized comparisons with recorded seeds and report the distribution, including its median and quantiles.
- [ ] Report sample counts, calendar and session timing errors where appropriate, hit and near-miss rates, directional results and forward returns. Keep projected-date returns and returns from confirmed turns separately identifiable. Keep direction-unspecified forecasts, different model versions, and evidence tiers in their established groups.
- [ ] Document the effects of overlapping windows, shared anchors, hindsight selection, small samples, regime changes and multiple comparisons. Use dependence-aware uncertainty estimates only where sample size and design support them.
- [ ] Add determinism and matching tests. Verify the same seed reproduces the same result, a different seed can change the sample, and benchmarks receive the same coverage and timing treatment as the model.

**Done when** the comparison report shows whether any observed improvement holds against simple baselines under equivalent conditions, with denominators and unresolved limitations visible.

## Open evidence and later monitoring

- [ ] Append E3 evidence for SH-001, SH-003 or SH-004 if a reliable archived broadcast, newsletter, recording or presentation shows the exact forecast and a release date before its target. Record the reference and digest in the provenance register. Rerun affected evaluations if the verified release changes the lead date.
- [ ] Check the original weekly workbook or seek clarification about the `2024-04-14` observation. Preserve the printed date and current flag until evidence supports an interpretation.
- [ ] Record the exact monthly anchor and fractional-month conversion if the source establishes them. The monthly alternatives remain a single scenario group and retain their original precision.
- [ ] Keep screenshot redistribution permission open while using the private archive. Record the permission scope and source if it is obtained before any decision to publish images.
- [ ] After Phase 3, prioritize descriptive cycle confluence, forward monitoring, independent market confirmation indicators and instrument expansion. Validate indicator definitions and overlapping-window rules before using them in performance claims.

## Verification and handoff updates

Run from the repository root with the project Python environment active.

```bash
python scripts/update_cycle_forecasts.py --dry-run
python -m pytest tests/test_cycle_forecasts.py tests/test_cycle_evaluation.py -q
python -m pytest -q
git diff --check
```

Before opening each PR, update the relevant checklist item, add links to the actual output or verification, and record the remaining evidence gaps. Include the branch, commit, test pass and skip counts, and any methodology or schema version change in the handoff. Record new dated observations and scores in their respective registers.
