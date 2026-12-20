"""Generated temporary observed-style contracts. Never private empirical data."""
from __future__ import annotations

from datetime import date, timedelta
import hashlib
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from money_maker_3000 import daily_research as D

L = D.learning


class DailyResearchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(tempfile.gettempdir()).resolve())
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = self.root / "store"
        self.legacy = self.root / "frozen"
        self.days = [(date(2026, 11, 30) + timedelta(days=i)).isoformat() for i in range(-850, 60)
                     if i % 7 < 5 and i not in (25, 32)]
        self.forward = [d for d in self.days if d >= "2026-11-30"]
        self.report = {"status": "ready", "source": "kibot", "sessions": self.forward,
                       "earlyCloseDates": ["2026-12-24"], "providerSuspended": False, "datasets": {}}
        self.strategy = "volatility-band-accumulator"
        for module in (D.research, D.forward):
            timer = patch.object(module, "now", side_effect=lambda: self.now)
            timer.start()
            self.addCleanup(timer.stop)
        self.snapshot(D.BASELINE)
        entry = self.report["datasets"]["SPY"]
        bars, m = D._input(self.report, "SPY", False)
        # Derive the pinned legacy plan through its public helper contract.
        count = len(bars)
        train, valid = bars[count*3//5-1].date, bars[count*4//5-1].date
        plan = dict(version="money-maker-learning-session.v1", pipelineVersion=L.VERSION,
                    datasetSha256=m["sha256"], symbol="SPY", sourceSha256=L._digest("kibot"),
                    priceBasis="unadjusted", classification="observed-attested", strategy=self.strategy,
                    horizonBars=5, trainEnd=train, validationEnd=valid, datasetRows=count,
                    datasetFirstDate=bars[0].date, datasetLastDate=D.BASELINE, provider="kibot",
                    retention=D.RETENTION, subscriptionVerification="operator-attestation-only")
        folder = self.legacy / L._digest(plan)
        folder.mkdir(mode=0o700, parents=True)
        artifact = L.train(entry["csvPath"], entry["manifestPath"], strategy=self.strategy, horizon_bars=5,
                           train_end=train, validation_end=valid)
        L.write_artifact(artifact, folder / "model.json")
        (folder / "plan.json").write_bytes(L._canonical(plan))
        (folder / "report.json").write_bytes(L._canonical(
            dict(version=plan["version"], planSha256=folder.name, modelSha256=artifact["sha256"])))

    def snapshot(self, latest):
        days = [d for d in self.days if d <= latest]
        lines = ["symbol,date,open,high,low,close,volume,source"]
        for i, d in enumerate(days):
            v = round(100 + 5 * math.sin(i/5), 3)
            lines.append(f"SPY,{d},{v},{v},{v},{v},1,kibot")
        csv, manifest = self.root / "bars.csv", self.root / "manifest.json"
        csv.write_bytes(("\n".join(lines)+"\n").encode())
        manifest.write_bytes(L._canonical(dict(
            version="learning-dataset.v1", symbol="SPY", source="kibot", classification="observed-attested",
            sourceEvidence="temporary contract", licenseEvidence="temporary contract", attribution="test only",
            rightsEvidence="test only", priceBasis="unadjusted", rowCount=len(days),
            sha256=hashlib.sha256(csv.read_bytes()).hexdigest())))
        observed = {d: (date.fromisoformat(d)+timedelta(days=1)).isoformat()+"T01:05:00Z"
                    for d in self.forward if d <= latest}
        self.now = observed[latest].replace("01:05", "01:15")
        self.report["latestExpectedDate"] = latest
        self.report["datasets"]["SPY"] = dict(
            csvPath=str(csv), manifestPath=str(manifest), firstObservedAtUtc=observed,
            latestDate=latest, retrievedAtUtc=observed[latest], missingDates=[], lateDates=[], correctedDates=[],
            correctedFields={}, lastAttemptError=None)

    def run_cycle(self, replay=False):
        return D.run_daily(self.report, self.store, self.legacy, replay=replay)

    def test_cycle_retry_stop_recovery_maturity_and_replay(self):
        self.snapshot("2026-12-11")
        first = self.run_cycle()
        self.assertEqual(first["status"], "partial", first["blocked"])
        item, = first["results"]
        self.assertEqual(item["predictions"]["created"], 3)
        self.assertEqual(item["shadow"]["decisions"], 1)  # only imported incumbent beyond known history
        self.assertEqual(item["forward"]["validScored"], 0)
        retry, = self.run_cycle()["results"]
        self.assertEqual(retry["predictions"]["created"], 0)
        self.assertEqual(retry["shadow"]["newDecisions"], 0)
        self.snapshot("2026-12-18")
        (self.store / "STOP").touch()
        self.assertEqual(self.run_cycle()["blocked"], [{"reason": "daily-operator-stop"}])
        (self.store / "STOP").unlink()
        result, = self.run_cycle()["results"]
        self.assertEqual(result["scoring"]["matured"], 3)
        self.assertEqual(result["forward"]["validScored"], 3)
        self.assertEqual(result["shadow"]["newDecisions"], 3)
        self.assertEqual(result["experimentId"], item["experimentId"])
        self.assertEqual(result["modelDisposition"], "retained")
        self.assertEqual(result["checkpoints"][0]["completedPairs"], 1)
        self.assertEqual(result["shadow"]["qualifiedEconomicDecisions"], 0)
        self.assertEqual(len(result["shadow"]["segments"]), 1)
        before = sorted(self.store.rglob("*"))
        replay, = self.run_cycle(True)["results"]
        self.assertEqual(before, sorted(self.store.rglob("*")))
        self.assertEqual(result["shadow"]["segments"], replay["shadow"]["segments"])
        self.assertEqual(result["forward"], replay["forward"])
        self.snapshot("2026-12-28")
        self.run_cycle()
        self.snapshot("2026-12-29")
        after, = self.run_cycle()["results"]
        self.assertIn("2026-12-24", after["shadow"]["breaks"])
        for segment in after["shadow"]["segments"]:
            self.assertFalse(segment["first"] <= "2026-12-24" <= segment["last"])
        self.assertTrue(any(s["first"] > "2026-12-24" for s in after["shadow"]["segments"]))

    def test_incomplete_stale_premature_and_wrong_source_fail_closed(self):
        self.snapshot("2026-12-11")
        entry = self.report["datasets"]["SPY"]
        entry["missingDates"] = ["2026-12-11"]
        self.assertEqual(self.run_cycle()["status"], "blocked")
        entry["missingDates"] = []
        self.now = "2026-12-14T14:30:00Z"
        self.assertEqual(self.run_cycle()["blocked"][0]["reason"], "daily-forecast-window-closed")
        self.now = "2026-12-12T12:00:00Z"
        entry["firstObservedAtUtc"]["2026-12-11"] = "2026-12-11T21:01:00Z"
        self.assertEqual(self.run_cycle()["blocked"][0]["reason"], "daily-premature-intake")
        self.snapshot("2026-12-11")
        self.report["source"] = "other"
        self.assertEqual(self.run_cycle()["status"], "blocked")
        self.assertFalse(list(self.store.rglob("forecast-*")))

    def test_stress_passive_cash_stop_and_reserve(self):
        rows = []
        for d, price in zip(self.forward, [100, 101, 75, 70, 80]):
            rows.append(dict(date=d, start=D._ny(d, "09:30").isoformat(), end=D._ny(d, "16:00").isoformat(),
                             availableAt=D._ny(d, "20:00").isoformat(), open=price, high=price, low=price, close=price))
        signals = [dict(index=-1, probabilityUp=.9, availableAt=rows[0]["start"])]
        base, stress = (D._book(rows, signals, bp) for bp in (10, 20))
        self.assertTrue(base["candidate"]["riskStopped"])
        self.assertEqual(base["cash"]["simulatedCosts"], 0)
        self.assertLess(stress["candidate"]["simulatedNetReturn"], base["candidate"]["simulatedNetReturn"])
        self.assertGreaterEqual(D.economic.simulate(rows, signals)["equity"][0]["simulatedCash"], 1900)

    def test_volume_only_revision_v_price_revision_and_waiting_for_volume(self):
        self.snapshot("2026-12-11")
        e = self.report["datasets"]["SPY"]
        e.update(correctedFields={"2026-12-10": ["volume"]}, correctedDates=["2026-12-10"])
        self.assertEqual(self.run_cycle()["status"], "partial")
        e["correctedFields"]["2026-12-10"].append("close")
        self.assertEqual(self.run_cycle()["blocked"][0]["reason"], "daily-review-price-revisions-before-resuming")
        e["correctedFields"]["2026-12-10"].pop()
        e["missingDates"] = ["2026-12-14"]
        self.report.update(status="incomplete", pendingVolumeDates=e["missingDates"], latestExpectedDate="2026-12-14")
        self.now = "2026-12-14T22:30:00Z"
        previous, = self.run_cycle(True)["results"]
        self.assertEqual(previous["latestDate"], "2026-12-11")
        self.assertEqual(previous["predictions"]["created"], 0)
        self.assertEqual(self.run_cycle()["status"], "blocked")

    def test_completed_checkpoint_creates_one_successor_and_replays_both(self):
        self.snapshot("2026-12-11")
        initial, = self.run_cycle()["results"]
        start = date.fromisoformat(self.days[-1])
        more = [(start+timedelta(days=i)).isoformat() for i in range(1, 90)
                if (start+timedelta(days=i)).weekday() < 5]
        self.days.extend(more)
        self.forward.extend(more)
        self.snapshot(more[-2])
        # The statistical gate itself has separate deterministic tests. Here force
        # a completed pair set to exercise the coordinator handoff only.
        with patch.object(D.forward, "evaluate_checkpoint", return_value={
                "status": "rejected", "completedPairs": 60}):
            successor, = self.run_cycle()["results"]
            retry, = self.run_cycle()["results"]
        self.assertNotEqual(initial["experimentId"], successor["experimentId"])
        self.assertEqual(successor["experimentId"], retry["experimentId"])
        self.assertEqual(retry["shadow"]["newDecisions"], 0)
        replay, = self.run_cycle(True)["results"]
        self.assertEqual(replay["experimentId"], successor["experimentId"])

    def test_open_deadline_checked_in_writer_at_creation_and_publication(self):
        self.snapshot("2026-12-11")
        entry = self.report["datasets"]["SPY"]
        bars, manifest = D._input(self.report, "SPY", False)
        prior, _ = D._legacy(self.legacy, entry, bars, manifest, self.strategy)
        self.store.mkdir(mode=0o700)
        store = D.research.EvidenceStore(self.store / f"SPY-{self.strategy}")
        experiment = D._register(store, bars, manifest, self.strategy, prior)
        ids = [m["id"] for m in experiment["payload"]["models"]]
        deadline = "2026-12-14T14:30:00Z"
        params = dict(retention=D.RETENTION, retrieved_at=entry["retrievedAtUtc"],
                      completed_at="2026-12-12T01:00:00Z")
        for samples in (1, 2, 3):
            with patch.object(D.forward, "now", side_effect=[self.now]*samples + [deadline]), self.assertRaisesRegex(
                    L.LearningError, "daily-forecast-window-closed"):
                D.forward.record_predictions(store, bars, manifest, ids, deadline=deadline, **params)
            self.assertEqual(store.records("forecast"), [])
        with patch.object(D.forward, "now", return_value=deadline):
            D.forward.record_predictions(store, bars, manifest, ids, **params)
        self.snapshot("2026-12-18")
        self.assertEqual(self.run_cycle()["blocked"][0]["reason"], "daily-stored-forecast-after-open")
        self.assertEqual(store.records("score"), [])
