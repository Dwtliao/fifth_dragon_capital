import unittest
from datetime import date, datetime
from decimal import Decimal

from cycle_research import evaluation as ev, market_data, provenance, reporting, sessions
from cycle_research.registry import FORECAST_FIELDS, MARKET_TZ, ROOT, load_sources, read_rows, validate_outcomes

DAY = date(2026, 11, 20)
LEAD = date(2026, 11, 10)
DAY_AFTER = date(2026, 11, 21)
RETRIEVAL = "2027-12-03T20:00:00+00:00"


class TestCycleEvaluation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = ROOT / "data"
        cls.forecasts = read_rows(data / "cycle_forecasts.csv", FORECAST_FIELDS)
        cls.sources = load_sources(ROOT)
        cls.provenance = read_rows(data / "cycle_forecast_provenance.csv", provenance.PROVENANCE_FIELDS)

    def result(self, bars, through, forecast=None, method="turn-v1", lead=LEAD):
        forecast = forecast or self.forecasts[0]
        plan = ev.plan_evaluation(forecast, lead, ev.METHODS[method])
        outcome = ev.evaluate(forecast, plan, bars, max(through, date(2026, 12, 2)), through,
                              method, "synthetic fixture", RETRIEVAL)
        validate_outcomes([outcome], {forecast["forecast_id"]: forecast}, self.sources)
        return outcome

    def fixture(self, minimum=DAY, maximum=None, anchor=DAY):
        bars = {}
        for i, day in enumerate(sessions.between(sessions.shift(anchor, -30), sessions.shift(anchor, 70))):
            x = sessions.POSITIONS[day]
            low = 50 + abs(x - sessions.POSITIONS[minimum]) if minimum else 50 + i
            high = 300 - abs(x - sessions.POSITIONS[maximum]) if maximum else 300 + i
            close = 170 + i
            bars[day] = market_data.Bar(*map(Decimal, (close, high, low, close)))
        return bars

    def test_exchange_sessions_and_intraday_cutoff(self):
        self.assertEqual(sessions.shift(date(2026, 11, 25), 1), date(2026, 11, 27))
        self.assertEqual(sessions.shift(date(2025, 1, 8), 1), date(2025, 1, 10))
        early = date(2026, 11, 27)
        self.assertEqual(sessions.completed_through(early, datetime(2026, 11, 27, 13, 5, tzinfo=MARKET_TZ)), date(2026, 11, 25))
        self.assertEqual(sessions.completed_through(early, datetime(2026, 11, 27, 13, 16, tzinfo=MARKET_TZ)), early)
        with self.assertRaisesRegex(ValueError, "outside the verified"):
            sessions.on_or_after(date(2029, 1, 2))

    def test_window_arithmetic_and_non_session_reference(self):
        self.assertEqual(ev.expand((DAY, DAY), "weeks", 2), (date(2026, 11, 6), date(2026, 12, 4)))
        self.assertEqual(ev.shift_month(date(2028, 1, 31), 1), date(2028, 2, 29))
        self.assertEqual(ev.shift_month(date(2027, 3, 31), -1), date(2027, 2, 28))
        plan = ev.plan_evaluation(self.forecasts[0] | {"projected_date": DAY_AFTER.isoformat()}, LEAD, 5)
        self.assertEqual(plan.target, (DAY_AFTER, DAY_AFTER))
        self.assertEqual(plan.reference, date(2026, 11, 23))
        self.assertEqual(plan.primary, (date(2026, 11, 18), date(2026, 11, 27)))

    def test_day_labeled_explicit_window_controls_matching_and_confirmation(self):
        start, end = date(2026, 11, 19), date(2026, 11, 24)
        forecast = self.forecasts[0] | {"projected_window_start": start.isoformat(), "projected_window_end": end.isoformat()}
        plan = ev.plan_evaluation(forecast, LEAD, 5)
        self.assertEqual(plan.target, (start, end))
        self.assertEqual(plan.reference, DAY)
        self.assertEqual(plan.final_after, sessions.shift(end, 10))
        bars = self.fixture(minimum=end)
        result = self.result(bars, plan.final_after, forecast)
        self.assertEqual(result["actual_turning_point_date"], end.isoformat())
        self.assertEqual((result["calendar_day_error"], result["trading_day_error"]), ("0", "0"))
        self.assertEqual(result["return_5td"], "0.025")
        self.assertNotEqual(result["return_5td"], result["observed_return_5td"])

    def test_confirmation_window_and_returns_prevent_lookahead(self):
        bars = self.fixture()
        early = self.result(bars, sessions.shift(DAY, 4))
        self.assertEqual(early["actual_turning_point_date"], "")
        self.assertEqual(early["return_5td"], "")
        local = self.result(bars, sessions.shift(DAY, 5))
        self.assertEqual(local["outcome_status"], "awaiting_confirmation")
        self.assertEqual(local["outcome_verification_status"], "confirmed_local_turn")
        self.assertEqual(local["confirmation_date"], "2026-11-30")
        self.assertEqual(local["return_5td"], "0.025")
        self.assertEqual(local["observed_return_5td"], "0.025")
        self.assertEqual(local["return_10td"], "")
        final = self.result(bars, sessions.shift(DAY, 10))
        self.assertEqual(final["outcome_status"], "confirmed_hit")
        self.assertEqual((final["calendar_day_error"], final["trading_day_error"]), ("0", "0"))
        self.assertEqual(final["window_finalization_date"], "2026-12-07")

    def test_direction_near_miss_and_ambiguity(self):
        through = sessions.shift(DAY, 10)
        high = self.result(self.fixture(minimum=None, maximum=DAY), through)
        self.assertEqual((high["actual_turning_point_type"], high["outcome_status"]), ("high", "direction_incorrect"))
        later = self.result(self.fixture(minimum=sessions.shift(DAY, 4)), through)
        self.assertEqual((later["trading_day_error"], later["calendar_day_error"], later["outcome_status"]), ("4", "7", "near_miss"))
        tie = self.result(self.fixture(maximum=DAY), through)
        self.assertEqual(tie["outcome_status"], "ambiguous")
        self.assertEqual(tie["actual_turning_point_date"], "")
        miss = self.result(self.fixture(minimum=None), through)
        self.assertEqual(miss["outcome_status"], "miss")

    def test_market_outcome_rejects_rehashed_inconsistent_flags_and_errors(self):
        forecast = self.forecasts[0]
        hit = self.result(self.fixture(), sessions.shift(DAY, 10))
        cases = {
            "direction_correct": "false", "within_forecast_window": "false", "within_secondary_window": "false",
            "calendar_day_error": "1", "trading_day_error": "-1", "absolute_timing_error": "2",
            "actual_turning_point_type": "high",
        }
        for field, value in cases.items():
            with self.subTest(field=field):
                forged = hit | {field: value}
                forged["outcome_id"] = f"SH-001-{ev.outcome_digest(forged)}"
                error = "direction_correct" if field == "actual_turning_point_type" else field
                with self.assertRaisesRegex(ValueError, error):
                    validate_outcomes([forged], {"SH-001": forecast}, self.sources)

    def test_market_outcome_rejects_rehashed_inconsistent_final_status(self):
        forecast = self.forecasts[0]
        through = sessions.shift(DAY, 10)
        for name, bars, wrong_status in (
            ("wrong type can't hit", self.fixture(minimum=None, maximum=DAY), "confirmed_hit"),
            ("primary hit can't be a near miss", self.fixture(), "near_miss"),
            ("secondary-only turn can't hit", self.fixture(minimum=sessions.shift(DAY, 4)), "confirmed_hit"),
            ("correct type can't be wrong direction", self.fixture(), "direction_incorrect"),
        ):
            with self.subTest(name=name):
                forged = self.result(bars, through) | {"outcome_status": wrong_status}
                forged["outcome_id"] = f"SH-001-{ev.outcome_digest(forged)}"
                with self.assertRaisesRegex(ValueError, "outcome status disagrees"):
                    validate_outcomes([forged], {"SH-001": forecast}, self.sources)

    def test_missing_session_and_non_spx_ohlc(self):
        bars = self.fixture()
        del bars[date(2026, 11, 27)]
        result = self.result(bars, sessions.shift(DAY, 10))
        self.assertEqual(result["outcome_status"], "insufficient_data")
        self.assertIn("2026-11-27", result["notes"])
        self.assertEqual(result["return_5td"], "")
        row = dict(instrument="SPY", date=DAY.isoformat(), open="70", high="80", low="60", close="75")
        with self.assertRaisesRegex(ValueError, "SPX index"):
            market_data.bars_from_rows([row], DAY)
        self.assertEqual(market_data.bars_from_rows([row | {"instrument": "SPX", "date": "2026-11-23"}], DAY), {})

    def test_evidence_promotion_leaves_forecast_and_is_cutoff_aware(self):
        row = self.forecasts[0]
        source = self.sources[row["source_id"]]
        entry = next(entry for entry in self.provenance if entry["forecast_id"] == row["forecast_id"])
        upgraded = entry | {"provenance_id": "TEST-E3", "evidence_level": "E3", "evidence_type": "archived_broadcast",
                            "evidence_recorded_at": "2026-12-04T18:00:00Z", "verified_publication_at": "2026-11-18",
                            "publication_verification_status": "verified", "evidence_reference": "synthetic archive"}
        entries = [entry, upgraded]
        provenance.validate_provenance(entries, {row["forecast_id"]: row}, self.sources)
        self.assertEqual(provenance.classify(row, source, entries, date(2026, 12, 2)).eligibility, "provisional")
        self.assertEqual(provenance.classify(row, source, entries, date(2026, 12, 4)).eligibility, "verified_publication")
        self.assertEqual(row["forecast_published_at"], "")
        with self.assertRaisesRegex(ValueError, "does not match"):
            provenance.validate_provenance(entries, {row["forecast_id"]: row | {"expected_turning_point": "high"}}, self.sources)

    def test_report_keeps_e1_timing_out_of_aggregate_and_shows_e2(self):
        outcome = self.result(self.fixture(), sessions.shift(DAY, 10), lead=date(2026, 11, 18))
        report = reporting.render(self.forecasts, self.sources, self.provenance, [outcome], date(2026, 12, 7), 365)
        self.assertIn("candidate prospective | E1", report)
        self.assertIn("2026-11-20 low", report)
        self.assertIn("E2 · timestamped repository record", report)
        self.assertEqual(report.count("Finalized forecasts **n = 0**"), 2)

    def test_report_counts_final_e2_only_in_repository_cohort(self):
        row = self.forecasts[2]
        target, lead = date(2027, 4, 9), date(2026, 12, 2)
        plan = ev.plan_evaluation(row, lead, 5)
        outcome = self.result(self.fixture(minimum=target, anchor=target), plan.final_after, row, lead=lead)
        report = reporting.render(self.forecasts, self.sources, self.provenance, [outcome], plan.final_after, 365)
        repository, publication = report.split("### E3 · Verified original publication", 1)
        self.assertIn("Finalized forecasts **n = 1**", repository)
        self.assertIn("Finalized forecasts **n = 0**", publication)

    def test_aggregate_key_separates_model_versions_and_unspecified_direction(self):
        by_id = {row["forecast_id"]: row for row in self.forecasts}
        directional, unspecified = by_id["SH-001"], by_id["SH-008"]
        self.assertNotEqual(reporting.cohort_key(directional), reporting.cohort_key(unspecified))
        same_version = unspecified | {"model_version": directional["model_version"]}
        self.assertNotEqual(reporting.cohort_key(directional), reporting.cohort_key(same_version))
        same_direction = directional | {"model_version": unspecified["model_version"]}
        self.assertNotEqual(reporting.cohort_key(same_direction), reporting.cohort_key(unspecified))
        self.assertEqual(reporting.cohort_key(by_id["SH-008"]), reporting.cohort_key(by_id["SH-009"]))

    def test_later_failed_refresh_preserves_final_score_and_evidence_lead(self):
        row = self.forecasts[2]
        target, lead = date(2027, 4, 9), date(2026, 12, 2)
        plan = ev.plan_evaluation(row, lead, 5)
        bars = self.fixture(minimum=target, anchor=target)
        final = self.result(bars, plan.final_after, row, lead=lead)
        del bars[target]
        later = sessions.shift(plan.final_after, 1)
        failed = self.result(bars, later, row, lead=lead)
        other_lead = date(2026, 12, 3)
        other = self.result(bars, later, row, lead=other_lead)
        latest, failures = reporting.latest_outcomes([final, failed, other], later)
        self.assertEqual(latest["SH-003", "turn-v1", lead.isoformat()], final)
        self.assertEqual(failures["SH-003", "turn-v1", other_lead.isoformat()], other)
        report = reporting.render(self.forecasts, self.sources, self.provenance, [final, failed, other], later, 365)
        self.assertIn("Finalized forecasts **n = 1**", report)
        self.assertIn("## Failed data refreshes", report)
        self.assertIn(f"2026-12-02 | {later} | Missing 1 required OHLC sessions: 2027-04-09 | {plan.final_after}", report)
