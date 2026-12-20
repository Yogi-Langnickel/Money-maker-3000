"""Offline SPY quote and candle diagnostics. No path to training or execution."""

from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import re


STAMP = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2})"
    r"(?:\.([0-9]{1,9}))?([Zz]|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)
INTERVALS = {"1m": 1, "15m": 15}
SIDES = ("bid", "ask", "midpoint", "lastExecution")
OHLCV = ("open", "high", "low", "close", "volume")
SECOND = 10**9


def timestamp(value):
    """Canonical UTC with nine fractional digits so distinct provider ticks survive."""
    match = STAMP.fullmatch(value) if type(value) is str else None
    if not match or match[3] == "-00:00":
        raise ValueError("invalid-observation-timestamp")
    try:
        moment = datetime.fromisoformat(match[1] + match[3].upper()).astimezone(UTC)
    except (ValueError, OverflowError):
        raise ValueError("invalid-observation-timestamp") from None
    return moment.isoformat()[:19] + "." + (match[2] or "").ljust(9, "0") + "Z"


def ticks(value):
    utc = timestamp(value)
    return int(datetime.fromisoformat(utc[:19] + "Z").timestamp()) * SECOND + int(utc[20:29])


def price(value, *, volume=False):
    if type(value) not in (str, int, Decimal) or not re.fullmatch(
        r"[0-9]{1,16}(?:\.[0-9]{1,16})?(?:[eE][+-]?[0-9]{1,2})?", str(value)
    ):
        raise ValueError("invalid-price")
    number = Decimal(value)
    if not (0 <= number <= (10**15 if volume else 10**8)) or (not number and not volume):
        raise ValueError("invalid-price")
    if number.as_tuple().exponent < -16:
        raise ValueError("excess-price-precision")
    return format(number, "f")


def quote(source, row, received):
    """Validate an exact-topic stream rate or a single v2 results element."""
    if source == "stream":
        if "InstrumentID" in row and (type(row["InstrumentID"]) is not int or row["InstrumentID"] != 3000):
            raise ValueError("wrong-instrument")
        data = {key: row.get(key[0].upper() + key[1:]) for key in ("date", "bid", "ask", "lastExecution", "quoteType")}
    elif source == "rates-v2" and type(row.get("instrumentId")) is int and row["instrumentId"] == 3000:
        data = row
    else:
        raise ValueError("wrong-source-or-instrument")
    bid, ask = price(data.get("bid")), price(data.get("ask"))
    delay = data.get("quoteType")
    if Decimal(bid) > Decimal(ask) or delay not in ("realtime", "delayed", None):
        raise ValueError("invalid-quote")
    last = data.get("lastExecution")
    raw = data.get("date")
    basis = "explicit-offset"
    # getRates v1.473.0 specifies UTC. One v2 wire form omits the designator.
    # Preserve that distinction and exclude it from any time-sensitive measure.
    if source == "rates-v2" and type(raw) is str and re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}", raw
    ):
        basis = "getRates-utc-contract-no-offset"
        raw += "Z"
    return dict(source=source, providerTimestampUtc=timestamp(raw), timestampBasis=basis,
                receivedAtUtc=timestamp(received), bid=bid, ask=ask,
                lastExecution=None if last is None else price(last), quoteType=delay)


def candle(interval, row, received, *, stream):
    """Keep update receipt separate from the bar interval it describes."""
    if interval not in INTERVALS or type(row.get("InstrumentID" if stream else "instrumentID")) is not int:
        raise ValueError("invalid-candle-identity")
    if row["InstrumentID" if stream else "instrumentID"] != 3000:
        raise ValueError("wrong-instrument")
    start = timestamp(row.get("OpenTime" if stream else "fromDate"))
    seen = timestamp(received)
    duration = INTERVALS[interval] * 60 * SECOND
    if ticks(start) % duration or seen < start:
        raise ValueError("invalid-candle-time")
    if stream:
        if row.get("Interval") != interval or ticks(row.get("CloseTime")) != ticks(start) + duration:
            raise ValueError("invalid-stream-interval")
    elif ticks(seen) < ticks(start) + duration:
        raise ValueError("premature-rest-candle")
    values = [price(row.get(key.title() if stream else key), volume=key == "volume") for key in OHLCV]
    opening, high, low, closing = map(Decimal, values[:4])
    if not low <= min(opening, closing) <= max(opening, closing) <= high:
        raise ValueError("invalid-ohlc")
    return dict(interval=interval, startUtc=start, receivedAtUtc=seen, values=values)


