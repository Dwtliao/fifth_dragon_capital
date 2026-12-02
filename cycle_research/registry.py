"""Validate the cycle research registers and ingest immutable forecast rows."""

import csv
import fcntl
import hashlib
import json
import os
import re
import stat
import tempfile
from calendar import monthrange
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
FORECAST_FIELDS = """forecast_id analyst model_id model_version instrument instrument_type
forecast_published_at forecast_recorded_at forecast_as_of_date anchor_date cycle_length
cycle_unit cycle_classification projected_date projected_window_start projected_window_end
date_precision expected_turning_point scenario_group_id scenario_condition forecast_classification
source_id source_url source_verification_status supersedes_forecast_id notes""".split()
OUTCOME_FIELDS = """outcome_id forecast_id evaluation_date evaluation_method_version
actual_turning_point_date actual_turning_point_type actual_turning_point_price calendar_day_error
trading_day_error absolute_timing_error within_forecast_window direction_correct return_5td
return_10td return_20td return_40td return_60td maximum_favorable_excursion
maximum_adverse_excursion confirmation_date outcome_status market_data_source notes
outcome_verification_status within_secondary_window market_as_of market_data_retrieved_at
market_data_sha256 calendar_version window_finalization_date projected_reference_session evaluation_lead_date
observed_return_5td observed_return_10td observed_return_20td observed_return_40td observed_return_60td
observed_maximum_favorable_excursion observed_maximum_adverse_excursion""".split()
SOURCE_FIELDS = """source_id analyst presentation_date chart_title original_filename artifact_sha256 source_url
date_acquired forecast_dates_shown verification_status transcription_notes""".split()
EVIDENCE_FIELDS = """evidence_id forecast_id forecast_sha256 published_at evidence_reference""".split()
OBSERVATION_FIELDS = """observation_id analyst model_id model_version instrument turning_point_date
turning_point_type elapsed_from_previous elapsed_unit source_id verification_status notes""".split()
PARAMETER_FIELDS = """parameter_id analyst model_id model_version parameter_set parameter value unit
source_id notes""".split()

FORECAST_CLASSES = {"prospective", "retrospective", "conditional", "internally_generated", "unverified"}
SOURCE_STATUSES = {"pending_source_attachment", "attached_unverified", "verified"}
UNITS = {"trading_days", "calendar_days", "calendar_weeks", "calendar_months"}
TURNS = {"high", "low", "trend_change"}
SCORED = {"confirmed_hit", "near_miss", "miss", "direction_incorrect", "ambiguous"}
OUTCOME_STATUSES = SCORED | {"pending", "awaiting_confirmation", "insufficient_data",
                             "excluded_from_prospective_scoring"}
MARKET_TZ = ZoneInfo("America/New_York")


def read_rows(path, fields):
    with path.open(encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file, strict=True)
        if reader.fieldnames != fields:
            raise ValueError(f"{path.name}: unexpected CSV header")
        rows = []
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f"{path.name}:{reader.line_num}: wrong number of columns")
            rows.append(row)
    return rows


def require(condition, message):
    if not condition:
        raise ValueError(message)


def indexed(rows, key, required):
    result = {}
    for row in rows:
        identifier = row[key]
        require(identifier and identifier not in result, f"Missing or duplicate {key}: {identifier!r}")
        for field in required.split():
            require(row[field].strip(), f"{identifier}: missing {field}")
        result[identifier] = row
    return result


def iso_date(value):
    parsed = date.fromisoformat(value)
    require(parsed.isoformat() == value, f"Expected YYYY-MM-DD, got {value!r}")
    return parsed


def timestamp(value):
    require("T" in value, f"Expected ISO timestamp with time zone, got {value!r}")
    parsed = datetime.fromisoformat(value)
    require(parsed.tzinfo is not None, f"Missing time zone in {value!r}")
    return parsed


def publication_date(value):
    return timestamp(value).astimezone(MARKET_TZ).date() if "T" in value else iso_date(value)


