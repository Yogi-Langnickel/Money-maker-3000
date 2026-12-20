"""Synthetic, isolated guest intake and first-vintage evidence checks."""
from datetime import datetime, timedelta
from email.message import Message
import fcntl
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import kibot_daily as k


class Intake(unittest.TestCase):
    def test_calendar_and_query(self):
        self.assertEqual(k.SESSIONS[59], "2027-02-25")
        self.assertEqual(k.expected(k.clock("2026-12-24", 12, 59))[-1], "2026-12-23")
        self.assertEqual(k.expected(k.clock("2026-12-25", 20))[-1], "2026-12-24")
        self.assertNotIn("2027-01-18", k.SESSIONS)
        self.assertEqual(k.clock("2027-06-01", 20).astimezone(k.UTC).hour, 0)
        self.assertEqual(k.clock("2026-12-11", 20).astimezone(k.UTC).hour, 1)
        with self.assertRaises(k.Blocked):
            k.expected(k.clock("2028-01-03", 16))
        with self.assertRaises(k.Blocked):
            k.query("SPY&x=1", "2026-12-11")
        self.assertIn("unadjusted=1", k.query("SPY", "2026-12-11"))

    def test_rows_fail_closed(self):
        valid = b"12/11/2026,10,11,9,10,100\r\n"
        def parse(body):
            return k.parse(body, "2026-12-10", "2026-12-14")
        self.assertEqual(list(parse(valid)), ["2026-12-11"])
        for body in (b"", valid*2, valid.replace(b"/11/", b"/20/"), valid.replace(b"11,", b"8,"),
                     valid.replace(b",10,", b",nan,"), valid.replace(b"100", b"0"), valid+b"x"):
            with self.assertRaises(k.Blocked):
                parse(body)

    def test_transport_and_refusal(self):
        body = b"12/11/2026,10,11,9,10,100\n"
        headers = Message()
        headers["Content-Type"] = "text/plain"
        headers["Content-Length"] = str(len(body))
        headers["Content-Disposition"] = 'attachment; filename="SPY_unadjusted.txt"'
        with patch.object(k.http.client, "HTTPSConnection") as connection, patch.object(k.ssl, "create_default_context"):
            response = connection.return_value.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.headers = headers
            response.read.return_value = body
            self.assertEqual(k.fetch("SPY", "2026-12-11"), body)
            with self.assertRaisesRegex(k.Blocked, "attachment"):
                k.fetch("QQQ", "2026-12-11")
            response.read.return_value = b"429 Quota"
            with self.assertRaisesRegex(k.Blocked, "guest-refusal"):
                k.fetch("SPY", "2026-12-11")
            response.status = 302
            with self.assertRaisesRegex(k.Blocked, "http-302"):
                k.fetch("SPY", "2026-12-11")

    def test_rights_gate_before_collection(self):
        with tempfile.TemporaryDirectory() as root, patch.object(k, "fetch") as fetch:
            repo = Path(root).resolve()
            folder = repo/k.STORE
            folder.mkdir(mode=0o700, parents=True)
            k.publish(folder/"approval.json", k.encode({"approved": False}), True)
            with self.assertRaisesRegex(k.Blocked, "rights"):
                k.run(repo, True)
            fetch.assert_not_called()

    def setUp(self):
        self.at = k.clock("2026-12-14", 21)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name).resolve()
        self.folder = self.repo / k.STORE
        self.folder.mkdir(mode=0o700, parents=True)
        (self.repo/k.BASE).mkdir(mode=0o700)
        k.publish(self.repo/k.BASE/"KIBOT-NOTICE.txt", b"test", True)

    def seed(self, repo, symbol):
        received = datetime(2026, 12, 11, 7, tzinfo=k.UTC)
        return (b"header\n", {"rowCount": 9}, {d:["12","13","9","11","80"] for d in k.SESSIONS[:9]},
                dict.fromkeys(k.SESSIONS[:9], received), received)

    def cycle(self, payload=None, write=True):
        with (patch.object(k, "approval", return_value="approved"), patch.object(k, "seed", self.seed),
              patch.object(k, "now", side_effect=lambda:self.at), patch.object(k, "load_dataset"),
              patch.object(k.time, "sleep"), patch.object(k, "fetch", side_effect=payload) as fetch):
            result = k.run(self.repo, write)
            self.assertEqual(fetch.call_count, len(payload or []))
            return result

    def test_replay_late_backfill_revisions_and_duplicate(self):
        first = b"12/14/2026,11,13,8,12,98\r\n"
        missing = self.cycle([first, first])
        self.assertEqual(missing["datasets"]["SPY"]["missingDates"], ["2026-12-11"])
        self.assertEqual(missing["datasets"]["SPY"]["latestDate"], "2026-12-10")
        self.assertEqual(missing, self.cycle())
        self.at += timedelta(hours=1)
        fill = b"12/11/2026,11,12,10,11,66\r\n12/13/2026,11,12,10,11,80\r\n"+first.replace(b"98",b"111")
        result = self.cycle([fill, fill])
        self.assertEqual(result, self.cycle(write=False))
        self.assertEqual(result["status"], "ready")
        entry = result["datasets"]["SPY"]
        self.assertEqual(entry["excludedNonSessionDates"], ["2026-12-13"])
        self.assertEqual(entry["correctedFields"], {"2026-12-14":["volume"]})
        self.assertIn("2026-12-11", entry["lateDates"])
        self.assertEqual(entry["retrievedAtUtc"], entry["firstObservedAtUtc"]["2026-12-11"])
        self.assertLess(entry["latestMatchingVintageUtc"]["2026-12-14"], entry["retrievedAtUtc"])
        self.assertIn(b",98,kibot", Path(entry["csvPath"]).read_bytes())
        self.assertEqual(entry["firstObservedAtUtc"]["2026-12-14"],
                         missing["datasets"]["SPY"]["firstObservedAtUtc"]["2026-12-14"])
        next(self.folder.glob("capture-*")).write_text("{}")
        with self.assertRaisesRegex(k.Blocked, "integrity"):
            self.cycle(write=False)

    def test_refusal_stops_and_interruption_recovers(self):
        result = self.cycle([k.Blocked("http-429")])
        self.assertTrue(result["providerSuspended"])
        self.at += timedelta(hours=1)
        self.assertEqual(result, self.cycle())

    def test_partial_materialization_is_repaired_but_conflict_blocks(self):
        payload = b"12/11/2026,11,12,10,11,66\r\n"
        result = self.cycle([payload, payload])
        path = Path(result["datasets"]["QQQ"]["manifestPath"])
        path.unlink()
        with self.assertRaises(FileNotFoundError):
            self.cycle(write=False)
        self.assertEqual(result, self.cycle())
        path.write_text("drift")
        with self.assertRaisesRegex(k.Blocked, "immutable"):
            self.cycle()

    def test_shared_status_lock_spans_caller_and_releases_on_failure(self):
        fd = os.open(self.folder, os.O_RDONLY)
        self.addCleanup(os.close, fd)
        with patch.object(k, "replay", return_value={"status": "ready"}):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                with k.locked_status(self.repo) as report:
                    self.assertEqual(report["status"], "ready")
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    raise RuntimeError("interrupted")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_calendar_boundary_pending_volume(self):
        self.at = k.clock("2026-12-14", 16)
        payload = b"12/11/2026,11,12,10,11,66\r\n"
        result = self.cycle([payload, payload])
        self.assertEqual(result["pendingVolumeDates"], ["2026-12-14"])
        self.assertEqual(result["status"], "incomplete")
