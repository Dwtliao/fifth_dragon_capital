"""Render the regression reproduction as a deterministic Markdown comparison."""

from dataclasses import replace
from datetime import timedelta

from . import regression as rg
from .registry import ROOT, iso_date

TITLES = {"SH-FIT-001": "November 18 five-observation daily fit",
          "SH-FIT-002": "December 2 ten-observation fractional daily fit",
          "SH-FIT-003": "December 2 thirteen-observation weekly fit"}
UNITS = {"daily": "trading sessions", "weekly": "weeks"}


def table(headers, rows):
    return ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|",
            *("| " + " | ".join(map(str, row)) + " |" for row in rows)]


def show(printed, value):
    digits = rg.places(printed)
    return f"{value:.{digits + 2 if digits else 0}f}"


def mark(ok):
    return "yes" if ok else "**no**"


def fit_section(result, reported, sources):
    fit, kind = result.fit, rg.fit_kind(result.fit_id)
    meta = result.rows[0]
    lines = [f"## {result.fit_id} · {TITLES[result.fit_id]}", "",
             f"Source `{meta['source_id']}` ({sources[meta['source_id']]}), model version {meta['model_version']}. "
             f"{increment_description(result.rows)} Y is the source index in {UNITS[kind]}.", "", "### Statistics", ""]
    statistics = rg.compare_statistics(result, reported)
    lines += table(["Statistic", "Printed", "Reproduced", "Within printed precision"],
                   [(name, printed, show(printed, value), mark(ok)) for name, printed, value, ok in statistics])
    lines += ["", f"Adjusted R² (not printed): {fit.adjusted_r_squared:.7f}. Residual degrees of freedom: {fit.df}.",
              "", "### Fitted rows", "", "Residual is predicted minus actual, the sheet's sign convention.", ""]
    comparisons = rg.compare_rows(result)
    body = []
    for row, entry in zip(result.fitted_rows, comparisons):
        body.append((entry["row"], row["turning_point_date"], row["y_printed"],
                     row["reported_fitted"], show(*entry["fitted"]), mark(rg.within(*entry["fitted"])),
                     row["reported_residual"], show(*entry["residual"]), mark(rg.within(*entry["residual"])),
                     row["reported_cumulative"], show(*entry["cumulative"]), mark(rg.within(*entry["cumulative"]))))
    lines += table(["Row", "Date", "Y", "Printed fit", "Reproduced fit", "OK", "Printed residual",
                    "Reproduced residual", "OK", "Printed cum.", "Reproduced cum.", "OK"], body)
    lines += ["", "### Projections", "",
              "Prediction intervals are for one new observation at the projected X and are conditional on the fitted model. "
              "They assume independent normal errors and a correctly specified model with fixed inputs, and they omit uncertainty "
              "from choosing the turning points, the increment sequence and the model form. They are not confidence intervals "
              "for the fitted mean and do not describe the analyst's reported standard error.", ""]
    rows = []
    for projection, row in zip(rg.project_dates(result), result.projection_rows):
        printed = rg.printed_date(projection["printed"])
        dates = projection["dates"]
        low80, high80 = projection["intervals"][0.80]
        low95, high95 = projection["intervals"][0.95]
        matches = ", ".join(name for name, day in dates.items() if day == printed) or "none"
        rows.append((projection["row"], f"{projection['x']:.6f}", row["reported_fitted"],
                     show(row["reported_fitted"], result.fit.predict(projection["x"])),
                     f"{low80:.2f} to {high80:.2f}", f"{low95:.2f} to {high95:.2f}", printed,
                     dates["nearest"], dates["floor"], dates["ceiling"], matches))
    lines += table(["Row", "X", "Printed index", "Reproduced index", "80% interval", "95% interval", "Printed date",
                    "Nearest", "Floor", "Ceiling", "Conventions matching the printed date"], rows)
    if kind == "weekly":
        lines += ["", "Projected dates map the index offset to the Friday of a Sunday-start week."]
    else:
        lines += ["", "Projected dates are the offset in exchange sessions from the first turning point."]
    lines += ["", "### Index gap conventions", "",
              "Rows whose date-derived gap disagrees with the printed Y gap, counting between consecutive turning dates.", ""]
    gaps = rg.gap_conventions(result)
    lines += table(["Convention", "Disagreeing rows"], [(name, ", ".join(map(str, rows)) or "none") for name, rows in gaps.items()])
    printed_fit = result.printed_fit
    worst = max(abs(a - b) for a, b in zip(fit.residuals, printed_fit.residuals))
    stats_ok, stats_total, matching_rows, row_total = displayed_x_check(result, reported)
    lines += ["", "### Input rounding", "",
              f"Refitting with X exactly as displayed changes the coefficient by {abs(printed_fit.slope - fit.slope):.2e}, "
              f"the intercept by {abs(printed_fit.intercept - fit.intercept):.2e} and the largest residual by {worst:.2e}. "
              f"At printed precision, displayed X reproduces {stats_ok} of {stats_total} printed statistics "
              f"and {matching_rows} of {row_total} printed fitted-value, residual and cumulative-index entries."]
    return lines


