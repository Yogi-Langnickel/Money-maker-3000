"""Two-symbol Kibot guest collector and offline, first-vintage daily replay."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import http.client
import json
import os
import re
import ssl
import stat
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from money_maker_3000.learning import _json, load_dataset

SYMBOLS = ("SPY", "QQQ")
NY = ZoneInfo("America/New_York")
UTC = timezone.utc
ROOT = Path("data/private/market-history")
STORE = ROOT / "kibot-continuous"
BASE = ROOT / "kibot-20261212"
STUDY = Path(".local/research-hypotheses/followup-20261206")
PROTOCOL = STUDY.parent / "kibot-spy-qqq-scorecard-20261129/forward-protocol.json"
RECEIPTS = [STUDY / f"kibot-intake-{day}/receipt.json" for day in ("20261206", "20261212")]
# Joint listing-exchange schedule. Extend only against both published calendars.
CLOSED = {"2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26",
          "2027-05-31", "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24"}
EARLY = ["2026-12-24", "2027-11-26"]
FIRST, LAST = date(2026, 11, 30), date(2027, 12, 31)
SESSIONS = [d.isoformat() for i in range((LAST - FIRST).days + 1)
            if (d := FIRST + timedelta(days=i)).weekday() < 5 and d.isoformat() not in CLOSED]
MAX_BODY = 65536


class Blocked(ValueError):
    """Only fixed reasons may cross the CLI boundary."""


def require(check, reason):
    if not check:
        raise Blocked(reason)


def now():
    return datetime.now(UTC)


def stamp(value):
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def clock(day, hour, minute=0):
    return datetime.fromisoformat(day).replace(hour=hour, minute=minute, tzinfo=NY)


def expected(at):
    require(at.tzinfo and FIRST <= at.astimezone(NY).date() <= LAST, "calendar-extension-required")
    return [day for day in SESSIONS if clock(day, 13 if day in EARLY else 16) <= at]


def digest(data):
    return sha256(data).hexdigest()


def encode(record):
    return (json.dumps(record, sort_keys=True, allow_nan=False, separators=(",", ":")) + "\n").encode()


def private(path, *, directory=False):
    info = path.lstat()
    require(path.resolve(strict=True) == path and info.st_uid == os.geteuid() and not info.st_mode & 0o077
            and (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1),
            "unsafe-private-path")


def read(path, checksum=None):
    private(path)
    require(path.stat().st_size <= 512 * 1024, "oversize-file")
    data = path.read_bytes()
    require(checksum is None or digest(data) == checksum, "digest-mismatch")
    return data


def publish(path, data, write):
    private(path.parent, directory=True)
    if write and not path.exists():
        require(not path.is_symlink(), "unsafe-private-path")
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.rename(handle.name, path)  # under exclusive archive lock
        fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    require(read(path) == data, "immutable-version-conflict")


def approval(repo):
    raw = read(repo / STORE / "approval.json")
    policy = _json(raw)
    require(policy["approved"] is True and type(policy["version"]) is int and policy["version"] == 1
            and policy["scope"] == "private-internal-research-and-archive"
            and policy["rights"] == "https://www.kibot.com/license.html"
            and policy["guestSchedule"] == "https://www.kibot.com/api/api-access.html",
            "guest-rights-required")
    pins = policy["pins"]
    calendar = STUDY / "forward-sessions.json"
    files = [calendar, PROTOCOL, BASE / "KIBOT-NOTICE.txt", *RECEIPTS,
             *(BASE / s / f for s in SYMBOLS for f in ("learning-dataset.json", "provenance.json"))]
    require(sorted(pins) == sorted(map(str, files)) and all(re.fullmatch("[0-9a-f]{64}", v)
            for v in pins.values()), "seed-approval-incomplete")
    for path in files:
        read(repo / path, pins[str(path)])
    plan = json.loads(read(repo / calendar))
    require(plan["protocolSha256"] == pins[str(PROTOCOL)]
            and [(s["businessDate"], s["earlyClose"]) for s in plan["sessions"]]
            == [(d, d in EARLY) for d in SESSIONS[:60]], "frozen-calendar-drift")
    return digest(raw)


def parse(body, start, end):
    require(0 < len(body) <= MAX_BODY * 2, "empty-or-oversize")
    rows = {}
    for line in body.splitlines():
        require(re.fullmatch(rb"[0-9]{2}/[0-9]{2}/[0-9]{4}(?:,[0-9]{1,7}(?:\.[0-9]{1,10})?){4},[0-9]{1,15}", line),
                "invalid-daily-row")
        raw, *values = line.decode("ascii").split(",")
        try:
            day = date(int(raw[6:]), int(raw[:2]), int(raw[3:5])).isoformat()
        except ValueError:
            raise Blocked("invalid-day") from None
        require(start <= day <= end and (not rows or day > next(reversed(rows))), "unordered-or-out-of-range")
        opening, high, low, close, volume = map(Decimal, values)
        require(0 < low <= min(opening, close) <= max(opening, close) <= high <= 1_000_000 and volume > 0,
                "invalid-daily-ohlcv")
        rows[day] = values
    return rows


def seed(repo, symbol):
    folder = repo / BASE / symbol
    bars, manifest = load_dataset(folder / "market-history.csv", folder / "learning-dataset.json")
    prefix = read(folder / "market-history.csv", manifest["sha256"])
    require(manifest["source"] == "kibot" and manifest["symbol"] == symbol
            and manifest["priceBasis"] == "unadjusted" and len(bars) == 2099
            and [b.date for b in bars[-9:]] == SESSIONS[:9] and prefix.endswith(b"\n"), "seed-mismatch")
    prov = json.loads(read(folder / "provenance.json"))
    raw = read(folder / "kibot-response.csv", prov["sha256"]["kibot-response.csv"])
    full = parse(raw, bars[0].date, bars[-1].date)
    versions = {day: full[day] for day in SESSIONS[:9]}
    for bar in bars[-9:]:
        require(list(map(float, versions[bar.date])) == [bar.open, bar.high, bar.low, bar.close, bar.volume],
                "seed-value-mismatch")
    captured = datetime.fromisoformat(prov["transport"]["retrievedAtUtc"])
    seen = dict.fromkeys(versions, captured)
    for receipt, days in zip(RECEIPTS, (SESSIONS[:5], SESSIONS[5:9])):
        info = json.loads(read(repo / receipt))["symbols"][symbol]
        body = read(repo / receipt.parent / f"{symbol}.csv", info["bodySha256"])
        rows = parse(body, "2026-11-27", days[-1])
        earlier = datetime.fromisoformat(info["transport"]["retrievedAtUtc"])
        for day in days:
            require(list(map(Decimal, rows[day])) == list(map(Decimal, versions[day])), "prior-vintage-mismatch")
            seen[day] = min(earlier, captured)
    return prefix, manifest, versions, seen, captured


def query(symbol, end):
    require(symbol in SYMBOLS and end in SESSIONS, "outside-guest-scope")
    return "/?" + urlencode(dict(action="history", user="guest", password="guest", symbol=symbol,
                                interval="daily", type="stocks", unadjusted=1, attach=1,
                                startdate="11/30/2026", enddate=date.fromisoformat(end).strftime("%m/%d/%Y")))


def fetch(symbol, end):
    # No login session, environment proxies, redirects or untrusted route arguments.
    context = ssl.create_default_context(cafile="/etc/ssl/cert.pem")
    conn = http.client.HTTPSConnection("api.kibot.com", timeout=20, context=context)
    try:
        conn.request("GET", query(symbol, end))
        with conn.getresponse() as response:
            require(response.status == 200, f"http-{response.status}")
            h = response.headers
            body = response.read(MAX_BODY + 1)
            require(not re.match(rb"\s*[45]\d\d\b", body), "guest-refusal")
            require(h.get_content_type() == "text/plain" and h.get_filename() == f"{symbol}_unadjusted.txt"
                    and len(h.get_all("Content-Disposition", [])) == 1
                    and len(h.get_all("Content-Type", [])) == 1, "unexpected-attachment")
            require(len(body) <= MAX_BODY and not h.get("Content-Encoding") and
                    ((h.get_all("Content-Length") == [str(len(body))] and not h.get("Transfer-Encoding"))
                     or (not h.get("Content-Length") and h.get_all("Transfer-Encoding") == ["chunked"])),
                    "length-or-encoding")
            return body
    finally:
        conn.close()


def acquire(symbol, previous, end):
    started = now()
    body = b""
    error = None
    try:
        candidate = fetch(symbol, end)
        parse(candidate, SESSIONS[0], end)
        body = candidate
    except Blocked as exc:
        error = str(exc)
    except (OSError, http.client.HTTPException):
        error = "transport-failure"
    return {"symbol": symbol, "previous": previous, "end": end, "start": SESSIONS[0],
            "startedAtUtc": stamp(started), "retrievedAtUtc": stamp(now()), "error": error,
            "body": body.decode("ascii"), "bodySha256": digest(body)}


def replay(repo, write=False, *, collect=False):
    folder = repo / STORE
    previous = approval(repo)
    data = {s: seed(repo, s) for s in SYMBOLS}
    last = {s: {} for s in SYMBOLS}
    changed = {s: {} for s in SYMBOLS}
    fields = {s: {} for s in SYMBOLS}
    excluded = {s: set() for s in SYMBOLS}
    latest = {s: {SESSIONS[8]: data[s][-1]} for s in SYMBOLS}
    prior = max(v[-1] for v in data.values())
    at = now()
    days = expected(at)
    require(days and days[-1] >= SESSIONS[8], "clock-precedes-seed")
    closed = [d for d in days if clock(d, 20) <= at]
    end = closed[-1]
    receipts = sorted(folder.glob("capture-*"))
    require(len(receipts) <= 4096, "receipt-capacity")
    denied = False
    for index, path in enumerate(receipts, 1):
        raw = read(path)
        record = json.loads(raw)
        require(path.name == f"capture-{index:05}-{digest(raw)}.json" and encode(record) == raw
                and record["previous"] == previous, "receipt-integrity")
        previous = digest(raw)
        symbol = record["symbol"]
        start = datetime.fromisoformat(record["startedAtUtc"])
        received = datetime.fromisoformat(record["retrievedAtUtc"])
        through = record["end"]
        body = record["body"].encode("ascii")
        require(symbol in SYMBOLS and record["start"] == SESSIONS[0] and through in SESSIONS
                and prior <= start <= received <= at and start >= clock(through, 20)
                and digest(body) == record["bodySha256"], "receipt-identity")
        prior = received
        last[symbol] = record
        if record["error"]:
            denied |= record["error"] in {"guest-refusal", "http-401", "http-402", "http-403", "http-429"}
            continue
        _, _, rows, seen, _ = data[symbol]
        for d, values in parse(body, SESSIONS[0], through).items():
            if d not in SESSIONS:
                excluded[symbol].add(d)
                continue
            if d in rows and list(map(Decimal, rows[d])) != list(map(Decimal, values)):
                changed[symbol].setdefault(d, stamp(received))
                names = ("open", "high", "low", "close", "volume")
                fields[symbol].setdefault(d, set()).update(
                    name for name, a, b in zip(names, rows[d], values) if Decimal(a) != Decimal(b))
                continue
            rows.setdefault(d, values)
            seen.setdefault(d, received)
            latest[symbol][d] = received

    # A durable checkpoint detects a missing journal tail. Earlier valid
    # checkpoints are retained so interruptions can only advance the head.
    checkpoints = sorted(folder.glob("verified-*"))
    if checkpoints:
        require(len(checkpoints) <= len(receipts) and all(c.name == "verified-" + r.name[8:]
                for c, r in zip(checkpoints, receipts)), "receipt-tail-missing")
    if write:
        for path in receipts[len(checkpoints):]:
            publish(folder / ("verified-" + path.name[8:]), b"verified\n", True)
    if collect and not denied:
        count = len(receipts)
        for s in SYMBOLS:
            delay = timedelta(seconds=5 if last[s].get("error") == "transport-failure" else 1800)
            if last[s] and at - datetime.fromisoformat(last[s]["retrievedAtUtc"]) < delay:
                continue
            require(count < 4096, "receipt-capacity")
            if count > len(receipts):
                time.sleep(0.5)
            record = acquire(s, previous, end)
            blob = encode(record)
            previous = digest(blob)
            count += 1
            publish(folder / f"capture-{count:05}-{previous}.json", blob, True)
            if record["error"]:
                break
        if count > len(receipts):
            # Derive outputs solely by replaying persisted records, never transient responses.
            return replay(repo, write=True)

    report = {"status": "ready", "sessions": SESSIONS, "latestExpectedDate": days[-1],
              "earlyCloseDates": EARLY, "pendingVolumeDates": days[len(closed):],
              "source": "kibot", "archiveHead": previous, "receiptCount": len(receipts),
              "providerSuspended": denied, "datasets": {}}
    for s in SYMBOLS:
        prefix, manifest, rows, seen, _ = data[s]
        missing = [day for day in days if day not in rows]
        contiguous = days[:days.index(missing[0])] if missing else days
        day = contiguous[-1]
        series = prefix + "".join(f"{s},{d},{','.join(rows[d])},kibot\n" for d in contiguous[9:]).encode()
        path = folder / f"{s}-{digest(series)}"
        if write:
            path.mkdir(mode=0o700, exist_ok=True)
        private(path, directory=True)
        csv = path / "market-history.csv"
        metadata = path / "learning-dataset.json"
        manifest.update(sha256=digest(series), rowCount=manifest["rowCount"] + len(contiguous) - 9,
                        attribution="Kibot / Oricsoft. See KIBOT-NOTICE.txt.",
                        sourceEvidence=f"Kibot guest, daily unadjusted USD {s} through {day}. "
                                       "Regular trade OHLC, vendor volume. First admissible local vintage.")
        publish(path / "KIBOT-NOTICE.txt", read(repo / BASE / "KIBOT-NOTICE.txt"), write)
        publish(csv, series, write)
        publish(metadata, encode(manifest), write)
        load_dataset(csv, metadata)
        error = last[s].get("error")
        if error or missing or denied:
            report["status"] = "incomplete"
        report["datasets"][s] = {
            "csvPath": str(csv), "manifestPath": str(metadata), "latestDate": day,
            # A later backfill can complete a prefix whose last row was already seen.
            "retrievedAtUtc": stamp(max(latest[s][day], max(seen[d] for d in contiguous))),
            "firstObservedAtUtc": {d: stamp(t) for d, t in seen.items()},
            "correctedFields": {d: sorted(v) for d, v in fields[s].items()},
            "missingDates": missing, "correctedDates": sorted(changed[s]), "correctedAtUtc": changed[s],
            "lateDates": [d for d, nxt in zip(SESSIONS, SESSIONS[1:]) if d in seen and seen[d] >= clock(nxt, 9, 30)],
            "excludedNonSessionDates": sorted(excluded[s]), "lastAttemptError": error,
            "lastAttemptAtUtc": last[s].get("retrievedAtUtc"), "rowCount": manifest["rowCount"],
            "lastAttemptThrough": last[s].get("end"),
            "latestMatchingVintageUtc": {d: stamp(t) for d, t in latest[s].items()}}
    return report


@contextmanager
def _locked(repo, collect):
    folder = repo / STORE
    private(folder, directory=True)
    fd = os.open(folder, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX if collect else fcntl.LOCK_SH)
        yield replay(repo, write=collect, collect=collect)
    finally:
        os.close(fd)


def locked_status(repo_root):
    """Hold the read lock across validation and the caller's downstream writes."""
    return _locked(Path(repo_root), False)


def run(repo, collect=False):
    with _locked(repo, collect) as result:
        return result


def status(repo_root):
    return run(Path(repo_root))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--collect", action="store_true")
    mode.add_argument("--status", action="store_true")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args()
    try:
        result = run(args.root, args.collect)
    except Blocked as exc:
        result = {"status": "blocked", "reason": str(exc)}
    except (OSError, KeyError, TypeError, AttributeError, ValueError, IndexError, RecursionError):
        result = {"status": "blocked", "reason": "missing-or-invalid-private-evidence"}
    print(json.dumps(result, allow_nan=False))
    raise SystemExit(int(result["status"] != "ready"))
