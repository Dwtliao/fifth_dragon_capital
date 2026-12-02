"""Session-aware implementation of the fixed SPX turning-point protocol."""

import hashlib
import json
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from . import sessions
from .registry import OUTCOME_FIELDS, iso_date, require, target_bounds

METHODS = {"turn-v1": 5, "turn-v1-n3": 3, "turn-v1-n10": 10, "turn-v1-n20": 20}
HORIZONS = (5, 10, 20, 40, 60)
MODEL_TOLERANCES = {"spx_trading_day": ("sessions", 3, 5), "spx_weekly_primary": ("weeks", 2, 4),
                    "spx_monthly_primary": ("months", 1, 2)}


def shift_month(day, offset):
    year, month = divmod(day.year * 12 + day.month - 1 + offset, 12)
    return date(year, month + 1, min(day.day, monthrange(year, month + 1)[1]))


def expand(bounds, unit, width):
    start, end = bounds
    if unit == "sessions":
        left = sessions.on_or_after(start)
        right = sessions.on_or_before(end) if left <= end else left
        return sessions.shift(left, -width), sessions.shift(right, width)
    if unit == "weeks":
        return start - timedelta(weeks=width), end + timedelta(weeks=width)
    return shift_month(start, -width), shift_month(end, width)


@dataclass(frozen=True)
class Plan:
    target: tuple[date, date]
    session_target: tuple[date, date]
    primary: tuple[date, date]
    secondary: tuple[date, date]
    reference: date | None
    candidates: tuple[date, ...]
    required: tuple[date, ...]
    final_after: date
    unit: str
    lead: date


def plan_evaluation(forecast, lead, neighborhood):
    target = target_bounds(forecast)
    unit, primary, secondary = MODEL_TOLERANCES[forecast["model_id"]]
    primary_window, secondary_window = expand(target, unit, primary), expand(target, unit, secondary)
    candidate_sessions = sessions.between(*secondary_window)
    candidates = tuple(day for day in candidate_sessions if lead < day)
    point = iso_date(forecast["projected_date"]) if forecast["date_precision"] == "day" else None
    reference = sessions.on_or_after(point) if point else None
    first_session = sessions.on_or_after(target[0])
    last_session = sessions.on_or_before(target[1]) if first_session <= target[1] else first_session
    session_target = first_session, last_session
    last = sessions.shift(candidate_sessions[-1], neighborhood)
    required = sessions.between(sessions.shift(candidates[0], -neighborhood), last) if candidates else ()
    return Plan(target, session_target, primary_window, secondary_window, reference, candidates, required, last, unit, lead)


def signed_distance(day, bounds, positions=None):
    start, end = bounds
    if start <= day <= end:
        return 0
    edge = start if day < start else end
    return positions[day] - positions[edge] if positions is not None else (day - edge).days


def match_fields(plan, expected, actual_type, actual_day):
    calendar_error = signed_distance(actual_day, plan.target)
    trading_error = signed_distance(actual_day, plan.session_target, sessions.POSITIONS)
    primary = plan.primary[0] <= actual_day <= plan.primary[1]
    secondary = plan.secondary[0] <= actual_day <= plan.secondary[1]
    return {
        "calendar_day_error": str(calendar_error),
        "trading_day_error": str(trading_error),
        "absolute_timing_error": str(abs(trading_error if plan.unit == "sessions" else calendar_error)),
        "within_forecast_window": str(primary).lower(),
        "within_secondary_window": str(secondary).lower(),
        "direction_correct": "" if expected == "trend_change" else str(expected == actual_type).lower(),
    }


def matched_status(fields):
    if fields["direction_correct"] == "false":
        return "direction_incorrect"
    return "confirmed_hit" if fields["within_forecast_window"] == "true" else "near_miss"


@dataclass(frozen=True)
class Turn:
    day: date
    direction: str
    price: Decimal
    confirmation: date
    tied: bool


def turns_at(day, bars, through, neighborhood):
    confirmation = sessions.shift(day, neighborhood)
    if confirmation > through:
        return []
    window = sessions.between(sessions.shift(day, -neighborhood), confirmation)
    if any(session not in bars for session in window):
        return []
    turns = []
    for direction, extreme in (("low", min), ("high", max)):
        price = getattr(bars[day], direction)
        prices = [getattr(bars[session], direction) for session in window]
        if price == extreme(prices):
            turns.append(Turn(day, direction, price, confirmation, prices.count(price) > 1))
    return turns


def decimal_string(value):
    return f"{value:.8f}".rstrip("0").rstrip(".")


