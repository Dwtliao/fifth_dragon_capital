"""Expanding-window walk-forward replay of the analyst-turn cohort (protocol `walk-v1`).

Each forecast is frozen from turns confirmed on or before its issuance date and scored against the
analyst's own next listed turn. The turns and increment labels are hindsight selections, so results
describe extrapolation of the analyst's series and say nothing about identifying market turns.
Simulated rows live outside the production registers.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import date, timedelta

from morning_brief.event_dates import shift_business_days

from . import evaluation as ev
from . import regression as rg
from . import sessions
from .registry import ROOT, iso_date, require

SIM_DIR = ROOT / "simulations"
CONFIG_PATH = SIM_DIR / "walk_v1_config.json"
FORECAST_FIELDS = """sim_id protocol_version cohort series_id model_id model_version source_id issuance_date
training_turn_count training_turn_ids training_sha256 training_last_confirmation confirmation_basis next_increment_rule
next_increment_class intercept slope residual_se residual_df x_next y_hat target_date target_unit
config_sha256 frozen_sha256""".split()
OUTCOME_FIELDS = """sim_id series_id actual_turn_id actual_date actual_confirmation evaluation_date
calendar_day_error session_error within_primary_window within_secondary_window label confirmation_basis
notes""".split()
KIND = {"sessions": "daily", "weeks": "weekly"}
NOTES = "Analyst-selected turn. Confirmation dates are rule-assumed, not verified against OHLC."


class InsufficientTraining(ValueError):
    """Too few turns were confirmed at the issuance date for a fit."""


@dataclass(frozen=True)
class Turn:
    series_id: str
    sequence: int
    turn_id: str
    day: date
    y: float
    increment_class: str
    confirmation: date
    basis: str
    source_id: str
    model_version: str


def load_config(path=CONFIG_PATH):
    raw = path.read_bytes()
    config = json.loads(raw)
    require(config["protocol"] == "walk-v1" and config["next_increment_rule"] == "alternate",
            "Unsupported walk-forward configuration")
    return config, hashlib.sha256(raw).hexdigest()


def confirmation_date(day, count):
    """The `count`-th exchange session strictly after `day`, the turn-v1 confirmation rule."""
    if sessions.START <= day and day + timedelta(days=30) <= sessions.END:
        return sessions.shift(sessions.on_or_after(day + timedelta(days=1)), count - 1), sessions.CALENDAR_VERSION
    return shift_business_days(day, count), "event_dates holiday rules, unverified"


def load_turns(config, root=ROOT):
    inputs, _ = rg.load_inputs(root)
    turns = {}
    for series_id in config["series"]:
        series = []
        for row in inputs[series_id]:
            if row["row_type"] != "fitted":
                continue
            day = iso_date(row["turning_point_date"])
            confirmed, basis = confirmation_date(day, config["confirmation_sessions"])
            series.append(Turn(series_id, int(row["source_row"]), f"{series_id}:{row['source_row']}", day,
                               float(row["y_printed"]), row["increment_class"], confirmed, basis,
                               row["source_id"], row["model_version"]))
        turns[series_id] = series
    return turns


def cumulative_x(turns):
    values, total = [], 0.0
    for turn in turns:
        total += rg.INCREMENTS[turn.increment_class]
        values.append(total)
    return values


def training_digest(turns):
    """Digest of the exact training rows: ids, dates, source index values, increment labels and confirmations."""
    rows = [[t.turn_id, t.day.isoformat(), f"{t.y:.8f}", t.increment_class, t.confirmation.isoformat(), t.basis] for t in turns]
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def digest(fields):
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def freeze(turns, as_of, config, config_sha, series_id):
    """Freeze one forecast from the turns confirmed on or before `as_of`, and nothing else."""
    spec = config["series"][series_id]
    eligible = [turn for turn in turns if turn.confirmation <= as_of]
    require(eligible == turns[:len(eligible)], "Turns must confirm in order")
    if len(eligible) < config["min_training_turns"]:
        raise InsufficientTraining(f"{series_id}: {len(eligible)} confirmed turns at {as_of}, "
                                   f"{config['min_training_turns']} required")
    x = cumulative_x(eligible)
    fit = rg.ols(x, [turn.y for turn in eligible])
    last = eligible[-1].increment_class
    require(last in ("short", "long"), f"{series_id}: last training increment must be short or long")
    next_class = "short" if last == "long" else "long"
    x_next = x[-1] + rg.INCREMENTS[next_class]
    y_hat = fit.predict(x_next)
    target = rg.offset_date(KIND[spec["unit"]], eligible[0].day, rg.round_half_up(y_hat - eligible[0].y))
    require(target > as_of, f"{series_id}: target {target} does not follow issuance {as_of}")
    row = {"sim_id": f"WF-{series_id}-{len(eligible) + 1:02d}", "protocol_version": config["protocol"],
           "cohort": config["cohort"], "series_id": series_id, "model_id": spec["model_id"],
           "model_version": eligible[0].model_version, "source_id": eligible[0].source_id,
           "issuance_date": as_of.isoformat(), "training_turn_count": str(len(eligible)),
           "training_turn_ids": ";".join(turn.turn_id for turn in eligible),
           "training_sha256": training_digest(eligible),
           "training_last_confirmation": eligible[-1].confirmation.isoformat(),
           "confirmation_basis": ";".join(sorted({turn.basis for turn in eligible})),
           "next_increment_rule": config["next_increment_rule"], "next_increment_class": next_class,
           "intercept": f"{fit.intercept:.8f}", "slope": f"{fit.slope:.8f}", "residual_se": f"{fit.residual_se:.8f}",
           "residual_df": str(fit.df), "x_next": f"{x_next:.8f}", "y_hat": f"{y_hat:.8f}",
           "target_date": target.isoformat(), "target_unit": spec["unit"], "config_sha256": config_sha}
    row["frozen_sha256"] = digest(row)
    return row


def windows(frozen, model_id):
    unit, primary, secondary = ev.MODEL_TOLERANCES[model_id]
    target = iso_date(frozen["target_date"])
    return ev.expand((target, target), unit, primary), ev.expand((target, target), unit, secondary)


def score(frozen, actual):
    """Score a frozen forecast against the analyst's next listed turn, on that turn's confirmation date."""
    target = iso_date(frozen["target_date"])
    issued = iso_date(frozen["issuance_date"])
    require(actual.day > issued, f"{frozen['sim_id']}: the scored turn does not follow issuance")
    primary, secondary = windows(frozen, frozen["model_id"])
    session_error = ""
    if frozen["target_unit"] == "sessions":
        session_error = str(sessions.POSITIONS[actual.day] - sessions.POSITIONS[target])
    in_primary = primary[0] <= actual.day <= primary[1]
    in_secondary = secondary[0] <= actual.day <= secondary[1]
    return {"sim_id": frozen["sim_id"], "series_id": frozen["series_id"], "actual_turn_id": actual.turn_id,
            "actual_date": actual.day.isoformat(), "actual_confirmation": actual.confirmation.isoformat(),
            "evaluation_date": actual.confirmation.isoformat(), "calendar_day_error": str((actual.day - target).days),
            "session_error": session_error, "within_primary_window": str(in_primary).lower(),
            "within_secondary_window": str(in_secondary).lower(),
            "label": "hit" if in_primary else "near_miss" if in_secondary else "miss",
            "confirmation_basis": actual.basis, "notes": NOTES}


def run(config=None, config_sha=None, turns=None):
    """Replay every series. Returns frozen forecasts, scored outcomes and the training-only turns."""
    if config is None:
        config, config_sha = load_config()
    turns = turns or load_turns(config)
    frozen, scored, training_only = [], [], []
    for series_id, series in turns.items():
        minimum = config["min_training_turns"]
        training_only += series[:minimum]
        for index in range(minimum, len(series)):
            forecast = freeze(series, series[index - 1].confirmation, config, config_sha, series_id)
            frozen.append(forecast)
            scored.append(score(forecast, series[index]))
    return frozen, scored, training_only