def number(value):
    try:
        parsed = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError(f"Invalid number: {value!r}") from exc
    require(parsed.is_finite(), f"Invalid number: {value!r}")
    return parsed


def target_bounds(row):
    """Return the inclusive target bounds while preserving the source label."""
    target = row["projected_date"]
    start, end = row["projected_window_start"], row["projected_window_end"]
    precision = row["date_precision"]
    explicit = None
    if start or end:
        explicit = iso_date(start), iso_date(end)
        require(explicit[0] <= explicit[1], "Forecast window ends before it starts")
    if precision == "window":
        require(explicit and not target, "Range-only forecast needs both bounds and no projected_date")
        return explicit
    if precision == "day":
        day = iso_date(target)
        require(not explicit or explicit[0] <= day <= explicit[1], "Explicit window must contain the day-level target")
        return explicit or (day, day)
    if precision == "month" and re.fullmatch(r"\d{4}-\d{2}", target):
        first = iso_date(f"{target}-01")
        last_month = first.month
    elif precision == "quarter" and (match := re.fullmatch(r"(\d{4})-Q([1-4])", target)):
        year, quarter = map(int, match.groups())
        first = date(year, 3 * (quarter - 1) + 1, 1)
        last_month = first.month + 2
    else:
        raise ValueError(f"Target {target!r} does not match precision {precision!r}")
    last = date(first.year, last_month, monthrange(first.year, last_month)[1])
    require(not explicit or first <= explicit[0] <= explicit[1] <= last,
            "Explicit window must fall within the stated month or quarter")
    return explicit or (first, last)


def first_target_day(row):
    return target_bounds(row)[0]


def forecast_evidence_digest(row, source):
    """Bind an evidence entry to a forecast version and its archived source."""
    excluded = {"forecast_recorded_at", "forecast_published_at", "source_verification_status", "notes"}
    content = [row[field] for field in FORECAST_FIELDS if field not in excluded]
    fields = ["source_id", "presentation_date", "original_filename", "source_url", "date_acquired"]
    if source.get("artifact_sha256"):
        fields.insert(3, "artifact_sha256")
    artifact = [source[field] for field in fields]
    return hashlib.sha256(json.dumps([content, artifact], ensure_ascii=False).encode("utf-8")).hexdigest()


def evidence_key(row, source):
    published = row["forecast_published_at"]
    return row["forecast_id"], forecast_evidence_digest(row, source), published


def validate_evidence(rows, forecasts):
    entries = indexed(rows, "evidence_id", "forecast_id forecast_sha256 evidence_reference")
    keys = set()
    for identifier, row in entries.items():
        require(row["forecast_id"] in forecasts, f"{identifier}: unknown forecast")
        require(re.fullmatch(r"[0-9a-f]{64}", row["forecast_sha256"]), f"{identifier}: invalid forecast digest")
        if row["published_at"]:
            publication_date(row["published_at"])
        key = row["forecast_id"], row["forecast_sha256"], row["published_at"]
        require(key not in keys, f"{identifier}: duplicate forecast evidence")
        keys.add(key)
    return keys


