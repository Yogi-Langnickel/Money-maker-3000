import copy
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from money_maker_3000 import etoro_spy_intraday_capture as candidate
from money_maker_3000 import feed_collection as collector
from money_maker_3000 import intraday_morning as morning


UTC = timezone.utc
CAPTURE_TIME = datetime(2026, 12, 11, 22, 20, tzinfo=UTC)
CUTOFF = CAPTURE_TIME + timedelta(minutes=10)
OPEN = datetime(2026, 12, 11, 14, 30, tzinfo=UTC)
FIXTURE_RETENTION = {
    "source": "etoro", "status": "approved", "retentionAllowed": True, "researchAllowed": True,
    "evidence": "Synthetic test attestation", "authorizationBasis": "customer-attestation",
    "activeCustomer": True,
}


def response(interval, count):
    minutes = 1 if interval == "OneMinute" else 15
    bars = [
        {
            "instrumentID": 3000, "fromDate": morning.stamp(OPEN + timedelta(minutes=minutes * index)),
            "open": 100, "high": 101, "low": 99, "close": 100, "volume": Decimal("1.5"),
        }
        for index in reversed(range(count))
    ]
    return {
        "interval": interval,
        "candles": [{
            "instrumentId": 3000, "candles": bars, "rangeOpen": 100, "rangeClose": 100,
            "rangeHigh": 101, "rangeLow": 99, "volume": 600,
        }],
    }


def private_json(path, value):
    path.write_text(json.dumps(value))
    path.chmod(0o600)


class CaptureTimingTests(unittest.TestCase):
    def test_normal_window_has_priority_and_following_morning_can_recover(self):
        for now, cutoff, mode in (
            (CAPTURE_TIME, CUTOFF, "scheduled-window"),
            (CUTOFF - timedelta(microseconds=1), CUTOFF, "scheduled-window"),
            (CUTOFF, CUTOFF, "scheduled-recovery"),
            (CUTOFF + timedelta(hours=9), CUTOFF, "scheduled-recovery"),
            (CAPTURE_TIME + timedelta(days=1) - timedelta(minutes=1), CUTOFF, "scheduled-recovery"),
            (CAPTURE_TIME + timedelta(days=1), CUTOFF + timedelta(days=1), "scheduled-window"),
        ):
            with self.subTest(now=now):
                self.assertEqual(candidate._cutoff(now, None, True), (cutoff, mode))
        for now in (CAPTURE_TIME - timedelta(microseconds=1), CUTOFF, CUTOFF + timedelta(hours=9)):
            with self.subTest(default=now), self.assertRaisesRegex(morning.MorningError, "outside-morning"):
                candidate._cutoff(now, None, False)

    def test_melbourne_fall_back_uses_a_strict_24_hour_elapsed_limit(self):
        due = datetime(2026, 4, 4, 9, 30, tzinfo=morning.MELBOURNE)
        deadline = datetime(2026, 4, 5, 8, 30, tzinfo=morning.MELBOURNE)
        just_before = deadline - timedelta(microseconds=1)
        due_utc = due.astimezone(UTC)
        self.assertEqual(candidate._cutoff(just_before, None, True), (due_utc, "scheduled-recovery"))
        self.assertEqual(candidate._cutoff(just_before, due, False), (due_utc, "manual-as-of"))
        for now in (deadline, deadline + timedelta(microseconds=1)):
            with self.subTest(now=now):
                with self.assertRaisesRegex(morning.MorningError, "recovery-cutoff-out-of-window"):
                    candidate._cutoff(now, None, True)
                with self.assertRaisesRegex(morning.MorningError, "historical-capture-out-of-window"):
                    candidate._cutoff(now, due, False)
        next_window = datetime(2026, 4, 5, 9, 20, tzinfo=morning.MELBOURNE)
        next_due = (next_window + timedelta(minutes=10)).astimezone(UTC)
        self.assertEqual(candidate._cutoff(next_window, None, True), (next_due, "scheduled-window"))

    def test_melbourne_spring_forward_still_uses_latest_due_cutoff_before_window(self):
        due = datetime(2026, 10, 3, 9, 30, tzinfo=morning.MELBOURNE).astimezone(UTC)
        wake = datetime(2026, 10, 4, 9, 19, tzinfo=morning.MELBOURNE)
        self.assertEqual(wake.astimezone(UTC) - due, timedelta(hours=22, minutes=49))
        self.assertEqual(candidate._cutoff(wake, None, True), (due, "scheduled-recovery"))

    def test_manual_as_of_keeps_controls_and_cannot_combine_with_recovery(self):
        now = CUTOFF + timedelta(hours=23, minutes=59)
        self.assertEqual(candidate._cutoff(now, CUTOFF, False), (CUTOFF, "manual-as-of"))
        with self.assertRaisesRegex(morning.MorningError, "historical-capture-out-of-window"):
            candidate._cutoff(now, now + timedelta(seconds=1), False)
        with self.assertRaisesRegex(morning.MorningError, "conflicting-capture-time-modes"):
            candidate._cutoff(now, CUTOFF, True)

    def test_cli_passes_recovery_and_manual_modes_without_combining_them(self):
        config = "/fixture/config.json"
        with patch.object(candidate, "capture", return_value={"status": "market-closed"}) as run, patch("builtins.print"):
            self.assertEqual(candidate.main(["--config", config]), 0)
            run.assert_called_once_with(config, as_of=None, recover_after_cutoff=False)
            run.reset_mock()
            self.assertEqual(candidate.main(["--config", config, "--recover-after-cutoff"]), 0)
            run.assert_called_once_with(config, as_of=None, recover_after_cutoff=True)
            run.reset_mock()
            self.assertEqual(candidate.main(["--config", config, "--as-of", morning.stamp(CUTOFF)]), 0)
            run.assert_called_once_with(config, as_of=CUTOFF, recover_after_cutoff=False)
            run.reset_mock()
            with patch("sys.stderr"), self.assertRaises(SystemExit) as error:
                candidate.main(["--config", config, "--recover-after-cutoff", "--as-of", morning.stamp(CUTOFF)])
            self.assertEqual(error.exception.code, 2)
            run.assert_not_called()

    def test_template_opts_in_without_changing_the_daily_timer(self):
        template = Path(__file__).resolve().parents[1] / "docs/intraday-morning-capture-launchd.plist.template"
        plist = plistlib.loads(template.read_bytes())
        self.assertEqual(plist["Label"], "com.yogi.money-maker.spy-intraday-candidate-capture")
        self.assertEqual(plist["StartCalendarInterval"], {"Hour": 9, "Minute": 20})
        self.assertEqual(plist["ProgramArguments"].count("--recover-after-cutoff"), 1)
        self.assertNotIn("--as-of", plist["ProgramArguments"])
        for timer in ("RunAtLoad", "StartInterval", "KeepAlive"):
            self.assertNotIn(timer, plist)