def forward_metrics(day, bars, through, direction, marker=""):
    metrics = {}
    used = set()
    if not day or day not in bars:
        return metrics, used
    initial = bars[day].close
    for horizon in HORIZONS:
        if sessions.POSITIONS[day] + horizon > sessions.POSITIONS[through]:
            break
        end = sessions.shift(day, horizon)
        window = sessions.between(day, end)
        if any(session not in bars for session in window):
            break
        used.update(window)
        metrics[f"{marker}return_{horizon}td"] = decimal_string(bars[end].close / initial - 1)
        if horizon == 20 and direction in {"high", "low"}:
            highs = [bars[session].high / initial - 1 for session in window[1:]]
            lows = [bars[session].low / initial - 1 for session in window[1:]]
            favorable, adverse = (max(highs), min(lows)) if direction == "low" else (-min(lows), -max(highs))
            metrics[f"{marker}maximum_favorable_excursion"] = decimal_string(max(0, favorable))
            metrics[f"{marker}maximum_adverse_excursion"] = decimal_string(min(0, adverse))
    return metrics, used


def outcome_digest(row):
    stable = {key: value for key, value in row.items() if key not in {"outcome_id", "market_data_retrieved_at"}}
    return hashlib.sha256(json.dumps(stable, sort_keys=True).encode()).hexdigest()[:20]


def evaluate(forecast, plan, bars, as_of, through, method, source, retrieved_at):
    require(through <= as_of, "Completed-session cutoff exceeds evaluation date")
    neighborhood = METHODS[method]
    identifier, direction = forecast["forecast_id"], forecast["expected_turning_point"]
    row = dict.fromkeys(OUTCOME_FIELDS, "")
    row.update(forecast_id=identifier, evaluation_date=as_of.isoformat(), evaluation_method_version=method,
               market_data_source=source, market_data_retrieved_at=retrieved_at, market_as_of=through.isoformat(),
               calendar_version=sessions.CALENDAR_VERSION, window_finalization_date=plan.final_after.isoformat(),
               evaluation_lead_date=plan.lead.isoformat(),
               projected_reference_session=plan.reference.isoformat() if plan.reference else "")
    due = {day for day in plan.required if day <= through}
    missing = sorted(due - bars.keys())
    used = due & bars.keys()
    notes = []
    if missing:
        status, verification = "insufficient_data", "incomplete_ohlc"
        notes.append(f"Missing {len(missing)} required OHLC sessions: {', '.join(map(str, missing[:5]))}")
    elif through < plan.final_after:
        status, verification = "awaiting_confirmation", "awaiting_window_completion"
    else:
        status, verification = "miss", "verified_full_window"

    if not missing:
        def timing_error(turn):
            if plan.unit == "sessions":
                return abs(signed_distance(turn.day, plan.session_target, sessions.POSITIONS))
            return abs(signed_distance(turn.day, plan.target))

        candidates = [turn for day in plan.candidates if day <= through
                      for turn in turns_at(day, bars, through, neighborhood)]
        if candidates:
            nearest = min(map(timing_error, candidates))
            closest = [turn for turn in candidates if timing_error(turn) == nearest]
            ambiguous = len(closest) > 1 or closest[0].tied
            if ambiguous:
                if status == "miss":
                    status = "ambiguous"
                notes.append("Closest confirmed extrema are tied or include a plateau")
            else:
                turn = closest[0]
                fields = match_fields(plan, direction, turn.direction, turn.day)
                row.update(actual_turning_point_date=turn.day.isoformat(), actual_turning_point_type=turn.direction,
                           actual_turning_point_price=decimal_string(turn.price), confirmation_date=turn.confirmation.isoformat(),
                           **fields)
                if status == "miss":
                    status = matched_status(fields)
                else:
                    verification = "confirmed_local_turn"
                    notes.append("Timing through completed sessions is provisional until the full window can be evaluated")
                follow_up, observed = forward_metrics(turn.day, bars, through, turn.direction, "observed_")
                row.update(follow_up)
                used.update(observed)
    metrics, projected = forward_metrics(plan.reference, bars, through, direction)
    row.update(metrics)
    used.update(projected)
    if plan.reference and plan.reference.isoformat() != forecast["projected_date"]:
        notes.append(f"Mapped the non-session target to {plan.reference} for session offsets and returns")
    if status == "miss":
        row["within_forecast_window"] = row["within_secondary_window"] = "false"
    values = [[day.isoformat(), *(decimal_string(value) for value in
                (bars[day].open, bars[day].high, bars[day].low, bars[day].close))] for day in sorted(used)]
    row.update(outcome_status=status, outcome_verification_status=verification,
               market_data_sha256=hashlib.sha256(json.dumps(values).encode()).hexdigest(), notes=". ".join(notes))
    row["outcome_id"] = f"{identifier}-{outcome_digest(row)}"
    return row
