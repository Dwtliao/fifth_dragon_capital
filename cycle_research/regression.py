"""Reproduce the printed spreadsheet regressions: Y = intercept + coefficient * cumulative X.

The fits use selected historical turning points and cumulative time, so an in-sample R-squared
is evidence of reproduction only, not of predictive skill.
"""

import math
from dataclasses import dataclass
from datetime import date, timedelta

from . import sessions
from .registry import ROOT, iso_date, read_rows, require

INPUT_FIELDS = """fit_id source_id model_version source_row row_type turning_point_printed turning_point_date
turning_point_label increment_printed increment_class x_printed y_printed reported_fitted reported_residual
reported_interval reported_cumulative projected_date_printed notes""".split()
REPORTED_FIELDS = "fit_id source_id statistic printed_value notes".split()

LONG = (math.sqrt(5) - 1) / 2
SHORT = 1 - LONG
INCREMENTS = {"start": 0.0, "unit": 1.0, "short": SHORT, "long": LONG}
EPS = 1e-9
DISPLAY_TOLERANCE = 5e-6  # X and increments print to at most six decimals, some to five
LEVELS = (0.80, 0.95)
SUNDAY, FRIDAY_OFFSET = 6, 5

# Phase 1 parameter register ids and the printed statistic each one transcribes.
REGISTER_MAP = {
    "SH-P-001": ("SH-FIT-001", "observations"), "SH-P-002": ("SH-FIT-001", "degrees_of_freedom"),
    "SH-P-003": ("SH-FIT-001", "constant"), "SH-P-004": ("SH-FIT-001", "x_coefficient"),
    "SH-P-005": ("SH-FIT-001", "standard_error_of_coefficient"),
    "SH-P-006": ("SH-FIT-001", "standard_error_of_y_estimate"), "SH-P-007": ("SH-FIT-001", "r_squared"),
    "SH-P-008": ("SH-FIT-003", "observations"), "SH-P-009": ("SH-FIT-003", "degrees_of_freedom"),
    "SH-P-010": ("SH-FIT-003", "constant"), "SH-P-011": ("SH-FIT-003", "x_coefficient"),
    "SH-P-012": ("SH-FIT-003", "standard_error_of_coefficient"),
    "SH-P-013": ("SH-FIT-003", "standard_error_of_y_estimate"), "SH-P-014": ("SH-FIT-003", "r_squared"),
    "SH-P-015": ("SH-FIT-003", "deviation_to_cycle_length"), "SH-P-016": ("SH-FIT-003", "short_increment_duration"),
    "SH-P-017": ("SH-FIT-003", "long_increment_duration"),
}


def places(text):
    return len(text.partition(".")[2])


def within(printed, value):
    """Compare at the printed precision: half a unit in the last printed digit."""
    return abs(float(printed) - value) <= 0.5 * 10 ** -places(printed) + EPS


def round_half_up(value):
    return math.floor(value + 0.5)


@dataclass(frozen=True)
class Fit:
    n: int
    df: int
    mean_x: float
    sxx: float
    intercept: float
    slope: float
    slope_se: float
    residual_se: float
    r_squared: float
    adjusted_r_squared: float
    fitted: tuple
    residuals: tuple  # predicted minus actual, the sheet's convention

    def predict(self, x):
        return self.intercept + self.slope * x


def ols(x, y):
    """Ordinary least squares with an intercept."""
    require(len(x) == len(y) and len(x) >= 3, "A fit needs at least three paired observations")
    n = len(x)
    mean_x, mean_y = sum(x) / n, sum(y) / n
    sxx = sum((v - mean_x) ** 2 for v in x)
    require(sxx > 0, "X values are constant")
    slope = sum((a - mean_x) * (b - mean_y) for a, b in zip(x, y)) / sxx
    intercept = mean_y - slope * mean_x
    fitted = tuple(intercept + slope * v for v in x)
    residuals = tuple(f - b for f, b in zip(fitted, y))
    ssr = sum(r * r for r in residuals)
    syy = sum((b - mean_y) ** 2 for b in y)
    residual_se = math.sqrt(ssr / (n - 2))
    r_squared = 1 - ssr / syy if syy else 1.0
    adjusted = 1 - (1 - r_squared) * (n - 1) / (n - 2)
    return Fit(n, n - 2, mean_x, sxx, intercept, slope, residual_se / math.sqrt(sxx), residual_se,
               r_squared, adjusted, fitted, residuals)


def _beta_fraction(a, b, x):
    tiny = 1e-300
    c, d = 1.0, 1.0 - (a + b) * x / (a + 1)
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 500):
        for term in (m * (b - m) * x / ((a - 1 + 2 * m) * (a + 2 * m)),
                     -(a + m) * (a + b + m) * x / ((a + 2 * m) * (a + 1 + 2 * m))):
            d = 1.0 + term * d
            c = 1.0 + term / c
            d = 1.0 / (d if abs(d) > tiny else tiny)
            c = c if abs(c) > tiny else tiny
            delta = d * c
            h *= delta
        if abs(delta - 1.0) < 1e-15:
            break
    return h