class ReaderModeTests(unittest.TestCase):
    def test_exact_json_controls_unrepresentable_decimal_exponents(self):
        raw = b'{"value":1e9999999999999999999999999}'
        with self.assertRaisesRegex(collector.CollectionError, "^invalid-json$"):
            collector._json(raw, exact_decimals=True)

    def test_intraday_reader_get_is_exact_and_budgeted(self):
        response_mock = MagicMock()
        response_mock.__enter__.return_value = response_mock
        response_mock.headers = {}
        payloads = [
            b'{"value":100.00000000000000001}',
            b'{"value":100.00000000000000002}',
        ]
        response_mock.read.side_effect = payloads
        opener = MagicMock()
        opener.open.return_value = response_mock
        profile = Path("mock-profile")
        get_profile = patch.object(collector, "_private_read", return_value=(
            b"ETORO_API_KEY=fixture-only-api\nETORO_USER_KEY=fixture-only-user\n"
        ))
        with get_profile as profile_read, patch.object(collector.urllib.request, "build_opener", return_value=opener), patch.object(collector.time, "sleep"):
            with self.assertRaisesRegex(collector.CollectionError, "conflicting-reader-modes"):
                collector.EtoroReader(profile, daily=True, spy_intraday=True)
            profile_read.assert_not_called()
            reader = collector.EtoroReader(profile, spy_intraday=True)
            one, fifteen = collector.SPY_INTRADAY_PATHS
            blocked_paths = (
                one.replace("3000", "3001"), one.replace("1000", "999"), one + "?foo=1", fifteen + "/",
                "/market-data/search", "/market-data/instruments/3000/history/candles/desc/OneDay/1000",
                "/data/instruments/3000/candles", "/trading/info/demo/portfolio",
            )
            for path in blocked_paths:
                with self.subTest(path=path), self.assertRaisesRegex(collector.CollectionError, "endpoint-not-allowlisted"):
                    reader.get(path)
            with self.assertRaisesRegex(collector.CollectionError, "query-not-allowlisted"):
                reader.get(one, {})
            default_reader = collector.EtoroReader(profile)
            daily_reader = collector.EtoroReader(profile, daily=True)
            for existing in (default_reader, daily_reader):
                with self.assertRaisesRegex(collector.CollectionError, "endpoint-not-allowlisted"):
                    existing.get(one)
            opener.open.assert_not_called()
            prices = []
            for path, raw in zip((one, fifteen), payloads, strict=True):
                prices.append(reader.get(path)["value"])
                self.assertEqual(reader.last_response_sha256, sha256(raw).hexdigest())
                request = opener.open.call_args.args[0]
                self.assertEqual(request.get_method(), "GET")
                self.assertEqual(request.full_url, "https://public-api.etoro.com/api/v1" + path)
            with self.assertRaisesRegex(collector.CollectionError, "request-budget"):
                reader.get(fifteen)
            self.assertEqual(reader.request_count, 2)
            self.assertEqual(prices, [Decimal("100.00000000000000001"), Decimal("100.00000000000000002")])
            self.assertNotEqual(*prices)


class CandidateCaptureTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(dir=Path(tempfile.gettempdir()).resolve())
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)
        self.archive = self.root / "archive"
        self.archive.mkdir(mode=0o700)
        self.learner_inbox = self.root / "learner-inbox"
        self.learner_inbox.mkdir(mode=0o700)
        self.config_path = self.root / "config.json"
        self.calendar_path = self.root / "calendar.json"
        self.profile_path = self.root / "profile"
        self.calendar = {
            "version": morning.CALENDAR_VERSION, "timezone": "America/New_York",
            "reference": "Synthetic fixture calendar",
            "firstDate": "2026-12-10", "lastDate": "2026-12-14", "closedDates": [],
            "sessions": [
                {"date": day, "opensAtUtc": day + "T14:30:00Z", "closesAtUtc": day + "T21:00:00Z"}
                for day in ("2026-12-10", "2026-12-11", "2026-12-14")
            ],
        }
        self.config = {
            "version": candidate.VERSION, "source": dict(candidate.SOURCE),
            "retention": dict(FIXTURE_RETENTION), "profilePath": str(self.profile_path),
            "calendarPath": str(self.calendar_path), "archivePath": str(self.archive),
            "learnerInboxPath": str(self.learner_inbox),
        }
        private_json(self.calendar_path, self.calendar)
        private_json(self.config_path, self.config)

    def fetch(self, *, responses=None, now=CAPTURE_TIME, as_of=None, recover_after_cutoff=False):
        reader = MagicMock()
        queued = iter(responses if responses is not None else [response("OneMinute", 390), response("FifteenMinutes", 26)])

        def get(_path):
            payload = next(queued)
            if isinstance(payload, Exception):
                raise payload
            reader.last_response_sha256 = sha256(json.dumps(payload, default=str).encode()).hexdigest()
            return payload

        reader.get.side_effect = get
        factory = MagicMock(return_value=reader)
        result = candidate.capture(str(self.config_path), as_of=as_of, recover_after_cutoff=recover_after_cutoff,
                                   clock=lambda: now, reader_factory=factory)
        return result, reader, factory

    def test_complete_archive_reuse_and_revisions(self):
        first, reader, factory = self.fetch()
        factory.assert_called_once_with(self.profile_path, spy_intraday=True)
        self.assertEqual([item.args[0] for item in reader.get.call_args_list], list(collector.SPY_INTRADAY_PATHS))
        self.assertEqual(first["status"], "candidate-captured")
        self.assertEqual(first["captureMode"], "scheduled-window")
        self.assertEqual(first["archiveAction"], "created")
        self.assertEqual(first["coverage"]["OneMinute"]["expectedCoreBars"], 390)
        self.assertEqual(first["coverage"]["FifteenMinutes"]["expectedCoreBars"], 26)
        self.assertEqual(first["crossCheck"], {
            "alignedNative15mBars": 26, "exactOhlcMatches": 26, "exactReportedVolumeMatches": 0,
        })
        self.assertEqual(first["boundary"]["learnerEligibility"], "unqualified")
        self.assertFalse(first["retrievedAfterCutoff"])
        records = list(self.archive.glob("candidate-*.json"))
        self.assertEqual(len(records), 1)
        original = records[0].read_bytes()
        stored = json.loads(original)
        self.assertEqual(stored["content"]["sourceBars"]["OneMinute"][0]["fromDate"], morning.stamp(OPEN))
        self.assertEqual(records[0].stat().st_mode & 0o777, 0o600)
        retried, _, _ = self.fetch(now=CAPTURE_TIME + timedelta(minutes=1))
        self.assertEqual(retried["archiveAction"], "reused")
        self.assertEqual(first["firstObservedAtUtc"], retried["firstObservedAtUtc"])
        self.assertGreater(retried["retrievedAtUtc"], first["retrievedAtUtc"])
        self.assertEqual(first["receiptSha256"], retried["receiptSha256"])
        self.assertEqual(records[0].read_bytes(), original)
        revised_minute = response("OneMinute", 390)
        revised_minute["candles"][0]["candles"][0]["volume"] = Decimal("2.0")
        revised, _, _ = self.fetch(responses=[revised_minute, response("FifteenMinutes", 26)])
        self.assertEqual(revised["archiveAction"], "created")
        self.assertNotEqual(first["contentSha256"], revised["contentSha256"])
        self.assertEqual(len(list(self.archive.glob("candidate-*.json"))), 2)
        self.assertFalse(list(self.learner_inbox.iterdir()))

    def test_comparison_and_archive_preserve_small_provider_decimal_differences(self):
        minute, native = response("OneMinute", 390), response("FifteenMinutes", 26)
        minute["candles"][0]["candles"][-1]["open"] = Decimal("100.00000000000000001")
        native["candles"][0]["candles"][-1]["open"] = Decimal("100.00000000000000002")
        report, _, _ = self.fetch(responses=[minute, native])
        self.assertEqual(report["crossCheck"]["exactOhlcMatches"], 25)
        stored = json.loads(next(self.archive.glob("candidate-*.json")).read_bytes())
        bars = stored["content"]["sourceBars"]
        self.assertEqual(bars["OneMinute"][0]["open"], "100.00000000000000001")
        self.assertEqual(bars["FifteenMinutes"][0]["open"], "100.00000000000000002")

    def test_partial_and_late_are_concretely_reported(self):
        partial, _, _ = self.fetch(responses=[response("OneMinute", 389), response("FifteenMinutes", 26)])
        self.assertEqual(partial["status"], "partial-candidate")
        self.assertEqual(partial["coverage"]["OneMinute"]["missingCoreBars"], 1)
        self.assertEqual(partial["crossCheck"]["alignedNative15mBars"], 25)
        late, _, _ = self.fetch(now=CAPTURE_TIME + timedelta(minutes=20),
                                as_of=CAPTURE_TIME + timedelta(minutes=10))
        self.assertEqual(late["sessionDate"], "2026-12-11")
        self.assertEqual(late["captureMode"], "manual-as-of")
        self.assertTrue(late["retrievedAfterCutoff"])

    def test_recovery_archives_actual_late_retrieval_for_only_the_latest_due_cutoff(self):
        now = CUTOFF + timedelta(minutes=15)
        result, reader, factory = self.fetch(now=now, recover_after_cutoff=True)
        factory.assert_called_once_with(self.profile_path, spy_intraday=True)
        self.assertEqual([item.args[0] for item in reader.get.call_args_list], list(collector.SPY_INTRADAY_PATHS))
        self.assertEqual((result["status"], result["captureMode"]), ("candidate-captured", "scheduled-recovery"))
        self.assertEqual(result["cutoffUtc"], morning.stamp(CUTOFF))
        self.assertEqual(result["retrievedAtUtc"], morning.stamp(now))
        self.assertTrue(result["retrievedAfterCutoff"])
        self.assertEqual(result["boundary"]["learnerEligibility"], "unqualified")
        stored = json.loads(next(self.archive.glob("candidate-*.json")).read_bytes())
        self.assertEqual(stored["content"]["cutoffUtc"], morning.stamp(CUTOFF))
        self.assertEqual(stored["content"]["sessionDate"], "2026-12-11")
        self.assertEqual(stored["metadata"]["firstObservedAtUtc"], morning.stamp(now))
        self.assertNotIn("captureMode", stored["content"])
        self.assertNotIn("captureMode", stored["metadata"])
        self.assertFalse(list(self.learner_inbox.iterdir()))
        partial, _, _ = self.fetch(now=now, recover_after_cutoff=True,
                                   responses=[response("OneMinute", 389), response("FifteenMinutes", 26)])
        self.assertEqual((partial["status"], partial["captureMode"]), ("partial-candidate", "scheduled-recovery"))
        self.assertEqual(partial["coverage"]["OneMinute"]["missingCoreBars"], 1)

    def test_recovery_on_closed_day_or_expired_retention_never_reads_provider(self):
        closed, reader, factory = self.fetch(now=CUTOFF + timedelta(days=1, minutes=15), recover_after_cutoff=True)
        self.assertEqual((closed["status"], closed["captureMode"]), ("market-closed", "scheduled-recovery"))
        self.assertEqual(closed["cutoffUtc"], morning.stamp(CUTOFF + timedelta(days=1)))
        self.assertEqual(closed["requests"], [])
        factory.assert_not_called()
        reader.get.assert_not_called()
        private_json(self.config_path, {**self.config, "retention": {
            **FIXTURE_RETENTION, "expiresAt": morning.stamp(CUTOFF + timedelta(minutes=1)),
        }})
        factory = MagicMock()
        with self.assertRaisesRegex(collector.CollectionError, "retention-expired"):
            candidate.capture(str(self.config_path), clock=lambda: CUTOFF + timedelta(minutes=2),
                              reader_factory=factory, recover_after_cutoff=True)
        factory.assert_not_called()
        self.assertFalse(list(self.archive.iterdir()))

    def test_no_credentials_or_transport_on_closed_day_or_invalid_preflight(self):
        result, reader, factory = self.fetch(now=CAPTURE_TIME + timedelta(days=1))
        self.assertEqual(result["status"], "market-closed")
        self.assertEqual(result["requests"], [])
        factory.assert_not_called()
        reader.get.assert_not_called()
        factory = MagicMock()
        for changes, now, code in (
            ({}, CAPTURE_TIME - timedelta(minutes=1), "outside-morning"),
            ({"retention": {**FIXTURE_RETENTION, "providerDeletionRequested": True}},
             CAPTURE_TIME, "retention-revoked"),
            ({"retention": {**FIXTURE_RETENTION, "expiresAt": "2026-12-10T00:00:00Z"}},
             CAPTURE_TIME, "retention-expired"),
            ({"learnerInboxPath": str(self.archive)}, CAPTURE_TIME, "overlapping-capture"),
            ({"profilePath": str(self.calendar_path)}, CAPTURE_TIME, "overlapping-capture"),
            ({"profilePath": str(self.config_path)}, CAPTURE_TIME, "overlapping-capture"),
        ):
            private_json(self.config_path, {**self.config, **changes})
            with self.subTest(code=code), self.assertRaisesRegex(ValueError, code):
                candidate.capture(str(self.config_path), clock=lambda: now, reader_factory=factory)
        factory.assert_not_called()
        self.assertFalse(list(self.archive.iterdir()))

    def test_transport_and_provider_schema_fail_closed_before_archive(self):
        valid = response("OneMinute", 390)
        for mutation, reason in (
            ("instrument", "provider-candle-instrument-mismatch"),
            ("duplicate", "invalid-provider-candle-order-or-alignment"),
            ("volume", "invalid-provider-candle-number"),
            ("added-key", "invalid-provider-candle-row"),
            ("transport", "authentication-failed"),
        ):
            malformed = copy.deepcopy(valid)
            row = malformed["candles"][0]["candles"][0]
            if mutation == "instrument":
                row["instrumentID"] = 0
            elif mutation == "duplicate":
                malformed["candles"][0]["candles"][1] = row
            elif mutation == "volume":
                row["volume"] = True
            elif mutation == "added-key":
                row["accountId"] = "synthetic-value"
            else:
                malformed = collector.CollectionError(reason)
            result, reader, _ = self.fetch(responses=[malformed, response("FifteenMinutes", 26)])
            with self.subTest(mutation=mutation):
                self.assertEqual((result["status"], result["reason"]), ("blocked", reason))
                self.assertEqual(reader.get.call_count, 1)
                self.assertFalse(list(self.archive.iterdir()))
                self.assertNotIn("synthetic-value", json.dumps(result))

    def test_rejects_corrupt_existing_immutable_receipt(self):
        self.fetch()
        stored = next(self.archive.glob("candidate-*.json"))
        record = json.loads(stored.read_bytes())
        record["metadata"]["firstObservedAtUtc"] = "2026-01-01T00:00:00Z"
        private_json(stored, record)
        before = stored.read_bytes()
        with self.assertRaisesRegex(morning.MorningError, "invalid-candidate-record"):
            self.fetch()
        self.assertEqual(stored.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
