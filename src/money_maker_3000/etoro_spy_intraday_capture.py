"""Capture eToro SPY intraday candidates in a private diagnostic archive."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from decimal import Decimal, localcontext
import json
from pathlib import Path
import re

from . import autonomous_research, feed_collection, intraday_morning

VERSION = "etoro-spy-intraday-candidate-capture.v1"
SOURCE = {"provider": "etoro", "symbol": "SPY", "instrumentId": 3000}
INTERVALS = (("OneMinute", 1, 1000), ("FifteenMinutes", 15, 160))
FIELDS = ("open", "high", "low", "close", "volume")
BOUNDARY = {
    "accountData": "absent", "executionRoutes": "absent",
    "candidateIntent": "skip", "researchReady": False, "learnerEligibility": "unqualified",
}
LIMITATIONS = [
    "source-price-and-adjustment-basis-unverified",
    "provider-finality-and-version-availability-unverified",
    "provider-volume-units-unverified",
    "candidate-grid-uses-provider-fromDate-and-requested-duration",
]


def _cutoff(now, as_of, recover_after_cutoff):
    morning = intraday_morning
    morning.require(isinstance(now, datetime) and now.utcoffset() is not None, "invalid-capture-clock")
    now = now.astimezone(timezone.utc)
    oldest = now - timedelta(hours=24)
    if as_of is not None:
        morning.require(not recover_after_cutoff, "conflicting-capture-time-modes")
        morning.require(isinstance(as_of, datetime) and as_of.utcoffset() is not None
                        and oldest < as_of <= now, "historical-capture-out-of-window")
        cutoff = morning.due_cutoff(as_of)
        morning.require(oldest < cutoff <= now, "historical-capture-out-of-window")
        return cutoff, "manual-as-of"
    melbourne = now.astimezone(morning.MELBOURNE)
    cutoff = datetime.combine(melbourne.date(), morning.MORNING, morning.MELBOURNE).astimezone(timezone.utc)
    if cutoff - timedelta(minutes=10) <= now < cutoff:
        return cutoff, "scheduled-window"
    morning.require(recover_after_cutoff, "outside-morning-capture-window")
    due = morning.due_cutoff(now)
    morning.require(oldest < due <= now, "recovery-cutoff-out-of-window")
    return due, "scheduled-recovery"


def _load_config(config_path, now):
    morning = intraday_morning
    path = morning.safe_path(config_path)
    raw, _ = morning.private_bytes(path, morning.DOCUMENT_LIMIT)
    config = feed_collection._json(raw)
    morning.keys(config, "version source retention profilePath calendarPath archivePath learnerInboxPath",
                 "invalid-capture-config")
    morning.require(config["version"] == VERSION and config["source"] == SOURCE
                    and type(config["source"]["instrumentId"]) is int, "invalid-capture-source")
    feed_collection.check_retention(config["retention"], morning.stamp(now))
    profile, calendar_path, archive, inbox = map(morning.safe_path, (
        config["profilePath"], config["calendarPath"], config["archivePath"], config["learnerInboxPath"],
    ))
    morning.require(
        profile not in (path, calendar_path)
        and not archive.is_relative_to(inbox) and not inbox.is_relative_to(archive)
        and not inbox.is_relative_to(profile) and not profile.is_relative_to(inbox)
        and all(not related.is_relative_to(archive) for related in (path, profile, calendar_path)),
        "overlapping-capture-paths",
    )
    autonomous_research.private_directory(archive)
    raw, _ = morning.private_bytes(calendar_path, morning.DOCUMENT_LIMIT)
    calendar = feed_collection._json(raw)
    return profile, archive, calendar, morning.read_calendar(calendar), morning.digest(raw), config["retention"]


def _decimal(value, maximum):
    valid_type = type(value) in (int, Decimal)
    intraday_morning.require(valid_type, "invalid-provider-candle-number")
    numeric = Decimal(value)
    intraday_morning.require(
        numeric.is_finite() and 0 <= numeric <= maximum
        and (not numeric or numeric.adjusted() >= -40)
        and len(numeric.as_tuple().digits) <= 64, "invalid-provider-candle-number",
    )
    return numeric


def _decimal_text(value):
    if not value:
        return "0"
    fixed = format(value, "f")
    return fixed.rstrip("0").rstrip(".") if "." in fixed else fixed


def _core_bars(payload, interval, minutes, maximum_count, session, retrieved_at):
    morning = intraday_morning
    morning.keys(payload, "interval candles", "invalid-provider-candle-envelope")
    groups = payload["candles"]
    morning.require(payload["interval"] == interval and type(groups) is list and len(groups) == 1,
                    "invalid-provider-candle-envelope")
    group = groups[0]
    morning.keys(group, "instrumentId candles rangeOpen rangeClose rangeHigh rangeLow volume",
                 "invalid-provider-candle-group")
    morning.require(type(group["instrumentId"]) is int and group["instrumentId"] == SOURCE["instrumentId"]
                    and type(group["candles"]) is list and len(group["candles"]) <= maximum_count,
                    "invalid-provider-candle-group")
    _decimal(group["volume"], 10**18)
    for field in ("rangeOpen", "rangeClose", "rangeHigh", "rangeLow"):
        _decimal(group[field], 10**12)
    length = timedelta(minutes=minutes)
    rows, previous = {}, None
    for row in group["candles"]:
        morning.keys(row, "instrumentID fromDate open high low close volume", "invalid-provider-candle-row")
        morning.require(type(row["instrumentID"]) is int and row["instrumentID"] == SOURCE["instrumentId"],
                        "provider-candle-instrument-mismatch")
        start = morning.utc(row["fromDate"])
        morning.require(start.second == start.microsecond == 0 and start.minute % minutes == 0
                        and start <= retrieved_at and (previous is None or start < previous),
                        "invalid-provider-candle-order-or-alignment")
        previous = start
        opening, high, low, close = (_decimal(row[field], 10**12) for field in FIELDS[:4])
        morning.require(0 < low <= min(opening, close) <= max(opening, close) <= high,
                        "invalid-provider-candle-ohlc")
        volume = _decimal(row["volume"], 10**15)
        end = start + length
        if start < session.closes and end > session.opens:
            morning.require(session.opens <= start < end <= min(session.closes, retrieved_at),
                            "provider-candle-crosses-session-or-retrieval")
            rows[start] = {
                "instrumentID": row["instrumentID"], "fromDate": row["fromDate"],
                **{field: _decimal_text(value) for field, value in zip(
                    FIELDS, (opening, high, low, close, volume), strict=True,
                )},
            }
    expected = (session.closes - session.opens) // length
    core = [rows[stamp] for stamp in sorted(rows)]
    return rows, core, {"responseBars": len(group["candles"]), "coreBars": len(core),
                        "expectedCoreBars": expected, "missingCoreBars": expected - len(core)}


def _comparison(minute, quarter_hour):
    paired, ohlc_matches, volume_matches = 0, 0, 0
    for start, candle in quarter_hour.items():
        starts = [start + timedelta(minutes=index) for index in range(15)]
        if not all(instant in minute for instant in starts):
            continue
        group = [minute[instant] for instant in starts]
        native = [Decimal(candle[field]) for field in FIELDS[:4]]
        aggregated = [Decimal(group[0]["open"]), max(Decimal(item["high"]) for item in group),
                      min(Decimal(item["low"]) for item in group), Decimal(group[-1]["close"])]
        paired += 1
        ohlc_matches += native == aggregated
        native_volume = Decimal(candle["volume"])
        with localcontext() as context:
            context.prec = 128
            aggregated_volume = sum(Decimal(item["volume"]) for item in group)
        volume_matches += native_volume == aggregated_volume
    return {"alignedNative15mBars": paired, "exactOhlcMatches": ohlc_matches,
            "exactReportedVolumeMatches": volume_matches}


def _archive(root, content, metadata):
    collector, morning = feed_collection, intraday_morning
    identity = morning.digest(collector._canonical(content))
    name = "candidate-" + content["sessionDate"] + "-" + identity + ".json"
    path = root / name
    with collector._store_lock(root):
        if morning.existing(path):
            raw = collector._private_read(path, collector.HTTP_RESPONSE_BODY_CAP)
            saved = collector._json(raw)
            morning.keys(saved, "version content contentSha256 metadata receiptSha256", "invalid-candidate-record")
            receipt = saved.pop("receiptSha256")
            morning.require(
                saved["version"] == VERSION and saved["content"] == content and saved["contentSha256"] == identity
                and receipt == morning.digest(collector._canonical(saved))
                and raw == collector._canonical({**saved, "receiptSha256": receipt}),
                "invalid-candidate-record",
            )
            return identity, receipt, "reused", saved["metadata"]["firstObservedAtUtc"]
        record = {"version": VERSION, "content": content, "contentSha256": identity, "metadata": metadata}
        receipt = morning.digest(collector._canonical(record))
        collector._exclusive(path, {**record, "receiptSha256": receipt})
        return identity, receipt, "created", metadata["firstObservedAtUtc"]


def _now():
    return datetime.now(timezone.utc)


def capture(config_path, *, as_of=None, recover_after_cutoff=False, clock=_now,
            reader_factory=feed_collection.EtoroReader):
    morning = intraday_morning
    now = clock()
    cutoff, mode = _cutoff(now, as_of, recover_after_cutoff)
    profile, archive, calendar, calendar_sessions, calendar_digest, retention = _load_config(config_path, now)
    sessions = morning.cutoff_sessions(calendar, calendar_sessions, cutoff)
    result = {"version": VERSION, "source": dict(SOURCE), "cutoffUtc": morning.stamp(cutoff), "captureMode": mode,
              "boundary": dict(BOUNDARY), "limitations": list(LIMITATIONS), "requests": []}
    if not sessions:
        return {**result, "status": "market-closed"}
    session = sessions[0]
    morning.require(session.closes <= now, "core-session-still-open")
    result["sessionDate"] = session.date
    try:
        reader = reader_factory(profile, spy_intraday=True)
    except feed_collection.CollectionError as error:
        return {**result, "status": "blocked", "reason": str(error)}
    rows, maps, coverage = {}, {}, {}
    observed = now
    for path, (interval, minutes, maximum_count) in zip(feed_collection.SPY_INTRADAY_PATHS, INTERVALS, strict=True):
        started = clock()
        morning.require(observed <= started, "invalid-capture-clock")
        feed_collection.check_retention(retention, morning.stamp(started))
        request = {"method": "GET", "interval": interval, "path": path, "startedAtUtc": morning.stamp(started)}
        result["requests"].append(request)
        try:
            body = reader.get(path)
        except feed_collection.CollectionError as error:
            return {**result, "status": "blocked", "reason": str(error)}
        observed = clock()
        morning.require(started <= observed, "invalid-capture-clock")
        request["retrievedAtUtc"] = morning.stamp(observed)
        try:
            maps[interval], rows[interval], coverage[interval] = _core_bars(
                body, interval, minutes, maximum_count, session, observed,
            )
        except morning.MorningError as error:
            return {**result, "status": "blocked", "reason": str(error)}
        response_digest = reader.last_response_sha256
        morning.require(type(response_digest) is str and re.fullmatch(r"[a-f0-9]{64}", response_digest) is not None,
                        "provider-response-digest-unavailable")
        request["responseBodySha256"] = response_digest

    candidate = {
        "source": dict(SOURCE), "cutoffUtc": result["cutoffUtc"], "sessionDate": session.date,
        "sessionOpensAtUtc": morning.stamp(session.opens), "sessionClosesAtUtc": morning.stamp(session.closes),
        "sourceBars": rows,
    }
    comparison = _comparison(maps["OneMinute"], maps["FifteenMinutes"])
    metadata = {"requests": result["requests"], "firstObservedAtUtc": morning.stamp(observed),
                "calendarSha256": calendar_digest, "coverage": coverage, "crossCheck": comparison,
                "learnerEligibility": "unqualified", "limitations": list(LIMITATIONS)}
    feed_collection.check_retention(retention, morning.stamp(observed))
    identity, receipt, action, first_seen = _archive(archive, candidate, metadata)
    status = "candidate-captured" if all(item["missingCoreBars"] == 0 for item in coverage.values()) else "partial-candidate"
    return {
        **result, "status": status, "coverage": coverage, "crossCheck": comparison,
        "contentSha256": identity, "receiptSha256": receipt, "archiveAction": action,
        "firstObservedAtUtc": first_seen, "retrievedAtUtc": morning.stamp(observed),
        "retrievedAfterCutoff": observed > cutoff,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--as-of", help="Use a previously due Melbourne cutoff within the last 24 hours.")
    mode.add_argument("--recover-after-cutoff", action="store_true",
                      help="Outside the scheduled window, try only the latest due cutoff under 24 hours old.")
    args = parser.parse_args(argv)
    try:
        report = capture(args.config, as_of=intraday_morning.utc(args.as_of) if args.as_of else None,
                         recover_after_cutoff=args.recover_after_cutoff)
    except (feed_collection.CollectionError, intraday_morning.MorningError) as error:
        report = {"version": VERSION, "status": "blocked", "reason": str(error), "boundary": dict(BOUNDARY)}
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        report = {"version": VERSION, "status": "blocked", "reason": "private-input-or-state-unavailable",
                  "boundary": dict(BOUNDARY)}
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))
    return int(report["status"] in ("blocked", "partial-candidate"))


if __name__ == "__main__":
    raise SystemExit(main())
