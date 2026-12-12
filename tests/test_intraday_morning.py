import csv
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from money_maker_3000 import intraday_learning, intraday_morning as morning


UTC = timezone.utc
FRIDAY = date(2026, 10, 30)
SATURDAY_CUTOFF = morning.utc("2026-10-30T22:30:00Z")


class IntradayMorningTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.inbox = self.root / "inbox"
        self.inbox.mkdir(mode=0o700)
        self.state_dir = self.root / "state"
        self.state_dir.mkdir(mode=0o700)
        self.store = self.state_dir / "morning.sqlite3"
        self.calendar = self.root / "calendar.json"
        self.config = self.root / "config.json"
        self.source = {
            "id": "generated-test-data",
            "provider": "fixture",
            "classification": "synthetic",
            "symbol": "SPY",
            "currency": "USD",
            "session": "us-core",
            "sessionEvidence": "generated calendar",
            "basis": "last-trade",
            "priceBasisEvidence": "generated test prices",
            "adjustmentBasis": "unadjusted",
            "adjustmentEvidence": "generated without adjustments",
            "volumeConvention": "provider-reported-unused",
            "availabilityConvention": "completed-at-and-local-publication-attested",
            "availabilityEvidence": "generated test timestamps",
            "finalityEvidence": "generated complete sessions",
            "reference": "generated test data",
            "rightsReference": "generated for a local unit test",
            "retention": "permitted-private-research",
        }
        self.retention_policy = None
        self.write_config()
        self.write_calendar([FRIDAY], first=FRIDAY - timedelta(days=1))
        self.read_actual_private_bytes = morning.private_bytes

        def simulated_file_time(path, limit):
            raw, published = self.read_actual_private_bytes(path, limit)
            if path.parent == self.inbox:
                published = datetime.fromtimestamp(path.stat().st_mtime, UTC)
            return raw, published

        timing = mock.patch.object(morning, "private_bytes", new=simulated_file_time)
        timing.start()
        self.addCleanup(timing.stop)

    def write_private(self, path, content, *, mtime=None):
        path.write_bytes(content)
        path.chmod(0o600)
        if mtime is not None:
            os.utime(path, (mtime.timestamp(), mtime.timestamp()))

    def write_json(self, path, document, **kwargs):
        self.write_private(path, json.dumps(document).encode(), **kwargs)

    def write_config(self):
        self.write_json(self.config, {
            "version": morning.VERSION,
            "source": self.source,
            "retentionPolicy": self.retention_policy,
            "calendarPath": str(self.calendar),
            "inboxPath": str(self.inbox),
            "storePath": str(self.store),
        })

    def session_bounds(self, business_date, early_close=False):
        return (
            datetime.combine(business_date, time(9, 30), morning.NEW_YORK).astimezone(UTC),
            datetime.combine(business_date, time(13 if early_close else 16), morning.NEW_YORK).astimezone(UTC),
        )

    def write_calendar(self, dates, *, first=None, last=None, early_close=None):
        sessions = []
        for business_date in dates:
            opening, closing = self.session_bounds(business_date, business_date == early_close)
            sessions.append({"date": business_date.isoformat(),
                             "opensAtUtc": morning.stamp(opening), "closesAtUtc": morning.stamp(closing)})
        first = first or dates[0]
        last = last or FRIDAY + timedelta(days=3)
        coverage = [first + timedelta(days=offset) for offset in range((last - first).days + 1)]
        self.write_json(self.calendar, {
            "version": morning.CALENDAR_VERSION,
            "timezone": "America/New_York",
            "reference": "bounded generated calendar",
            "firstDate": first.isoformat(),
            "lastDate": last.isoformat(),
            "closedDates": [day.isoformat() for day in coverage if day.weekday() < 5 and day not in dates],
            "sessions": sessions,
        })

    def write_session(self, business_date, *, early_close=False, base=100, incomplete=False,
                      bad_digest=False, reported_at=None, mtime=None):
        opening, closing = self.session_bounds(business_date, early_close)
        reported_at = reported_at or closing + timedelta(minutes=30)
        mtime = mtime or reported_at
        minute = timedelta(minutes=1)
        size = (closing - opening) // minute
        stream = io.StringIO(newline="")
        writer = csv.writer(stream)
        writer.writerow(intraday_learning.CSV_COLUMNS)
        for index in range(size - int(incomplete)):
            bar_start = opening + index * minute
            price = base if index < size - 4 else base - (3 if base % 2 else 1)
            writer.writerow(["SPY", business_date.isoformat(), bar_start.astimezone(morning.NEW_YORK).isoformat(),
                             morning.stamp(bar_start), morning.stamp(bar_start + minute),
                             price, price + 1, price - 1, price, 100])
        body = stream.getvalue().encode()
        stem = business_date.isoformat()
        self.write_private(self.inbox / (stem + ".csv"), body, mtime=mtime)
        self.write_json(self.inbox / (stem + ".json"), {
            "version": morning.SESSION_VERSION,
            "sessionDate": stem,
            "source": self.source,
            "sha256": "0" * 64 if bad_digest else morning.digest(body),
            "providerCompletedAtUtc": morning.stamp(closing),
            "providerReceiptSha256": morning.digest(b"generated receipt" + body),
            "completionEvidenceSha256": morning.digest(b"generated completion" + body),
            "observedAtUtc": morning.stamp(reported_at),
        }, mtime=mtime)
        return body

    def process(self, *, cutoff=SATURDAY_CUTOFF, now=None, read_only=False):
        return morning.process(str(self.config), cutoff, now or cutoff + timedelta(minutes=30),
                               read_only=read_only, allow_synthetic=True)

    def test_latest_cutoff_uses_melbourne_clock_across_dst(self):
        self.assertEqual(morning.due_cutoff(morning.utc("2026-10-30T22:29:59Z")),
                         morning.utc("2026-10-29T22:30:00Z"))
        self.assertEqual(morning.due_cutoff(SATURDAY_CUTOFF), SATURDAY_CUTOFF)
        self.assertEqual(morning.due_cutoff(morning.utc("2026-07-10T23:30:00Z")),
                         morning.utc("2026-07-10T23:30:00Z"))
        self.assertEqual(morning.scope(morning.load_config(str(self.config), SATURDAY_CUTOFF, allow_synthetic=True),
                                       SATURDAY_CUTOFF)[-1].date,
                         "2026-10-30")
        config = morning.load_config(str(self.config), SATURDAY_CUTOFF, allow_synthetic=True)
        for now, expected_window_start, interval in (
            ("2026-04-04T23:30:00Z", "2026-04-03T23:30:00Z", 25),
            ("2026-10-03T22:30:00Z", "2026-10-02T22:30:00Z", 23),
        ):
            current = morning.due_cutoff(morning.utc(now))
            previous = morning.due_cutoff(current - timedelta(seconds=1))
            self.assertEqual(current - previous, timedelta(hours=interval))
            self.assertEqual(morning.base_result(current, config)["windowStartUtcExclusive"], expected_window_start)

    def test_status_does_not_write_and_weekend_is_market_closed(self):
        self.assertEqual(self.process(read_only=True)["status"], "not-run")
        self.assertFalse(self.store.exists())
        saturday_new_york = SATURDAY_CUTOFF + timedelta(days=1)
        closed = self.process(cutoff=saturday_new_york)
        self.assertEqual(closed["status"], "market-closed")
        self.assertIsNone(closed["expectedSessionDate"])
        self.assertEqual(closed["windowStartUtcExclusive"], "2026-10-30T22:30:00Z")
        before = self.store.read_bytes(), self.store.stat().st_mtime_ns, set(self.state_dir.iterdir())
        self.assertEqual(self.process(cutoff=saturday_new_york, read_only=True), closed)
        self.assertEqual(before, (self.store.read_bytes(), self.store.stat().st_mtime_ns, set(self.state_dir.iterdir())))
        with self.assertRaisesRegex(morning.MorningError, "cutoff-outside-approved-calendar"):
            self.process(cutoff=SATURDAY_CUTOFF + timedelta(days=15))
        self.assertEqual(self.process(cutoff=SATURDAY_CUTOFF + timedelta(days=3))["status"], "market-closed")
        calendar = json.loads(self.calendar.read_bytes())
        calendar["closedDates"].remove("2026-11-02")
        self.write_json(self.calendar, calendar)
        with self.assertRaisesRegex(morning.MorningError, "incomplete-calendar-weekday-coverage"):
            self.process(cutoff=SATURDAY_CUTOFF + timedelta(days=3))

    def test_missing_to_late_recovery_is_idempotent_and_preserves_first_bytes(self):
        missing = self.process()
        self.assertEqual(missing["status"], "missing-session")
        self.assertEqual(missing["expectedSessionDate"], "2026-10-30")
        self.assertEqual(self.process(), missing)
        late = SATURDAY_CUTOFF + timedelta(minutes=1)
        body = self.write_session(FRIDAY, mtime=late)
        result = self.process()
        self.assertEqual(result["status"], "late-session")
        self.assertIsNone(result["fit"])
        self.assertEqual(result["windowBarCounts"], {"1m": 390, "15m": 26})
        self.assertNotEqual(result["runId"], missing["runId"])
        self.assertTrue(result["observations"][0]["lateForCutoff"])
        self.assertEqual(result["observations"][0]["observedAtUtc"], morning.stamp(late))
        self.assertEqual(self.process(), result)
        with closing(sqlite3.connect(self.store)) as connection:
            self.assertEqual(connection.execute("SELECT body FROM observations").fetchall(), [(body,)])
            self.assertEqual(connection.execute("SELECT count(*) FROM runs").fetchone(), (2,))
        self.write_session(FRIDAY, base=200, mtime=late + timedelta(minutes=1))
        with self.assertRaisesRegex(morning.MorningError, "revised-observation"):
            self.process()
        self.assertEqual(self.process(read_only=True), result)

    def test_actual_publication_cannot_be_backdated_by_manifest_or_mtime(self):
        self.write_session(FRIDAY)
        with mock.patch.object(morning, "private_bytes", new=self.read_actual_private_bytes):
            result = self.process(now=datetime.now(UTC))
        self.assertEqual(result["status"], "late-session")
        self.assertGreater(morning.utc(result["observations"][0]["observedAtUtc"]), SATURDAY_CUTOFF)

    def test_manifest_requires_both_lowercase_evidence_digests(self):
        self.write_session(FRIDAY)
        path = self.inbox / "2026-10-30.json"
        original = json.loads(path.read_bytes())
        observed = morning.utc(original["observedAtUtc"])
        for field in ("providerReceiptSha256", "completionEvidenceSha256"):
            with self.subTest(field=field):
                missing = {key: value for key, value in original.items() if key != field}
                self.write_json(path, missing, mtime=observed)
                with self.assertRaisesRegex(morning.MorningError, "invalid-inbox-manifest"):
                    self.process()
                self.write_json(path, {**original, field: "A" * 64}, mtime=observed)
                with self.assertRaisesRegex(morning.MorningError, "invalid-inbox-provider-evidence-digest"):
                    self.process()
        self.assertEqual(self.process(read_only=True)["status"], "not-run")

    def test_recapture_preserves_original_provider_completion_across_cutoffs(self):
        monday = FRIDAY + timedelta(days=3)
        self.write_calendar([FRIDAY, monday], first=FRIDAY - timedelta(days=1), last=monday)
        self.write_session(FRIDAY)
        path = self.inbox / "2026-10-30.json"
        original_bytes = path.read_bytes()
        original = json.loads(original_bytes)
        friday_receipt = self.process()
        recaptured_at = SATURDAY_CUTOFF + timedelta(minutes=10)
        completion = morning.utc(original["providerCompletedAtUtc"])
        recapture = {**original, "providerCompletedAtUtc": completion.isoformat(),
                     "providerReceiptSha256": "a" * 64, "observedAtUtc": morning.stamp(recaptured_at)}
        self.write_json(path, recapture, mtime=recaptured_at)
        self.assertEqual(self.process(), friday_receipt)

        self.write_session(monday)
        monday_cutoff = SATURDAY_CUTOFF + timedelta(days=3)
        for revised in (
            {"providerCompletedAtUtc": morning.stamp(completion + timedelta(seconds=1))},
            {"completionEvidenceSha256": "b" * 64},
        ):
            with self.subTest(revised=revised):
                self.write_json(path, {**recapture, **revised}, mtime=recaptured_at)
                with self.assertRaisesRegex(morning.MorningError, "revised-provider-completion-conflicts"):
                    self.process(cutoff=monday_cutoff)
        self.assertEqual(self.process(cutoff=monday_cutoff, read_only=True)["status"], "not-run")
        self.write_json(path, recapture, mtime=recaptured_at)
        recovered = self.process(cutoff=monday_cutoff)
        self.assertEqual(recovered["observations"][0], friday_receipt["observations"][0])
        with closing(sqlite3.connect(self.store)) as connection:
            self.assertEqual(connection.execute("SELECT manifest FROM observations WHERE date = '2026-10-30'").fetchone(),
                             (original_bytes,))

    def test_retention_expiry_and_revocation_use_actual_clock_before_store_access(self):
        self.source.update(provider="etoro", classification="observed-attested")
        self.retention_policy = {
            "source": "etoro", "status": "approved", "retentionAllowed": True, "researchAllowed": True,
            "evidence": "generated evidence for policy unit test", "authorizationBasis": "customer-attestation",
            "activeCustomer": True, "expiresAt": morning.stamp(SATURDAY_CUTOFF + timedelta(minutes=5)),
        }
        self.write_config()
        self.assertEqual(self.process(now=SATURDAY_CUTOFF)["status"], "missing-session")
        for read_only in (False, True):
            with self.subTest(read_only=read_only), mock.patch.object(morning, "init_store") as connect:
                with self.assertRaisesRegex(morning.MorningError, "retention-expired"):
                    self.process(read_only=read_only)
                connect.assert_not_called()
        self.retention_policy.update(providerDeletionRequested=True)
        self.write_config()
        with self.assertRaisesRegex(morning.MorningError, "retention-revoked-or-unsupported"):
            self.process(now=SATURDAY_CUTOFF, read_only=True)

    def test_late_snapshot_can_join_a_future_timely_session_without_backdating(self):
        monday = FRIDAY + timedelta(days=3)
        self.write_calendar([FRIDAY, monday], first=FRIDAY - timedelta(days=1), last=monday)
        friday_arrival = SATURDAY_CUTOFF + timedelta(minutes=10)
        self.write_session(FRIDAY, mtime=friday_arrival)
        friday = self.process()
        self.assertEqual(friday["status"], "late-session")
        self.write_session(monday)
        monday_receipt = self.process(cutoff=SATURDAY_CUTOFF + timedelta(days=3))
        self.assertEqual(monday_receipt["status"], "insufficient-history")
        self.assertEqual(monday_receipt["fit"]["sessionCount"], 2)
        self.assertEqual(monday_receipt["observations"][0]["observedAtUtc"], morning.stamp(friday_arrival))
        self.assertFalse(monday_receipt["observations"][0]["lateForCutoff"])
        self.assertEqual(self.process(read_only=True), friday)

    def test_incomplete_and_fit_failure_rollback_then_recover(self):
        earlier = FRIDAY - timedelta(days=1)
        self.write_calendar([earlier, FRIDAY], early_close=FRIDAY)
        self.write_session(earlier, bad_digest=True)
        self.write_session(FRIDAY, early_close=True, incomplete=True)
        with self.assertRaisesRegex(morning.MorningError, "incomplete-or-invalid-minute-session"):
            self.process()
        self.write_session(FRIDAY, early_close=True)
        with self.assertRaisesRegex(morning.MorningError, "inbox-body-digest-mismatch"):
            self.process()
        self.write_session(earlier)
        with mock.patch.object(intraday_learning, "fit_sessions", side_effect=OSError("test recovery")):
            with self.assertRaises(OSError):
                self.process()
        self.assertEqual(self.process(read_only=True)["status"], "not-run")
        result = self.process()
        self.assertEqual(result["status"], "insufficient-history")
        self.assertEqual(result["fit"]["sessionCount"], 2)
        self.assertEqual(result["fit"]["intervals"]["1m"]["barCount"], 600)
        self.assertEqual(result["fit"]["intervals"]["15m"]["barCount"], 40)
        self.assertEqual(result["windowBarCounts"], {"1m": 210, "15m": 14})
        self.assertTrue(all(not item["lateForCutoff"] for item in result["observations"]))
        with closing(sqlite3.connect(self.store)) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM observations").fetchone(), (2,))
            self.assertEqual(connection.execute("SELECT count(*) FROM runs").fetchone(), (1,))

    def test_gap_prevents_use_of_older_sessions_and_source_remains_frozen(self):
        first = FRIDAY - timedelta(days=2)
        self.write_calendar([first, first + timedelta(days=1), FRIDAY])
        self.write_session(first)
        self.write_session(FRIDAY)
        result = self.process()
        self.assertEqual([row["sessionDate"] for row in result["observations"]], ["2026-10-30"])
        self.source["id"] = "other-generated-test-source"
        self.write_config()
        with self.assertRaisesRegex(morning.MorningError, "frozen-source-profile-changed"):
            self.process()

    def test_concurrent_complete_runs_fit_once_and_replay_without_inbox(self):
        business_dates = [FRIDAY - timedelta(days=offset) for offset in range(115)]
        business_dates = sorted(day for day in business_dates if day.weekday() < 5)[-76:]
        self.write_calendar(business_dates)
        for index, business_date in enumerate(business_dates):
            self.write_session(business_date, base=96 + (index * 13) % 17)
        with mock.patch.object(intraday_learning, "fit_sessions", wraps=intraday_learning.fit_sessions) as fits:
            with ThreadPoolExecutor(2) as executor:
                futures = [executor.submit(self.process) for _ in range(2)]
                first, second = [future.result(timeout=20) for future in futures]
            self.assertEqual(fits.call_count, 1)
        self.assertEqual(first, second)
        self.assertEqual(first["status"], "fitted")
        self.assertEqual(first["fit"]["sessionCount"], 76)
        self.assertEqual(first["fit"]["intervals"]["1m"]["barCount"], 76 * 390)
        self.assertEqual(first["fit"]["intervals"]["15m"]["barCount"], 76 * 26)
        self.assertIsNotNone(first["fit"]["intervals"]["1m"]["model"])
        with closing(sqlite3.connect(self.store)) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM observations").fetchone(), (76,))
            self.assertEqual(connection.execute("SELECT count(*) FROM runs").fetchone(), (1,))
        for item in self.inbox.iterdir():
            item.unlink()
        self.assertEqual(self.process(read_only=True), first)
        self.assertEqual(self.process(), first)
        with closing(sqlite3.connect(self.store)) as connection, connection:
            connection.execute("UPDATE observations SET body = ? WHERE date = ?", (b"corrupt", FRIDAY.isoformat()))
        with self.assertRaisesRegex(morning.MorningError, "run-observation-integrity-mismatch"):
            self.process(read_only=True)

    def test_cli_handles_untrusted_input_and_read_only_status(self):
        args = ["status", "--config", str(self.config), "--as-of", morning.stamp(SATURDAY_CUTOFF)]
        command = [sys.executable, "-B", "-m", "money_maker_3000.intraday_morning", *args]
        refused = subprocess.run(command, capture_output=True, check=False)
        self.assertEqual(refused.returncode, 1)
        self.assertEqual(json.loads(refused.stdout)["reason"], "unsupported-source-classification")
        command.append("--allow-synthetic-smoke")
        result = subprocess.run(command, capture_output=True, check=True)
        self.assertEqual(json.loads(result.stdout)["status"], "not-run")
        self.assertFalse(self.store.exists())
        self.config.chmod(0o644)
        result = subprocess.run(command, capture_output=True, check=False)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["status"], "blocked")
        self.assertNotIn(str(self.config), result.stdout.decode())