def _regularized_beta(a, b, x):
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x))
    if x < (a + 1) / (a + b + 2):
        return front * _beta_fraction(a, b, x) / a
    return 1 - front * _beta_fraction(b, a, 1 - x) / b


def t_cdf(t, df):
    tail = 0.5 * _regularized_beta(df / 2, 0.5, df / (df + t * t))
    return 1 - tail if t >= 0 else tail


def t_quantile(probability, df):
    require(0.5 < probability < 1 and df >= 1, "Quantile needs 0.5 < p < 1 and positive degrees of freedom")
    low, high = 0.0, 1e6
    for _ in range(200):
        middle = (low + high) / 2
        low, high = (middle, high) if t_cdf(middle, df) < probability else (low, middle)
    return (low + high) / 2


def prediction_interval(fit, x, level):
    """Interval for one new observation at X. It assumes independent normal errors and a fixed model."""
    half = t_quantile((1 + level) / 2, fit.df) * fit.residual_se * math.sqrt(
        1 + 1 / fit.n + (x - fit.mean_x) ** 2 / fit.sxx)
    center = fit.predict(x)
    return center - half, center + half


def load_inputs(root=ROOT):
    data = root / "data"
    inputs, reported = {}, {}
    for row in read_rows(data / "cycle_regression_inputs.csv", INPUT_FIELDS):
        inputs.setdefault(row["fit_id"], []).append(row)
    for row in read_rows(data / "cycle_regression_reported.csv", REPORTED_FIELDS):
        fit_id, statistic = row["fit_id"], row["statistic"]
        statistics = reported.setdefault(fit_id, {})
        require(statistic not in statistics, f"{fit_id}: duplicate printed statistic {statistic}")
        statistics[statistic] = row
    require(set(inputs) == set(reported), "Every fit needs inputs and printed statistics")
    for fit_id, rows in inputs.items():
        validate_rows(fit_id, rows)
    return dict(sorted(inputs.items())), reported


def exact_x(rows):
    values, total = [], 0.0
    for row in rows:
        total += INCREMENTS[row["increment_class"]]
        values.append(total)
    return values


def validate_rows(fit_id, rows):
    require([int(row["source_row"]) for row in rows] == list(range(1, len(rows) + 1)), f"{fit_id}: rows out of order")
    kinds = [row["row_type"] for row in rows]
    count = kinds.count("fitted")
    require(kinds == ["fitted"] * count + ["projection"] * (len(rows) - count) and count >= 3,
            f"{fit_id}: fitted rows must precede projection rows")
    require(rows[0]["increment_class"] == "start", f"{fit_id}: first row must start the cumulative X")
    for row, x in zip(rows, exact_x(rows)):
        label = f"{fit_id} row {row['source_row']}"
        require(row["increment_class"] in INCREMENTS and (row["increment_class"] == "start") == (row["source_row"] == "1"),
                f"{label}: invalid increment class")
        if row["increment_printed"]:
            require(abs(float(row["increment_printed"]) - INCREMENTS[row["increment_class"]]) <= DISPLAY_TOLERANCE,
                    f"{label}: printed increment disagrees")
        require(abs(float(row["x_printed"]) - x) <= DISPLAY_TOLERANCE, f"{label}: printed X disagrees with the cumulative increments")
        if row["row_type"] == "fitted":
            iso_date(row["turning_point_date"])
            require(row["y_printed"] and row["reported_residual"], f"{label}: fitted row needs Y and residual")
        else:
            require(not row["y_printed"] and row["projected_date_printed"], f"{label}: projection row needs a printed date only")


@dataclass(frozen=True)
class Reproduction:
    fit_id: str
    rows: list
    fitted_rows: list
    projection_rows: list
    x: list
    y: list
    fit: Fit
    printed_fit: Fit  # the same data with X exactly as displayed


def reproduce(fit_id, rows):
    fitted = [row for row in rows if row["row_type"] == "fitted"]
    x_exact = exact_x(rows)
    y = [float(row["y_printed"]) for row in fitted]
    x_printed = [float(row["x_printed"]) for row in fitted]
    return Reproduction(fit_id, rows, fitted, rows[len(fitted):], x_exact, y,
                        ols(x_exact[:len(fitted)], y), ols(x_printed, y))