def displayed_x_check(result, reported):
    """Printed statistics and row entries that still reproduce when X is used exactly as displayed."""
    displayed = replace(result, x=[float(row["x_printed"]) for row in result.rows], fit=result.printed_fit)
    stats = rg.compare_statistics(displayed, reported)
    entries = [comparison for row in rg.compare_rows(displayed) for field, comparison in row.items() if field != "row"]
    return sum(ok for *_, ok in stats), len(stats), sum(rg.within(*entry) for entry in entries), len(entries)


def rounding_summary(results, reported):
    parts, clean, identical = [], [], []
    for fit_id, result in results.items():
        if {row["increment_class"] for row in result.rows} - {"start"} == {"unit"}:
            identical.append(fit_id)  # displayed and exact X coincide
            continue
        _, _, matching, total = displayed_x_check(result, reported[fit_id])
        parts.append(f"{fit_id}: {total - matching} of {total}")
        if matching == total:
            clean.append(fit_id)
    text = ("Unrounded fractional increments reproduce both fractional sheets. Printed row entries that displayed X misses, by fit: "
            + "; ".join(parts) + ".")
    if clean:
        text += f" Where displayed X misses none ({', '.join(clean)}), the printed output does not distinguish the two inputs."
    if identical:
        text += f" {', '.join(identical)} uses unit increments, so displayed and exact X are identical."
    return text


def increment_description(rows):
    classes = {row["increment_class"] for row in rows} - {"start"}
    if classes == {"unit"}:
        return "X uses unit increments (0, 1, 2, ...)."
    return ("The reconstruction uses unrounded increments of 1/φ (long, shown as 0.618034) and "
            "1 − 1/φ (short, shown as 0.381966) in the transcribed sequence.")


def projection_summary(results):
    parts = []
    for fit_id, result in results.items():
        projections = rg.project_dates(result)
        matching = [name for name in ("nearest", "floor", "ceiling")
                    if all(p["dates"][name] == rg.printed_date(p["printed"]) for p in projections)]
        parts.append(f"{fit_id}: {', '.join(matching) or 'none'}")
    return ("Offset rounding that reproduces every printed projected date, by fit. " + "; ".join(parts) +
            ". A rounding rule that matches fewer printed dates is not the sheet's convention.")


