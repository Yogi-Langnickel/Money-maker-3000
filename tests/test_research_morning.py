"""Offline dispatcher contracts, including wake-up and US/Australian DST."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from contextlib import contextmanager
from itertools import chain, repeat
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
    @staticmethod
    def missing_report(day, *symbols):
        previous = M.intake.SESSIONS[M.intake.SESSIONS.index(day) - 1]
        return {"status": "incomplete" if symbols else "ready", "latestExpectedDate": day,
                "providerSuspended": False, "pendingVolumeDates": [],
                "datasets": {s: {"missingDates": [day] if s in symbols else [],
                                 "lastAttemptAtUtc": M.morning.stamp(M.intake.clock(day, 20, 15)),
                                 "latestDate": previous if s in symbols else day}
                             for s in M.intake.SYMBOLS}}

    def test_preflight_retries_holiday_gap_once_per_slot_until_fresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp).resolve()
            ops = repo / M.OPS
            ops.mkdir(mode=0o700, parents=True)
            with (patch.object(M, "datetime", wraps=datetime) as timer,
                  patch.object(M, "offline", return_value={}),
                  patch.object(M.intake, "status") as replay,
                  patch.object(M, "collect", return_value={"status": "incomplete", "exitCode": 1}) as collect):
                for day, missing, attempts in ((25, ("SPY", "QQQ"), 0), (26, ("SPY", "QQQ"), 1),
                                               (27, ("QQQ",), 2), (28, (), 2)):
                    timer.now.return_value = datetime(2026, 12, day, 9, 15, 1,
                                                      tzinfo=M.morning.MELBOURNE).astimezone(M.UTC)
                    replay.return_value = self.missing_report("2026-12-24", *missing)
                    result = M.tick(repo, "a"*40)[-1]
                    self.assertEqual(result["slot"], "preflight")
                    self.assertEqual(M.tick(repo, "a"*40), [])
                    self.assertEqual(collect.call_count, attempts)
                    self.assertEqual(replay.call_count, day - 25)
                    doc = json.loads((ops / "receipts" / result["receipt"]).read_bytes())
                    if day in (26, 27):
                        self.assertEqual(doc["status"], "blocked")
                        self.assertEqual(doc["results"]["collection"], collect.return_value)
                    else:
                        self.assertEqual(doc["results"]["collection"]["status"], "no-new-closed-vintage")

    def test_weekend_preflight_tracks_both_timezones_and_next_open(self):
        for friday, monday, ny_hour in (("2026-12-18", "2026-12-21", 17),
                                        ("2027-03-19", "2027-03-22", 18),
                                        ("2027-04-16", "2027-04-19", 19)):
            with self.subTest(friday=friday):
                local = datetime.fromisoformat(monday + "T09:15").replace(tzinfo=M.morning.MELBOURNE)
                self.assertEqual(local.astimezone(M.intake.NY).hour, ny_hour)
                replay = lambda: self.missing_report(friday, "SPY")
                self.assertTrue(M.preflight_needed(local, replay))
                self.assertTrue(M.preflight_needed(M.intake.clock(monday, 9, 29), replay))
                self.assertFalse(M.preflight_needed(M.intake.clock(monday, 9, 30), self.fail))
        self.assertFalse(M.preflight_needed(M.intake.clock("2026-12-24", 19, 59), self.fail))
        self.assertTrue(M.preflight_needed(M.intake.clock("2026-12-24", 20),
                                           lambda: self.missing_report("2026-12-24", "SPY")))
        for day in ("2027-12-31", "2028-01-01"):
            with self.assertRaisesRegex((M.morning.MorningError, M.intake.Blocked), "calendar-extension"):
                M.preflight_needed(M.intake.clock(day, 21), self.fail)

    def test_preflight_rejects_suspended_invalid_or_stale_evidence(self):
        now = M.intake.clock("2026-12-25", 17, 15)
        report = self.missing_report("2026-12-24", "SPY")
        for change in ({"status": "ready"}, {"status": "unknown"}, {"providerSuspended": True},
                       {"providerSuspended": None}, {"pendingVolumeDates": ["2026-12-24"]},
                       {"latestExpectedDate": "2026-12-23"}, {"datasets": {"SPY": report["datasets"]["SPY"]}}):
            with self.subTest(change=change), self.assertRaises(M.morning.MorningError):
                M.preflight_needed(now, lambda: {**report, **change})
        spy = report["datasets"]["SPY"]
        for missing in ("2026-12-24", [M.intake.SESSIONS[0]], ["2026-12-24"]*2, ["2026-12-25"], []):
            spy["missingDates"] = missing
            with self.subTest(missing=missing), self.assertRaises(M.morning.MorningError):
                M.preflight_needed(now, lambda: report)
        spy.update(missingDates=["2026-12-23"], latestDate="2026-12-22")
        self.assertFalse(M.preflight_needed(now, lambda: report))

    def test_preflight_does_not_collect_on_failed_replay_stop_or_expired_window(self):
        for failure, reason in (("prefix", "verify-private-inputs-and-runtime"), ("rights", "guest-rights-required"),
                                ("partial", "preflight-already-attempted"), ("transport", "preflight-already-attempted"),
                                ("stop", "operator-stop"), ("delay", "preflight-window-closed")):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as tmp:
                repo = Path(tmp).resolve()
                ops = repo / M.OPS
                ops.mkdir(mode=0o700, parents=True)

                def replay(root):
                    if failure == "prefix":
                        raise FileNotFoundError("private/path")
                    if failure == "rights":
                        raise M.intake.Blocked("guest-rights-required")
                    if failure == "stop":
                        (ops / "STOP").touch()
                    if failure == "delay":
                        timer.now.return_value = datetime.fromisoformat("2026-12-25T22:30:00Z")
                    report = self.missing_report("2026-12-24", "QQQ")
                    if failure in ("partial", "transport"):
                        entry = report["datasets"]["SPY" if failure == "partial" else "QQQ"]
                        entry["lastAttemptAtUtc"] = "2026-12-25T22:15:00Z"
                        if failure == "transport":
                            entry["lastAttemptError"] = "transport-failure"
                        tomorrow = datetime.fromisoformat("2026-12-26T22:15:00Z")
                        self.assertTrue(M.preflight_needed(tomorrow, lambda: report, target=tomorrow))
                    return report

                with (patch.object(M, "datetime", wraps=datetime) as timer,
                      patch.object(M, "offline", return_value={}),
                      patch.object(M.intake, "status", side_effect=replay),
                      patch.object(M, "collect") as collect):
                    timer.now.return_value = datetime.fromisoformat("2026-12-25T22:15:00Z")
                    result = M.tick(repo, "a"*40)[-1]
                    doc = json.loads((ops / "receipts" / result["receipt"]).read_bytes())
                    self.assertEqual(doc["results"]["collection"], {"status": "blocked", "reason": reason})
                    collect.assert_not_called()

    def test_clock_rollback_cannot_start_early_or_seal_an_invalid_preflight(self):
        target = datetime.fromisoformat("2026-12-25T22:15:00Z")
        started = target + timedelta(milliseconds=100)
        for stage, offset, missing in (("dispatch", -2000, ("SPY",)), ("replay", 200, ("SPY",)),
                                       ("publication", 200, ())):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as tmp:
                repo = Path(tmp).resolve()
                ops = repo / M.OPS
                ops.mkdir(mode=0o700, parents=True)
                receipts = M.private.private_directory(ops / "receipts", create=True)
                M.private.write_once(ops / "enrolled.txt", M.morning.stamp(target).encode())
                with (patch.object(M, "datetime", wraps=datetime) as timer,
                      patch.object(M, "due", return_value=[("preflight", target)]),
                      patch.object(M.intake, "status", return_value=self.missing_report("2026-12-24", *missing)) as replay,
                      patch.object(M, "collect", return_value={"status": "complete", "exitCode": 0}) as collect):
                    now = target + timedelta(milliseconds=offset)
                    timer.now.side_effect = chain([started, now], repeat(target - timedelta(seconds=1)))
                    with self.assertRaisesRegex(M.morning.MorningError, "dispatch-clock-regression"):
                        M.tick(repo, "a"*40)
                    collect.assert_not_called()
                    self.assertEqual(replay.call_count, int(stage != "dispatch"))
                    self.assertEqual(list(receipts.iterdir()), [])
                    timer.now.side_effect = None
                    timer.now.return_value = target + timedelta(seconds=1)
                    self.assertEqual(M.tick(repo, "a"*40)[0]["status"], "complete")
                    self.assertEqual(M.tick(repo, "a"*40), [])
                    self.assertEqual(collect.call_count, int(bool(missing)))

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
