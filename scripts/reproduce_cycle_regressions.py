"""Reproduce the Harley spreadsheet regressions and write the comparison report."""

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cycle_research import regression
from cycle_research.regression_report import render
from cycle_research.registry import ROOT

REPORT = ROOT / "reports" / "regression_reproduction.md"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=REPORT, help="Markdown report path")
    parser.add_argument("--check", action="store_true", help="Fail if the committed report differs from a fresh render")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        inputs, reported = regression.load_inputs()
        results = {fit_id: regression.reproduce(fit_id, rows) for fit_id, rows in inputs.items()}
        failures = [(fit_id, name) for fit_id, result in results.items()
                    for name, _, _, ok in regression.compare_statistics(result, reported[fit_id]) if not ok]
        report = render()
    except (OSError, ValueError) as exc:
        logging.error("Regression reproduction failed: %s", exc)
        return 1
    for fit_id, name in failures:
        logging.error("%s: %s does not reproduce at the printed precision", fit_id, name)
    if args.check:
        if not args.output.exists() or args.output.read_text(encoding="utf-8") != report:
            logging.error("%s is out of date", args.output)
            return 1
    else:
        args.output.write_text(report, encoding="utf-8")
        logging.info("Report written to %s", args.output)
    logging.info("%d fits, %d printed statistics checked, %d failures", len(results),
                 sum(len(rows) for rows in reported.values()), len(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
