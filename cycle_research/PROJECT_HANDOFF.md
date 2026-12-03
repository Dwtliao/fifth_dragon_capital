# Market cycle research project handoff

Last updated December 3, 2026. Keep this file current as work is reviewed and merged. Record the relevant commit or PR and the verification result when closing an item. Use the [methodology](methodology.md) for scoring rules and the [forecast register](data/cycle_forecasts.csv) for original forecast terms.

## Current state

| Work | Status | Reference |
|---|---|---|
| Phase 1 forecast registry and source manifest | Merged | PR #99 |
| Phase 2 SPX evaluator, evidence levels and reporting | Merged | PR #100, `dcec88d` |
| E2 provenance for SH-008 and SH-009 | Merged | PR #101, `315854a` |
| SH-001 market verification | Wait for the completed December 7, 2026 session | [Task 1](#task-1--complete-the-sh-001-market-check-after-december-7) |
| Phase 3 regression reproduction | Merged: PR #102, `61ab2ed` | [Task 2](#task-2--reproduce-the-three-harley-regressions) |
| Phase 3 walk-forward validation | `walk-v1` analyst-turn replay merged in PR #103, `6b04a29`. The analyst-turn audit (Task 3A) merged in PR #108, `bc1b01e`. The `indep-v1` protocol for the independent cohort is frozen in draft PR #109 and its implementation remains open | [Task 3](#task-3--build-expanding-window-validation) |
| Historical SPX data sourcing | Yahoo OHLC archived for 2019 onward. Reuse it for research and refresh on demand. Archive and verification tooling merged in PRs #105 and #106, and the TradingView normalizer in PR #107 | [Historical data sourcing](#historical-data-sourcing) |
| Phase 3 benchmarks | `bench-v1` protocol frozen in PR #111. The daily single-interval benchmarks are implemented on a feature branch and await review. Weekly, price-pullback and forward-return comparisons remain open | [Task 4](#task-4--compare-against-benchmarks) |

**Resume order.** Task 3A is merged in PR #108. Complete Task 1 once Yahoo supplies the completed December 7 session. Task 3B is merged in PR #110 and the `bench-v1` implementation awaits review. Next are the open Task 4 items below. Start new code work from updated `main` on a feature branch, following the [development conventions](../CLAUDE.md).

Keep forecasts, outcomes, provenance and research outputs distinct. Use the importer for forecast and provenance additions. Leave frozen terms intact and append a revision when a forecast changes. Keep the five source screenshots and raw provider extracts in the private archive. The public repository carries the filenames, hashes, acquisition dates and source notes. [Source manifest](sources/source_manifest.csv)

## Task 1 — Complete the SH-001 market check after December 7

- [ ] Retrieve completed, unadjusted Yahoo SPX (`^GSPC`) daily OHLC for every required session from **November 12 through December 7, 2026**. Check coverage and price bounds, then archive the exact input privately with the provider, retrieval time, covered dates and SHA-256.
- [ ] Dry-run `scripts/evaluate_cycle_forecasts.py` for `SH-001` with that snapshot. Check the turning point, confirmation date, timing errors and available returns against the provisional result. Investigate any difference that changes the turning point, score or interpretation. The sensitivity methods have their own confirmation dates.
- [ ] Append the evaluator's results for SH-001 and regenerate the [performance report](reports/forecast_performance.md). Check that rerunning adds no duplicate rows. SH-001 remains E1 and stays outside prospective aggregates until independent E3 evidence establishes prior publication.

**Execution notes.** The earliest same-day cutoff is December 7 at 4:15 p.m. New York time (3:15 p.m. Chicago time). Wait for Yahoo to supply the completed bar. Pin the evaluation and report to `--as-of 2026-12-07` for this milestone, even if the archive is fetched later. Pass the archived CSV, provider reference and actual retrieval timestamp to the evaluator. The November 20 low, zero timing error and five-session return are provisional comparison points in the outcome ledger. Later return horizons stay blank until their sessions exist.

Use the existing archive and evaluator commands as written. The archiver also fetches FRED. If that fetch fails after Yahoo has been archived, proceed once the Yahoo snapshot passes validation. Run the evaluator for `--forecast-id SH-001` and use the `turn-v1` result from the dry run to check whether the primary method is finalized. After that check passes, rerun the same command without `--dry-run` and let the evaluator append all applicable method rows with their own statuses. If the December 7 Yahoo bar is missing or `turn-v1` is still pending, leave the ledger untouched and retry on demand.

## Historical data sourcing

Reuse the private Yahoo SPX snapshot covering 1,991 sessions from 2019-01-02 through 2026-12-02. Fetch a new snapshot only when a forecast becomes eligible for confirmation or a research run needs a later cutoff. Use a completed, gap-free window and record the exact snapshot so the run can be reproduced. A second provider is optional when a material data issue needs investigation. See the [verification report](reports/spx_history_verification.md) for previous provider comparisons.

A manually downloaded TradingView `SP:SPX` daily CSV with ISO dates is an alternate for manual review and can be used in scripts if permitted. The December 2 export is already archived privately and covers 2,495 sessions from 2016-12-29 through 2026-12-02. The existing Yahoo and TradingView comparison found identical turning-point candidates at all four tested neighborhoods. Further provider qualification is optional.

For the historical cohort, document the session calendar used and label any rule-assumed dates. Keep that research calendar separate from the production evaluation calendar if earlier dates require different coverage.

Tooling: `scripts/archive_spx_history.py` archives Yahoo OHLC and FRED closes, `scripts/normalize_tradingview_export.py` archives and normalizes a manual TradingView download, and `scripts/check_spx_history.py` writes the aggregate-only [verification report](reports/spx_history_verification.md). The [README](README.md) shows the commands and the [methodology](methodology.md) states the comparison rules. All files stay in the private archive, and the report lists dates and difference sizes, never prices.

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

### 3A. Audit the analyst turns

- [x] Pin the existing Yahoo snapshot by filename, SHA-256 and cutoff (December 2, 2026). Verify the hash, OHLC and requested session coverage with the existing archive utilities. Use a versioned research session schedule over 2019–2026, following the archived coverage check and its known closures. Keep the production evaluator calendar intact.
- [x] Check each transcribed date against the five sessions on each side. Record the originally assumed confirmation date, the observed confirmation date where supported and a disposition for each row: verified unique low, tied or not a low, non-session, or incomplete coverage. The verified date is the fifth following session. Preserve April 14, 2024 as printed and unresolved. Record any differences and what they would change in the replay. Keep the committed `walk-v1` inputs, outputs and limitations as the original baseline. Done by `scripts/audit_walk_forward_turns.py` (see the [audit report](reports/walk_forward_turn_audit.md)). 22 of 23 turns are verified unique lows with observed confirmations equal to the assumed ones, and no forecast in the replay changes. The one exception is the Sunday 2024-04-14 turn, which is a non-session, stays as printed and keeps its assumed confirmation. The weekly-series dates are checked as daily lows, which is the only test the `turn-v1` rule defines.

### 3B. Build the independent cohort

- [x] **`indep-v1` frozen December 3, 2026** ([protocol](methodology.md#independent-market-turn-protocol-for-the-daily-cycle-indep-v1), [config](simulations/indep_v1_config.json)). Daily cycle only. Merged in PR #109. Original goal: version and freeze the protocol for the holdout period, cycle family, selection and spacing of eligible lows, ties, gaps, issuance and minimum training count. Start with the daily cycle and add weekly only when its rule is specified. Use the five-session extrema as candidates, with a declared past-only spacing rule for cycle anchors. If fitting fractional increments, specify how labels become known at confirmation without using the analyst's labels or the next turn. Reuse existing detection, fit and scoring code where the rules agree.
- [x] At each issuance, train only on confirmed inputs. Freeze the eligible IDs and digest, issue date, target and rule version before observing the test window. Score the frozen target with the same `turn-v1` timing windows, including misses with complete data and unresolved windows with incomplete data. Keep simulation artifacts separate from the live forecast registers. Record the snapshot reference and digest alongside the outputs. Done by `scripts/run_independent_cohort.py` (see the [cohort report](reports/independent_cohort_indep_v1.md)).
- [x] Verify reproducibility and test that altering bars after issuance leaves that issuance’s forecast unchanged. Cover missing sessions, ties and the confirmation boundary. Report the market-detected cohort separately from the hindsight-selected analyst replay. Done: `freeze` drops every bar and session after the issuance session before computing anything, and the tests alter and remove later bars, a tied low, a missing bar and the confirmation boundary.

**Status (December 3, 2026).** `walk-v1` replays 5 daily and 8 weekly forecasts. See the [replay report](reports/walk_forward_walk_v1.md). `indep-v1` replays 30 daily forecasts (28 finalized, 2 open) from 59 market-detected anchors, with 50 short and 8 long intervals after the first anchor. See the [cohort report](reports/independent_cohort_indep_v1.md). Aggregate rates stay withheld for both until the Task 4 benchmarks exist, including one at the same single-interval horizon. The weekly independent cohort has no protocol yet.

**Done when** the simulation can be replayed from a fixed configuration and archived inputs, every target can be traced to information available at issuance, and prospective forecasts and simulated results are clearly distinguished.

## Task 4 — Compare against benchmarks

Use the frozen Task 3 protocol, archived snapshot and cutoff for the comparison. Include a benchmark at the same single-interval horizon as the cycle forecast, since the fixed 80- and 82-session projections are full-cycle references that answer a different timing question. Start with fixed 80- and 82-session projections from the same confirmed anchors and issuance dates, then add the seeded eligible-date baseline. Draw targets that would have been eligible at each issuance using a predeclared horizon. Apply the scoring and coverage rules uniformly afterward. Log which cases are paired and the denominators for every rate. Add the remaining baselines only once their inputs and comparison periods are defined. Keep the weekly baselines open until there is a comparable weekly cohort.

- [ ] **`bench-v1` frozen December 3, 2026** ([protocol](methodology.md#benchmark-protocol-for-the-independent-daily-cohort-bench-v1), [config](simulations/bench_v1_config.json)). Daily single-interval benchmarks and full-cycle references only. No code or scoring exists yet. The checkbox closes when the implementation, tests and first run are merged. Original goal: implement fixed 80- and 82-session schedules, fixed 20- and 32-week schedules, unconditional short/long selection, a predeclared price-pullback rule, and seeded eligible-date draws. Match forecast counts and evaluation periods where the design allows. Explain any unavoidable difference in coverage or cadence.
- [ ] Apply the same scoring rules, data coverage requirements, tolerances and direction assumptions to every comparable candidate. Run randomized comparisons with recorded seeds and report the distribution, including its median and quantiles.
- [ ] Report sample counts, calendar and session timing errors where appropriate, hit and near-miss rates, directional results and forward returns. Keep projected-date returns and returns from confirmed turns separately identifiable. Keep direction-unspecified forecasts, different model versions, and evidence tiers in their established groups.
- [ ] Document the effects of overlapping windows, shared anchors, hindsight selection, small samples, regime changes and multiple comparisons. Use dependence-aware uncertainty estimates only where sample size and design support them.
- [ ] Add determinism and matching tests. Verify the same seed reproduces the same result, a different seed can change the sample, and benchmarks receive the same coverage and timing treatment as the model.

**Status (December 3, 2026).** `bench-v1` is implemented for the daily cohort: `scripts/run_benchmarks.py` and the [comparison report](reports/benchmark_comparison_bench_v1.md). On the 28 finalized windows the model's paired hit-rate difference against the seeded draws has a median of −0.143, and 98.6% of replicates are at or below zero. That is descriptive, not a significance test. The model's horizons from its last anchor run 20 to 48 sessions, so no benchmark matches them exactly. The report records this, and the earlier assumption that they cluster near 31 and 51 was corrected. Still open: the weekly baselines, the price-pullback rule, forward returns, and a benchmark for the `walk-v1` cohort. The checkboxes above stay open until those are decided.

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
python -m pytest tests/test_cycle_forecasts.py tests/test_cycle_evaluation.py tests/test_cycle_regression.py \
  tests/test_cycle_walk_forward.py tests/test_cycle_history.py tests/test_cycle_tradingview.py -q
python -m pytest -q
python scripts/reproduce_cycle_regressions.py --check
python scripts/run_walk_forward.py --check
python scripts/check_spx_history.py --check   # needs the private archive; the tests use synthetic data
git diff --check
```

Before opening each PR, update the relevant checklist item, add links to the actual output or verification, and record the remaining evidence gaps. Include the branch, commit, test pass and skip counts, and any methodology or schema version change in the handoff. Record new dated observations and scores in their respective registers.
