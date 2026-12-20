"""Offline dispatcher contracts, including wake-up and US/Australian DST."""
from __future__ import annotations

from datetime import datetime, timezone
from contextlib import contextmanager
import os
import json
from pathlib import Path
import tempfile
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools import research_morning as M


class DispatcherTests(unittest.TestCase):
    def test_summer_winter_overlap_and_short_session(self):
        for local, expected in (
            ("2026-12-22T12:15", "after-volume"), ("2027-04-20T10:15", "after-volume"),
            ("2027-03-23T11:15", "after-volume"), ("2026-12-22T00:15", "before-open"),
            ("2027-03-22T23:15", "before-open"), ("2027-04-19T22:15", "before-open"),
            ("2026-12-25T09:30", "morning"), ("2026-12-25T12:16", "after-volume"),
            ("2026-12-23T09:15", "preflight")):
            with self.subTest(local=local):
                now = datetime.fromisoformat(local).replace(tzinfo=M.morning.MELBOURNE).astimezone(M.UTC)
                self.assertEqual(M.due(now)[-1][0], expected)
        self.assertEqual([k for k, _ in M.due(datetime.fromisoformat("2026-12-26T01:15:00Z"))], ["morning"])

    def test_rollover_once_and_prior_missed_slots(self):
        with tempfile.TemporaryDirectory(dir=Path(tempfile.gettempdir()).resolve()) as t:
            repo = Path(t)
            ops = repo / M.OPS
            ops.mkdir(mode=0o700, parents=True)
            clock = datetime.fromisoformat("2026-12-21T22:30:00Z")
            with patch.object(M, "datetime", wraps=datetime) as timer, patch.object(
                    M, "offline", return_value={"intraday": {"status": "unqualified"}}) as offline, patch.object(
                        M, "collect", side_effect=AssertionError("must remain offline")):
                timer.now.return_value = clock
                first = M.tick(repo, "a"*40)
                self.assertEqual(first[0]["status"], "partial")
                self.assertEqual(M.tick(repo, "a"*40), [])
                self.assertEqual(offline.call_count, 1)
                receipt = json.loads((ops / "receipts" / first[0]["receipt"]).read_bytes())
                self.assertEqual(receipt["dispatch"], "manual")
                self.assertEqual(receipt["lateBySeconds"], 0)
                self.assertEqual(M.status(repo)["latest"]["morning"]["receipt"], first[0]["receipt"])
                missed = M.missed_slots(ops / "receipts", clock, datetime.fromisoformat("2026-12-24T23:00:00Z"))
                self.assertTrue(any("before-open" in p for p in missed))
                self.assertTrue(any("preflight" in p for p in missed))
                self.assertNotIn(first[0]["receipt"], missed)
                (ops / "STOP").touch()
                timer.now.return_value = datetime.fromisoformat("2026-12-22T01:15:05Z")
                with self.assertRaisesRegex(M.morning.MorningError, "operator-stop"):
                    M.tick(repo, "a"*40)

    def test_lane_failure_does_not_hide_candidate_status_or_run_models(self):
        with patch.object(M, "intraday_status", return_value={"status": "unqualified"}), patch.object(
                M.intake, "locked_status", side_effect=ValueError("private/path")), patch.object(M.daily, "run_daily") as run:
            result = M.offline(Path("/unused"), datetime.now(timezone.utc), include_intraday=True)
            self.assertEqual(result["intraday"]["status"], "unqualified")
            self.assertEqual(M.receipt_status(result), "blocked")
            self.assertNotIn("private/path", str(result))
            run.assert_not_called()

    def test_waiting_for_volume_uses_read_only_replay(self):
        pending = ["2026-12-21"]
        entry = {"latestDate": "2026-12-18", "retrievedAtUtc": "2026-12-20T03:12:00Z", "missingDates": pending,
                 "lateDates": [], "correctedDates": [], "lastAttemptError": None}
        status = dict(status="incomplete", archiveHead="a"*64, receiptCount=2, latestExpectedDate=pending[0],
                      pendingVolumeDates=pending, providerSuspended=False, datasets={"SPY": entry, "QQQ": entry})
        order = []

        @contextmanager
        def locked(repo):
            order.append("locked")
            yield status
            order.append("released")

        def daily(*args, **kwargs):
            order.append("daily")
            return {"status": "complete", "results": []}

        def studies(*args):
            order.append("studies")
            return {"H2H3": {"status": "observing"}}

        fake = SimpleNamespace(run_studies=studies)
        with patch.dict(sys.modules, {"tools.forward_studies": fake}), patch.object(
                M.intake, "locked_status", side_effect=locked), patch.object(
                M.daily, "run_daily", side_effect=daily) as run:
            result = M.offline(Path("/unused"), datetime.fromisoformat("2026-12-21T22:30:00Z"), include_intraday=False)
            self.assertTrue(run.call_args.kwargs["replay"])
            self.assertEqual(order, ["locked", "daily", "released", "studies"])
            self.assertEqual(result["daily"]["newPredictions"], 0)
            self.assertEqual(result["daily"]["nextCheckUtc"], "2026-12-22T01:15:00Z")

    def test_replay_blocker_surfaces_and_heterogeneous_studies_are_safe(self):
        waiting = {"status": "waiting-for-vendor-completion", "previousCycleReplay": {"status": "blocked"}}
        self.assertEqual(M.receipt_status({"daily": waiting, "studies": {"version": 1}}), "blocked")
        self.assertEqual(M.receipt_status({"studies": ["unexpected"]}), "blocked")
        waiting["previousCycleReplay"]["status"] = "complete"
        self.assertEqual(M.receipt_status({"daily": waiting}), "waiting-for-vendor-completion")

    def test_known_producer_orphan_recovery_and_unrelated_links(self):
        with tempfile.TemporaryDirectory(dir=Path(tempfile.gettempdir()).resolve()) as t:
            repo = Path(t)
            ops = repo / M.OPS
            ops.mkdir(mode=0o700, parents=True)
            with patch.object(M, "datetime", wraps=datetime) as timer, patch.object(
                    M, "offline", return_value={"intraday": {"status": "unqualified"}}):
                timer.now.return_value = datetime.fromisoformat("2026-12-21T22:30:00Z")
                report, = M.tick(repo, "a"*40)
                path = ops / "receipts" / report["receipt"]
                for file in (ops / "enrolled.txt", path):
                    pending = file.parent / ".pending-a1b2c3d4"
                    os.link(file, pending)
                    M.status(repo)
                    self.assertTrue(pending.exists())
                    self.assertEqual(M.tick(repo, "a"*40), [])
                    self.assertFalse(pending.exists())
                os.link(path, path.parent / "unrelated")
                with self.assertRaises(M.private.EconomicError):
                    M.tick(repo, "a"*40)

    def test_partial_and_mismatched_candidates_do_not_hide_complete_revision(self):
        import test_intraday_qualification as fixtures

        case = fixtures.IntradayQualificationTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.write_json(case.root / "capture-config.json", case.capture_value)
        for defect in ("gap", "mismatch"):
            record = json.loads(case.original_candidate)
            rows = record["content"]["sourceBars"]
            if defect == "gap":
                rows["OneMinute"].pop(12)
                record["metadata"]["coverage"]["OneMinute"].update(coreBars=389, missingCoreBars=1)
            else:
                rows["FifteenMinutes"][0]["high"] = "102"
            record["metadata"]["crossCheck"] = M.capture._comparison(*(
                {M.morning.utc(row["fromDate"]): row for row in rows[k]} for k in ("OneMinute", "FifteenMinutes")))
            case.replace_candidate(record)
            with self.assertRaises(M.morning.MorningError):
                case.qualify()
            partial = json.loads(case.candidate.read_bytes())
            target = case.archive / f"candidate-{fixtures.DATE}-{partial['contentSha256']}.json"
            case.write_bytes(target, case.candidate.read_bytes())
            case.write_bytes(case.candidate, case.original_candidate)
        with patch.object(M, "CAPTURE", Path(".")), patch.object(
                M.morning, "process", return_value={"status": "fitted"}) as learner:
            result = M.intraday_status(case.root, fixtures.CUTOFF, case.config)
            learner.assert_called_once()
            self.assertEqual((result["candidateVersions"], result["completeSessions"]), (3, 1))
            self.assertEqual(sorted((item["missingOneMinute"], item["mismatchedNativeOhlc"])
                                    for item in result["incompleteVersions"]), [(0, 1), (1, 0)])
            target.write_bytes(target.read_bytes() + b" ")
            with self.assertRaisesRegex(M.morning.MorningError, "candidate-digest"):
                M.intraday_status(case.root, fixtures.CUTOFF)