def render(root=ROOT):
    inputs, reported = rg.load_inputs(root)
    results = {fit_id: rg.reproduce(fit_id, rows) for fit_id, rows in inputs.items()}
    sources = {row["source_id"]: row["chart_title"] for row in rg.read_rows(
        root / "sources" / "source_manifest.csv", "source_id analyst presentation_date chart_title original_filename artifact_sha256 source_url date_acquired forecast_dates_shown verification_status transcription_notes".split())}
    lines = ["# Harley regression reproduction", "",
             "Reproduces the three spreadsheet fits printed in the privately archived screenshots, using the versioned rows in "
             "[`cycle_regression_inputs.csv`](../data/cycle_regression_inputs.csv) and the printed statistics in "
             "[`cycle_regression_reported.csv`](../data/cycle_regression_reported.csv). Generated by "
             "`scripts/reproduce_cycle_regressions.py`. Results are kept apart from the analyst-reported values and the frozen forecast and outcome registers.", "",
             "Comparison tolerance is half a unit in the last printed digit. Each fit is ordinary least squares with an intercept on the exact printed Y series.",
             "", "**These fits use selected historical turning points and cumulative time. A near-perfect in-sample R² supplies no evidence of predictive skill.** "
             "Cumulative series that both increase produce a high R² almost regardless of the cycle. Walk-forward validation and benchmarks are separate work.", "",
             "## Summary", ""]
    summary = []
    for fit_id, result in results.items():
        comparisons = rg.compare_statistics(result, reported[fit_id])
        summary.append((fit_id, result.rows[0]["source_id"], result.rows[0]["model_version"], result.fit.n, result.fit.df,
                        f"{result.fit.slope:.4f}", f"{result.fit.intercept:.3f}", f"{result.fit.residual_se:.4f}",
                        f"{result.fit.r_squared:.7f}", f"{sum(ok for *_, ok in comparisons)} of {len(comparisons)}"))
    lines += table(["Fit", "Source", "Model version", "n", "df", "Coefficient", "Intercept", "Residual SE", "R²",
                    "Printed statistics reproduced"], summary)
    for fit_id, result in results.items():
        lines += ["", *fit_section(result, reported[fit_id], sources)]
    lines += ["", "## Phase 1 parameter register against the reproduction", "",
              "Compared at the register's precision. The five-observation sheet prints no coefficient standard error, so SH-P-005 "
              "is checked against the reproduced value only.", ""]
    register = rg.compare_register(root, results)
    lines += table(["Parameter", "Fit", "Statistic", "Register", "Reproduced", "Agrees"],
                   [(pid, fid, stat, value, show(value, reproduced), mark(ok)) for pid, fid, stat, value, reproduced, ok in register])
    weekly = results["SH-FIT-003"]
    first = iso_date(weekly.fitted_rows[0]["turning_point_date"])
    sunday = first - timedelta(days=(first.weekday() - rg.SUNDAY) % 7)
    origin = sunday - timedelta(weeks=int(weekly.y[0]))
    january = iso_date("1950-01-01")
    lines += ["", "## Open items", "",
              f"- **Sunday 2024-04-14.** Kept as printed. The Sunday-start week index reproduces every printed weekly gap, including the 25 and 16 "
              f"around this row, while the Monday-start index disagrees on those two. That is consistent with the date being a week label under a "
              f"Sunday-start convention. It does not establish what the analyst intended, so no calendar adjustment is made.",
              f"- **Weekly origin.** Under the Sunday-start convention the printed Y implies week zero begins {origin}. "
              f"The first Sunday of 1950 is {january}, which is {(january - origin).days // 7} weeks later. The origin remains unresolved.",
              "- **Daily origin.** The daily Y values are source session indexes. Their gaps equal exchange-session counts, but the absolute origin "
              f"cannot be tested because the session calendar covers {rg.sessions.START.year}–{rg.sessions.END.year}. A separately sourced historical "
              "schedule is needed for that check.",
              "- **Rounding.** " + rounding_summary(results, reported),
              "- **Projection dates.** " + projection_summary(results),
              "- **Not reproduced here.** The monthly primary cycle has no printed regression. The theoretical durations and the weekly sheet's "
              "`[Lucas 76 + 29 = 105] / 2 = 52.5?` annotation remain analyst-reported."]
    return "\n".join(lines) + "\n"
