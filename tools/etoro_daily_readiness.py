"""Reproduce redacted calendar and source comparisons from private eToro receipts."""

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from money_maker_3000 import autonomous_research as research
from money_maker_3000 import etoro_daily as daily
from money_maker_3000 import feed_collection as feed
from money_maker_3000.autonomous_recovery import external_lock


OHLC = ("open", "high", "low", "close")
US_SESSIONS = (
    ("2025-03-07", "before-dst-start", time(16)),
    ("2025-03-10", "after-dst-start", time(16)),
    ("2025-10-31", "before-dst-transition", time(16)),
    ("2025-11-03", "after-dst-transition", time(16)),
    ("2025-11-27", "holiday", None),
    ("2025-11-28", "early-close", time(13)),
)
ASX_SESSIONS = (
    ("2025-12-24", "early-close", time(14)),
    ("2026-01-26", "holiday", None),
    ("2026-10-02", "before-dst-start", time(16)),
    ("2026-10-05", "after-dst-start", time(16)),
)
EX_DATES = {
    "SPY": ("2025-12-18", "2025-12-19"),
    "QQQ": ("2025-12-19", "2025-12-22"),
    "VAS": ("2026-06-30", "2026-07-01"),
}


def group_dates(rows, zone, *, day_shift=0):
    groups = defaultdict(list)
    for row in rows:
        opened = feed._utc(row["time"]).astimezone(zone)
        day = opened.date() + timedelta(days=day_shift)
        groups[day.isoformat()].append(row)
    return groups


