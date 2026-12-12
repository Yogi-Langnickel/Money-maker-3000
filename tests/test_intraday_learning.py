import csv
import io
import json
import unittest
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from money_maker_3000.intraday_learning import (
    CSV_COLUMNS,
    IntradayLearningError,
    fit_sessions,
    parse_session,
)


NY = ZoneInfo("America/New_York")
UTC = timezone.utc
MINUTE = timedelta(minutes=1)


def session_rows(day, *, early=False, base=100, pattern=None, early_spike=False):
    opens = datetime.combine(day, time(9, 30), tzinfo=NY).astimezone(UTC)
    closes = datetime.combine(day, time(13 if early else 16), tzinfo=NY).astimezone(UTC)
    expected = (closes - opens) // MINUTE
    rows = []
    for index in range(expected):
        start = opens + index * MINUTE
        close = base
        if (pattern, index) in ((0, expected - 2), (1, expected - 16)):
            close += 4
        if early_spike and index == 0:
            close += 10
        rows.append([
            "SPY", day.isoformat(), start.astimezone(NY).isoformat(), start.isoformat(),
            (start + MINUTE).isoformat(), str(base), str(max(base, close) + 1),
            str(base - 1), str(close), str(index + 1),
        ])
    return opens, closes, rows


def encoded(rows, header=CSV_COLUMNS):
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return output.getvalue().encode("ascii")


def parsed(day, **options):
    opens, closes, rows = session_rows(day, **options)
    return parse_session(encoded(rows), day.isoformat(), opens, closes)


class IntradaySessionTests(unittest.TestCase):
    def test_grid_aggregation_precise_ohlcv(self):
        day = date(2026, 12, 7)
        opens, closes, rows = session_rows(day)
        rows[0][5:9] = ["100.1001", "101.2333", "99.0109", "100.0009"]
        rows[14][5:9] = ["101.0033", "111.0209", "95.0007", "103.00"]
        rows[15][9] = "1000.25001"
        session = parse_session(encoded(rows), day.isoformat(), opens, closes)
        self.assertEqual(len(session.one_minute), 390)
        self.assertEqual(len(session.fifteen_minute), 26)
        first, following = session.fifteen_minute[:2]
        self.assertEqual(first.start_utc, opens)
        self.assertEqual(first.end_utc, following.start_utc)
        self.assertEqual(first.end_utc, opens + 15 * MINUTE)
        self.assertEqual(session.one_minute[-1].end_utc, closes)
        self.assertEqual(session.fifteen_minute[-1].end_utc, closes)
        self.assertEqual(
            (first.open, first.high, first.low, first.close, first.volume),
            (Decimal("100.1001"), Decimal("111.0209"), Decimal("95.0007"), Decimal("103.00"), Decimal(120)),
        )
        self.assertEqual(following.volume, Decimal("1000.25001") + sum(range(17, 31)))

    def test_daylight_offset_and_early_close_use_supplied_calendar(self):
        for day, hour, early, minutes, derived in (
            (date(2026, 7, 2), 13, False, 390, 26),
            (date(2026, 11, 27), 14, True, 210, 14),
        ):
            with self.subTest(day=day):
                opens, closes, rows = session_rows(day, early=early)
                session = parse_session(encoded(rows), day.isoformat(), opens, closes)
                self.assertEqual(opens.hour, hour)
                self.assertEqual((len(session.one_minute), len(session.fifteen_minute)), (minutes, derived))
                self.assertEqual(session.fifteen_minute[-1].end_utc, closes)

    def test_incomplete_overlapping_and_contaminated_input(self):
        day = date(2026, 12, 7)
        opens, closes, rows = session_rows(day)
        cases = [
            ("missing-opening", rows[1:]),
            ("missing-final", rows[:-1]),
            ("missing-middle", rows[:15] + rows[16:]),
            ("duplicate-minute", rows[:15] + [rows[14]] + rows[16:]),
            ("disordered-minute", rows[:15] + [rows[16], rows[15]] + rows[17:]),
            ("extra-after-close", rows + [rows[-1]]),
            ("mixed-session", rows[:20] + [rows[20][:1] + ["2026-12-08"] + rows[20][2:]] + rows[21:]),
            ("mixed-symbol", [["QQQ", *rows[0][1:]]] + rows[1:]),
        ]
        for name, batch in cases:
            with self.subTest(name=name), self.assertRaisesRegex(IntradayLearningError, r"^intraday-"):
                parse_session(encoded(batch), day.isoformat(), opens, closes)

    def test_timestamp_cannot_spoof_equivalent_instant_or_session_bounds(self):
        day = date(2026, 12, 7)
        opens, closes, rows = session_rows(day)
        for index, value in (
            (2, "2026-12-07T10:30:00-04:00"),
            (2, "2026-12-07T09:30:00-04:60"),
            (3, "2026-12-07T09:30:00-05:00"),
            (3, "2026-12-07T14:30:00"),
            (4, "2026-12-07T14:32:00Z"),
        ):
            with self.subTest(index=index, value=value), self.assertRaisesRegex(IntradayLearningError, "timestamp|grid"):
                contaminated = rows[0].copy()
                contaminated[index] = value
                parse_session(encoded([contaminated, *rows[1:]]), day.isoformat(), opens, closes)
        for opening, closing in (
            (opens.replace(tzinfo=None), closes), (opens + MINUTE, closes),
            (opens, closes - 15 * MINUTE), (opens, closes + timedelta(days=1)),
        ):
            with self.subTest(opening=opening, closing=closing):
                with self.assertRaisesRegex(IntradayLearningError, "session-bounds"):
                    parse_session(encoded(rows), day.isoformat(), opening, closing)

    def test_rejects_invalid_header_and_ohlcv(self):
        day = date(2026, 12, 7)
        opens, closes, rows = session_rows(day)
        with self.assertRaisesRegex(IntradayLearningError, "csv-header"):
            parse_session(encoded(rows, (*CSV_COLUMNS, "account_id")), day.isoformat(), opens, closes)
        with self.assertRaisesRegex(IntradayLearningError, "csv-header"):
            parse_session(encoded(rows, (*CSV_COLUMNS[:-1], "volume_shares")), day.isoformat(), opens, closes)
        for index, value, reason in (
            (5, "NaN", "ohlc"), (6, "Infinity", "ohlc"), (6, "0", "ohlc"),
            (7, "1e10", "ohlc"), (8, "1000.50", "ohlc"),
            (9, "-1", "volume"), (9, "NaN", "volume"), (9, "1000000000000001", "volume"),
        ):
            with self.subTest(index=index, value=value), self.assertRaisesRegex(IntradayLearningError, reason):
                invalid = rows[0].copy()
                invalid[index] = value
                parse_session(encoded([invalid, *rows[1:]]), day.isoformat(), opens, closes)


class IntradayFitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        origin = date(2026, 1, 5)
        # Synthetic calendar only. Production intake supplies verified exchange membership.
        cls.dates = [day for offset in range(112) if (day := origin + timedelta(days=offset)).weekday() < 5]
        cls.sessions = [
            parsed(day, base=100 + index % 12, pattern=index % 3)
            for index, day in enumerate(cls.dates)
        ]

    def test_empty_and_short_history_withhold_models_and_metrics(self):
        for length in (0, 2, 72):
            with self.subTest(length=length):
                report = fit_sessions(self.sessions[:length])
                self.assertEqual(report["status"], "insufficient-history")
                self.assertEqual(report["sessionCount"], length)
                self.assertEqual(report["intervals"]["1m"]["barCount"], length * 390)
                self.assertEqual(report["intervals"]["15m"]["barCount"], length * 26)
                self.assertEqual(report["unlabeledTailCount"], min(length, 5))
                for interval in report["intervals"].values():
                    self.assertIsNone(interval["model"])
                    self.assertIsNone(interval["holdoutBrier"])

    def test_rejects_reverse_or_duplicate_sessions(self):
        for batch in (self.sessions[:2][::-1], [self.sessions[0], self.sessions[0]]):
            with self.subTest(), self.assertRaisesRegex(IntradayLearningError, "session-order"):
                fit_sessions(batch)

    def test_same_session_labels_and_distinct_interval_fit(self):
        report = fit_sessions(self.sessions)
        self.assertEqual(report["status"], "fitted")
        self.assertEqual(report["purgedEndpointCount"], 10)
        self.assertEqual(report["unlabeledTailCount"], 5)
        self.assertEqual(report["intervals"]["1m"]["observationCount"], len(self.sessions))
        self.assertEqual(report["intervals"]["15m"]["observationCount"], len(self.sessions))
        self.assertEqual([split["count"] for split in report["splits"].values()], [43, 11, 11])
        self.assertEqual(report["splits"]["train"]["lastLabelDate"], self.dates[47].isoformat())
        self.assertEqual(report["splits"]["validation"]["firstFeatureDate"], self.dates[48].isoformat())
        self.assertEqual(report["splits"]["validation"]["lastLabelDate"], self.dates[63].isoformat())
        self.assertEqual(report["splits"]["holdout"]["firstFeatureDate"], self.dates[64].isoformat())
        self.assertEqual(report["splits"]["holdout"]["lastLabelDate"], self.dates[-1].isoformat())
        minute, quarter_hour = [report["intervals"][key] for key in ("1m", "15m")]
        self.assertEqual(minute["baselineHoldoutBrier"], quarter_hour["baselineHoldoutBrier"])
        self.assertNotEqual(minute["model"]["states"], quarter_hour["model"]["states"])
        self.assertFalse(minute["constantTrainingFeature"])
        self.assertFalse(minute["oneClassTraining"])
        self.assertIn("recovery-observed", minute["sparseTrainingStates"])
        self.assertFalse(report["boundary"]["researchReady"])
        self.assertEqual(report["boundary"]["candidateIntent"], "skip")
        json.dumps(report, allow_nan=False)

    def test_holdout_outcomes_do_not_change_fitting_and_first_bar_is_outside_windows(self):
        original = fit_sessions(self.sessions)
        first = parsed(self.dates[0], base=100, pattern=0, early_spike=True)
        early_spike = fit_sessions([first, *self.sessions[1:]])
        self.assertEqual(original, early_spike)
        replacement = parsed(self.dates[-1], base=90, pattern=2)
        changed = fit_sessions([*self.sessions[:-1], replacement])
        for key in ("1m", "15m"):
            self.assertEqual(original["intervals"][key]["model"], changed["intervals"][key]["model"])
            self.assertEqual(original["intervals"][key]["validationBrier"], changed["intervals"][key]["validationBrier"])
        self.assertNotEqual(original["splits"]["holdout"]["positives"], changed["splits"]["holdout"]["positives"])

    def test_one_class_and_constant_features_are_reported(self):
        sessions = [parsed(day, base=100 + index) for index, day in enumerate(self.dates[:73])]
        report = fit_sessions(sessions)
        self.assertEqual(report["status"], "fitted")
        for interval in report["intervals"].values():
            self.assertTrue(interval["oneClassTraining"])
            self.assertTrue(interval["constantTrainingFeature"])
            self.assertEqual(interval["holdoutBrier"], interval["baselineHoldoutBrier"])


if __name__ == "__main__":
    unittest.main()
