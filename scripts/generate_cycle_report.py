"""Generate the cycle forecast performance report from the validated registers."""

import argparse
import csv
import logging
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cycle_research.provenance import PROVENANCE_FIELDS
from cycle_research.registry import FORECAST_FIELDS, MARKET_TZ, OUTCOME_FIELDS, ROOT, iso_date, load_sources, read_rows, validate_registry
from cycle_research.reporting import render


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", type=iso_date, default=datetime.now(MARKET_TZ).date())
    parser.add_argument("--horizon-days", type=int, default=365)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "reports")
    parser.add_argument("--dry-run", action="store_true", help="Print Markdown to stdout")
    args = parser.parse_args()
    if args.horizon_days < 0:
        parser.error("--horizon-days must be nonnegative")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        validate_registry()
        data = ROOT / "data"
        markdown = render(read_rows(data / "cycle_forecasts.csv", FORECAST_FIELDS), load_sources(ROOT),
                          read_rows(data / "cycle_forecast_provenance.csv", PROVENANCE_FIELDS),
                          read_rows(data / "cycle_forecast_outcomes.csv", OUTCOME_FIELDS), args.as_of, args.horizon_days)
        if args.dry_run:
            sys.stdout.write(markdown)
        else:
            path = args.output_dir / "forecast_performance.md"
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists() or path.read_text(encoding="utf-8") != markdown:
                path.write_text(markdown, encoding="utf-8")
            logging.info("Report available at %s", path)
        return 0
    except (OSError, ValueError, csv.Error) as exc:
        logging.error("Report failed: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
