"""Generated prices isolate the forward protocol from private study evidence."""
from datetime import date, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from money_maker_3000.market_history import Bar
from tools import forward_studies as f, kibot_daily as k


class Studies(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        self.days = k.SESSIONS
        self.first = self.days[15]
        history = [(date(2026, 11, 27) - timedelta(days=i)).isoformat() for i in reversed(range(300))]
        self.bars = {s: {d: Bar(s, d, 100, 110, 90, 100, 200, "kibot") for d in history+self.days[:16]}
                     for s in k.SYMBOLS}
        self.at = k.clock("2026-12-20", 10)
        self.report = {"sessions": self.days, "latestExpectedDate": self.days[14], "archiveHead": "snapshot",
                       "status": "ready", "datasets": {s: {
                           "lastAttemptError": None,
                           "firstObservedAtUtc": {d: k.stamp(k.clock(d, 20)) for d in self.days},
                           "latestMatchingVintageUtc": {}} for s in k.SYMBOLS}}

    def test_no_early_score_missing_withheld(self):
        with patch.object(f, "tail_statistics", side_effect=AssertionError):
            result = f.tails(self.folder, self.report, self.bars, self.at)
            self.assertEqual(result["status"], "observing")
            self.report["latestExpectedDate"] = self.days[59]
            result = f.tails(self.folder, self.report, self.bars, k.clock(self.days[60], 10))
            self.assertEqual(result["status"], "withheld")

    def complete_window(self):
        for s in k.SYMBOLS:
            for day in self.days[16:60]:
                self.bars[s][day] = Bar(s, day, 100, 101, 99, 100, 210, "kibot")
        self.report["latestExpectedDate"] = self.days[59]

    def test_disputed_priors_prevent_scoring_even_with_sixty_deliveries(self):
        self.complete_window()
        deadline = k.clock(self.days[60], 9, 30)
        path = self.folder / "tail-scorecard.json"
        with (patch.object(f, "tail_statistics", side_effect=AssertionError),
              patch.object(f, "fingerprint", side_effect=AssertionError)):
            early = f.tails(self.folder, self.report, self.bars, deadline - timedelta(microseconds=1))
            self.assertEqual(early["status"], "observing")
            self.assertEqual(early["reason"], "unverified-prior-close")
            self.assertEqual(early["matchedSessions"], 60)
            self.assertEqual(early["missingElapsed"], [])
            self.assertEqual(early["priorClose"], {
                "date": "2026-11-27", "affectedOutcome": "2026-11-30",
                "unresolvedSymbols": ["SPY", "QQQ"], "missingSymbols": []})
            self.assertEqual(early["invalidPriorCount"], 2)
            self.assertEqual(early["missingPriorCount"], 0)
            self.assertEqual(early["excludedCount"], 0)
            self.assertFalse(path.exists())
            for s in k.SYMBOLS:
                self.report["datasets"][s]["firstObservedAtUtc"]["2026-11-27"] = "2026-11-29T01:00:00Z"
                self.bars[s]["2026-11-27"] = Bar(s, "2026-11-27", 100, 110, 90, 99, 200, "kibot")
            final = f.tails(self.folder, self.report, self.bars, deadline)
            self.assertEqual(final, {**early, "status": "withheld"})
            self.assertEqual(f.existing(path), final)
            with (patch.object(f, "UNVERIFIED_PRIOR_CLOSES", frozenset()),
                  patch.object(f, "freeze", side_effect=AssertionError)):
                self.assertEqual(f.tails(self.folder, self.report, self.bars, deadline + timedelta(days=1)), final)

    def test_missing_prior_and_late_delivery_count_separately(self):
        self.complete_window()
        deadline = k.clock(self.days[60], 9, 30)
        del self.bars["QQQ"]["2026-11-27"]
        with patch.object(f, "tail_statistics", side_effect=AssertionError):
            early = f.tails(self.folder, self.report, self.bars, deadline - timedelta(minutes=1))
            self.assertEqual(early["matchedSessions"], 60)
            self.assertEqual(early["status"], "observing")
            self.assertEqual(early["priorClose"]["missingSymbols"], ["QQQ"])
            self.report["datasets"]["SPY"]["firstObservedAtUtc"][self.days[32]] = k.stamp(deadline)
            result = f.tails(self.folder, self.report, self.bars, deadline + timedelta(hours=2))
        self.assertEqual(result["status"], "withheld")
        self.assertEqual(result["matchedSessions"], 59)
        self.assertEqual(result["missingElapsed"], [self.days[32]])
        self.assertEqual(result["missingElapsedCount"], 1)
        self.assertEqual(result["priorClose"]["missingSymbols"], ["QQQ"])
        self.assertEqual(result["priorClose"]["unresolvedSymbols"], ["SPY"])
        self.assertEqual(result["missingPriorCount"], 1)
        self.assertEqual(result["invalidPriorCount"], 1)

    def test_dispute_suppresses_conflicting_score_without_blocking_other_studies(self):
        path = self.folder / "tail-scorecard.json"
        f.freeze(path, {"protocol": f.TAIL, "status": "scored", "H2": {"supports": True}})
        previous = path.read_bytes()
        f.enroll(self.folder, self.days, self.at)
        self.report.update(providerSuspended=False, latestExpectedDate=self.first)
        read = k.read
        with (patch.object(k, "read", side_effect=lambda p, *args: b"" if args else read(p)),
              patch.object(k, "now", return_value=k.clock(self.first, 21)),
              patch.object(k, "status", return_value=self.report),
              patch.object(f, "load_inputs", return_value=self.bars)):
            result = f.run_studies(self.folder, self.report, self.folder)
        self.assertTrue(result["H2H3"]["conflictingScorecard"])
        self.assertNotIn("H2", result["H2H3"])
        self.assertNotIn("H3", result["H2H3"])
        self.assertEqual(path.read_bytes(), previous)
        self.assertEqual(result["H6H7H8"]["boundOrigins"], 1)

    @patch.object(f, "UNVERIFIED_PRIOR_CLOSES", frozenset())
    def test_tail_recovery_after_deadline_rejects_late_first_receipts(self):
        self.complete_window()
        deadline = k.clock(self.days[60], 9, 30)
        for symbol, index, delay in [("SPY", 59, 30), ("QQQ", 27, 0)]:
            with self.subTest(symbol=symbol), tempfile.TemporaryDirectory() as tmp:
                seen = self.report["datasets"][symbol]["firstObservedAtUtc"]
                with (patch.dict(seen, {self.days[index]: k.stamp(deadline + timedelta(minutes=delay))}),
                      patch.object(f, "tail_statistics", side_effect=AssertionError)):
                    result = f.tails(Path(tmp).resolve(), self.report, self.bars, deadline + timedelta(hours=2))
                    self.assertEqual(result["status"], "withheld")
                    self.assertEqual(result["missingElapsed"], [self.days[index]])
        self.assertEqual(f.tails(self.folder, self.report, self.bars,
                                 deadline + timedelta(hours=2))["status"], "scored")

    def test_theory_recovery_gates_all_outcome_dates_by_final_deadline(self):
        days = [(date(2027, 1, 1) + timedelta(days=i)).isoformat() for i in range(302)]
        self.report.update(sessions=days, latestExpectedDate=days[300])
        end = k.clock(days[301], 9, 30)
        for s in k.SYMBOLS:
            self.bars[s] = {d: Bar(s, d, 100, 101, 99, 100, 210, "kibot") for d in days[:301]}
            self.report["datasets"][s]["firstObservedAtUtc"] = {d: k.stamp(k.clock(d, 20)) for d in days}
        self.report["datasets"]["QQQ"]["firstObservedAtUtc"][days[297]] = k.stamp(end)
        self.report["datasets"]["SPY"]["firstObservedAtUtc"][days[300]] = k.stamp(end + timedelta(minutes=30))
        with (patch.object(f, "enroll", return_value={"first": days[0]}),
              patch.object(f, "bind", return_value={"status": "bound", "values": {}}),
              patch.object(f, "final_theories", side_effect=AssertionError)):
            result = f.theories(self.folder, self.report, self.bars, end + timedelta(hours=2))
            self.assertEqual(result["status"], "withheld")
            self.assertEqual(result["matured"], 59)
            self.assertEqual(result["missingAtDeadline"], [days[297], days[300]])

    @patch.object(f, "UNVERIFIED_PRIOR_CLOSES", frozenset())
    def test_once_only_tie_rank_and_drift(self):
        self.complete_window()
        now = k.clock(self.days[59], 21)
        result = f.tails(self.folder, self.report, self.bars, now)
        self.assertEqual(result["status"], "scored")
        self.assertEqual(result["H2"]["rank"], 3)
        self.assertFalse(result["H2"]["supports"])
        self.assertEqual(result["H3"]["selectedDates"], self.days[:6])
        with patch.object(f, "tail_statistics", side_effect=AssertionError):
            self.assertEqual(result, f.tails(self.folder, self.report, self.bars, now))
            self.bars["QQQ"][self.days[1]] = Bar("QQQ", self.days[1], 100, 104, 95, 96, 200, "kibot")
            with self.assertRaisesRegex(k.Blocked, "drift"):
                f.tails(self.folder, self.report, self.bars, now)

    def test_binding_maturity_and_calendar_extension(self):
        report = self.report
        def check(instant):
            with patch.object(k, "now", return_value=instant):
                return f.theories(self.folder, report, self.bars, instant)
        result = check(self.at)
        self.assertEqual(result["first"], "2026-12-21")
        self.assertTrue(result["calendarExtensionRequired"])
        report["latestExpectedDate"] = self.first
        at = k.clock(self.first, 21)
        self.assertEqual(check(at)["boundOrigins"], 1)
        self.assertEqual(check(at)["matured"], 0)
        for s in k.SYMBOLS:
            for d in self.days[16:21]:
                self.bars[s][d] = Bar(s, d, 100, 101, 99, 100, 210, "kibot")
        report["latestExpectedDate"] = self.days[20]
        later = k.clock(self.days[20], 21)
        self.assertEqual(check(later)["matured"], 1)
        self.assertEqual(check(later)["boundOrigins"], 2)
        self.assertEqual(len(list(self.folder.glob("origin-*"))), 2)
        self.bars["QQQ"][self.first] = Bar("QQQ", self.first, 100, 103, 98, 99, 230, "kibot")
        with self.assertRaisesRegex(k.Blocked, "drift"):
            check(later)

    def test_no_retroactive_origin_or_stale_bind(self):
        end = k.clock(self.days[16], 9, 30)
        self.report["status"] = "incomplete"
        self.assertIsNone(f.bind(self.folder, self.bars, self.report, self.first, end, end-timedelta(minutes=1)))
        self.report["status"] = "ready"
        with patch.object(k, "now", return_value=end):
            rec = f.bind(self.folder, self.bars, self.report, self.first, end, end)
        self.assertEqual(rec["status"], "missed")
        self.assertIsNone(rec["values"])

    def test_no_inferred_volume_completion(self):
        nxt = self.days[16]
        end = k.clock(nxt, 9, 30)
        at = k.clock(self.first, 21)
        self.bars["SPY"][self.first] = Bar("SPY", self.first, 100, 101, 96, 97, 210, "kibot")
        with patch.object(k, "now", return_value=at):
            rec = f.bind(self.folder, self.bars, self.report, self.first, end, at)
        self.assertEqual(rec["values"]["SPY"]["groups"]["H8"], "pending-overnight-rebuild")
        self.assertEqual(f.check_volume(self.folder, rec, self.report, nxt, at), "waiting-for-preopen-recheck")
        before = k.clock(nxt, 8, 15)
        for s in k.SYMBOLS:
            self.report["datasets"][s]["latestMatchingVintageUtc"][self.first] = k.stamp(before)
        self.assertEqual(f.check_volume(self.folder, rec, self.report, nxt, before),
                         "reconfirmed-no-provider-rebuild-marker")

    def test_units_and_chronological_block_contrasts(self):
        dates = self.days[:6]
        self.bars["SPY"][dates[-1]] = Bar("SPY", dates[-1], 100, 106, 96, 105, 210, "kibot")
        outcome = f.outcomes(self.bars["SPY"], dates)
        self.assertEqual(outcome["H7"], 100)
        self.assertAlmostEqual(outcome["H8"], 5)
        pairs = [(i % 2, float(i % 2)) for i in range(60)]
        self.assertEqual(f.contrasts(pairs)["descriptiveBlockRange"], [1, 1])
        with self.assertRaises(k.Blocked):
            f.contrasts(pairs[:-1])
