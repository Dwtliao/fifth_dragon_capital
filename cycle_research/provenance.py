"""Prospective evidence tracked separately from frozen forecast content."""

from dataclasses import dataclass
from datetime import date
from hashlib import sha256

from .registry import (
    MARKET_TZ, first_target_day, forecast_evidence_digest, indexed, iso_date, publication_date, require, timestamp,
)

PROVENANCE_FIELDS = """provenance_id forecast_id forecast_sha256 evidence_level evidence_type
evidence_recorded_at verified_publication_at publication_verification_status evidence_reference notes""".split()
TYPES = {"E1": {"dated_chart_screenshot"}, "E2": {"timestamped_repository_record"},
         "E3": {"archived_broadcast", "archived_newsletter", "archived_recording", "timestamped_presentation"}}


@dataclass(frozen=True)
class Provenance:
    level: str
    evidence_type: str
    publication_status: str
    published_at: str
    lead_date: date
    eligibility: str


def provenance_digest(forecast, source):
    payload = f"{forecast_evidence_digest(forecast, source)}\n{forecast['forecast_recorded_at']}"
    return sha256(payload.encode()).hexdigest()


def validate_provenance(rows, forecasts, sources):
    entries = indexed(rows, "provenance_id", """forecast_id forecast_sha256 evidence_level evidence_type
                      evidence_recorded_at publication_verification_status evidence_reference""")
    for identifier, entry in entries.items():
        forecast = forecasts.get(entry["forecast_id"])
        require(forecast, f"{identifier}: unknown forecast")
        source = sources[forecast["source_id"]]
        require(entry["forecast_sha256"] == provenance_digest(forecast, source),
                f"{identifier}: provenance does not match the forecast and archived source")
        level = entry["evidence_level"]
        require(entry["evidence_type"] in TYPES.get(level, set()), f"{identifier}: invalid evidence type for {level}")
        received = timestamp(entry["evidence_recorded_at"])
        registered = timestamp(forecast["forecast_recorded_at"])
        recorded = received.astimezone(MARKET_TZ).date()
        forecast_recorded = registered.astimezone(MARKET_TZ).date()
        as_of, chart = iso_date(forecast["forecast_as_of_date"]), iso_date(source["presentation_date"])
        start = first_target_day(forecast)
        verified = entry["publication_verification_status"] == "verified"
        published = entry["verified_publication_at"]
        require(entry["publication_verification_status"] == ("verified" if level == "E3" else "pending"),
                f"{identifier}: inconsistent publication status")
        require(verified == bool(published), f"{identifier}: verified publication timestamp required only for E3")
        require(received >= registered, f"{identifier}: evidence predates recording")
        if level == "E1":
            require(source["original_filename"] and source["date_acquired"] and chart < start,
                    f"{identifier}: E1 needs an acquired chart dated before the target")
            require(iso_date(source["date_acquired"]) <= recorded, f"{identifier}: evidence predates acquisition")
            if source["original_filename"].startswith("private-archive:/"):
                reference = f"{source['original_filename']}#sha256={source['artifact_sha256']}"
                require(entry["evidence_reference"] == reference, f"{identifier}: E1 must identify the private artifact and its SHA-256")
        elif level == "E2":
            require(forecast_recorded < start and recorded < start,
                    f"{identifier}: E2 needs a repository record available before the target")
        else:
            day = publication_date(published)
            require(max(as_of, chart) <= day < start and day <= recorded,
                    f"{identifier}: E3 needs verified publication of these forecast terms before the target")
    return entries


def classify(forecast, source, entries, as_of):
    available = [row for row in entries if row["forecast_id"] == forecast["forecast_id"]
                 and timestamp(row["evidence_recorded_at"]).astimezone(MARKET_TZ).date() <= as_of]
    level = max((row["evidence_level"] for row in available), default="E0")
    strongest = [row for row in available if row["evidence_level"] == level]
    best = min(strongest, key=lambda row: (
        publication_date(row["verified_publication_at"] or row["evidence_recorded_at"]),
        timestamp(row["evidence_recorded_at"])), default=None)
    classification = forecast["forecast_classification"]
    recorded = timestamp(forecast["forecast_recorded_at"]).astimezone(MARKET_TZ).date()
    published = best["verified_publication_at"] if best else ""
    if level == "E3":
        lead, eligibility = publication_date(published), "verified_publication"
    elif level == "E2":
        lead = timestamp(best["evidence_recorded_at"]).astimezone(MARKET_TZ).date()
        eligibility = "repository_tracking"
    elif level == "E1":
        lead, eligibility = iso_date(source["presentation_date"]), "provisional"
    else:
        lead, eligibility = recorded, "excluded"
    if classification in {"conditional", "retrospective"}:
        eligibility = "excluded"
    return Provenance(level, best["evidence_type"] if best else "no_qualifying_evidence",
                      best["publication_verification_status"] if best else "unverified",
                      published, lead, eligibility)
