from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from functools import partial
from pathlib import Path
import copy
import json
import os
import subprocess
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from money_maker_3000 import autonomous_research, feed_collection, intraday_morning as morning
from money_maker_3000 import etoro_spy_intraday_capture as capture
from money_maker_3000 import intraday_qualification as qualification
from money_maker_3000 import signal_toolkit

from test_etoro_spy_intraday_capture import FIXTURE_RETENTION, response

UTC = timezone.utc
PRIOR_WEEK = datetime.now(UTC).date() - timedelta(days=7)
FRIDAY = PRIOR_WEEK - timedelta(days=(PRIOR_WEEK.weekday() - 4) % 7)
DATE = FRIDAY.isoformat()
PREVIOUS = (FRIDAY - timedelta(days=1)).isoformat()
CUTOFF = datetime.combine(FRIDAY + timedelta(days=1), morning.MORNING, morning.MELBOURNE).astimezone(UTC)
CAPTURE_TIME = CUTOFF - timedelta(minutes=10)
SESSION_OPEN = datetime.combine(FRIDAY, time(9, 30), morning.NEW_YORK).astimezone(UTC)
SESSION_CLOSE = datetime.combine(FRIDAY, time(16), morning.NEW_YORK).astimezone(UTC)


class GeneratedQuoteReader:
    """Return generated protocol fixtures without credentials or a network connection."""

    def __init__(self, profile, *, spy_intraday, early=False):
        self.last_response_sha256 = None
        self.early = early

    def get(self, path):
        minutes = 1 if path == feed_collection.SPY_INTRADAY_PATHS[0] else 15
        interval = "OneMinute" if minutes == 1 else "FifteenMinutes"
        count = (210 if self.early else 390) // minutes
        result = response(interval, count)
        bars = result["candles"][0]["candles"]
        for index, bar in enumerate(reversed(bars)):
            bar["fromDate"] = morning.stamp(SESSION_OPEN + timedelta(minutes=index * minutes))
            bar["close"] = Decimal("100.100000000001")
        self.last_response_sha256 = morning.digest(json.dumps(result, default=str).encode())
        return result


class IntradayQualificationTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=Path(tempfile.gettempdir()).resolve())
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.archive = self.root / "archive"
        self.inbox = self.root / "inbox"
        self.state = self.root / "state"
        for directory in (self.archive, self.inbox, self.state):
            directory.mkdir(mode=0o700)
        self.calendar = self.root / "calendar.json"
        self.config = self.root / "learner.json"
        self.capture_config = self.root / "capture.json"
        self.evidence = self.root / "provider-evidence.fixture"
        self.approval = self.root / "approval.json"
        self.csv_path = self.inbox / (DATE + ".csv")
        self.manifest_path = self.inbox / (DATE + ".json")
        self.source = {
            "id": "generated-etoro-protocol-fixture",
            "provider": "etoro", "classification": "observed-attested", "symbol": "SPY",
            "currency": "USD", "session": "us-core", "basis": "last-trade", "adjustmentBasis": "unadjusted",
            "volumeConvention": "provider-reported-unused",
            "availabilityConvention": "completed-at-and-local-publication-attested",
            "retention": "permitted-private-research",
            **{field: "Generated test fixture. No eToro evidence."
               for field in ("reference", "rightsReference", "sessionEvidence", "priceBasisEvidence",
                             "adjustmentEvidence", "availabilityEvidence", "finalityEvidence")},
        }
        self.learner = {
            "version": morning.VERSION, "source": self.source, "retentionPolicy": FIXTURE_RETENTION.copy(),
            "calendarPath": str(self.calendar), "inboxPath": str(self.inbox), "storePath": str(self.state / "learner.db"),
        }
        self.calendar_value = {
            "version": morning.CALENDAR_VERSION, "timezone": "America/New_York",
            "reference": "Generated test calendar", "firstDate": PREVIOUS, "lastDate": DATE,
            "closedDates": [], "sessions": [
                {"date": day.isoformat(),
                 "opensAtUtc": morning.stamp(datetime.combine(day, time(9, 30), morning.NEW_YORK)),
                 "closesAtUtc": morning.stamp(datetime.combine(day, time(16), morning.NEW_YORK))}
                for day in (FRIDAY - timedelta(days=1), FRIDAY)
            ],
        }
        self.write_json(self.calendar, self.calendar_value)
        self.write_json(self.config, self.learner)
        self.capture_value = {
            "version": capture.VERSION, "source": dict(capture.SOURCE), "retention": dict(FIXTURE_RETENTION),
            "profilePath": str(self.root / "unused-test-profile"), "calendarPath": str(self.calendar),
            "archivePath": str(self.archive), "learnerInboxPath": str(self.inbox),
        }
        self.write_json(self.capture_config, self.capture_value)
        self.captured = capture.capture(str(self.capture_config), clock=lambda: CAPTURE_TIME,
                                        reader_factory=GeneratedQuoteReader)
        self.candidate = next(self.archive.glob("candidate-*.json"))
        self.original_candidate = self.candidate.read_bytes()
        self.write_bytes(self.evidence, b"generated synthetic exact-version statement fixture; no provider claim")
        self.approval_value = {
            "version": qualification.APPROVAL_VERSION, "decision": "approved",
            "method": "provider-exact-version-statement",
            "candidateReceiptSha256": self.captured["receiptSha256"],
            "sourceProfileSha256": signal_toolkit.digest(self.source),
            "completionEvidenceSha256": morning.digest(self.evidence.read_bytes()),
            "providerEvidenceReference": "Generated protocol fixture reviewed for unit test",
            "providerCompletedAtUtc": morning.stamp(SESSION_CLOSE + timedelta(seconds=5)),
            "reviewedAtUtc": morning.stamp(CAPTURE_TIME + timedelta(minutes=1)),
        }
        self.write_json(self.approval, self.approval_value)

    @staticmethod
    def write_bytes(path, value):
        path.write_bytes(value)
        path.chmod(0o600)

    def write_json(self, path, value):
        self.write_bytes(path, feed_collection._canonical(value))

    def qualify(self, *, publish=False, now=CAPTURE_TIME + timedelta(minutes=2), evidence=None, capture_calendar=None):
        return qualification.qualify(str(self.config), str(self.candidate), str(self.approval),
                                     str(evidence or self.evidence), str(capture_calendar or self.calendar),
                                     publish=publish, clock=lambda: now)

    def replace_candidate(self, record):
        modified = copy.deepcopy(record)
        modified["contentSha256"] = morning.digest(feed_collection._canonical(modified["content"]))
        core = {key: value for key, value in modified.items() if key != "receiptSha256"}
        modified["receiptSha256"] = morning.digest(feed_collection._canonical(core))
        self.write_json(self.candidate, modified)
        self.write_json(self.approval, {**self.approval_value, "candidateReceiptSha256": modified["receiptSha256"]})

    def test_generated_fixture_check_publish_and_existing_learner_ingest(self):
        with patch.object(feed_collection, "EtoroReader") as provider:
            checked = self.qualify()
            self.assertEqual(checked["status"], "qualified")
            self.assertIsNone(checked["durablyAvailableAtUtc"])
            self.assertFalse(checked["lateForCandidateCutoff"])
            self.assertEqual(list(self.inbox.iterdir()), [])
            published = self.qualify(publish=True)
            provider.assert_not_called()

        body = self.csv_path.read_bytes()
        manifest = json.loads(self.manifest_path.read_bytes())
        self.assertIn(b"100.100000000001", body)
        self.assertEqual(manifest["providerReceiptSha256"], self.captured["receiptSha256"])
        self.assertEqual(manifest["sha256"], morning.digest(body))
        self.assertEqual(manifest["completionEvidenceSha256"], morning.digest(self.evidence.read_bytes()))
        self.assertEqual(manifest["observedAtUtc"], self.approval_value["reviewedAtUtc"])
        self.assertEqual(published["status"], "published")
        self.assertEqual(self.candidate.read_bytes(), self.original_candidate)

        # A generated timeline models timely durable publication while the
        # real filesystem test below exercises late publication.
        local_publication = CAPTURE_TIME + timedelta(minutes=3)
        read_actual = morning.private_bytes

        def synthetic_time(path, limit):
            raw, published_at = read_actual(path, limit)
            return raw, local_publication if path in (self.csv_path, self.manifest_path) else published_at

        with patch.object(morning, "private_bytes", new=synthetic_time):
            result = morning.process(str(self.config), CUTOFF, CUTOFF)
        self.assertEqual(result["status"], "insufficient-history")
        self.assertEqual(result["fit"]["sessionCount"], 1)
        self.assertEqual(result["windowBarCounts"], {"1m": 390, "15m": 26})
        self.assertFalse(result["observations"][0]["lateForCutoff"])

    def test_post_cutoff_capture_and_publication_are_not_backdated(self):
        alternate = self.root / "late-capture"
        alternate.mkdir(mode=0o700)
        self.write_json(self.capture_config, {**self.capture_value, "archivePath": str(alternate)})
        captured_at = CUTOFF + timedelta(minutes=1)
        captured = capture.capture(str(self.capture_config), as_of=CUTOFF, clock=lambda: captured_at,
                                   reader_factory=GeneratedQuoteReader)
        self.assertTrue(captured["retrievedAfterCutoff"])
        self.candidate = next(alternate.glob("candidate-*.json"))
        self.write_json(self.approval, {
            **self.approval_value, "candidateReceiptSha256": captured["receiptSha256"],
            "reviewedAtUtc": morning.stamp(captured_at + timedelta(minutes=1)),
        })
        now = datetime.now(UTC)
        published = self.qualify(publish=True, now=now)
        self.assertTrue(published["lateForCandidateCutoff"])
        self.assertEqual(morning.utc(published["candidateObservedAtUtc"]), captured_at)
        own_stats = [path.stat() for path in (self.csv_path, self.manifest_path)]
        actual_publication = max(max(item.st_mtime, item.st_ctime) for item in own_stats)
        self.assertEqual(morning.utc(published["durablyAvailableAtUtc"]),
                         datetime.fromtimestamp(actual_publication, UTC))
        late = morning.process(str(self.config), CUTOFF, datetime.now(UTC))
        self.assertEqual(late["status"], "late-session")
        self.assertIsNone(late["fit"])
        self.assertGreater(morning.utc(late["observations"][0]["observedAtUtc"]), CUTOFF)

    def test_requires_available_review_and_matching_evidence_bytes(self):
        self.approval.unlink()
        with self.assertRaisesRegex(morning.MorningError, "reviewed-approval-unavailable"):
            self.qualify(publish=True)
        self.write_json(self.approval, self.approval_value)
        with self.assertRaisesRegex(morning.MorningError, "provider-completion-evidence-unavailable"):
            self.qualify(evidence=self.root / "absent-evidence")
        self.write_bytes(self.evidence, self.evidence.read_bytes() + b" changed")
        with self.assertRaisesRegex(morning.MorningError, "provider-completion-evidence-digest-mismatch"):
            self.qualify(publish=True)
        self.assertEqual(list(self.inbox.iterdir()), [])

    def test_approval_must_match_source_receipt_and_actual_capture_chronology(self):
        for changes, reason in (
            ({"decision": "pending"}, "invalid-qualification-approval"),
            ({"method": "inferred-from-candle-duration"}, "invalid-qualification-approval"),
            ({"providerEvidenceReference": "unknown"}, "invalid-qualification-approval"),
            ({"candidateReceiptSha256": "0" * 64}, "approval-candidate-or-source-mismatch"),
            ({"sourceProfileSha256": "0" * 64}, "approval-candidate-or-source-mismatch"),
            ({"providerCompletedAtUtc": morning.stamp(CAPTURE_TIME + timedelta(seconds=1))},
             "invalid-reviewed-completion-chronology"),
            ({"providerCompletedAtUtc": morning.stamp(SESSION_CLOSE - timedelta(seconds=1))},
             "invalid-reviewed-completion-chronology"),
            ({"reviewedAtUtc": morning.stamp(CAPTURE_TIME - timedelta(seconds=1))},
             "invalid-reviewed-completion-chronology"),
        ):
            with self.subTest(changes=changes), self.assertRaisesRegex(morning.MorningError, reason):
                self.write_json(self.approval, {**self.approval_value, **changes})
                self.qualify(publish=True)
        self.assertEqual(list(self.inbox.iterdir()), [])

    def test_candidate_receipt_source_session_and_grid_checks(self):
        self.write_bytes(self.candidate, self.original_candidate + b"\n")
        with self.assertRaisesRegex(morning.MorningError, "candidate-digest-or-canonical"):
            self.qualify()
        for edit, reason in (
            (lambda record: record["content"]["source"].update(instrumentId=3001), "invalid-candidate-source"),
            (lambda record: record["content"].update(sessionDate=PREVIOUS), "outside-approved-calendar"),
            (lambda record: record["content"]["sourceBars"]["OneMinute"].pop(), "incomplete-candidate-session"),
            (lambda record: record["content"]["sourceBars"]["FifteenMinutes"].pop(), "incomplete-candidate-session"),
            (lambda record: record["content"]["sourceBars"]["OneMinute"][1].update(fromDate=morning.stamp(SESSION_OPEN)),
             "candidate-bar-grid-or-instrument-mismatch"),
            (lambda record: record["content"]["sourceBars"]["FifteenMinutes"][0].update(high="102"),
             "candidate-native-and-derived-ohlc-mismatch"),
            (lambda record: record["metadata"]["requests"][0].update(path="/market-data/search"),
             "invalid-candidate-request"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(morning.MorningError, reason):
                record = json.loads(self.original_candidate)
                edit(record)
                self.replace_candidate(record)
                self.qualify(publish=True)
        self.assertEqual(list(self.inbox.iterdir()), [])

    def test_expired_retention_and_disjoint_inbox_preflight(self):
        self.write_json(self.config, {
            **self.learner, "retentionPolicy": {**FIXTURE_RETENTION, "expiresAt": morning.stamp(CAPTURE_TIME)},
        })
        with patch.object(qualification, "read_candidate") as read_candidate:
            with self.assertRaisesRegex(morning.MorningError, "retention-expired"):
                self.qualify(publish=True)
            read_candidate.assert_not_called()
        self.write_json(self.config, self.learner)
        with self.assertRaisesRegex(morning.MorningError, "overlapping-qualification-paths"):
            self.qualify(evidence=self.inbox / "evidence.fixture")
        with self.assertRaisesRegex(morning.MorningError, "overlapping-qualification-paths"):
            self.qualify(evidence=self.calendar)
        with self.assertRaisesRegex(morning.MorningError, "overlapping-qualification-paths"):
            self.qualify(capture_calendar=self.approval)
        self.assertEqual(list(self.inbox.iterdir()), [])

    def test_rejects_forged_archive_calendar_digest_even_with_recomputed_receipt(self):
        candidate = json.loads(self.original_candidate)
        candidate["metadata"]["calendarSha256"] = "0" * 64
        self.replace_candidate(candidate)
        with self.assertRaisesRegex(morning.MorningError, "candidate-capture-calendar-digest-mismatch"):
            self.qualify(publish=True)
        self.assertEqual(list(self.inbox.iterdir()), [])

    def test_archived_original_calendar_allows_extension_only_for_same_core_session(self):
        original = self.root / "original-capture-calendar.json"
        self.write_bytes(original, self.calendar.read_bytes())
        monday = FRIDAY + timedelta(days=3)
        active = copy.deepcopy(self.calendar_value)
        active["lastDate"] = monday.isoformat()
        active["sessions"].append({
            "date": monday.isoformat(),
            "opensAtUtc": morning.stamp(datetime.combine(monday, time(9, 30), morning.NEW_YORK)),
            "closesAtUtc": morning.stamp(datetime.combine(monday, time(16), morning.NEW_YORK)),
        })
        self.write_json(self.calendar, active)
        with self.assertRaisesRegex(morning.MorningError, "candidate-capture-calendar-digest-mismatch"):
            self.qualify()
        qualified = self.qualify(capture_calendar=original)
        self.assertEqual(qualified["status"], "qualified")
        self.assertEqual(qualified["captureCalendarSha256"], morning.digest(original.read_bytes()))
        active["sessions"][-2]["closesAtUtc"] = morning.stamp(SESSION_OPEN + timedelta(minutes=210))
        self.write_json(self.calendar, active)
        with self.assertRaisesRegex(morning.MorningError, "candidate-session-outside-approved-calendar"):
            self.qualify(capture_calendar=original, publish=True)
        self.assertEqual(list(self.inbox.iterdir()), [])

    def test_archive_calendar_hash_alone_cannot_approve_a_different_session(self):
        wrong = copy.deepcopy(self.calendar_value)
        wrong["sessions"][-1]["closesAtUtc"] = morning.stamp(SESSION_OPEN + timedelta(minutes=210))
        archive_calendar = self.root / "misbound-archive-calendar.json"
        self.write_json(archive_calendar, wrong)
        candidate = json.loads(self.original_candidate)
        candidate["metadata"]["calendarSha256"] = morning.digest(archive_calendar.read_bytes())
        self.replace_candidate(candidate)
        with self.assertRaisesRegex(morning.MorningError, "candidate-session-outside-approved-calendar"):
            self.qualify(capture_calendar=archive_calendar, publish=True)
        self.assertEqual(list(self.inbox.iterdir()), [])

    def test_interruption_recovery_concurrent_retry_and_revision_conflict(self):
        write_once = autonomous_research.write_once

        def interrupted(path, raw):
            if path == self.manifest_path:
                raise OSError("synthetic interrupted manifest write")
            write_once(path, raw)

        with patch.object(autonomous_research, "write_once", side_effect=interrupted):
            with self.assertRaises(OSError):
                self.qualify(publish=True)
        body = self.csv_path.read_bytes()
        inode = self.csv_path.stat().st_ino
        self.assertFalse(self.manifest_path.exists())
        with self.assertRaisesRegex(morning.MorningError, "incomplete-inbox-pair"):
            morning.process(str(self.config), CUTOFF, datetime.now(UTC))
        pending = self.inbox / ".pending-a1b2c3d4"
        os.link(self.csv_path, pending)
        self.assertEqual(self.qualify()["status"], "qualified")
        self.assertTrue(pending.exists())
        self.assertEqual(self.csv_path.stat().st_nlink, 2)
        self.assertFalse(self.manifest_path.exists())

        with ThreadPoolExecutor(2) as pool:
            attempts = [pool.submit(self.qualify, publish=True) for _ in range(2)]
            statuses = [item.result(timeout=10)["status"] for item in attempts]
        self.assertCountEqual(statuses, ["published", "already-published"])
        self.assertEqual(self.csv_path.read_bytes(), body)
        self.assertEqual(self.csv_path.stat().st_ino, inode)
        self.assertFalse(pending.exists())
        self.assertEqual(self.csv_path.stat().st_nlink, 1)
        manifest = self.manifest_path.read_bytes()
        self.write_json(self.approval, {**self.approval_value,
                                       "reviewedAtUtc": morning.stamp(CAPTURE_TIME + timedelta(minutes=2))})
        with self.assertRaisesRegex(morning.MorningError, "immutable-inbox-session-conflict"):
            self.qualify(publish=True)
        self.assertEqual(self.manifest_path.read_bytes(), manifest)

    def test_early_close_accepts_exactly_210_minutes_and_14_native_bars(self):
        alternate = self.root / "early-close-capture"
        alternate.mkdir(mode=0o700)
        self.write_json(self.capture_config, {**self.capture_value, "archivePath": str(alternate)})
        closes = SESSION_OPEN + timedelta(minutes=210)
        calendar = copy.deepcopy(self.calendar_value)
        calendar["sessions"][-1]["closesAtUtc"] = morning.stamp(closes)
        self.write_json(self.calendar, calendar)
        candidate = capture.capture(str(self.capture_config), clock=lambda: CAPTURE_TIME,
                                    reader_factory=partial(GeneratedQuoteReader, early=True))
        self.assertEqual(candidate["coverage"]["FifteenMinutes"]["coreBars"], 14)
        self.candidate = next(alternate.glob("candidate-*.json"))
        self.write_json(self.approval, {
            **self.approval_value, "candidateReceiptSha256": candidate["receiptSha256"],
            "providerCompletedAtUtc": morning.stamp(closes + timedelta(seconds=5)),
        })
        self.assertEqual(self.qualify(publish=True)["status"], "published")
        self.assertEqual(len(self.csv_path.read_bytes().splitlines()), 211)

    def test_read_only_check_waits_for_concurrent_manifest_publication(self):
        before_manifest = Event()
        check_started = Event()
        finish_manifest = Event()
        write_once = autonomous_research.write_once
        lock = qualification.inbox_lock

        def delayed_publication(path, raw):
            if path == self.manifest_path:
                before_manifest.set()
                if not finish_manifest.wait(10):
                    raise TimeoutError("test did not release final publication")
            write_once(path, raw)

        @contextmanager
        def observed_lock(inbox, *, publish):
            if not publish:
                check_started.set()
            with lock(inbox, publish=publish):
                yield

        with (
            patch.object(autonomous_research, "write_once", new=delayed_publication),
            patch.object(qualification, "inbox_lock", new=observed_lock),
            ThreadPoolExecutor(2) as pool,
        ):
            writer = pool.submit(self.qualify, publish=True)
            try:
                self.assertTrue(before_manifest.wait(5))
                self.assertTrue(self.csv_path.exists())
                self.assertFalse(self.manifest_path.exists())
                checker = pool.submit(self.qualify)
                self.assertTrue(check_started.wait(5))
                self.assertFalse(checker.done())
            finally:
                finish_manifest.set()
            self.assertEqual(writer.result(timeout=10)["status"], "published")
            self.assertEqual(checker.result(timeout=10)["status"], "already-published")

    def test_withdrawal_while_waiting_for_inbox_lock_blocks_publication(self):
        lock = qualification.inbox_lock
        for path, reason in (
            (self.candidate, "candidate-file-unavailable"),
            (self.approval, "reviewed-approval-unavailable"),
            (self.evidence, "provider-completion-evidence-unavailable"),
        ):
            with self.subTest(path=path.name):
                original = path.read_bytes()
                waiting = Event()

                @contextmanager
                def observed_lock(inbox, *, publish):
                    waiting.set()
                    with lock(inbox, publish=publish):
                        yield

                with patch.object(qualification, "inbox_lock", new=observed_lock), ThreadPoolExecutor(1) as pool:
                    with lock(self.inbox, publish=True):
                        writer = pool.submit(self.qualify, publish=True)
                        self.assertTrue(waiting.wait(5))
                        path.unlink()
                    with self.assertRaisesRegex(morning.MorningError, reason):
                        writer.result(timeout=10)
                self.assertEqual(list(self.inbox.iterdir()), [])
                self.write_bytes(path, original)

    def test_cli_check_is_read_only_with_socket_operations_denied(self):
        script = """
import runpy
import sys

def deny(event, _args):
    if event.startswith('socket.'):
        raise PermissionError('offline-test-network-denied')

sys.addaudithook(deny)
runpy.run_module('money_maker_3000.intraday_qualification', run_name='__main__')
"""
        command = [
            sys.executable, "-B", "-c", script, "--check", "--config", str(self.config),
            "--candidate", str(self.candidate), "--capture-calendar", str(self.calendar),
            "--approval", str(self.approval), "--evidence", str(self.evidence),
        ]
        result = subprocess.run(command, capture_output=True, check=True)
        self.assertEqual(json.loads(result.stdout)["status"], "qualified")
        self.assertEqual(list(self.inbox.iterdir()), [])
        self.assertNotIn(str(self.root), result.stdout.decode())


if __name__ == "__main__":
    unittest.main()
