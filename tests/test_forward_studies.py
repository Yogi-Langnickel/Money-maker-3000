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
        self.report = {"sessions": self.days, "latestExpectedDate": self.days[14], "archiveHead": k.digest(b"snapshot"),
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

    def test_disputed_close_windows_follow_the_enrollment_grid(self):
        # Synthetic rows at lags 266, 248 and 16 before the registered first
        # origin. Count the scheduled sessions even across an intake gap.
        dates = []
        for day, length in (("2025-11-28", 18), ("2025-12-24", 232), ("2026-11-27", 1)):
            dates.extend((date.fromisoformat(day) + timedelta(days=i)).isoformat() for i in range(length))
        history = {s: dict.fromkeys(dates) for s in k.SYMBOLS}
        del history["QQQ"]["2026-11-27"]
        holds = f.unverified_closes(history, self.first)
        self.assertEqual(holds, {
            "H6": {day: {s: list(range(1, count+1)) for s in k.SYMBOLS}
                   for day, count in [("2025-11-28", 2), ("2025-12-24", 5), ("2026-11-27", 52)]},
            "H7": {"2026-11-27": {"SPY": [23], "QQQ": [23]}}})
        shifted = f.unverified_closes(history, self.days[16])
        self.assertNotIn("H7", shifted)
        self.assertEqual(shifted["H6"]["2025-11-28"]["SPY"], [1, 2])
        self.assertEqual(f.unverified_closes(history, self.days[17])["H6"]["2025-11-28"]["SPY"], [1])

    def theory_window(self, volume=False):
        # Synthetic calendar extension, balanced affected groups. No private
        # observations or projections of the exchange schedule.
        days = self.days + [(date(2028, 1, 1)+timedelta(days=i)).isoformat() for i in range(60)]
        self.report.update(sessions=days, latestExpectedDate=days[315])
        for s in k.SYMBOLS:
            for d in days[16:316]:
                self.bars[s][d] = Bar(s, d, 100, 101, 99, 100, 210, "kibot")
                self.report["datasets"][s]["firstObservedAtUtc"][d] = k.stamp(k.clock(d, 20))
        f.enroll(self.folder, self.days, self.at)

        def bound(folder, bars, report, day, deadline, at):
            arm = ((days.index(day) - 15) // 5) % 2
            groups = {"H6": arm, "H7": arm, "H8": arm if volume else "excluded"}
            return {"day": day, "status": "bound", "values": {s: {"groups": groups} for s in k.SYMBOLS}}

        self.enterContext(patch.object(f, "bind", side_effect=bound))
        return k.clock(days[316], 9, 30)

    def test_theory_holds_wait_for_deadline_and_survive_replay(self):
        deadline = self.theory_window()
        path = self.folder / "theory-scorecard.json"
        with patch.object(f, "outcome", side_effect=AssertionError), patch.object(f, "contrasts", side_effect=AssertionError):
            early = f.theories(self.folder, self.report, self.bars, deadline-timedelta(microseconds=1))
            self.assertEqual((early["status"], early["boundOrigins"], early["matured"]), ("observing", 60, 60))
            self.assertEqual(early["unverifiedCloses"]["H7"]["2026-11-27"]["SPY"], [23])
            self.assertFalse(path.exists())
            saved = {p: p.read_bytes() for p in self.folder.iterdir()}
            final = f.theories(self.folder, self.report, self.bars, deadline)
        self.assertEqual(final["status"], "withheld")
        for h in ("H6", "H7"):
            self.assertEqual(final[h], {"status": "withheld", "reason": "unverified-close"})
        self.assertEqual(final["H8"]["reason"], "insufficient-primary-group")
        self.assertEqual(f.existing(path), final)
        saved[path] = path.read_bytes()
        with patch.object(f, "UNVERIFIED_SEED_CLOSES", {}), patch.object(f, "final_theories", side_effect=AssertionError):
            self.assertEqual(f.theories(self.folder, self.report, self.bars, deadline+timedelta(hours=3)), final)
        self.assertEqual(saved, {p: p.read_bytes() for p in self.folder.iterdir()})

    def test_independent_volume_comparison_survives_close_hold(self):
        deadline = self.theory_window(volume=True)
        with patch.object(f, "outcome", wraps=f.outcome) as outcome:
            result = f.theories(self.folder, self.report, self.bars, deadline)
        self.assertEqual(result["status"], "partial")
        self.assertEqual({call.args[0] for call in outcome.call_args_list}, {"H8"})
        for s in k.SYMBOLS:
            self.assertEqual(result["H8"][s]["status"], "scored")
        with patch.object(f, "final_theories", side_effect=AssertionError):
            self.assertEqual(f.theories(self.folder, self.report, self.bars, deadline), result)

    def test_conflicting_theory_comparison_is_never_returned_or_rewritten(self):
        deadline = self.theory_window()
        path = self.folder / "theory-scorecard.json"
        f.freeze(path, {"plan": f.PLAN, "status": "partial", "H7": {"QQQ": {"difference": 1}}})
        saved = path.read_bytes()
        with patch.object(f, "final_theories", side_effect=AssertionError):
            for when, status in ((deadline-timedelta(seconds=1), "observing"), (deadline, "withheld")):
                result = f.theories(self.folder, self.report, self.bars, when)
                self.assertEqual(result["status"], status)
                self.assertTrue(result["conflictingScorecard"])
                self.assertNotIn("H7", result)
                self.assertEqual(path.read_bytes(), saved)

    def test_premature_volume_score_does_not_escape_through_a_partial_card(self):
        f.enroll(self.folder, self.days, self.at)
        self.report["latestExpectedDate"] = self.first
        at = k.clock(self.first, 21)
        path = self.folder / "theory-scorecard.json"
        f.freeze(path, {"plan": f.PLAN, "status": "partial", "H6": f.CLOSE_HOLD, "H7": f.CLOSE_HOLD,
                        "H8": {"SPY": {"status": "scored", "difference": 99}}})
        saved = path.read_bytes()
        with patch.object(k, "now", return_value=at):
            result = f.theories(self.folder, self.report, self.bars, at)
        self.assertTrue(result["conflictingScorecard"])
        self.assertEqual((result["boundOrigins"], result["matured"]), (1, 0))
        self.assertNotIn("H8", result)
        self.assertEqual(path.read_bytes(), saved)

    def test_replay_checks_inventory_arm_counts_and_volume_without_rescoring(self):
        deadline = self.theory_window(volume=True)
        valid = f.theories(self.folder, self.report, self.bars, deadline)
        self.assertEqual(valid["status"], "partial")
        path = self.folder / "theory-scorecard.json"
        saved = path.read_bytes()
        with (patch.object(f, "outcome", side_effect=AssertionError), patch.object(f, "contrasts", side_effect=AssertionError)):
            for changes in ({"status": "withheld"}, {"recordedAtUtc": k.stamp(deadline-timedelta(seconds=1))},
                            {"H7": valid["H8"]}):
                with self.subTest(changes=changes), tempfile.TemporaryDirectory() as tmp:
                    folder = Path(tmp).resolve()
                    f.enroll(folder, self.days, self.at)
                    f.freeze(folder / path.name, {**valid, **changes})
                    result = f.theories(folder, self.report, self.bars, deadline)
                    self.assertTrue(result["conflictingScorecard"])
                    self.assertNotIn("H8", result)

            bind = f.bind.side_effect
            for group in ("pending-overnight-rebuild", "excluded"):
                def altered(*args):
                    rec = bind(*args)
                    rec["values"]["SPY"]["groups"]["H8"] = group
                    return rec

                with (patch.object(f, "bind", side_effect=altered),
                      patch.object(f, "check_volume", return_value=None),
                      patch.object(f, "freeze", side_effect=lambda path, value: value)):
                    result = f.theories(self.folder, self.report, self.bars, deadline)
                    self.assertTrue(result["conflictingScorecard"])
                    self.assertNotIn("H8", result)
            seen = self.report["datasets"]["QQQ"]["firstObservedAtUtc"]
            seen[self.report["sessions"][315]] = k.stamp(deadline)
            result = f.theories(self.folder, self.report, self.bars, deadline)
            self.assertTrue(result["conflictingScorecard"])
            self.assertNotIn("H8", result)
        self.assertEqual(path.read_bytes(), saved)

    def test_replay_rejects_invalid_contrast_fields_and_numeric_lookalikes(self):
        deadline = self.theory_window(volume=True)
        valid = f.theories(self.folder, self.report, self.bars, deadline)
        existing = f.existing
        bad = {"difference": [{}, True, float("inf")], "definedReplicates": [-1, True, 0, 1.5, 2001],
               "descriptiveBlockRange": [None, "range", [0], [1, 0], [False, 1], [0, float("nan")]],
               "counts": [[30., 30.]]}
        for field, values in bad.items():
            for value in values:
                spy = {**valid["H8"]["SPY"], field: value}
                card = {**valid, "H8": {**valid["H8"], "SPY": spy}}
                with (self.subTest(field=field, value=value), patch.object(f, "existing", side_effect=lambda p:
                      card if p.name == "theory-scorecard.json" else existing(p)),
                      patch.object(f, "outcome", side_effect=AssertionError)):
                    result = f.theories(self.folder, self.report, self.bars, deadline)
                    self.assertTrue(result["conflictingScorecard"])
                    self.assertNotIn("H8", result)
        empty = {"difference": 0, "definedReplicates": 0, "descriptiveBlockRange": None}
        self.assertTrue(f.valid_contrast(empty))
        self.assertFalse(f.valid_contrast({**empty, "descriptiveBlockRange": [0, 1]}))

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
        self.report["archiveHead"] = k.digest(b"refreshed")
        for s in k.SYMBOLS:
            self.report["datasets"][s]["latestMatchingVintageUtc"][self.first] = k.stamp(before)
        self.assertEqual(f.check_volume(self.folder, rec, self.report, nxt, before),
                         "reconfirmed-no-provider-rebuild-marker")

    def preopen_origin(self):
        day, nxt = self.first, self.days[16]
        at = k.clock(nxt, 8, 15)
        for i, s in enumerate(k.SYMBOLS):
            self.bars[s][day] = Bar(s, day, 100, 101, 96, 97, 210, "kibot")
            observed = k.stamp(at + timedelta(seconds=i))
            self.report["datasets"][s]["firstObservedAtUtc"][day] = observed
            self.report["datasets"][s]["latestMatchingVintageUtc"][day] = observed
        bound = at + timedelta(seconds=2)
        with patch.object(k, "now", return_value=bound):
            rec = f.bind(self.folder, self.bars, self.report, day, k.clock(nxt, 9, 30), bound)
        return rec, nxt, bound + timedelta(seconds=1)

    def test_preopen_assessment_counts_distinct_receipts_and_never_upgrades(self):
        rec, nxt, at = self.preopen_origin()
        for repeated, expected in [((), "first-observation"), (("SPY",), "mixed-observations"),
                                   (("QQQ",), "mixed-observations"), (k.SYMBOLS, "reconfirmed")]:
            with self.subTest(repeated=repeated), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp).resolve()
                self.report["archiveHead"] = k.digest(b"refreshed") if repeated else rec["archiveHead"]
                matches = {s: k.stamp(at) if s in repeated else rec["values"][s]["firstObservedAtUtc"]
                           for s in k.SYMBOLS}
                for s in k.SYMBOLS:
                    self.report["datasets"][s]["latestMatchingVintageUtc"][self.first] = matches[s]
                reason = expected + "-no-provider-rebuild-marker"
                self.assertEqual(f.check_volume(folder, rec, self.report, nxt, at), reason)
                path = folder / f"volume-{self.first}.json"
                self.assertEqual(f.existing(path)["matchingVintageUtc"], matches)
                saved = path.read_bytes()
                later = k.clock(nxt, 9)
                self.report["archiveHead"] = k.digest(b"later")
                for s in k.SYMBOLS:
                    self.report["datasets"][s]["latestMatchingVintageUtc"][self.first] = k.stamp(later)
                self.assertEqual(f.check_volume(folder, rec, self.report, nxt, later), reason)
                self.assertEqual(path.read_bytes(), saved)
                self.assertEqual(f.comparison_plan([rec] * 60, {})["H8"]["status"], "withheld")

    def test_origin_snapshot_allows_prior_repeats_but_blocks_post_binding_receipts(self):
        rec, nxt, at = self.preopen_origin()
        path = self.folder / f"volume-{self.first}.json"
        bound = f.volume_time(rec["recordedAtUtc"])
        early = k.stamp(bound - timedelta(microseconds=1))
        for s in k.SYMBOLS:
            self.report["datasets"][s]["latestMatchingVintageUtc"][self.first] = early
        late = k.stamp(bound + timedelta(microseconds=1))
        self.report["datasets"]["QQQ"]["latestMatchingVintageUtc"][self.first] = late
        self.assertEqual(f.check_volume(self.folder, rec, self.report, nxt, at), "waiting-for-preopen-recheck")
        self.assertFalse(path.exists())
        self.report["datasets"]["QQQ"]["latestMatchingVintageUtc"][self.first] = k.stamp(bound)
        expected = "reconfirmed-no-provider-rebuild-marker"
        self.assertEqual(f.check_volume(self.folder, rec, self.report, nxt, at), expected)
        prior = f.existing(path)
        self.assertEqual(f.sealed_volume_status(rec, prior, nxt, at), expected)
        prior["matchingVintageUtc"]["QQQ"] = late
        with self.assertRaisesRegex(k.Blocked, "invalid-volume-assessment"):
            f.sealed_volume_status(rec, prior, nxt, at)
        with self.assertRaisesRegex(k.Blocked, "invalid-volume-archive"):
            f.sealed_volume_status(rec, {**prior, "archiveHead": ""}, nxt, at)
        refreshed = {**prior, "archiveHead": k.digest(b"refresh")}
        self.assertEqual(f.sealed_volume_status(rec, refreshed, nxt, at), expected)

    def test_volume_missing_stale_reversed_or_future_cannot_repair_a_miss(self):
        rec, nxt, at = self.preopen_origin()
        self.report["archiveHead"] = k.digest(b"refreshed")
        path = self.folder / f"volume-{self.first}.json"
        opens = k.clock(nxt, 9, 30)
        for latest in (None, k.clock(nxt, 7, 59), k.clock(nxt, 8, 14), at + timedelta(microseconds=1), opens):
            with self.subTest(latest=latest):
                self.report["datasets"]["QQQ"]["latestMatchingVintageUtc"] = (
                    {} if latest is None else {self.first: k.stamp(latest)})
                self.assertEqual(f.check_volume(self.folder, rec, self.report, nxt, at),
                                 "waiting-for-preopen-recheck")
                self.assertFalse(path.exists())
        self.assertEqual(f.check_volume(self.folder, rec, self.report, nxt, opens), "missed-preopen-recheck")
        saved = path.read_bytes()
        self.report["datasets"]["QQQ"]["latestMatchingVintageUtc"][self.first] = k.stamp(at)
        self.assertEqual(f.check_volume(self.folder, rec, self.report, nxt, opens), "missed-preopen-recheck")
        self.assertEqual(path.read_bytes(), saved)

    def test_legacy_volume_remains_unverified_after_refresh_and_invalid_seals_block(self):
        rec, nxt, at = self.preopen_origin()
        later = k.clock(nxt, 10)
        path = self.folder / f"volume-{self.first}.json"
        old = {"day": self.first, "origin": k.digest(k.encode(rec)), "recordedAtUtc": k.stamp(at),
               "archiveHead": self.report["archiveHead"], "status": "reconfirmed-no-provider-rebuild-marker"}
        f.freeze(path, old)
        saved = path.read_bytes()
        self.report["archiveHead"] = k.digest(b"refreshed")
        for s in k.SYMBOLS:
            self.report["datasets"][s]["latestMatchingVintageUtc"][self.first] = k.stamp(k.clock(nxt, 9))
        self.assertEqual(f.check_volume(self.folder, rec, self.report, nxt, later),
                         "legacy-preopen-observation-no-provider-rebuild-marker")
        self.assertEqual(path.read_bytes(), saved)
        for changes in ({"status": "missed-preopen-recheck"}, {"recordedAtUtc": k.stamp(k.clock(nxt, 9, 30))},
                        {"recordedAtUtc": k.stamp(k.clock(nxt, 8, 15))}, {"origin": "different"},
                        {"matchingVintageUtc": {"SPY": k.stamp(at)}},
                        *({"matchingVintageUtc": {"SPY": rec["recordedAtUtc"], "QQQ": value}} for value in
                          (rec["values"]["QQQ"]["firstObservedAtUtc"], k.stamp(later), "invalid", None))):
            with (self.subTest(changes=changes), patch.object(f, "existing", return_value={**old, **changes}),
                  self.assertRaisesRegex(k.Blocked, "volume")):
                f.check_volume(self.folder, rec, self.report, nxt, later)

    def test_units_and_chronological_block_contrasts(self):
        dates = self.days[:6]
        self.bars["SPY"][dates[-1]] = Bar("SPY", dates[-1], 100, 106, 96, 105, 210, "kibot")
        self.assertEqual(f.outcome("H7", self.bars["SPY"], dates), 100)
        self.assertAlmostEqual(f.outcome("H8", self.bars["SPY"], dates), 5)
        pairs = [(i % 2, float(i % 2)) for i in range(60)]
        self.assertEqual(f.contrasts(pairs)["descriptiveBlockRange"], [1, 1])
        with self.assertRaises(k.Blocked):
            f.contrasts(pairs[:-1])
