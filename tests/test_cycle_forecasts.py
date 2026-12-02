import shutil
import tempfile
import unittest
from datetime import date
from pathlib import Path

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
        self.assertTrue(all(not row["anchor_date"] and not row["projected_window_start"] for row in rows))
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
        row = self.forecasts[0]
        verified_sources = self.sources | {row["source_id"]: self.sources[row["source_id"]] | {"verification_status": "verified"}}
        row = row | {"forecast_classification": "prospective", "source_verification_status": "verified",
                     "forecast_published_at": ""}
        with self.assertRaisesRegex(ValueError, "requires verified prior publication"):
            registry.validate_forecasts([row], verified_sources)
        with self.assertRaisesRegex(ValueError, "must precede"):
            registry.validate_forecasts([row | {"forecast_published_at": "2026-11-20"}], verified_sources)
        forecasts = registry.validate_forecasts([row | {"forecast_published_at": "2026-11-18"}], verified_sources)
        outcome = self.outcomes[0] | {"outcome_status": "confirmed_hit", "market_data_source": "fixture",
                                     "actual_turning_point_date": "2026-11-20", "actual_turning_point_type": "low",
                                     "actual_turning_point_price": "100", "confirmation_date": "2026-12-03"}
        with self.assertRaisesRegex(ValueError, "invalid confirmation chronology"):
            registry.validate_outcomes([outcome], forecasts, verified_sources)
        with self.assertRaisesRegex(ValueError, "observed turn predates forecast lead"):
            registry.validate_outcomes([outcome | {"actual_turning_point_date": "2026-11-18",
                                                   "confirmation_date": "2026-11-30"}], forecasts, verified_sources)
        registry.validate_outcomes([outcome | {"confirmation_date": "2026-11-30"}], forecasts, verified_sources)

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
