"""Markdown summaries of market timing and prospective cohorts."""

from collections import defaultdict
from datetime import timedelta
from math import sqrt
from statistics import mean, median

from . import sessions
from .evaluation import HORIZONS, METHODS, MODEL_TOLERANCES, expand
from .provenance import classify
from .registry import MARKET_TZ, SCORED, iso_date, target_bounds, timestamp

COHORTS = {"repository_tracking": "E2 · Repository tracking", "verified_publication": "E3 · Verified original publication"}


def visible_forecasts(forecasts, as_of):
    return {row["forecast_id"]: row for row in forecasts
            if timestamp(row["forecast_recorded_at"]).astimezone(MARKET_TZ).date() <= as_of}


def selected_versions(forecasts, grades):
    roots, selected = {}, {}
    for identifier, forecast in forecasts.items():
        prior = forecast["supersedes_forecast_id"]
        root = roots.get(prior, identifier)
        roots[identifier] = root
        grade = grades.get(identifier)
        if grade and grade.eligibility in COHORTS and grade.lead_date < target_bounds(forecasts[root])[0]:
            selected[root] = identifier
    return set(selected.values())


def latest_outcomes(outcomes, as_of):
    latest = {}
    failed = {}
    for row in outcomes:
        if row["evaluation_method_version"] not in METHODS or iso_date(row["evaluation_date"]) > as_of:
            continue
        key = row["forecast_id"], row["evaluation_method_version"], row["evaluation_lead_date"]
        destination = failed if row["outcome_status"] == "insufficient_data" else latest
        prior = destination.get(key)
        rank = row["outcome_status"] in SCORED, row["evaluation_date"]
        if not prior or rank >= (prior["outcome_status"] in SCORED, prior["evaluation_date"]):
            destination[key] = row
    return latest, failed


def cohort_key(forecast):
    """Keep model versions and direction-unspecified forecasts out of directional statistics."""
    direction = "direction unspecified" if forecast["expected_turning_point"] == "trend_change" else "directional"
    return forecast["analyst"], forecast["model_id"], forecast["model_version"], forecast["instrument"], direction


def target_label(row):
    return row["projected_date"] or f"{row['projected_window_start']} to {row['projected_window_end']}"


def percentage(value):
    return f"{float(value):.2%}" if value != "" else "—"


def performance(rows):
    errors = [int(row["calendar_day_error"]) for row in rows if row["calendar_day_error"]]
    signed = f"{mean(errors):+.1f}" if errors else "—"
    if errors:
        mae, medae, rmse = f"{mean(map(abs, errors)):.1f}", f"{median(list(map(abs, errors))):.1f}", f"{sqrt(mean(x*x for x in errors)):.1f}"
    else:
        mae = medae = rmse = "—"
    counts = [sum(row["outcome_status"] == status for row in rows)
              for status in ("confirmed_hit", "near_miss", "miss", "direction_incorrect", "ambiguous")]
    direction = [row for row in rows if row["direction_correct"]]
    accuracy = percentage(sum(row["direction_correct"] == "true" for row in direction) / len(direction)) if direction else "—"
    windows = [percentage(sum(row[field] == "true" for row in rows) / len(rows))
               for field in ("within_forecast_window", "within_secondary_window")]
    return [len(rows), len(errors), *counts, *windows, accuracy, mae, medae, rmse, signed]


