import csv
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch

from cycle_research import registry


class TestCycleRegistry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sources = {row["source_id"]: row for row in registry.read_rows(
            registry.ROOT / "sources" / "source_manifest.csv", registry.SOURCE_FIELDS)}
        cls.forecasts = registry.read_rows(registry.ROOT / "data" / "cycle_forecasts.csv", registry.FORECAST_FIELDS)
        cls.outcomes = registry.read_rows(registry.ROOT / "data" / "cycle_forecast_outcomes.csv", registry.OUTCOME_FIELDS)

    def test_committed_register_and_provenance(self):
        counts, added = registry.validate_registry()
        for name, minimum in {"forecasts": 7, "outcomes": 7, "sources": 4, "observations": 18, "parameters": 28}.items():
            self.assertGreaterEqual(counts[name], minimum)
        self.assertEqual(added, 0)
        forecasts = {row["forecast_id"]: row for row in self.forecasts}
        self.assertEqual(forecasts["SH-001"]["forecast_as_of_date"], "2026-11-18")
        self.assertEqual(forecasts["SH-002"]["forecast_as_of_date"], "2026-12-02")
        for identifier, target in (("SH-003", "2027-04-09"), ("SH-004", "2027-11-26")):
            self.assertEqual(forecasts[identifier]["projected_date"], target)
            self.assertEqual(forecasts[identifier]["forecast_classification"], "prospective")

    def test_conditional_group_retains_source_precision(self):
        rows = self.forecasts[4:7]
        self.assertEqual({row["scenario_group_id"] for row in rows}, {"SH-MPC-APR2025"})
        self.assertEqual([row["projected_date"] for row in rows], ["2027-10", "2029-05", "2031-Q4"])
        self.assertTrue(all(not row["anchor_date"] for row in rows))
        self.assertEqual(registry.target_bounds(rows[-1]), (date(2031, 11, 1), date(2031, 12, 31)))
        with self.assertRaisesRegex(ValueError, "require a scenario group"):
            registry.validate_forecasts([rows[0] | {"scenario_group_id": ""}], self.sources)
        with self.assertRaisesRegex(ValueError, "Mismatched scenario group"):
            registry.validate_forecasts([rows[0], rows[1] | {"instrument": "SPY"}], self.sources)

    def test_source_observation_is_preserved_with_sunday_flag(self):
        observations = registry.read_rows(registry.ROOT / "data" / "cycle_observations.csv", registry.OBSERVATION_FIELDS)
        sunday = next(row for row in observations if row["turning_point_date"] == "2024-04-14")
        self.assertEqual(sunday["elapsed_from_previous"], "25")
        self.assertEqual(sunday["verification_status"], "needs_date_verification")

    def test_duplicate_and_malformed_forecasts_are_rejected(self):
        row = self.forecasts[2]
        with self.assertRaisesRegex(ValueError, "duplicate forecast_id"):
            registry.validate_forecasts([row, row], self.sources)
        cases = [({"forecast_recorded_at": "2026-12-02T12:00:00"}, "Missing time zone"),
                 ({"source_id": "UNKNOWN"}, "Missing or mismatched source"),
                 ({"projected_date": "2027-02-30"}, "day is out of range"),
                 ({"cycle_length": "NaN"}, "Invalid number"),
                 ({"cycle_unit": "weeks"}, "supported unit")]
        for change, message in cases:
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, message):
                registry.validate_forecasts([row | change], self.sources)

    def test_window_boundaries_and_precision(self):
        row = self.forecasts[2] | {"projected_window_start": "2027-04-09", "projected_window_end": "2027-04-23"}
        self.assertEqual(registry.first_target_day(row), date(2027, 4, 9))
        self.assertEqual(registry.first_target_day(row | {"projected_date": "2027-04-23"}), date(2027, 4, 9))
        self.assertEqual(registry.first_target_day(row | {"projected_date": "", "date_precision": "window"}), date(2027, 4, 9))
        with self.assertRaisesRegex(ValueError, "must contain"):
            registry.first_target_day(row | {"projected_date": "2027-04-24"})
        with self.assertRaisesRegex(ValueError, "does not match precision"):
            registry.first_target_day(self.forecasts[4] | {"projected_date": "2027-10-01"})

    def test_outcome_verification_gate_and_confirmation_chronology(self):
        for forecast, classification in zip((self.forecasts[0], self.forecasts[1], self.forecasts[4]),
                                            ("unverified", "retrospective", "conditional")):
            forecast = forecast | {"forecast_classification": classification}
            with self.subTest(forecast=forecast["forecast_id"]), self.assertRaisesRegex(ValueError, "lacks eligibility"):
                outcome = self.outcomes[0] | {"forecast_id": forecast["forecast_id"], "outcome_status": "miss"}
                registry.validate_outcomes([outcome], {forecast["forecast_id"]: forecast}, self.sources)
        row, verified_sources = self.verified_forecast(self.forecasts[0], "2026-11-18")
        forecasts = registry.validate_forecasts([row], verified_sources, self.evidence(row, verified_sources))
        outcome = self.outcomes[0] | {"outcome_status": "confirmed_hit", "market_data_source": "fixture",
                                     "actual_turning_point_date": "2026-11-20", "actual_turning_point_type": "low",
                                     "actual_turning_point_price": "100", "confirmation_date": "2026-12-03"}
        with self.assertRaisesRegex(ValueError, "invalid confirmation chronology"):
            registry.validate_outcomes([outcome], forecasts, verified_sources)
        with self.assertRaisesRegex(ValueError, "observed turn predates forecast lead"):
            registry.validate_outcomes([outcome | {"actual_turning_point_date": "2026-11-18",
                                                   "confirmation_date": "2026-11-30"}], forecasts, verified_sources)
        with self.assertRaisesRegex(ValueError, "final scores require the market-data evaluator"):
            registry.validate_outcomes([outcome | {"confirmation_date": "2026-11-30"}], forecasts, verified_sources)

    def verified_forecast(self, row, published):
        source = self.sources[row["source_id"]] | {
            "verification_status": "verified", "original_filename": "test-source.pdf", "date_acquired": "2026-12-02",
        }
        return (row | {"forecast_classification": "prospective", "source_verification_status": "verified",
                       "forecast_published_at": published}, self.sources | {source["source_id"]: source})

    def evidence(self, row, sources):
        return [{"evidence_id": "TEST-E1", "forecast_id": row["forecast_id"],
                 "forecast_sha256": registry.forecast_evidence_digest(row, sources[row["source_id"]]),
                 "published_at": row["forecast_published_at"], "evidence_reference": "test-source.pdf, page 1"}]

    def test_late_verification_requires_matching_evidence_and_source_chronology(self):
        row, sources = self.verified_forecast(self.forecasts[0], "2026-11-18")
        evidence = self.evidence(row, sources)
        with self.assertRaisesRegex(ValueError, "needs evidence"):
            registry.validate_forecasts([row], sources)
        for changes in ({"expected_turning_point": "high"}, {"forecast_published_at": "2026-11-19"}):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, "needs evidence"):
                registry.validate_forecasts([row | changes], sources, evidence)
        for published, message in (("", "requires verified prior publication"), ("2026-11-20", "must precede")):
            changed = row | {"forecast_published_at": published}
            with self.assertRaisesRegex(ValueError, message):
                registry.validate_forecasts([changed], sources, self.evidence(changed, sources))
        changed = row | {"source_id": "SH-SRC-004"}
        changed, sources = self.verified_forecast(changed, "2026-11-18")
        with self.assertRaisesRegex(ValueError, "Publication predates"):
            registry.validate_forecasts([changed], sources, self.evidence(changed, sources))

    def test_verified_manifest_requires_artifact_and_acquisition_date(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            shutil.copytree(registry.ROOT / "sources", root / "sources")
            path = root / "sources" / "source_manifest.csv"
            source = self.sources["SH-SRC-001"] | {"verification_status": "verified", "date_acquired": "", "original_filename": ""}
            for changes in ({"date_acquired": "2026-12-02"}, {"original_filename": "test-source.pdf"}):
                with path.open("w", newline="") as stream:
                    writer = csv.DictWriter(stream, fieldnames=registry.SOURCE_FIELDS)
                    writer.writeheader()
                    writer.writerow(source | changes)
                with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, "acquisition date and an artifact"):
                    registry.load_sources(root)

    def test_final_scoring_waits_for_window_month_and_quarter_end(self):
        row = self.forecasts[2]
        outcome = self.outcomes[2] | {"outcome_status": "miss", "market_data_source": "fixture"}
        cases = (
            ("window", "", "2027-04-09", "2027-04-23", "2027-04-09", "2027-04-23"),
            ("month", "2028-02", "", "", "2028-02-01", "2028-02-29"),
            ("quarter", "2027-Q4", "", "", "2027-10-01", "2027-12-31"),
            ("day", "2027-04-09", "", "", "2027-04-08", "2027-04-09"),
        )
        for precision, target, start, end, early, last in cases:
            forecast, sources = self.verified_forecast(row | {
                "date_precision": precision, "projected_date": target, "projected_window_start": start,
                "projected_window_end": end,
            }, "")
            forecasts = registry.validate_forecasts([forecast], sources, self.evidence(forecast, sources))
            with self.subTest(precision=precision):
                with self.assertRaisesRegex(ValueError, "scoring predates target end"):
                    registry.validate_outcomes([outcome | {"evaluation_date": early}], forecasts, sources)
                with self.assertRaisesRegex(ValueError, "final scores require the market-data evaluator"):
                    registry.validate_outcomes([outcome | {"evaluation_date": last}], forecasts, sources)

    def test_revision_forks_are_rejected_but_linear_revisions_are_valid(self):
        original = self.forecasts[2]
        first = original | {"forecast_id": "TEST-001", "supersedes_forecast_id": original["forecast_id"]}
        second = first | {"forecast_id": "TEST-002"}
        with self.assertRaisesRegex(ValueError, "already superseded"):
            registry.validate_forecasts([original, first, second], self.sources)
        registry.validate_forecasts([original, first, second | {"supersedes_forecast_id": first["forecast_id"]}], self.sources)

    def test_import_rejects_clock_rollback_without_changing_recording_times(self):
        original = self.forecasts[2]
        incoming = original | {"forecast_id": "TEST-001", "forecast_recorded_at": ""}
        with patch.object(registry, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 12, 1, tzinfo=timezone.utc)
            with self.assertRaisesRegex(ValueError, "Clock is behind"):
                registry.new_forecasts([original], [incoming])
            self.assertEqual(registry.new_forecasts([original], [original]), [])

    def test_cli_dry_run_and_concurrent_writers(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            shutil.copytree(registry.ROOT, root / "cycle_research")
            (root / "morning_brief").mkdir()
            shutil.copy2(registry.ROOT.parent / "morning_brief" / "event_dates.py", root / "morning_brief")
            (root / "scripts").mkdir()
            script = root / "scripts" / "update_cycle_forecasts.py"
            shutil.copy2(registry.ROOT.parent / "scripts" / script.name, script)
            path = root / "cycle_research" / "data" / "cycle_forecasts.csv"
            original = path.read_bytes()
            commands = []
            for number in (1, 2):
                batch = root / f"batch-{number}.csv"
                with batch.open("w", newline="") as stream:
                    writer = csv.DictWriter(stream, fieldnames=registry.FORECAST_FIELDS)
                    writer.writeheader()
                    writer.writerow(self.forecasts[2] | {"forecast_id": f"TEST-00{number}",
                                                        "forecast_recorded_at": "", "projected_date": "2099-04-10"})
                commands.append([sys.executable, str(script), "--forecasts", str(batch)])

            result = subprocess.run([*commands[0], "--dry-run"], capture_output=True, text=True, check=True, timeout=10)
            self.assertIn("1 forecasts rows would be appended", result.stderr)
            self.assertEqual(path.read_bytes(), original)

            with subprocess.Popen(commands[0], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as first:
                second = subprocess.run(commands[1], capture_output=True, text=True, check=True, timeout=10)
                _, error = first.communicate(timeout=10)
                self.assertEqual(first.returncode, 0, error)
            self.assertIn("1 forecasts rows appended", second.stderr)
            self.assertTrue(path.read_bytes().startswith(original))
            appended = registry.read_rows(path, registry.FORECAST_FIELDS)[-2:]
            self.assertEqual({row["forecast_id"] for row in appended}, {"TEST-001", "TEST-002"})

    def test_evidence_and_outcome_batches_preserve_existing_records(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            shutil.copytree(registry.ROOT / "data", root / "data")
            shutil.copytree(registry.ROOT / "sources", root / "sources")
            row = self.forecasts[2]
            item = self.evidence(row, self.sources)[0]
            for name, record, field in (
                ("evidence", item, "evidence_reference"),
                ("outcomes", self.outcomes[2] | {"outcome_id": "TEST-O1"}, "notes"),
            ):
                self.assertEqual(registry.validate_registry(root, [record], register=name, write=True)[1], 1)
                self.assertEqual(registry.validate_registry(root, [record], register=name, write=True)[1], 0)
                with self.assertRaisesRegex(ValueError, "immutable record differs"):
                    registry.validate_registry(root, [record | {field: "changed"}], register=name, write=True)

    def test_revision_import_is_append_only_atomic_and_idempotent(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for folder in ("data", "sources"):
                shutil.copytree(registry.ROOT / folder, root / folder)
            path = root / "data" / "cycle_forecasts.csv"
            original = path.read_bytes()
            prior = self.forecasts[2]
            revision = prior | {"forecast_id": "TEST-001", "supersedes_forecast_id": prior["forecast_id"],
                                "forecast_recorded_at": "", "projected_date": "2099-04-10"}
            self.assertEqual(registry.validate_registry(root, [revision])[1], 1)
            self.assertEqual(path.read_bytes(), original)
            bad = revision | {"forecast_id": "TEST-002", "supersedes_forecast_id": "unknown"}
            with self.assertRaisesRegex(ValueError, "earlier registry row"):
                registry.validate_registry(root, [revision, bad], write=True)
            self.assertEqual(path.read_bytes(), original)
            with self.assertRaisesRegex(ValueError, "leave forecast_recorded_at blank"):
                registry.validate_registry(root, [revision | {"forecast_recorded_at": prior["forecast_recorded_at"]}], write=True)
            self.assertEqual(registry.validate_registry(root, [revision], write=True)[1], 1)
            updated = path.read_bytes()
            self.assertTrue(updated.startswith(original))
            self.assertEqual(registry.validate_registry(root, [revision], write=True)[1], 0)
            with self.assertRaisesRegex(ValueError, "immutable record differs"):
                registry.validate_registry(root, [revision | {"projected_date": "2099-04-11"}], write=True)
            self.assertEqual(path.read_bytes(), updated)

    def test_csv_header_and_column_count_are_checked(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "data.csv"
            path.write_text("wrong,header\n")
            with self.assertRaisesRegex(ValueError, "unexpected CSV header"):
                registry.read_rows(path, ["id", "value"])
            path.write_text("id,value\n1,2,3\n")
            with self.assertRaisesRegex(ValueError, "wrong number of columns"):
                registry.read_rows(path, ["id", "value"])
