"""Audit the analyst's transcribed turns against an archived SPX snapshot (Task 3A).

Each fitted turn is checked with the `turn-v1` rule: a turn is a low that is the minimum over five sessions
either side. Confirmation is the fifth following session. The session schedule comes from the holiday rules and
the known closures, the same schedule the archive verification uses. The production evaluator calendar is not used.
The committed `walk-v1` replay is left as the baseline. This module only reports what verified confirmation dates
would change in it.
"""

import csv
import io
from dataclasses import replace
from datetime import date

from . import history
from . import walk_forward as wf
from .registry import ROOT, require

SCHEDULE_VERSION = "rules-2019-2026-v1"
SCHEDULE_START = date(2019, 1, 1)
NEIGHBORHOOD = 5
CONFIRMATION_SESSIONS = 5
SNAPSHOT_FILE = "2026-12-02-yahoo-spx-ohlc.csv"
SNAPSHOT_SHA256 = "c3709d5979de9f76959d2409fe2e7c0a3c8c99163f13145500f19c7a621252e5"
SNAPSHOT_CUTOFF = date(2026, 12, 2)
AUDIT_CSV = wf.SIM_DIR / "walk_v1_turn_audit.csv"
REPORT = ROOT / "reports" / "walk_forward_turn_audit.md"
FIELDS = """turn_id date disposition assumed_confirmation assumed_basis observed_confirmation
confirmation_difference_days""".split()
VERIFIED = "verified_unique_low"
DISPOSITIONS = (VERIFIED, "tied_low", "not_a_low", "non_session", "incomplete_coverage")
DESCRIPTIONS = {VERIFIED: "The turn's low is the only minimum over the five sessions either side.",
                "tied_low": "The turn's low equals another session's low in the window.",
                "not_a_low": "A session in the window has a lower low.",
                "non_session": "The printed date is not a session.",
                "incomplete_coverage": "A session in the window has no bar, or the window runs past the snapshot."}


def load_snapshot(directory):
    """The pinned Yahoo extract: hash-verified, against its sidecar and the pinned digest, with clean session coverage."""
    path = directory / SNAPSHOT_FILE
    meta = history.read_sidecar(path)
    require(meta["csv_sha256"] == SNAPSHOT_SHA256, f"{SNAPSHOT_FILE}: hash does not match the pinned snapshot")
    bars = history.read_ohlc(path)
    _, through, missing, extra, _ = history.extract_coverage(bars, meta)
    require(through == SNAPSHOT_CUTOFF, f"{SNAPSHOT_FILE}: requested window ends {through}, not {SNAPSHOT_CUTOFF}")
    require(not missing and not extra, f"{SNAPSHOT_FILE}: {len(missing)} sessions missing, {len(extra)} unexpected dates")
    require(not history.bar_issues(bars), f"{SNAPSHOT_FILE}: bars break OHLC bounds")
    return bars, meta


def schedule():
    """The versioned research session schedule, in order."""
    return history.rule_sessions(SCHEDULE_START, SNAPSHOT_CUTOFF)


def classify(day, bars, calendar):
    """Disposition of a printed low date, and the fifth following session when it is a verified low."""
    if day not in calendar:
        return "non_session", None
    position = calendar.index(day)
    window = calendar[position - NEIGHBORHOOD:position + NEIGHBORHOOD + 1]
    if position < NEIGHBORHOOD or position + NEIGHBORHOOD >= len(calendar) or any(session not in bars for session in window):
        return "incomplete_coverage", None
    lows = [bars[session][2] for session in window]
    low = bars[day][2]
    if low > min(lows):
        return "not_a_low", None
    if lows.count(low) > 1:
        return "tied_low", None
    return VERIFIED, calendar[position + CONFIRMATION_SESSIONS]


def audit(turns, bars, calendar):
    """One row per analyst turn, in series order."""
    rows = []
    for turn in turns:
        disposition, observed = classify(turn.day, bars, calendar)
        rows.append({"turn_id": turn.turn_id, "date": turn.day.isoformat(), "disposition": disposition,
                     "assumed_confirmation": turn.confirmation.isoformat(), "assumed_basis": turn.basis,
                     "observed_confirmation": observed.isoformat() if observed else "",
                     "confirmation_difference_days": str((observed - turn.confirmation).days) if observed else ""})
    return rows


def verified_turns(turns, rows):
    """Copies of `turns` with the observed confirmation substituted where the audit verified it."""
    observed = {row["turn_id"]: row for row in rows if row["observed_confirmation"]}
    return [replace(turn, confirmation=date.fromisoformat(observed[turn.turn_id]["observed_confirmation"]),
                    basis=f"observed, {SNAPSHOT_FILE}")
            if turn.turn_id in observed else turn for turn in turns]