def statistic_values(fit):
    return {"constant": fit.intercept, "standard_error_of_y_estimate": fit.residual_se, "r_squared": fit.r_squared,
            "observations": fit.n, "degrees_of_freedom": fit.df, "x_coefficient": fit.slope,
            "standard_error_of_coefficient": fit.slope_se, "deviation_to_cycle_length": 100 * fit.residual_se / fit.slope,
            "long_increment_duration": fit.slope * LONG, "short_increment_duration": fit.slope * SHORT}


def compare_statistics(result, reported):
    values = statistic_values(result.fit)
    return [(name, row["printed_value"], values[name], within(row["printed_value"], values[name]))
            for name, row in reported.items()]


def compare_rows(result):
    """Printed fitted values, residuals and cumulative index against the reproduction."""
    comparisons = []
    for row, x in zip(result.rows, result.x):
        fitted = result.fit.predict(x)
        entry = {"row": int(row["source_row"]), "fitted": (row["reported_fitted"], fitted),
                 "cumulative": (row["reported_cumulative"], result.fit.slope * x)}
        if row["row_type"] == "fitted":
            entry["residual"] = (row["reported_residual"], fitted - float(row["y_printed"]))
        comparisons.append(entry)
    return comparisons


def week_index(day, start_weekday):
    """Whole weeks since an arbitrary Monday-aligned epoch, with weeks beginning on start_weekday."""
    return (day - timedelta(days=(day.weekday() - start_weekday) % 7)).toordinal() // 7


def weekdays_between(first, last):
    return sum((first + timedelta(days=i)).weekday() < 5 for i in range(1, (last - first).days + 1))


GAP_CONVENTIONS = {
    "daily": {"exchange sessions": lambda a, b: sessions.POSITIONS[b] - sessions.POSITIONS[a],
              "weekdays, no holidays": weekdays_between},
    "weekly": {"calendar days / 7, rounded": lambda a, b: round_half_up((b - a).days / 7),
               "calendar days / 7, floored": lambda a, b: (b - a).days // 7,
               "Monday-start week index": lambda a, b: week_index(b, 0) - week_index(a, 0),
               "Sunday-start week index": lambda a, b: week_index(b, SUNDAY) - week_index(a, SUNDAY)},
}


def fit_kind(fit_id):
    return "weekly" if fit_id == "SH-FIT-003" else "daily"


def gap_conventions(result):
    """For each date-counting convention, the fitted rows whose index gap disagrees with the printed Y gap."""
    days = [iso_date(row["turning_point_date"]) for row in result.fitted_rows]
    printed = [int(b - a) for a, b in zip(result.y, result.y[1:])]
    outcome = {}
    for name, count in GAP_CONVENTIONS[fit_kind(result.fit_id)].items():
        computed = [count(a, b) for a, b in zip(days, days[1:])]
        outcome[name] = [index + 2 for index, (p, c) in enumerate(zip(printed, computed)) if p != c]
    return outcome


def offset_date(kind, first, steps):
    """Date `steps` after the first turning point: exchange sessions (daily) or the Friday of a Sunday-start week (weekly)."""
    if kind == "daily":
        return sessions.shift(sessions.on_or_after(first), steps)
    return first - timedelta(days=(first.weekday() - SUNDAY) % 7) + timedelta(weeks=steps, days=FRIDAY_OFFSET)


def project_dates(result):
    """Map each projected index to a date under nearest, floor and ceiling offsets from the first turning point."""
    first = iso_date(result.fitted_rows[0]["turning_point_date"])
    origin = result.y[0]
    rounding = {"nearest": round_half_up, "floor": math.floor, "ceiling": math.ceil}
    rows = []
    for row, x in zip(result.projection_rows, result.x[len(result.fitted_rows):]):
        offset = result.fit.predict(x) - origin
        printed = row["projected_date_printed"]
        dates = {}
        for name, convert in rounding.items():
            dates[name] = offset_date(fit_kind(result.fit_id), first, convert(offset))
        intervals = {level: prediction_interval(result.fit, x, level) for level in LEVELS}
        rows.append({"row": int(row["source_row"]), "x": x, "offset": offset, "printed": printed, "dates": dates,
                     "intervals": intervals})
    return rows


def printed_date(text):
    return date(2000 + int(text[-2:]), ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
                .index(text[3:6]) + 1, int(text[:2]))


def compare_register(root, results):
    """Phase 1 parameter transcriptions against the reproduction, at the register's precision."""
    parameters = {row["parameter_id"]: row for row in read_rows(
        root / "data" / "cycle_model_parameters.csv",
        "parameter_id analyst model_id model_version parameter_set parameter value unit source_id notes".split())}
    comparisons = []
    for parameter_id, (fit_id, statistic) in REGISTER_MAP.items():
        value = parameters[parameter_id]["value"]
        reproduced = statistic_values(results[fit_id].fit)[statistic]
        comparisons.append((parameter_id, fit_id, statistic, value, reproduced, within(value, reproduced)))
    return comparisons