def validate_forecasts(rows, sources, evidence=()):
    forecasts = indexed(rows, "forecast_id", """analyst model_id model_version instrument
                        instrument_type forecast_recorded_at forecast_as_of_date date_precision
                        expected_turning_point forecast_classification source_id source_verification_status""")
    preceding = {}
    groups = {}
    superseded = set()
    source_evidence = validate_evidence(evidence, forecasts)
    for identifier, row in forecasts.items():
        try:
            source = sources.get(row["source_id"])
            require(source and source["analyst"] == row["analyst"], "Missing or mismatched source")
            require(row["source_verification_status"] in SOURCE_STATUSES, "Invalid source status")
            require(not row["source_url"] or row["source_url"] == source["source_url"],
                    "Forecast URL differs from manifest")
            classification = row["forecast_classification"]
            require(classification in FORECAST_CLASSES, "Invalid forecast classification")
            require(row["expected_turning_point"] in TURNS, "Invalid turning-point type")
            start = first_target_day(row)
            recorded = timestamp(row["forecast_recorded_at"])
            as_of = iso_date(row["forecast_as_of_date"])
            recorded_day = recorded.astimezone(MARKET_TZ).date()
            published = row["forecast_published_at"]
            require(as_of <= recorded_day, "As-of date comes after recording")
            if published:
                require(publication_date(published) <= recorded_day, "Publication comes after recording")
                if "T" in published:
                    require(timestamp(published) <= recorded, "Publication comes after recording")
            verified = row["source_verification_status"] == "verified"
            if verified:
                require(source["verification_status"] == "verified", "Forecast source is not verified in the manifest")
                require(evidence_key(row, source) in source_evidence, "Verified forecast needs evidence for this version and publication date")
                if published:
                    require(max(as_of, iso_date(source["presentation_date"])) <= publication_date(published),
                            "Publication predates the forecast as-of date or its source")
                    require(publication_date(published) <= iso_date(source["date_acquired"]),
                            "Publication comes after source acquisition")
            if classification in {"prospective", "internally_generated"}:
                require(as_of < start and (not published or publication_date(published) < start),
                        "Prospective forecast must precede the target period")
                require(recorded_day < start or (
                    classification == "prospective" and published
                    and verified
                ), "Late recording requires verified prior publication")
            if row["anchor_date"]:
                require(iso_date(row["anchor_date"]) <= as_of, "Anchor comes after the as-of date")
            if row["cycle_length"] or row["cycle_unit"]:
                require(row["cycle_unit"] in UNITS and number(row["cycle_length"]) > 0,
                        "Cycle length needs a positive value and supported unit")

            group, condition = row["scenario_group_id"], row["scenario_condition"]
            require(bool(group) == bool(condition) == (classification == "conditional"),
                    "Conditional forecasts require a scenario group and condition")
            identity = tuple(row[field] for field in ("analyst", "model_id", "instrument"))
            if group:
                require(groups.setdefault(group, identity) == identity, "Mismatched scenario group")

            replaces = row["supersedes_forecast_id"]
            if replaces:
                prior = preceding.get(replaces)
                require(prior, "Revision must reference an earlier registry row")
                require(replaces not in superseded, "Forecast already superseded; revise the latest version")
                superseded.add(replaces)
                require(identity == tuple(prior[field] for field in ("analyst", "model_id", "instrument")),
                        "Revision must keep the original analyst, model and instrument")
                require(recorded >= timestamp(prior["forecast_recorded_at"]), "Revision predates original recording")
                require(as_of >= iso_date(prior["forecast_as_of_date"]), "Revision predates original as-of date")
            preceding[identifier] = row
        except ValueError as exc:
            raise ValueError(f"{identifier}: {exc}") from exc
    return forecasts