def render(forecasts, sources, provenance, outcomes, as_of, horizon):
    forecasts = visible_forecasts(forecasts, as_of)
    grades = {identifier: classify(row, sources[row["source_id"]], provenance, as_of)
              for identifier, row in forecasts.items()}
    chosen = selected_versions(forecasts, grades)
    latest, failed = latest_outcomes(outcomes, as_of)
    display = {}
    for (identifier, method, lead), row in latest.items():
        if identifier not in grades:
            continue
        prior = display.get((identifier, method))
        current_lead = grades[identifier].lead_date.isoformat()
        if not prior or (lead == current_lead, row["evaluation_date"]) >= (
                prior["evaluation_lead_date"] == current_lead, prior["evaluation_date"]):
            display[identifier, method] = row
    superseded = {row["supersedes_forecast_id"] for row in forecasts.values()}
    aggregate = {cohort: defaultdict(list) for cohort in COHORTS}
    lines = ["# Market cycle forecast performance", "", f"As of **{as_of}**. Timing uses completed New York market sessions.",
             "", "## Forecasts and evidence", "",
             "| ID | Target | Classification | Evidence | Chart date | Acquired | Verified publication | Publication status | Scoring eligibility | Market outcome | Outcome verification |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    completed = []
    for identifier, forecast in forecasts.items():
        grade = grades[identifier]
        source = sources[forecast["source_id"]]
        row = display.get((identifier, "turn-v1"))
        attempt = row or failed.get((identifier, "turn-v1", grade.lead_date.isoformat()))
        description = attempt["outcome_status"] if attempt else ("excluded" if forecast["forecast_classification"] == "retrospective" else "pending")
        classification = ("candidate prospective" if grade.eligibility == "provisional" else "verified prospective"
                          if grade.eligibility == "verified_publication" else forecast["forecast_classification"].replace("_", " "))
        eligibility = grade.eligibility if identifier in chosen or grade.eligibility not in COHORTS else "revision excluded"
        if row and identifier in chosen and iso_date(row["evaluation_lead_date"]) != grade.lead_date:
            eligibility += " · refresh evaluation"
        lines.append(f"| {identifier} | {target_label(forecast)} | {classification} | {grade.level} · {grade.evidence_type.replace('_', ' ')} | "
                     f"{source['presentation_date']} | {source['date_acquired'] or '—'} | {grade.published_at or '—'} | "
                     f"{grade.publication_status} | {eligibility.replace('_', ' ')} | {description.replace('_', ' ')} | "
                     f"{attempt['outcome_verification_status'].replace('_', ' ') if attempt else 'pending'} |")
        if row:
            completed.append(row)
            if (identifier in chosen and row["outcome_status"] in SCORED
                    and iso_date(row["evaluation_lead_date"]) == grade.lead_date):
                key = cohort_key(forecast)
                aggregate[grade.eligibility][key].append(row)

    lines.extend(["", "## Timing and market behavior", "",
                  "The primary method uses five sessions on each side. A confirmed local turn can be shown while the full window awaits confirmation.", ""])
    if completed:
        lines.extend(["| ID | Completed bars through | Observed turn | Price | Confirmed | Calendar Δ | Session Δ | Full window due |",
                      "|---|---|---|---:|---|---:|---:|---|"])
    for row in completed:
        turn = f"{row['actual_turning_point_date']} {row['actual_turning_point_type']}" if row["actual_turning_point_date"] else "—"
        lines.append(f"| {row['forecast_id']} | {row['market_as_of']} | {turn} | {row['actual_turning_point_price'] or '—'} | "
                     f"{row['confirmation_date'] or '—'} | {row['calendar_day_error'] or '—'} | "
                     f"{row['trading_day_error'] or '—'} | {row['window_finalization_date']} |")
    if completed:
        lines.extend(["", "| ID | Return reference | 5 sessions | 10 sessions | 20 sessions | 40 sessions | 60 sessions | 20-session MFE | 20-session MAE |",
                      "|---|---|---:|---:|---:|---:|---:|---:|---:|"])
    for row in completed:
        for prefix, label in (("", "Projected close"), ("observed_", "Observed turn close")):
            if prefix and not row["actual_turning_point_date"]:
                continue
            returns = [percentage(row[f"{prefix}return_{days}td"]) for days in HORIZONS]
            excursions = [percentage(row[f"{prefix}maximum_{kind}_excursion"]) for kind in ("favorable", "adverse")]
            lines.append("| " + " | ".join([row["forecast_id"], label, *returns, *excursions]) + " |")
    for row in completed:
        source_label, separator, url = row["market_data_source"].rpartition(", https://")
        source = f"[{source_label}](https://{url})" if separator else row["market_data_source"]
        note = f" {row['notes']}." if row["notes"] else ""
        lines.extend(["", f"{row['forecast_id']} uses completed daily OHLC.{note} {source}"])
    if not completed:
        lines.append("No market-data evaluations available.")

    lines.extend(["", "## Prospective performance", "",
                  "Finalized primary-method outcomes only. Each revision chain contributes at most one result. Timing errors use calendar days and apply to matched turning points."])
    for cohort, label in COHORTS.items():
        groups = aggregate[cohort]
        count = sum(map(len, groups.values()))
        lines.extend(["", f"### {label}", "", f"Finalized forecasts **n = {count}**."])
        if groups:
            lines.extend(["", "| Analyst / model / version / instrument / direction | n | Matched | Hit | Near miss | Miss | Wrong direction | Ambiguous | Primary window | Secondary window | Direction accuracy | Mean abs. | Median abs. | RMSE | Mean signed |",
                          "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"])
        for key, rows in sorted(groups.items()):
            lines.append("| " + " | ".join([" / ".join(key), *map(str, performance(rows))]) + " |")

    lines.extend(["", "## Neighborhood sensitivity", "",
                  "| ID | Neighborhood | Status | Observed turn | Session Δ | Full window due |",
                  "|---|---:|---|---|---:|---|"])
    for (identifier, method), row in display.items():
        if identifier in forecasts and method in METHODS and method != "turn-v1":
            lines.append(f"| {identifier} | ±{METHODS[method]} | {row['outcome_status'].replace('_', ' ')} | "
                         f"{row['actual_turning_point_date'] or '—'} | {row['trading_day_error'] or '—'} | {row['window_finalization_date']} |")
    failed_rows = [(key, row) for key, row in failed.items() if key[0] in forecasts]
    if failed_rows:
        lines.extend(["", "## Failed data refreshes", "",
                      "| ID | Method | Evidence lead | Attempt date | Data issue | Retained final result |",
                      "|---|---|---|---|---|---|"])
    for key, row in failed_rows:
        identifier, method, lead = key
        retained = latest.get(key)
        result = retained["evaluation_date"] if retained and retained["outcome_status"] in SCORED else "—"
        lines.append(f"| {identifier} | {method} | {lead} | {row['evaluation_date']} | {row['notes'] or 'Insufficient OHLC'} | {result} |")
    lines.extend(["", f"## Active and upcoming forecasts through {as_of + timedelta(days=horizon)}", ""])
    for identifier, forecast in forecasts.items():
        if identifier in superseded or forecast["forecast_classification"] == "retrospective":
            continue
        start, end = target_bounds(forecast)
        window = ""
        unit, width, _ = MODEL_TOLERANCES.get(forecast["model_id"], (None, 0, 0))
        if unit and (unit != "sessions" or sessions.START <= start <= end <= sessions.END):
            lower, upper = expand((start, end), unit, width)
            window = f". Primary monitoring window {lower} to {upper} ({'active' if lower <= as_of <= upper else 'upcoming'})"
        else:
            lower, upper = start, end
        if upper < as_of or lower > as_of + timedelta(days=horizon):
            continue
        lines.append(f"- **{identifier}** {target_label(forecast)}, {forecast['expected_turning_point'].replace('_', ' ')}"
                     f" ({forecast['forecast_classification'].replace('_', ' ')}){window}.")
    revisions = [(identifier, row["supersedes_forecast_id"]) for identifier, row in forecasts.items() if row["supersedes_forecast_id"]]
    if revisions:
        lines.extend(["", "## Forecast revisions", "", *(f"- {identifier} supersedes {prior}." for identifier, prior in revisions)])
    return "\n".join(lines) + "\n"