def replay_impact(config, config_sha, turns, rows):
    """Forecasts of the walk-v1 replay that change when verified confirmation dates replace the assumed ones.

    Returns (forecast count, changed forecast ids and what changed). Only counts are reported, never aggregate rates.
    """
    verified = {series_id: verified_turns(series, rows) for series_id, series in turns.items()}
    base_frozen, base_scored, _ = wf.run(config, config_sha, turns)
    new_frozen, new_scored, _ = wf.run(config, config_sha, verified)
    require([row["sim_id"] for row in base_frozen] == [row["sim_id"] for row in new_frozen],
            "Verified confirmation dates change which forecasts exist")
    outcomes, new_outcomes = {r["sim_id"]: r for r in base_scored}, {r["sim_id"]: r for r in new_scored}
    changes = []
    for old, new in zip(base_frozen, new_frozen):
        what = [name for name, key in (("issuance", "issuance_date"), ("training set", "training_turn_ids"),
                                       ("target", "target_date")) if old[key] != new[key]]
        if outcomes[old["sim_id"]]["label"] != new_outcomes[old["sim_id"]]["label"]:
            what.append("label")
        if outcomes[old["sim_id"]]["evaluation_date"] != new_outcomes[old["sim_id"]]["evaluation_date"]:
            what.append("evaluation date")
        if what:
            changes.append((old["sim_id"], what))
    return len(base_frozen), changes


def csv_text(rows):
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def table(headers, rows):
    return ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|",
            *("| " + " | ".join(map(str, row)) + " |" for row in rows)]


def render(rows, meta, config_sha, impact):
    count, changes = impact
    counts = {name: sum(row["disposition"] == name for row in rows) for name in DISPOSITIONS}
    differing = [row for row in rows if row["confirmation_difference_days"] not in ("", "0")]
    lines = ["# Audit of the analyst turns against archived SPX bars", "",
             "Generated by `scripts/audit_walk_forward_turns.py`. It checks the transcribed turns behind the "
             "[`walk-v1` replay](walk_forward_walk_v1.md) against a pinned Yahoo snapshot. The replay itself is unchanged and remains the "
             "original baseline. Prices are not reproduced here. Rows carry dates and dispositions only.", "",
             "## Snapshot and schedule", "",
             f"- Snapshot: `{SNAPSHOT_FILE}` in the private archive. SHA-256 `{SNAPSHOT_SHA256}`.",
             f"- Provider: {meta['provider']}. Retrieved {meta['retrieved_at']}. Cutoff {SNAPSHOT_CUTOFF}. "
             f"{meta['coverage']['rows']} sessions from {meta['coverage']['first']} through {meta['coverage']['last']}.",
             f"- Session schedule `{SCHEDULE_VERSION}`: weekday holiday rules from {SCHEDULE_START} with the known closures excluded. "
             "The archive verification found no missing session and no unexpected bar against it. The production evaluator calendar "
             "`nyse-2025-2028-v1` is not used.",
             f"- Rule: `turn-v1`. A turn is a low that is the minimum over {NEIGHBORHOOD} sessions either side. The verified confirmation is "
             f"the {CONFIRMATION_SESSIONS}th following session. Every printed turn is a low. Weekly-series dates are checked as daily lows too.",
             f"- Walk-forward configuration SHA-256: `{config_sha}`.", "",
             "## Dispositions", ""]
    lines += table(["Disposition", "Turns", "Meaning"], [(name, counts[name], DESCRIPTIONS[name]) for name in DISPOSITIONS])
    lines += ["", "Turns are counted once per fit, so a date shared by two fits is counted twice. "
              "2024-04-14 is a Sunday. It is kept as printed and its meaning stays unresolved.", "",
              "## Confirmation dates", "",
              f"Of {sum(bool(row['observed_confirmation']) for row in rows)} turns with an observed confirmation, "
              f"{len(differing)} differ from the assumed date. "
              "Turns without a verified low keep the assumed date in the impact test below. "
              "A positive difference means the observed date is later.", ""]
    if differing:
        lines += table(["Turn", "Date", "Assumed", "Observed", "Difference (days)", "Assumed basis"],
                       [(r["turn_id"], r["date"], r["assumed_confirmation"], r["observed_confirmation"],
                         r["confirmation_difference_days"], r["assumed_basis"]) for r in differing])
    else:
        lines.append("No assumed confirmation date differs from the observed one.")
    lines += ["", "## What verified dates would change in the replay", "",
              f"Replaying `walk-v1` with the observed confirmation dates substituted changes {len(changes)} of {count} forecasts. "
              "Hit rates are not computed."]
    if changes:
        lines += [""] + table(["Forecast", "Changes"], [(sim_id, ", ".join(what)) for sim_id, what in changes])
    lines += ["", "## Every turn", ""]
    lines += table(["Turn", "Date", "Disposition", "Assumed", "Observed", "Difference (days)"],
                   [(r["turn_id"], r["date"], r["disposition"], r["assumed_confirmation"], r["observed_confirmation"] or "—",
                     r["confirmation_difference_days"] or "—") for r in rows])
    return "\n".join(lines) + "\n"


def outputs(directory):
    """The audit CSV and report, built from the pinned snapshot and the committed walk-v1 inputs."""
    bars, meta = load_snapshot(directory)
    config, config_sha = wf.load_config()
    turns = wf.load_turns(config)
    calendar = schedule()
    rows = [row for series in turns.values() for row in audit(series, bars, calendar)]
    impact = replay_impact(config, config_sha, turns, rows)
    return {AUDIT_CSV: csv_text(rows), REPORT: render(rows, meta, config_sha, impact)}