def windows(sessions, entry_dates):
    """Use a validated exchange calendar. Every exit is exactly five sessions later."""
    by_day = {session.date: i for i, session in enumerate(sessions)}
    for day in entry_dates:
        index = by_day[day]
        for role, session in (("entry", sessions[index]), ("exit", sessions[index + 5])):
            for side, start in (("open", session.opens), ("close", session.closes - timedelta(minutes=15))):
                yield dict(entryDate=day, sessionDate=session.date, role=role, side=side,
                           startUtc=timestamp(start.isoformat()),
                           endUtc=timestamp((start + timedelta(minutes=15)).isoformat()))


def _fresh(rows, window):
    """Group same-time observations. Conflicts are unusable, exact duplicates count once."""
    events = defaultdict(dict)
    reasons = Counter()
    for ordinal, row in enumerate(rows):
        if row["timestampBasis"] != "explicit-offset":
            reasons["unconfirmed-offset"] += 1
            continue
        at, received = row["providerTimestampUtc"], row["receivedAtUtc"]
        if not window["startUtc"] <= at < window["endUtc"]:
            reasons["outside"] += 1
            continue
        if row["quoteType"] == "delayed" or not 0 <= ticks(received) - ticks(at) <= 2 * SECOND:
            reasons["stale-or-delayed"] += 1
            continue
        rates = tuple(None if row[k] is None else Decimal(row[k]) for k in ("bid", "ask", "lastExecution"))
        if rates in events[at]:
            reasons["duplicate"] += 1
        arrival = (received, ordinal)
        events[at][rates] = min(arrival, events[at].get(rates, arrival))
    result = []
    for at, versions in sorted(events.items()):
        if len(versions) != 1:
            reasons["conflict"] += 1
        else:
            ((bid, ask, last), (seen, ordinal)), = versions.items()
            result.append((ticks(at), seen, (bid, ask, (bid + ask) / 2, last), ordinal))
    return result, dict(reasons)