def validate_outcomes(rows, forecasts, sources):
    outcomes = indexed(rows, "outcome_id", "forecast_id evaluation_date evaluation_method_version outcome_status")
    for identifier, row in outcomes.items():
        forecast = forecasts.get(row["forecast_id"])
        require(forecast, f"{identifier}: unknown forecast")
        status = row["outcome_status"]
        require(status in OUTCOME_STATUSES, f"{identifier}: invalid outcome status")
        evaluated = iso_date(row["evaluation_date"])
        recorded = timestamp(forecast["forecast_recorded_at"]).astimezone(MARKET_TZ).date()
        require(recorded <= evaluated, f"{identifier}: evaluation predates recording")
        actual, confirmation = row["actual_turning_point_date"], row["confirmation_date"]
        if actual:
            require(iso_date(actual) <= evaluated, f"{identifier}: turning point comes after evaluation")
        if confirmation:
            require(actual and iso_date(actual) < iso_date(confirmation) <= evaluated,
                    f"{identifier}: invalid confirmation chronology")
        if row["actual_turning_point_type"]:
            require(row["actual_turning_point_type"] in TURNS, f"{identifier}: invalid actual turn type")
        for field in ("within_forecast_window", "direction_correct", "within_secondary_window"):
            require(row[field] in {"", "true", "false"}, f"{identifier}: invalid {field}")
        for field in ("calendar_day_error", "trading_day_error", "absolute_timing_error"):
            if row[field]:
                require(re.fullmatch(r"-?\d+", row[field]), f"{identifier}: {field} must be an integer")
        if row["absolute_timing_error"]:
            require(int(row["absolute_timing_error"]) >= 0, f"{identifier}: negative absolute timing error")
        for field in ("actual_turning_point_price", "return_5td", "return_10td", "return_20td", "return_40td",
                      "return_60td", "maximum_favorable_excursion", "maximum_adverse_excursion",
                      *(field for field in OUTCOME_FIELDS if field.startswith("observed_"))):
            if row[field]:
                number(row[field])
        if row["evaluation_method_version"].startswith("turn-v1"):
            validate_market_outcome(row, forecast, evaluated)
            continue
        if status in SCORED:
            classification = forecast["forecast_classification"]
            source = sources[forecast["source_id"]]
            require(classification == "internally_generated" or (
                classification == "prospective"
                and forecast["source_verification_status"] == source["verification_status"] == "verified"
            ), f"{identifier}: forecast lacks eligibility for prospective scoring")
            require(row["market_data_source"], f"{identifier}: missing market data source")
            require(evaluated >= target_bounds(forecast)[1], f"{identifier}: scoring predates target end")
            published = forecast["forecast_published_at"]
            issued = publication_date(published) if classification == "prospective" and published else recorded
            if actual:
                require(iso_date(actual) > issued, f"{identifier}: observed turn predates forecast lead")
            if status in {"confirmed_hit", "near_miss", "direction_incorrect"}:
                require(confirmation and row["actual_turning_point_type"] and row["actual_turning_point_price"],
                        f"{identifier}: scored turn requires a confirmed date, type and price")
            # Final scores require verified sessions and completed OHLC coverage.
            raise ValueError(f"{identifier}: final scores require the market-data evaluator")
    return outcomes


def validate_market_outcome(row, forecast, evaluated):
    from .evaluation import METHODS, match_fields, matched_status, outcome_digest, plan_evaluation
    from .sessions import CALENDAR_VERSION, POSITIONS, shift

    identifier = row["outcome_id"]
    method = row["evaluation_method_version"]
    require(method in METHODS and row["calendar_version"] == CALENDAR_VERSION,
            f"{identifier}: unknown evaluation method or calendar")
    through = iso_date(row["market_as_of"])
    final_after = iso_date(row["window_finalization_date"])
    lead = iso_date(row["evaluation_lead_date"])
    plan = plan_evaluation(forecast, lead, METHODS[method])
    require(through in POSITIONS and final_after in POSITIONS and through <= evaluated,
            f"{identifier}: invalid evaluation session chronology")
    require(final_after == plan.final_after, f"{identifier}: incorrect evaluation finalization date")
    require(row["projected_reference_session"] == (plan.reference.isoformat() if plan.reference else ""),
            f"{identifier}: incorrect projected reference session")
    require(row["market_data_source"] and re.fullmatch(r"[0-9a-f]{64}", row["market_data_sha256"]),
            f"{identifier}: missing market data provenance")
    require(timestamp(row["market_data_retrieved_at"]).astimezone(MARKET_TZ).date() >= evaluated,
            f"{identifier}: retrieval predates evaluation date")
    require(identifier == f"{row['forecast_id']}-{outcome_digest(row)}", f"{identifier}: invalid outcome digest")
    status, verification = row["outcome_status"], row["outcome_verification_status"]
    actual, confirmation = row["actual_turning_point_date"], row["confirmation_date"]
    if actual:
        turn, actual_type = iso_date(actual), row["actual_turning_point_type"]
        require(confirmation and turn in plan.candidates and shift(turn, METHODS[method]) == iso_date(confirmation) <= through
                and actual_type in {"high", "low"} and row["actual_turning_point_price"] and number(row["actual_turning_point_price"]) > 0,
                f"{identifier}: invalid confirmed turn")
        fields = match_fields(plan, forecast["expected_turning_point"], actual_type, turn)
        for field, value in fields.items():
            require(row[field] == value, f"{identifier}: inconsistent {field}")
        if status in SCORED:
            require(status == matched_status(fields), f"{identifier}: outcome status disagrees with the confirmed turn")
    else:
        for field in ("actual_turning_point_type", "actual_turning_point_price", "calendar_day_error", "trading_day_error",
                      "absolute_timing_error", "direction_correct"):
            require(not row[field], f"{identifier}: {field} requires a confirmed turn")
        window_flag = "false" if status == "miss" else ""
        for field in ("within_forecast_window", "within_secondary_window"):
            require(row[field] == window_flag, f"{identifier}: inconsistent {field} without a confirmed turn")
    if status in SCORED:
        require(through >= final_after and verification == "verified_full_window",
                f"{identifier}: final outcome requires complete evaluation window")
        require(bool(actual) == (status in {"confirmed_hit", "near_miss", "direction_incorrect"}),
                f"{identifier}: inconsistent confirmed turn")
    elif status == "awaiting_confirmation":
        require(through < final_after and verification == ("confirmed_local_turn" if actual else "awaiting_window_completion"),
                f"{identifier}: inconsistent provisional outcome")
    else:
        require(status == "insufficient_data" and verification == "incomplete_ohlc" and not actual,
                f"{identifier}: inconsistent market-data status")