def stamp(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def sample(rows, zone, open_window):
    result = {"count": len(rows), "completeFields": sum(all(row[key] is not None for key in OHLC) for row in rows)}
    if len(rows) == 1:
        row = rows[0]
        opened = feed._utc(row["time"])
        result.update({
            "providerOpenUtc": stamp(opened),
            "providerOpenLocal": opened.astimezone(zone).isoformat(),
            "firstObservedAt": row["firstObservedAt"],
            "insideExchangeOpenWindow": open_window[0] <= opened <= open_window[1] if open_window else None,
        })
    return result


def ex_date_move(previous, current):
    if len(previous) != 1 or len(current) != 1:
        return "missing-or-ambiguous-date"
    close, opened = previous[0]["close"], current[0]["open"]
    if close is None or opened is None:
        return "missing-field"
    change = Decimal(opened) - Decimal(close)
    if change == 0:
        return "flat"
    return "up" if change > 0 else "down"


def calendar_comparison(series, symbol):
    australian = symbol == "VAS"
    zone = ZoneInfo("Australia/Sydney" if australian else "America/New_York")
    grouped = {
        "exchangeLocalDate": {side: group_dates(rows, zone) for side, rows in series.items()},
        "utcDate": {side: group_dates(rows, timezone.utc) for side, rows in series.items()},
        "nextUtcDate": {side: group_dates(rows, timezone.utc, day_shift=1) for side, rows in series.items()},
    }
    before, ex_date = EX_DATES[symbol]
    sessions = ASX_SESSIONS if australian else US_SESSIONS
    samples = []
    for day, event, closed in sessions:
        local_day = date.fromisoformat(day)
        open_times = (time(9, 59, 45), time(10)) if australian else (time(9, 30),) * 2
        window = [datetime.combine(local_day, point, zone) for point in open_times] if closed else None
        close = datetime.combine(local_day, closed, zone) if closed else None
        samples.append({
            "date": day,
            "event": event,
            "exchangeContinuousOpenWindowUtc": [stamp(boundary) for boundary in window] if window else None,
            "exchangeContinuousCloseUtc": stamp(close) if close else None,
            "candidateJoins": {
                basis: {side: sample(side_days.get(day, []), zone, window) for side, side_days in groups.items()}
                for basis, groups in grouped.items()
            },
        })
    return {
        "exchangeTimeZone": zone.key,
        "providerOpenLocalHourMinuteCounts": {
            side: dict(Counter(feed._utc(row["time"]).astimezone(zone).strftime("%H:%M") for row in rows))
            for side, rows in series.items()
        },
        "scheduledSessions": samples,
        "distribution": {
            "previousTradingDate": before,
            "exchangeExDate": ex_date,
            "exDateOpenVsPriorClose": {
                basis: {side: ex_date_move(days.get(before, []), days.get(ex_date, [])) for side, days in groups.items()}
                for basis, groups in grouped.items()
            },
        },
    }


def legacy_rows(path, retention):
    research.private_directory(path.parent)
    with external_lock(path.parent, ".collector.lock"):
        raw = feed._private_read(path, 32 * 1024 * 1024)
    old = feed._json(raw)
    keys = {"schemaVersion", "symbol", "source", "observations", "interpretation", "retention", "unresolvedMissingDates"}
    if (type(old) is not dict or set(old) != keys or old["schemaVersion"] != feed.VERSION
            or old["source"] != "etoro" or old["symbol"] != "SPY" or old["retention"] != retention
            or path.name != f"SPY-{hashlib.sha256(raw).hexdigest()}.json"):
        raise ValueError("legacy-version-invalid")
    feed.check_retention(old["retention"], research.now())
    feed.validate_interpretation(old["interpretation"], "SPY")
    rows = feed.validate_observations(old["observations"])
    missing = old["unresolvedMissingDates"]
    if type(missing) is not list or missing != sorted(set(missing)) or not set(missing) <= {row["date"] for row in rows}:
        raise ValueError("legacy-gap-state-invalid")
    return rows, frozenset(missing)


def compare_legacy(series, rows, missing, *, day_shift=0):
    old = {row["date"]: row for row in rows if row["date"] not in missing}
    result = {"legacyRows": len(rows), "excludedLegacyUnavailableDates": len(missing), "sides": {}}
    for side, observations in series.items():
        new = group_dates(observations, timezone.utc, day_shift=day_shift)
        common = old.keys() & new.keys()
        pairs = [(old[day], new[day][0]) for day in sorted(common) if len(new[day]) == 1]
        fields = {key: {"equal": 0, "different": 0, "missingInEither": 0} for key in OHLC}
        for prior, latest in pairs:
            for key in OHLC:
                lhs, rhs = prior[key], latest[key]
                if lhs is None or rhs is None:
                    fields[key]["missingInEither"] += 1
                else:
                    match = Decimal(str(lhs)) == Decimal(rhs)
                    fields[key]["equal" if match else "different"] += 1
        result["sides"][side] = {
            "commonUtcDates": len(common),
            "ambiguousCommonUtcDates": len(common) - len(pairs),
            "legacyOnlyUtcDates": len(old.keys() - new.keys()),
            "dailyOnlyUtcDates": len(new.keys() - old.keys()),
            "exactTimestampMatches": sum(feed._utc(first["timestamp"]) == feed._utc(second["time"]) for first, second in pairs),
            "fields": fields,
        }
    return result


def readiness(root, symbol, *, retrieved_at=None, legacy_version=None):
    root = research.private_directory(root)
    with external_lock(root, ".collector.lock"):
        entries = daily.read_journal(root, symbol)
        if retrieved_at is not None:
            end = feed._utc(retrieved_at)
            entries = [item for item in entries if feed._utc(item[2]["retrievedAt"]) <= end]
        receipt, digest, _ = daily.verify_journal(entries, symbol)
    if receipt is None or (retrieved_at is not None and feed._utc(receipt["retrievedAt"]) != end):
        return {"symbol": symbol, "status": "no-receipt", "researchEligibility": "ineligible"}
    summary = daily.summary(receipt, digest)
    summary.pop("datasetSha256")
    series = receipt["series"]
    for side, rows in series.items():
        observed = [feed._utc(row["firstObservedAt"]) for row in rows]
        summary["sides"][side]["firstObservedAtRange"] = [stamp(min(observed)), stamp(max(observed))] if observed else None
    packet = daily.packet(receipt)
    reasons = research.validate_packet(packet)
    if not receipt["coverageVerified"]:
        reasons = sorted(set(reasons) | {"provider-coverage-unverified"})
    summary.update({
        "symbol": symbol,
        "currency": receipt["interpretation"]["currency"],
        "receiptsVerified": len(entries),
        "researchEligibility": "ineligible" if reasons else "eligible",
        "eligibilityReasons": reasons,
        "calendarComparison": calendar_comparison(series, symbol),
    })
    if legacy_version is not None:
        rows, missing = legacy_rows(legacy_version, receipt["retention"])
        summary["legacySourceComparison"] = {
            "utcDate": compare_legacy(series, rows, missing),
            "nextUtcDate": compare_legacy(series, rows, missing, day_shift=1),
        }
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--daily-root", type=Path, required=True)
    parser.add_argument("--symbol", choices=("SPY", "QQQ", "VAS.ASX"), required=True)
    parser.add_argument("--retrieved-at", help="Select an exact receipt retrieval time instead of latest")
    parser.add_argument("--legacy-spy-version", type=Path)
    args = parser.parse_args()
    if args.legacy_spy_version is not None and args.symbol != "SPY":
        parser.error("legacy comparison requires SPY")
    try:
        result = readiness(args.daily_root, "VAS" if args.symbol == "VAS.ASX" else args.symbol,
                           retrieved_at=args.retrieved_at, legacy_version=args.legacy_spy_version)
    except (KeyError, OSError, TypeError, ValueError):
        result = {"status": "unavailable", "reason": "private-evidence-missing-invalid-or-unauthorized", "researchEligibility": "ineligible"}
    result["symbol"] = args.symbol
    print(json.dumps(result, allow_nan=False, sort_keys=True))
    return int(result["status"] in {"unavailable", "no-receipt"})


if __name__ == "__main__":
    raise SystemExit(main())