def compare(window, quotes, updates, native, *, acknowledged=False):
    """Compare one immutable REST version at a time. Never infer finality or a fill."""
    subscribed = acknowledged is True
    stream = [q for q in quotes if q["source"] == "stream"]
    if not subscribed:
        stream, updates = [], []
    events, excluded = _fresh(stream, window)
    snapshots, rest_excluded = _fresh([q for q in quotes if q["source"] == "rates-v2"], window)
    causal = [event for event in events if window["startUtc"] <= event[1] < window["endUtc"]]
    # A websocket batch shares one receipt clock. Preserve its wire order on ties.
    first = min(causal, key=lambda event: (event[1], event[3]), default=None)
    times = [ticks(window["startUtc"]), *sorted(ticks(e[1]) for e in causal), ticks(window["endUtc"])]
    gaps = [b - a for a, b in zip(times, times[1:])]
    coverage = dict(acknowledged=subscribed, usableQuotes=len(causal), missingQuote=not causal,
                    gapCount=sum(gap > 15 * SECOND for gap in gaps), maxGapSeconds=max(gaps) / SECOND,
                    missingStreamBars={})
    result = dict(eligible=False, streamExcluded=excluded, v2Excluded=rest_excluded, coverage=coverage,
                  v2Fresh=len(snapshots), streamFresh=len(events), firstObserved=None, comparisons={})
    if first:
        result["firstObserved"] = dict(receivedAtUtc=first[1], providerNanoseconds=str(first[0]),
                                       bid=str(first[2][0]), ask=str(first[2][1]),
                                       spread=str(first[2][1] - first[2][0]))
    grid = {}
    for bar in native:
        key = bar["interval"], bar["startUtc"]
        if key in grid:
            raise ValueError("duplicate-rest-version")
        grid[key] = bar
    for interval, minutes in INTERVALS.items():
        step = minutes * 60 * SECOND
        counts = Counter(missingRest=0, missingStream=0)
        hits = {side: Counter() for side in ("open", "close")}
        for offset in range(0, 15, minutes):
            start = datetime.fromisoformat(window["startUtc"]) + timedelta(minutes=offset)
            key = interval, timestamp(start.isoformat())
            at = ticks(key[1])
            pushes = [row for row in updates if (row["interval"], row["startUtc"]) == key]
            counts["updates"] += len(pushes)
            versions = {tuple(map(Decimal, row["values"])) for row in pushes}
            counts["intervalsWithChanges"] += int(len(versions) > 1)
            if not pushes:
                counts["missingStream"] += 1
            if key not in grid:
                counts["missingRest"] += 1
                continue
            target = tuple(map(Decimal, grid[key]["values"]))
            for row in pushes:
                values = tuple(map(Decimal, row["values"]))
                counts["ohlcEqual"] += int(values[:4] == target[:4])
                counts["volumeEqual"] += int(values[4] == target[4])
                counts["seenAfterIntervalEnd"] += int(ticks(row["receivedAtUtc"]) >= at + step)
            complete = [(t, rates) for t, _, rates, _ in events if at <= t < at + step and rates[3] is not None]
            if not complete:
                continue
            for side, event, boundary, value in (
                ("open", complete[0], at, target[0]), ("close", complete[-1], at + step, target[3])
            ):
                when, rates = event
                if abs(when - boundary) > 2 * SECOND or len(set(rates)) == 1:
                    continue
                hits[side]["compared"] += 1
                for name, rate in zip(SIDES, rates, strict=True):
                    hits[side][name + "Exact"] += int(rate == value)
                    hits[side][name + "Near"] += int(abs(rate - value) <= Decimal("0.005"))
        coverage["missingStreamBars"][interval] = counts["missingStream"]
        result["comparisons"][interval] = dict(updates=dict(counts), **{k: dict(v) for k, v in hits.items()})
    coverage["completeStream"] = (subscribed and bool(causal) and not coverage["gapCount"]
                                  and not any(coverage["missingStreamBars"].values()))
    return result


def pairs(reports):
    """Pair coverage only. Each arm needs an on-time stream at both endpoints."""
    groups = defaultdict(dict)
    for item in reports:
        window = item["window"]
        key = window["role"] + "-" + window["side"]
        group = groups[window["entryDate"]]
        if key in group:
            raise ValueError("duplicate-arm")
        coverage = item.get("coverage", {})
        quote_seen = item.get("firstObserved") if coverage.get("acknowledged") is True else None
        status = item["status"]
        result = dict(sessionDate=window["sessionDate"], status=status, observed=None)
        if quote_seen is not None:
            field = "ask" if window["role"] == "entry" else "bid"
            elapsed = ticks(quote_seen["receivedAtUtc"]) - ticks(window["startUtc"])
            if not 0 <= elapsed < 900 * SECOND:
                raise ValueError("noncausal-window")
            result["observed"] = {field: quote_seen[field], "spread": quote_seen["spread"],
                                  "receivedAtUtc": quote_seen["receivedAtUtc"],
                                  "providerNanoseconds": quote_seen["providerNanoseconds"]}
            if status in ("observed", "partial"):
                if elapsed > 2 * SECOND:
                    result["status"] = "late-first"
                else:
                    result["status"] = "on-time" if status == "observed" and coverage.get("completeStream") else "partial"
        elif status in ("observed", "partial"):
            result["status"] = "missing-quote"
        group[key] = result
    results = []
    for day, group in sorted(groups.items()):
        if set(group) != {"entry-open", "entry-close", "exit-open", "exit-close"}:
            raise ValueError("incomplete-window-plan")
        complete = all(row["status"] == "on-time" for row in group.values())
        results.append(dict(entryDate=day, windows=group, allWindowsOnTime=complete,
                            economicDecision=False, eligible=False))
    return results
