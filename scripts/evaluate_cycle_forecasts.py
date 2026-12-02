"""Evaluate SPX forecast timing against completed daily OHLC."""

import argparse
import csv
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cycle_research import sessions
from cycle_research.evaluation import METHODS, MODEL_TOLERANCES, evaluate, expand, plan_evaluation
from cycle_research.market_data import YAHOO_SOURCE, fetch_spx, read_ohlc
from cycle_research.provenance import PROVENANCE_FIELDS, classify, validate_provenance
from cycle_research.registry import (
    FORECAST_FIELDS, MARKET_TZ, OUTCOME_FIELDS, ROOT, iso_date, load_sources, read_rows, target_bounds, timestamp, validate_registry,
)


def build_plans(forecasts, sources, provenance, as_of, through):
    plans = []
    for forecast in forecasts:
        if forecast["forecast_classification"] == "retrospective":
            continue
        if timestamp(forecast["forecast_recorded_at"]).astimezone(MARKET_TZ).date() > as_of:
            continue
        bounds = target_bounds(forecast)
        unit, _, width = MODEL_TOLERANCES[forecast["model_id"]]
        if unit != "sessions" and expand(bounds, unit, width)[0] > through:
            continue
        if unit == "sessions" and bounds[0] > sessions.END:
            continue
        source = sources[forecast["source_id"]]
        lead = classify(forecast, source, provenance, as_of).lead_date
        for method, neighborhood in METHODS.items():
            plan = plan_evaluation(forecast, lead, neighborhood)
            if plan.secondary[0] <= through and plan.required:
                plans.append((forecast, method, plan))
    return plans


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--instrument", choices=["SPX"], default="SPX")
    parser.add_argument("--as-of", type=iso_date, help="New York evaluation date, default today")
    parser.add_argument("--forecast-id", action="append", help="Evaluate specific forecast IDs")
    parser.add_argument("--analyst", help="Evaluate forecasts attributed to this analyst")
    parser.add_argument("--model", choices=sorted(MODEL_TOLERANCES), help="Evaluate forecasts from this model")
    parser.add_argument("--ohlc-csv", type=Path, help="Local SPX CSV with instrument,date,open,high,low,close")
    parser.add_argument("--market-data-source", help="Provider and reference for a local OHLC extract")
    parser.add_argument("--retrieved-at", type=timestamp, help="ISO timestamp for the local OHLC extract")
    parser.add_argument("--dry-run", action="store_true", help="Print evaluation rows as CSV without appending")
    args = parser.parse_args()
    if args.ohlc_csv and not (args.market_data_source or "").strip():
        parser.error("--ohlc-csv requires --market-data-source")
    if not args.ohlc_csv and (args.market_data_source or args.retrieved_at):
        parser.error("--market-data-source and --retrieved-at describe a local --ohlc-csv")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        now = datetime.now(timezone.utc)
        as_of = args.as_of or now.astimezone(MARKET_TZ).date()
        through = sessions.completed_through(as_of, now)
        forecasts = read_rows(ROOT / "data" / "cycle_forecasts.csv", FORECAST_FIELDS)
        sources = load_sources(ROOT)
        entries = read_rows(ROOT / "data" / "cycle_forecast_provenance.csv", PROVENANCE_FIELDS)
        validate_provenance(entries, {row["forecast_id"]: row for row in forecasts}, sources)
        if unknown := set(args.forecast_id or ()) - {row["forecast_id"] for row in forecasts}:
            raise ValueError(f"Unknown forecast IDs: {', '.join(sorted(unknown))}")
        forecasts = [row for row in forecasts if row["instrument"] == args.instrument
                     and (not args.forecast_id or row["forecast_id"] in args.forecast_id)
                     and (not args.analyst or row["analyst"] == args.analyst)
                     and (not args.model or row["model_id"] == args.model)]
        plans = build_plans(forecasts, sources, entries, as_of, through)
        if not plans:
            logging.info("No evaluation windows have opened through %s", through)
            return 0
        start = min(min(plan.required[0], plan.reference or plan.required[0]) for _, _, plan in plans)
        bars = read_ohlc(args.ohlc_csv, through) if args.ohlc_csv else fetch_spx(start, through)
        retrieved = (args.retrieved_at or datetime.now(timezone.utc)).isoformat(timespec="seconds")
        source = args.market_data_source or YAHOO_SOURCE
        outcomes = [evaluate(forecast, plan, bars, as_of, through, method, source, retrieved)
                    for forecast, method, plan in plans]
        _, added = validate_registry(incoming=outcomes, register="outcomes", write=not args.dry_run, evaluated=True)
        for row in outcomes:
            logging.info("%s %s %s %s", row["forecast_id"], row["evaluation_method_version"], row["outcome_status"],
                         row["actual_turning_point_date"] or row["notes"])
        logging.info("%s through %s. %d snapshots %s", as_of, through, added,
                     "would be appended" if args.dry_run else "appended")
        if args.dry_run:
            writer = csv.DictWriter(sys.stdout, fieldnames=OUTCOME_FIELDS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(outcomes)
        return 0
    except (OSError, ValueError, csv.Error, KeyError) as exc:
        logging.error("Evaluation failed: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