def load_sources(root):
    sources = indexed(read_rows(root / "sources" / "source_manifest.csv", SOURCE_FIELDS), "source_id",
                      "analyst presentation_date chart_title verification_status")
    for identifier, source in sources.items():
        presented = iso_date(source["presentation_date"])
        acquired = source["date_acquired"]
        if acquired:
            require(iso_date(acquired) >= presented, f"{identifier}: acquisition predates the source")
        require(source["verification_status"] in SOURCE_STATUSES, f"{identifier}: invalid source status")
        digest = source["artifact_sha256"]
        if digest or source["original_filename"].startswith("private-archive:/"):
            require(re.fullmatch(r"[0-9a-f]{64}", digest), f"{identifier}: invalid or missing artifact SHA-256")
        if source["verification_status"] == "verified":
            require(acquired and (source["original_filename"].strip() or source["source_url"].strip()),
                    f"{identifier}: verified source needs an acquisition date and an artifact reference")
    return sources


def validate_registry(root=ROOT, incoming=(), *, write=False, register="forecasts", evaluated=False):
    """Validate all registers and append the selected batch under one directory lock."""
    from .provenance import PROVENANCE_FIELDS

    data = root / "data"
    registers = {
        "forecasts": (data / "cycle_forecasts.csv", FORECAST_FIELDS),
        "outcomes": (data / "cycle_forecast_outcomes.csv", OUTCOME_FIELDS),
        "evidence": (data / "cycle_forecast_evidence.csv", EVIDENCE_FIELDS),
        "provenance": (data / "cycle_forecast_provenance.csv", PROVENANCE_FIELDS),
    }
    # Lock the directory inode so concurrent writers share a lock after replacing a CSV.
    directory = os.open(data, os.O_RDONLY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX if incoming else fcntl.LOCK_SH)
        sources = load_sources(root)
        rows = {name: read_rows(path, fields) for name, (path, fields) in registers.items()}
        path, fields = registers[register]
        if register == "forecasts":
            additions = new_forecasts(rows[register], incoming) if incoming else []
        else:
            if register == "outcomes":
                require(evaluated or not any(row["evaluation_method_version"].startswith("turn-v1") for row in incoming),
                        "Market-data outcomes must be generated by the evaluator")
                if evaluated:
                    # A retry of the same evaluation retains its first retrieval timestamp.
                    retrieval = {row["outcome_id"]: row["market_data_retrieved_at"] for row in rows[register]}
                    incoming = [row | {"market_data_retrieved_at": retrieval.get(row["outcome_id"], row["market_data_retrieved_at"])}
                                for row in incoming]
            additions = new_rows(rows[register], incoming, fields[0])
        rows[register].extend(additions)
        counts = review_data(data, sources, **rows)
        if write and additions:
            append_rows(path, fields, additions, directory)
        return counts, len(additions)
    finally:
        os.close(directory)


