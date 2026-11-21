"""Synthetic daily Data contract and interrupted collection coverage."""
from copy import deepcopy
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit

from money_maker_3000 import autonomous_cli as C, autonomous_research as A
from money_maker_3000 import etoro_daily as D, feed_collection as F
from money_maker_3000.economic_portfolio import EconomicError

from test_feed_collection import MAPPING, MEANING


RETENTION = {
    "source": "etoro",
    "status": "approved",
    "retentionAllowed": True,
    "researchAllowed": True,
    "authorizationBasis": "customer-attestation",
    "evidence": "synthetic contract tests only",
    "activeCustomer": True,
}
FIRST = "2024-03-08T21:00:00Z"
SECOND = "2024-03-11T20:00:00Z"


def row(stamp=FIRST, price=50, volume=None):
    return {"time": stamp, "open": str(price), "high": str(price + 1),
            "low": str(price - 1), "close": str(price), "volume": volume}


class DataReader:
    def __init__(self, *, bid_first=50, fail_ask=None, empty=False, omit_ask=False):
        self.calls = []
        self.bid_first = bid_first
        self.fail_ask = fail_ask
        self.empty = empty
        self.omit_ask = omit_ask

    def get(self, path, query=None):
        self.calls.append((path, deepcopy(query)))
        if path.endswith("/coverage"):
            intervals = [] if self.empty else [{"interval": "1d", "firstCandle": FIRST, "lastCandle": SECOND,
                                                  "candles": 2, "loadedAt": "2024-03-12T15:00:00Z"}]
            return {"instrumentId": 1, "symbol": "SPY", "intervals": intervals}
        side = query["side"]
        if side == "ask" and self.fail_ask:
            failure, self.fail_ask = self.fail_ask, None
            raise failure
        last = "cursor" in query
        values = [row(SECOND, 52 if side == "bid" else 53)] if last else [row(FIRST, self.bid_first if side == "bid" else 51)]
        if side == "ask" and self.omit_ask:
            values, last = [], True
        return {"instrumentId": 1, "symbol": "SPY/USD", "interval": "1d", "side": side,
                "window": {key: query[key] for key in ("from", "to")}, "results": values,
                "pagination": {"limit": D.PAGE_LIMIT, "hasNext": not last, "nextCursor": None if last else "opaque=="}}


def framed_response(body, framing):
    class WireSocket:
        def makefile(self, *args):
            return io.BytesIO(b"HTTP/1.1 200 OK\r\n" + framing + b"\r\n" + body)

    response = http.client.HTTPResponse(WireSocket())
    response.begin()
    return response


def assign_receipt_digest(receipt):
    digest = hashlib.sha256(F._canonical(receipt)).hexdigest()
    return D._filename(receipt, digest), digest, receipt


class DailyCollectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.collector = self.root / "collector"

    def collect(self, reader):
        return D.collect(reader, mapping=MAPPING, interpretation=MEANING, retention=RETENTION,
                         root=self.collector, started_at=D._now())

    def journal(self):
        return D.verify_journal(D.read_journal(self.collector, "SPY"), "SPY")

    def config(self, name, *, collector=None, store=None, collection=None):
        path = self.root / name
        value = {
            "version": A.VERSION, "source": "etoro", "retention": RETENTION,
            "collectorRoot": str(collector or self.collector), "storeRoot": str(store or self.root / "research"),
            "collectorVersionPath": None, "packetPath": None, "legacyRoot": None, "profitRoot": None,
            "symbol": "SPY", "collection": collection,
        }
        A.write_once(path, F._canonical(value))
        return path

    def test_pages_exact_sides_retrieval_and_revisions_with_reversion(self):
        reader = DataReader()
        result = self.collect(reader)
        self.assertEqual(result["coverageStatus"], "full-count-and-span-matched")
        first, digest, _ = self.journal()
        self.assertEqual(result["datasetSha256"], digest)
        self.assertEqual(result["pages"], 4)
        self.assertEqual(result["utcDateGaps"], 1)
        self.assertEqual(first["series"]["bid"][0]["close"], "50")
        self.assertEqual(first["series"]["ask"][0]["close"], "51")
        self.assertIsNone(first["series"]["ask"][0]["volume"])
        self.assertEqual(reader.calls[2][1]["cursor"], "opaque==")
        self.assertNotIn(b"opaque==", F._canonical(first))
        original_time = first["series"]["bid"][0]["firstObservedAt"]
        self.collect(DataReader(bid_first=55))
        amended, prior_digest, _ = self.journal()
        self.assertEqual(amended["changes"]["bid"]["revisedTimes"], [FIRST])
        self.assertGreater(amended["series"]["bid"][0]["firstObservedAt"], original_time)
        self.collect(DataReader())
        restored, _, _ = self.journal()
        self.assertEqual(restored["priorSha256"], prior_digest)
        self.assertEqual(restored["series"]["bid"][0]["firstObservedAt"], original_time)
        self.assertEqual(restored["changes"]["bid"]["revisedTimes"], [FIRST])

    def test_full_provider_mismatch_does_not_publish(self):
        first = self.collect(DataReader())
        with self.assertRaisesRegex(F.CollectionError, "daily-provider-coverage-count-or-span-mismatch"):
            self.collect(DataReader(omit_ask=True))
        self.assertEqual(self.journal()[1], first["datasetSha256"])
        self.assertEqual(len(D.read_journal(self.collector, "SPY")), 1)

    def test_interruption_keeps_prior_and_same_page_retry_is_safe(self):
        before = self.collect(DataReader())
        with self.assertRaises(KeyboardInterrupt):
            self.collect(DataReader(bid_first=55, fail_ask=KeyboardInterrupt()))
        self.assertEqual(self.journal()[1], before["datasetSha256"])
        reader = DataReader(bid_first=55, fail_ask=F.CollectionError("provider-transport-failure"))
        with patch.object(D.clock, "sleep"):
            result = self.collect(reader)
        self.assertEqual(reader.calls[3], reader.calls[4])
        self.assertEqual(result["sides"]["bid"]["revised"], 1)
        self.assertEqual(len(D.read_journal(self.collector, "SPY")), 2)

    def test_prepublication_crash_cannot_select_partial_receipt(self):
        before = self.collect(DataReader())
        with patch.object(F.os, "replace", side_effect=OSError("simulated crash")):
            with self.assertRaises(OSError):
                self.collect(DataReader(bid_first=55))
        self.assertEqual(self.journal()[1], before["datasetSha256"])
        self.assertEqual(len(D.read_journal(self.collector, "SPY")), 1)

    def test_verified_empty_coverage_is_a_no_data_receipt(self):
        report = self.collect(DataReader(empty=True))
        self.assertEqual(report["status"], "no-data")
        self.assertEqual(report["coverageStatus"], "provider-reports-no-daily-history")
        self.assertFalse(any(self.journal()[0]["series"].values()))
        cycle = C.coordinate(self.config("empty.json"), offline_only=True)
        self.assertIn("no-data", cycle["eligibilityReasons"])
        self.assertEqual(cycle["economicEvidence"], "not-evaluated")

    def test_full_window_count_mismatch_cannot_enter_via_imported_journal(self):
        self.collect(DataReader())
        receipt, _, _ = self.journal()
        receipt["coverage"]["daily"]["candles"] = 3
        receipt["coverageVerified"] = False
        digest = hashlib.sha256(F._canonical(receipt)).hexdigest()
        with self.assertRaisesRegex(F.CollectionError, "daily-provider-coverage-count-or-span-mismatch"):
            D.verify_journal([(D._filename(receipt, digest), digest, receipt)], "SPY")

    def test_offline_intake_snapshot_restore_and_replay_bind_both_sides(self):
        collected = self.collect(DataReader())
        config = self.config("offline.json")
        with patch.object(F.EtoroReader, "__init__", side_effect=AssertionError("offline must not construct transport")):
            cycle = C.coordinate(config, offline_only=True)
            self.assertEqual(cycle, C.coordinate(config, offline_only=True))
            self.assertEqual(cycle["status"], "input-ineligible")
            self.assertEqual(cycle["sourceNativeObservations"], 2)
            self.assertEqual(cycle["eligibilityReasons"], [
                "adjustmentBasis-unverified", "completed-ohlc-availability-unverified", "sessionConvention-unverified",
            ])
            original_replay = C.coordinate(config, mode="replay")
            self.assertEqual(original_replay["collectorVersionsVerified"], 1)
            self.assertEqual(original_replay["modelCount"], 0)
            self.assertEqual(original_replay["decisionCount"], 0)
            snapshots = self.root / "snapshots"
            snap = C.coordinate(config, mode="snapshot", snapshot_path=snapshots)
            restore_root = self.root / "restore"
            restored = C.coordinate(config, mode="restore", snapshot_path=snapshots / (snap["sha256"] + ".json"),
                                    restore_root=restore_root)
            self.assertEqual(restored["semanticReplay"], original_replay)
            restored_dir = restore_root / "collector"
            restored_cfg = self.config("restored.json", collector=restored_dir, store=restore_root / "autonomous")
            self.assertEqual(C.coordinate(restored_cfg, mode="replay"), original_replay)
        original = next(self.collector.glob("SPY-daily-*.json"))
        after = restored_dir / original.name
        self.assertEqual(original.read_bytes(), after.read_bytes())
        self.assertEqual(hashlib.sha256(after.read_bytes()).hexdigest(), collected["datasetSha256"])
        # Ask has no OHLC contribution to the diagnostic projection. Replay still
        # detects changing it because the offline input pins the full receipt.
        tampered = json.loads(after.read_bytes())
        tampered["series"]["ask"][0]["volume"] = "7"
        after.write_bytes(F._canonical(tampered))
        with self.assertRaisesRegex(F.CollectionError, "daily-receipt-chain-mismatch"):
            C.coordinate(restored_cfg, mode="replay")

    def test_truncated_http_body_retries_the_same_page_without_publishing_partial_data(self):
        before = self.collect(DataReader())
        profile = self.root / "profile"
        A.write_once(profile, b"ETORO_API_KEY=mock\nETORO_USER_KEY=mock\n")
        reader = F.EtoroReader(profile, daily=True)
        source = DataReader(bid_first=55)
        ask_attempts = []

        def open_request(request, *, timeout):
            url = urlsplit(request.full_url)
            query = dict(parse_qsl(url.query)) or None
            if query:
                query["limit"] = int(query["limit"])
            body = F._canonical(source.get(url.path, query))
            declared = len(body)
            if query and query["side"] == "ask" and "cursor" in query:
                ask_attempts.append(request.full_url)
                declared += 2
            return framed_response(body, f"Content-Length: {declared}\r\n".encode())

        with patch.object(reader._opener, "open", side_effect=open_request), patch.object(D.clock, "sleep"):
            with self.assertRaisesRegex(F.CollectionError, "^provider-transport-failure$"):
                self.collect(reader)
        self.assertEqual(len(ask_attempts), 3)
        self.assertEqual(len(set(ask_attempts)), 1)
        self.assertEqual(self.journal()[1], before["datasetSha256"])
        self.assertEqual(len(D.read_journal(self.collector, "SPY")), 1)

    def test_chunked_eof_and_oversized_framing_are_controlled(self):
        profile = self.root / "profile"
        A.write_once(profile, b"ETORO_API_KEY=mock\nETORO_USER_KEY=mock\n")
        reader = F.EtoroReader(profile, daily=True)
        url = "/data/instruments/1/candles/coverage"
        with patch.object(D.clock, "sleep"):
            for framing, body, reason in (
                (b"Transfer-Encoding: chunked\r\n", b"2\r\n{}\r\n", "provider-transport-failure"),
                (b"Content-Length: 2\r\nContent-Length: 9\r\n", b"{}", "provider-transport-failure"),
                (f"Content-Length: {F.HTTP_RESPONSE_BODY_CAP + 1}\r\n".encode(), b"{}", "response-too-large"),
            ):
                with self.subTest(framing=framing):
                    response = framed_response(body, framing)
                    with patch.object(reader._opener, "open", return_value=response):
                        with self.assertRaisesRegex(F.CollectionError, f"^{reason}$"):
                            reader.get(url)

    def test_read_only_daily_fifo_lock_fails_without_blocking(self):
        self.collect(DataReader())
        config = self.config("offline.json")
        lockfile = self.collector / ".collector.lock"
        lockfile.unlink()
        os.mkfifo(lockfile, mode=0o600)
        result = subprocess.run(
            [sys.executable, "-m", "money_maker_3000.cli", "autonomous-status", "--config", str(config)],
            capture_output=True, text=True, check=False, timeout=5,
        )
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr.strip(), "snapshot-unsafe-external-lock")

    def test_rehashed_journal_cannot_forget_a_prior_window(self):
        self.collect(DataReader())
        self.collect(DataReader(empty=True))
        first, second = D.read_journal(self.collector, "SPY")
        receipt = second[2]
        self.assertIsNotNone(receipt["window"])
        receipt["window"] = None
        with self.assertRaisesRegex(F.CollectionError, "daily-refresh-range-narrowed-use-separate-store"):
            D.verify_journal([first, assign_receipt_digest(receipt)], "SPY")

    def test_snapshot_preflight_rejects_corrupt_ask_or_inactive_rights_before_writing(self):
        self.collect(DataReader())
        config = self.config("offline.json")
        C.coordinate(config)
        snapshots = self.root / "snapshots"
        snap = C.coordinate(config, mode="snapshot", snapshot_path=snapshots)
        original = snapshots / (snap["sha256"] + ".json")
        destination = self.root / "restore"

        for defect, reason in (
            ("ask-invalid-file-hash", "daily-receipt-chain-mismatch"),
            ("ask-rehashed", "replay-daily-receipt-missing"),
            ("inactive-retention", "snapshot-invalid-daily-collector-binding"),
        ):
            with self.subTest(defect=defect):
                modified = json.loads(original.read_bytes())
                item = next(item for item in modified["files"] if item["family"] == "collector")
                receipt = item["payload"]
                if defect == "inactive-retention":
                    receipt["retention"]["activeCustomer"] = False
                else:
                    receipt["series"]["ask"][0]["volume"] = "7"
                if defect != "ask-invalid-file-hash":
                    item["name"], item["sha256"], _ = assign_receipt_digest(receipt)
                modified.pop("sha256")
                modified["sha256"] = hashlib.sha256(F._canonical(modified)).hexdigest()
                invalid = self.root / (defect + ".json")
                A.write_once(invalid, F._canonical(modified))
                with self.assertRaisesRegex((F.CollectionError, EconomicError), reason):
                    C.coordinate(config, mode="restore", snapshot_path=invalid, restore_root=destination)
                self.assertFalse(destination.exists())

        self.assertEqual(C.coordinate(config, mode="restore", snapshot_path=original,
                                      restore_root=destination)["status"], "restored-and-replayed")

    def test_status_rejects_rehashed_ask_only_and_deleted_receipts(self):
        self.collect(DataReader())
        config = self.config("offline.json")
        C.coordinate(config)
        self.assertEqual(C.coordinate(config, mode="status")["softwareHealth"], "healthy")
        path = next(self.collector.glob("SPY-daily-*.json"))
        receipt = json.loads(path.read_bytes())
        path.unlink()
        for mutate in (False, True):
            with self.subTest(rehashed=mutate):
                if mutate:
                    receipt["series"]["ask"][0]["volume"] = "7"
                    replacement, digest, _ = assign_receipt_digest(receipt)
                    A.write_once(self.collector / replacement, F._canonical(receipt))
                    self.assertEqual(self.journal()[1], digest)
                with self.assertRaisesRegex(EconomicError, "replay-daily-receipt-missing"):
                    C.coordinate(config, mode="status")

    def test_legacy_reader_cannot_issue_new_data_requests(self):
        profile = self.root / "profile"
        A.write_once(profile, b"ETORO_API_KEY=mock\nETORO_USER_KEY=mock\n")
        old = F.EtoroReader(profile)
        with self.assertRaisesRegex(F.CollectionError, "endpoint-not-allowlisted"):
            old.get("/data/instruments/1/candles/coverage")
        new = F.EtoroReader(profile, daily=True)
        for path, query in (
            ("/data/instruments/1/candles/coverage", {"side": "bid"}),
            ("/data/instruments/1/candles", None),
            ("/data/instruments/1/candles", {"interval": "1m"}),
            ("/data/instruments/1/candles/preview", None),
            ("/data/instruments/2147483648/candles/coverage", None),
        ):
            with self.subTest(path=path, query=query), self.assertRaises(F.CollectionError):
                new.get(path, query)
        self.assertEqual(new.request_count, 0)

    def test_module_cli_invalid_day_is_a_redacted_error(self):
        result = subprocess.run(
            [sys.executable, "-m", "money_maker_3000.feed_collection",
             "--profile", "/never-read", "--daily-from", "invalid", "--daily-to", "2024-03-12"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["reason"], "daily-invalid-utc-date")
        self.assertEqual(result.stderr, "")


if __name__ == "__main__":
    unittest.main()
