# Market cycle forecast research

Can cycle forecasts identify meaningful market turning-point windows more accurately than simple benchmarks? The registry preserves what was known at forecast time so that future evaluations can answer that question. It is a research tool for monitoring SPX and other instruments.

| File | Contents |
|---|---|
| [Forecast register](data/cycle_forecasts.csv) | Original targets, timing, direction, source and revision history |
| [Outcome register](data/cycle_forecast_outcomes.csv) | Status and evaluation results by forecast and methodology version |
| [Historical observations](data/cycle_observations.csv) | Transcribed model fit inputs and reported intervals |
| [Model parameters](data/cycle_model_parameters.csv) | Analyst-reported theory and regression parameters, identified by parameter set |
| [Source manifest](sources/source_manifest.csv) | Presentation details and verification gaps |

The [Stan Harley profile](analysts/stan_harley.md) links the three model descriptions. The [methodology](methodology.md) defines prospective eligibility and the initial evaluation rules. The [April](../market_events/market_events_2027-04.md), [October](../market_events/market_events_2027-10.md) and [November 2027](../market_events/market_events_2027-11.md) calendar entries record the monitoring windows.

## Validate or import forecasts

Run from the repository root with Python 3.12 or later. This workflow uses the standard library.

```bash
python scripts/update_cycle_forecasts.py
python scripts/update_cycle_forecasts.py --forecasts /path/to/batch.csv --dry-run
python scripts/update_cycle_forecasts.py --forecasts /path/to/batch.csv
python -m unittest discover -s tests -p 'test_cycle_forecasts.py' -v
```

Add the source to the manifest first. Copy the forecast CSV header into a batch file, fill in the new rows, and leave `forecast_recorded_at` blank. The importer sets it to the current UTC timestamp. Retries of identical rows are no-ops. Changed content under an existing ID fails validation. List a revision after its predecessor and assign it a new ID with `supersedes_forecast_id` populated. Review the CSV diff and commit the source and forecast together.

`forecast_as_of_date` is the source's stated date. `forecast_published_at` holds an evidenced release date or an ISO timestamp with an offset. The latter remains blank when only a chart date is known. The US market calendar date uses New York time for chronology checks. The forecast's explicit window, when provided, uses inclusive boundaries. `projected_date` supports `YYYY-MM-DD`, `YYYY-MM` and `YYYY-Qn`. For a range-only source use `date_precision=window` and fill both explicit window bounds. Scores and observed prices belong in the outcome register.

The initial outcome rows are administrative status snapshots under `register-v1`. SH-001 awaits publication and SPX outcome verification. SH-002 is excluded from prospective scoring because the cited source postdates the target. SH-003 and SH-004 were registered ahead of their targets and await primary-source attachment. SH-005 through SH-007 are mutually exclusive scenarios for the same monthly cycle anchor.
