"""Synthetic tests of timing, version comparison and observation-only H1 pairing."""

from datetime import datetime, timedelta
from types import SimpleNamespace
import unittest
from zoneinfo import ZoneInfo

from tools import spy_evidence as spy


def sessions():
    eastern = ZoneInfo("America/New_York")
    days = (21, 22, 23, 24, 28, 29, 30, 31, 4)
    result = []
    for day in days:
        opened = datetime(2027 if day == 4 else 2026, 1 if day == 4 else 12, day, 9, 30, tzinfo=eastern)
        result.append(SimpleNamespace(date=opened.date().isoformat(), opens=opened,
                                      closes=opened.replace(hour=13 if day == 24 else 16, minute=0)))
    return result


def rate(stamp, *, seen=None, bid="10", delay=None):
    return spy.quote("stream", {"Date": stamp, "Bid": bid, "Ask": "10.02", "LastExecution": "10.01",
                                "QuoteType": delay}, seen or stamp)


def bar():
    return dict(InstrumentID=3000, Interval="1m", OpenTime="2026-12-21T14:30:00Z",
                CloseTime="2026-12-21T14:31:00Z", Open=10, High=11, Low=9, Close="10.01", Volume=3)


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        self.windows = list(spy.windows(sessions(), ["2026-12-21"]))
        self.window = self.windows[0]

    def test_time(self):
        self.assertEqual(spy.timestamp("2026-12-21T01:00:00.1000101+02:00"), "2026-12-20T23:00:00.100010100Z")
        self.assertEqual(spy.ticks("2026-12-21T14:30:00.000000001Z") - spy.ticks(self.window["startUtc"]), 1)
        for bad in ("2026-02-29T00:00:00Z", "2026-12-21T01:00:00.123", "2026-12-21T01:00:00-00:00",
                    "2026-12-21T01:00:00+00:60", "2026-12-21T01:00:00.1234567890Z", None, True):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                spy.timestamp(bad)

    def test_v2_contract_normalization_does_not_grant_freshness(self):
        row = dict(date="2026-12-21T14:30:00.123", instrumentId=3000, quoteType="realtime", bid=10, ask=11)
        seen = "2026-12-21T14:30:01Z"
        value = spy.quote("rates-v2", row, seen)
        self.assertEqual(value["providerTimestampUtc"], "2026-12-21T14:30:00.123000000Z")
        self.assertEqual(value["timestampBasis"], "getRates-utc-contract-no-offset")
        report = spy.compare(self.window, [value], [], [])
        self.assertEqual(report["v2Fresh"], 0)
        self.assertEqual(report["v2Excluded"], {"unconfirmed-offset": 1})
        self.assertIsNone(report["firstObserved"])
        for change in (dict(date="2026-12-21T14:30:00"), dict(date="2026-12-21T14:30:00.1234"),
                       dict(date="2026-12-31T24:01:01.123"), dict(bid=True), dict(bid=12),
                       dict(instrumentId=3001), dict(ask=None)):
            with self.assertRaises(ValueError):
                spy.quote("rates-v2", {**row, **change}, seen)
        with self.assertRaises(ValueError):
            rate(row["date"], seen=seen)

    def test_market_windows(self):
        self.assertEqual(self.windows[-1]["sessionDate"], "2026-12-29")
        early = list(spy.windows(sessions(), ["2026-12-24"]))
        self.assertEqual(early[1]["startUtc"], "2026-12-24T17:45:00.000000000Z")
        summer = [SimpleNamespace(date=f"2027-03-{day}", opens=datetime(2027, 3, day, 9, 30,
                  tzinfo=ZoneInfo("America/New_York")), closes=datetime(2027, 3, day, 16, 0,
                  tzinfo=ZoneInfo("America/New_York"))) for day in (12, 15, 16, 17, 18, 19)]
        windows = list(spy.windows(summer, ["2027-03-12"]))
        self.assertIn("T14:30", windows[0]["startUtc"])
        self.assertIn("T13:30", windows[2]["startUtc"])

    def test_common_support_and_candle_updates(self):
        start, end = bar()["OpenTime"], bar()["CloseTime"]
        update = spy.candle("1m", bar(), start, stream=True)
        change = spy.candle("1m", dict(bar(), Close=11), end, stream=True)
        native = spy.candle("1m", dict(instrumentID=3000, fromDate=start, open=10, high=11, low=9,
                                       close="10.01", volume=7), end, stream=False)
        report = spy.compare(self.window, [rate(start), rate("2026-12-21T14:30:59Z")], [update, change], [native],
                             acknowledged=True)
        metrics = report["comparisons"]["1m"]
        self.assertEqual(metrics["updates"]["volumeEqual"], 0)
        self.assertEqual(metrics["updates"]["ohlcEqual"], 1)
        self.assertEqual(metrics["updates"]["intervalsWithChanges"], 1)
        self.assertEqual(metrics["updates"]["missingRest"], 14)
        self.assertEqual(metrics["open"]["bidNear"], 1)
        self.assertEqual(metrics["close"]["midpointExact"], 1)
        self.assertEqual(metrics["close"]["lastExecutionExact"], 1)
        self.assertFalse(report["eligible"])
        with self.assertRaises(ValueError):
            spy.compare(self.window, [], [], [native, native])
        for change in (dict(Interval="15m"), dict(OpenTime=start.replace("00Z", "01Z")), dict(InstrumentID=1),
                       dict(High=8), dict(CloseTime=start), dict(Volume=-1)):
            with self.assertRaises(ValueError):
                spy.candle("1m", {**bar(), **change}, end, stream=True)

    def test_duplicate_conflict_delayed_future_and_late(self):
        t = "2026-12-21T14:30:01Z"
        rows = [rate(t), rate(t), rate(t, bid="9"), rate(t, seen=self.window["startUtc"]),
                rate(t, delay="delayed"), rate(t, seen="2026-12-21T14:30:03.000000001Z"),
                rate("2026-12-21T14:44:59Z", seen=self.window["endUtc"])]
        report = spy.compare(self.window, rows, [], [], acknowledged=True)
        self.assertIsNone(report["firstObserved"])
        self.assertEqual(report["streamExcluded"], {"duplicate": 1, "conflict": 1, "stale-or-delayed": 3})

    def test_acknowledgment_padding_silence_and_gaps(self):
        q = rate(self.window["startUtc"])
        for ack, rows in ((False, [q]), (True, []), (True, [rate("2026-12-21T14:29:59Z")])):
            sample = spy.compare(self.window, rows, [], [], acknowledged=ack)
            self.assertIsNone(sample["firstObserved"])
            coverage = sample["coverage"]
            self.assertTrue(coverage["missingQuote"])
            self.assertFalse(coverage["completeStream"])
            self.assertEqual(coverage["missingStreamBars"], {"1m": 15, "15m": 1})
            self.assertEqual(coverage["gapCount"], 1)
        coverage = spy.compare(self.window, [q], [], [], acknowledged=True)["coverage"]
        self.assertFalse(coverage["missingQuote"])
        self.assertFalse(coverage["completeStream"])
        self.assertEqual(coverage["maxGapSeconds"], 900)

    def test_batch_order_preserves_first_ask_and_exact_provider_time(self):
        received = "2026-12-21T14:30:01Z"
        rows = [spy.quote("stream", dict(Bid=9, Ask=ask, Date="2026-12-21T14:30:00." + tick + "Z"), received)
                for ask, tick in ((11, "000000002"), (10, "000000001"))]
        first = spy.compare(self.window, rows, [], [], acknowledged=True)["firstObserved"]
        self.assertEqual(first["ask"], "11")
        self.assertEqual(first["providerNanoseconds"], str(spy.ticks(self.window["startUtc"]) + 2))

    def test_paired_first_quotes_are_not_decisions(self):
        rows = []
        for w in self.windows:
            start = datetime.fromisoformat(w["startUtc"])
            quotes = [rate((start + timedelta(seconds=n)).isoformat()) for n in range(0, 900, 15)]
            updates = []
            for step in (1, 15):
                for minute in range(0, 15, step):
                    at = start + timedelta(minutes=minute)
                    update = dict(bar(), OpenTime=at.isoformat(), Interval=f"{step}m",
                                  CloseTime=(at + timedelta(minutes=step)).isoformat())
                    updates.append(spy.candle(update["Interval"], update, at.isoformat(), stream=True))
            sample = spy.compare(w, quotes, updates, [], acknowledged=True)
            rows.append(dict(window=w, status="observed", firstObserved=sample["firstObserved"],
                             coverage=sample["coverage"]))
        pair, = spy.pairs(rows)
        self.assertTrue(pair["allWindowsOnTime"])
        self.assertFalse(pair["economicDecision"])
        self.assertEqual(pair["windows"]["entry-open"]["observed"]["ask"], "10.02")
        self.assertEqual(pair["windows"]["exit-close"]["observed"]["bid"], "10")
        rows[0]["coverage"]["acknowledged"] = False
        pair, = spy.pairs(rows)
        self.assertIsNone(pair["windows"]["entry-open"]["observed"])
        self.assertFalse(pair["allWindowsOnTime"])
        rows[0]["firstObserved"] = None
        rows[-1]["status"] = "interrupted"
        pair, = spy.pairs(rows)
        self.assertFalse(pair["allWindowsOnTime"])
        self.assertEqual(pair["windows"]["entry-open"]["status"], "missing-quote")
        with self.assertRaises(ValueError):
            spy.pairs(rows[:-1])
        with self.assertRaises(ValueError):
            spy.pairs(rows + rows[:1])
