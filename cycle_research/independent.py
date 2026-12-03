"""Independent market-turn cohort for the daily cycle (protocol `indep-v1`).

Anchors are market lows detected from archived SPX bars by past-only rules. Each forecast is frozen from the bars
available at its issuance session and scored against market turns under the `turn-v1` rules. No analyst turn or
label is used. This is a retrospective holdout. Simulated rows live outside the production registers.
"""

import hashlib
import json
from dataclasses import dataclass

from . import history
from . import regression as rg
from . import turn_audit
from .registry import ROOT, iso_date, require

SIM_DIR = ROOT / "simulations"
CONFIG_PATH = SIM_DIR / "indep_v1_config.json"
FORECAST_FIELDS = """sim_id protocol_version cohort snapshot_sha256 schedule_version issuance_date issuance_position
training_anchor_count training_anchors training_sha256 last_label next_label intercept slope residual_se residual_df
x_next y_hat target_position target_date config_sha256 frozen_sha256""".split()
OUTCOME_FIELDS = """sim_id target_position target_date label actual_date actual_type actual_tied session_error
calendar_day_error within_primary_window within_secondary_window required_through notes""".split()
SKIP_FIELDS = "issuance_date issuance_position anchor_count reason target_position".split()
ANCHOR_FIELDS = "anchor_date position confirmation_date interval_sessions label".split()
OPPOSITE = {"short": "long", "long": "short"}


@dataclass(frozen=True)
class Anchor:
    position: int
    day: object
    confirmation: int
    interval: int  # sessions since the previous anchor, 0 for the first
    label: str


def load_config(path=CONFIG_PATH):
    """The frozen configuration and its digest. Refuses a draft or a configuration that disagrees with the pinned audit inputs."""
    raw = path.read_bytes()
    config = json.loads(raw)
    require(config["protocol"] == "indep-v1" and config["status"] == "frozen", "indep-v1 must be frozen before it runs")
    require(config["next_increment_rule"] == "alternate" and config["tie_policy"] == "no_anchor", "Unsupported indep-v1 rules")
    snapshot = config["snapshot"]
    require((snapshot["filename"], snapshot["sha256"], snapshot["cutoff"]) ==
            (turn_audit.SNAPSHOT_FILE, turn_audit.SNAPSHOT_SHA256, turn_audit.SNAPSHOT_CUTOFF.isoformat()),
            "The configuration does not pin the audited snapshot")
    require(config["schedule"]["version"] == turn_audit.SCHEDULE_VERSION and config["schedule"]["through"] == snapshot["cutoff"]
            and iso_date(config["schedule"]["start"]) == turn_audit.SCHEDULE_START, "The configuration does not pin the audited schedule")
    require(config["neighborhood_sessions"] == turn_audit.NEIGHBORHOOD == config["confirmation_sessions"],
            "The neighborhood and confirmation sessions must match turn-v1")
    return config, hashlib.sha256(raw).hexdigest()


def schedule(config):
    return history.rule_sessions(iso_date(config["schedule"]["start"]), iso_date(config["schedule"]["through"]))


def digest(fields):
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def turns_at(position, bars, calendar, neighborhood):
    """The turn-v1 turns at a schedule position as (direction, tied) pairs.

    Empty when the window runs past either end of the schedule or any session in it has no bar. Gaps are never
    closed up: the window is five scheduled sessions each side, not five available bars.
    """
    if position < neighborhood or position + neighborhood >= len(calendar):
        return []
    days = [calendar[p] for p in range(position - neighborhood, position + neighborhood + 1)]
    if any(day not in bars for day in days):
        return []
    found = []
    for direction, index, pick in (("low", 2, min), ("high", 1, max)):
        values = [bars[day][index] for day in days]
        value = bars[calendar[position]][index]
        if value == pick(values):
            found.append((direction, values.count(value) > 1))
    return found


def eligible_lows(bars, calendar, neighborhood):
    """Positions of untied lows, in confirmation order. A tied low supplies no anchor."""
    return [position for position in range(len(calendar))
            if ("low", False) in turns_at(position, bars, calendar, neighborhood)]


def accept_anchors(eligible, calendar, config):
    """Accept the first eligible low, then the first later low at least `anchor_spacing_sessions` after the last accepted anchor."""
    spacing, short_max = config["anchor_spacing_sessions"], config["label_threshold"]["short_max_sessions"]
    anchors = []
    for position in eligible:
        if not anchors:
            anchors.append(Anchor(position, calendar[position], position + config["confirmation_sessions"], 0, "start"))
        elif position - anchors[-1].position >= spacing:
            interval = position - anchors[-1].position
            anchors.append(Anchor(position, calendar[position], position + config["confirmation_sessions"], interval,
                                  "short" if interval <= short_max else "long"))
    return anchors


def training_digest(anchors):
    rows = [[a.day.isoformat(), a.position, a.confirmation, a.interval, a.label] for a in anchors]
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def skip_reason(anchor_count, target, issuance_position, config):
    if anchor_count < config["min_training_anchors"]:
        return "insufficient_training"
    if target is not None and target <= issuance_position:
        return "target_not_after_issuance"
    return None