def review_data(data, sources, forecasts, outcomes, evidence, provenance):
    from .provenance import validate_provenance

    forecasts = validate_forecasts(forecasts, sources, evidence)
    outcomes = validate_outcomes(outcomes, forecasts, sources)
    provenance = validate_provenance(provenance, forecasts, sources)
    observations = indexed(read_rows(data / "cycle_observations.csv", OBSERVATION_FIELDS), "observation_id",
                           "analyst model_id model_version instrument turning_point_date turning_point_type source_id verification_status")
    parameters = indexed(read_rows(data / "cycle_model_parameters.csv", PARAMETER_FIELDS), "parameter_id",
                         "analyst model_id model_version parameter_set parameter value unit source_id")
    for identifier, row in observations.items():
        iso_date(row["turning_point_date"])
        require(row["turning_point_type"] in TURNS, f"{identifier}: invalid observation turn type")
        if row["elapsed_from_previous"] or row["elapsed_unit"]:
            require(row["elapsed_unit"] in UNITS and number(row["elapsed_from_previous"]) > 0,
                    f"{identifier}: invalid reported interval")
    for row in parameters.values():
        number(row["value"])
    for row in (*observations.values(), *parameters.values()):
        source = sources.get(row["source_id"])
        require(source and source["analyst"] == row["analyst"], f"{row['source_id']}: missing or mismatched source")
    return {"forecasts": len(forecasts), "outcomes": len(outcomes), "sources": len(sources),
            "observations": len(observations), "parameters": len(parameters), "evidence": len(evidence),
            "provenance": len(provenance)}


def new_forecasts(original, incoming):
    existing = {row["forecast_id"]: row for row in original}
    seen = indexed(incoming, "forecast_id", "")
    recorded = datetime.now(timezone.utc).isoformat(timespec="seconds")
    additions = []
    for identifier, row in seen.items():
        if prior := existing.get(identifier):
            candidate = row | {"forecast_recorded_at": row["forecast_recorded_at"] or prior["forecast_recorded_at"]}
            require(candidate == prior, f"{identifier}: immutable record differs; use a new revision ID")
            continue
        require(not row["forecast_recorded_at"], f"{identifier}: leave forecast_recorded_at blank for new forecasts")
        additions.append(row | {"forecast_recorded_at": recorded})
    if additions and original:
        latest = max(timestamp(row["forecast_recorded_at"]) for row in original)
        require(timestamp(recorded) >= latest, "Clock is behind the latest recorded forecast")
    return additions


def new_rows(original, incoming, key):
    existing = {row[key]: row for row in original}
    additions = []
    for identifier, row in indexed(incoming, key, "").items():
        if identifier in existing:
            require(row == existing[identifier], f"{identifier}: immutable record differs; use a new ID")
        else:
            additions.append(row)
    return additions


def append_rows(path, fields, rows, directory):
    original = path.read_bytes()
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            file.write(original)
            if not original.endswith(b"\n"):
                file.write(b"\n")
        with temporary.open("a", encoding="utf-8", newline="") as file:
            csv.DictWriter(file, fieldnames=fields, lineterminator="\n").writerows(rows)
            file.flush()
            os.fsync(file.fileno())
        temporary.chmod(stat.S_IMODE(path.stat().st_mode))
        temporary.replace(path)
        os.fsync(directory)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
