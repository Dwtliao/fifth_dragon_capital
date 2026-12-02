"""Validate or append to the local market cycle forecast registry."""

import argparse
import csv
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cycle_research.registry import FORECAST_FIELDS, read_rows, validate_registry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--forecasts", type=Path, help="CSV batch matching the forecast register header")
    parser.add_argument("--dry-run", action="store_true", help="Validate the batch without writing it")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        incoming = read_rows(args.forecasts, FORECAST_FIELDS) if args.forecasts else []
        counts, additions = validate_registry(incoming=incoming, write=not args.dry_run)
    except (OSError, ValueError, csv.Error) as exc:
        logging.error("Registry update failed: %s", exc)
        return 1

    action = "would be appended" if args.dry_run else "appended"
    if args.forecasts:
        logging.info("%d forecasts %s", additions, action)
    logging.info("Validated registry: %s", ", ".join(f"{value} {name}" for name, value in counts.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