def freeze(bars, calendar, issuance_position, config, config_sha):
    """Freeze one forecast from the bars through `issuance_position`, and nothing later.

    Returns (forecast row, None), or (None, skipped issuance row). Bars and sessions after the issuance session are
    dropped before anything is computed, so later data cannot reach the anchors, the fit or the target.
    """
    seen = calendar[:issuance_position + 1]
    visible = {day: bar for day, bar in bars.items() if day <= seen[-1]}
    anchors = accept_anchors(eligible_lows(visible, seen, config["neighborhood_sessions"]), seen, config)
    skipped = {"issuance_date": seen[-1].isoformat(), "issuance_position": str(issuance_position),
               "anchor_count": str(len(anchors)), "target_position": ""}
    if skip_reason(len(anchors), None, issuance_position, config):
        return None, {**skipped, "reason": "insufficient_training"}
    x, total = [], 0.0
    for anchor in anchors:
        total += rg.INCREMENTS[anchor.label]
        x.append(total)
    fit = rg.ols(x, [float(anchor.position) for anchor in anchors])
    next_label = OPPOSITE[anchors[-1].label]
    x_next = x[-1] + rg.INCREMENTS[next_label]
    y_hat = fit.predict(x_next)
    target = rg.round_half_up(y_hat)
    reason = skip_reason(len(anchors), target, issuance_position, config)
    if reason:
        return None, {**skipped, "target_position": str(target), "reason": reason}
    row = {"sim_id": f"IND-{seen[-1].isoformat()}", "protocol_version": config["protocol"], "cohort": config["cohort"],
           "snapshot_sha256": config["snapshot"]["sha256"], "schedule_version": config["schedule"]["version"],
           "issuance_date": seen[-1].isoformat(), "issuance_position": str(issuance_position),
           "training_anchor_count": str(len(anchors)),
           "training_anchors": ";".join(f"{a.day.isoformat()}:{a.label}" for a in anchors),
           "training_sha256": training_digest(anchors), "last_label": anchors[-1].label, "next_label": next_label,
           "intercept": f"{fit.intercept:.8f}", "slope": f"{fit.slope:.8f}", "residual_se": f"{fit.residual_se:.8f}",
           "residual_df": str(fit.df), "x_next": f"{x_next:.8f}", "y_hat": f"{y_hat:.8f}", "target_position": str(target),
           "target_date": calendar[target].isoformat() if target < len(calendar) else "", "config_sha256": config_sha}
    row["frozen_sha256"] = digest(row)
    return row, None


def score(row, bars, calendar, config):
    """Score a frozen forecast against market turns under turn-v1. See the protocol's scoring rules for precedence."""
    neighborhood, primary, secondary = config["neighborhood_sessions"], config["scoring"]["primary_sessions"], config["scoring"]["secondary_sessions"]
    target, issued, last = int(row["target_position"]), int(row["issuance_position"]), len(calendar) - 1
    first = max(target - secondary, issued + 1)
    required = range(first - neighborhood, target + secondary + neighborhood + 1)
    out = dict.fromkeys(OUTCOME_FIELDS, "")
    out.update(sim_id=row["sim_id"], target_position=row["target_position"], target_date=row["target_date"],
               required_through=calendar[required[-1]].isoformat() if required[-1] <= last else "")
    missing = [p for p in required if p <= last and calendar[p] not in bars]
    if missing:
        return {**out, "label": "incomplete_data",
                "notes": f"{len(missing)} required sessions have no bar, first {calendar[missing[0]].isoformat()}"}
    if required[-1] > last:
        return {**out, "label": "open", "notes": "The window needs sessions after the cutoff"}
    candidates = [(p, direction, tied) for p in range(first, target + secondary + 1)
                  for direction, tied in turns_at(p, bars, calendar, neighborhood)]
    if not candidates:
        return {**out, "label": "miss", "within_primary_window": "false", "within_secondary_window": "false"}
    nearest = min(abs(p - target) for p, _, _ in candidates)
    closest = [c for c in candidates if abs(c[0] - target) == nearest]
    if len(closest) > 1 or closest[0][2]:
        return {**out, "label": "ambiguous",
                "notes": f"{len(closest)} closest candidates at {nearest} sessions" + (", the closest is tied" if len(closest) == 1 else "")}
    position, direction, tied = closest[0]
    in_primary = nearest <= primary
    label = "direction_incorrect" if direction == "high" else "hit" if in_primary else "near_miss"
    out.update(label=label, actual_date=calendar[position].isoformat(), actual_type=direction, actual_tied="false",
               session_error=str(position - target), calendar_day_error=str((calendar[position] - calendar[target]).days), within_primary_window=str(in_primary).lower(), within_secondary_window="true")
    return out


def run(bars, calendar, config, config_sha):
    """Replay every issuance in the holdout. Returns forecasts, scored outcomes, skipped issuances and the accepted anchors."""
    anchors = accept_anchors(eligible_lows(bars, calendar, config["neighborhood_sessions"]), calendar, config)
    start, end = iso_date(config["holdout"]["issuance_from"]), iso_date(config["holdout"]["issuance_through"])
    frozen, scored, skipped = [], [], []
    for anchor in anchors:
        if not start <= calendar[anchor.confirmation] <= end:
            continue
        row, skip = freeze(bars, calendar, anchor.confirmation, config, config_sha)
        count = int(skip["anchor_count"] if skip else row["training_anchor_count"])
        require(count == anchors.index(anchor) + 1, f"{calendar[anchor.confirmation]}: truncated replay disagrees with the full run")
        if skip:
            skipped.append(skip)
        else:
            frozen.append(row)
            scored.append(score(row, bars, calendar, config))
    return frozen, scored, skipped, anchors
