"""Bounded, private retrieval receipts for eToro's paginated Data candle route."""
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
from pathlib import Path
import re
import time as clock

from . import feed_collection as F


SCHEMA = "etoro-daily-retrieval.v1"
CANDLE_DOCS = "https://api-portal.etoro.com/api-reference/data/get-price-candles-for-an-instrument"
COVERAGE_DOCS = "https://api-portal.etoro.com/api-reference/data/get-where-price-candles-exist-for-an-instrument"
SIDES = ("bid", "ask")
FIELDS = ("time", *F.PRICE_FIELDS)
MAX_DAYS = 10080
WINDOW_DAYS = 730
PAGE_LIMIT = 200
MAX_PAGES = 12
MAX_BARS = 10000
MAX_RECORD_BYTES = 16 * 1024 * 1024
MAX_RECORDS = 256
MAX_JOURNAL_BYTES = 64 * 1024 * 1024
REQUEST_BUDGET = 180
_TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6}0*)?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])")
_DECIMAL = re.compile(r"[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]{1,3})?")


def _require(ok, reason):
    if not ok:
        raise F.CollectionError(reason)


def _now():
    return _stamp(datetime.now(timezone.utc))


def _instant(value):
    _require(isinstance(value, str) and len(value) <= 40 and _TIMESTAMP.fullmatch(value),
             "daily-invalid-timestamp")
    try:
        return F._utc(value)
    except OverflowError:
        raise F.CollectionError("daily-invalid-timestamp") from None


def _stamp(value):
    return value.isoformat().replace("+00:00", "Z")


def _midnight(value):
    return _stamp(datetime.combine(value, time(), tzinfo=timezone.utc))


def _day(value):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value:
            return parsed
    except (TypeError, ValueError):
        pass
    raise F.CollectionError("daily-invalid-utc-date")


def validate_range(start, end, now):
    first, last = _day(start), _day(end)
    _require(0 < (last - first).days <= MAX_DAYS and last <= _instant(now).date() + timedelta(days=1),
             "daily-range-out-of-bounds")
    return first, last


def valid_query(query):
    if type(query) is not dict or set(query) - {"cursor"} != {"interval", "from", "to", "side", "format", "limit"}:
        return False
    if (query["interval"] != "1d" or query["format"] != "verbose" or query["side"] not in SIDES
            or type(query["limit"]) is not int or query["limit"] != PAGE_LIMIT):
        return False
    if "cursor" in query and not _cursor(query["cursor"]):
        return False
    try:
        start, end = _instant(query["from"]), _instant(query["to"])
        return timedelta(0) < end - start <= timedelta(days=WINDOW_DAYS)
    except F.CollectionError:
        return False


def _cursor(value):
    return isinstance(value, str) and 0 < len(value) <= 4096 and value.isascii() and all(32 < ord(c) < 127 for c in value)


def _decimal(value, *, volume=False):
    if value is None:
        return None
    _require(isinstance(value, str) and len(value) <= 64 and _DECIMAL.fullmatch(value),
             "daily-invalid-decimal")
    try:
        number = Decimal(value)
    except InvalidOperation:
        raise F.CollectionError("daily-invalid-decimal") from None
    _require((0 if volume else Decimal("1e-12")) <= number <= 10**12,
             "daily-decimal-out-of-bounds")
    return number


def _observation(row):
    _require(type(row) is dict and set(row) == set(FIELDS), "daily-invalid-row")
    opened = _instant(row["time"])
    op, high, low, close, _ = (_decimal(row[field], volume=field == "volume") for field in F.PRICE_FIELDS)
    prices = [price for price in (op, high, low, close) if price is not None]
    _require((high is None or high == max(prices)) and (low is None or low == min(prices)),
             "daily-invalid-ohlc")
    return opened


def _display(label, mapping, *, allow_empty=False):
    if label is None:
        _require(allow_empty, "daily-provider-symbol-missing")
        return
    expected = {mapping["providerSymbol"], mapping["displayName"], f"{mapping['providerSymbol']}/{mapping['currency']}"}
    _require(isinstance(label, str) and label in expected, "daily-provider-symbol-mismatch")


def _coverage(payload, mapping, observed):
    _require(type(payload) is dict and set(payload) == {"instrumentId", "symbol", "intervals"}
             and F._instrument_id(payload["instrumentId"]) and payload["instrumentId"] == mapping["instrumentId"]
             and type(payload["intervals"]) is list and len(payload["intervals"]) <= 32,
             "daily-invalid-coverage")
    _display(payload["symbol"], mapping, allow_empty=not payload["intervals"])
    daily = None
    for item in payload["intervals"]:
        _require(type(item) is dict and isinstance(item.get("interval"), str)
                 and re.fullmatch(r"[1-9][0-9]{0,2}[mhdw]", item["interval"]), "daily-invalid-coverage-interval")
        # The API can add other intervals independently of the daily contract.
        if item["interval"] == "1d":
            _require(daily is None, "daily-duplicate-coverage-interval")
            daily = item
    if daily is not None:
        _check_daily_coverage(daily, observed)
    return {"symbol": payload["symbol"], "daily": daily}


def _check_daily_coverage(daily, observed):
    _require(type(daily) is dict and set(daily) == {"interval", "firstCandle", "lastCandle", "candles", "loadedAt"}
             and daily["interval"] == "1d" and type(daily["candles"]) is int and 1 <= daily["candles"] <= MAX_BARS,
             "daily-invalid-coverage-count")
    _require(_instant(daily["firstCandle"]) <= _instant(daily["lastCandle"]) <= _instant(daily["loadedAt"]) <= observed,
             "daily-invalid-coverage-times")


def _covers_full_window(coverage, start, end):
    return coverage is not None and start <= _instant(coverage["firstCandle"]) <= _instant(coverage["lastCandle"]) < end


def _get(reader, path, query=None):
    for attempt in range(3):
        try:
            return reader.get(path, query) if query is not None else reader.get(path)
        except F.CollectionError as error:
            if attempt == 2 or str(error) not in ("provider-transport-failure", "daily-provider-temporarily-unavailable"):
                raise
            clock.sleep(1.1 * (attempt + 1))


def _page(payload, mapping, query, observed):
    _require(type(payload) is dict and set(payload) == {"instrumentId", "symbol", "interval", "side", "window", "pagination", "results"}
             and F._instrument_id(payload["instrumentId"]) and payload["instrumentId"] == mapping["instrumentId"]
             and payload["interval"] == "1d" and payload["side"] == query["side"]
             and type(payload["results"]) is list and len(payload["results"]) <= PAGE_LIMIT,
             "daily-invalid-page")
    _display(payload["symbol"], mapping, allow_empty=not payload["results"])
    window = payload["window"]
    start, end = _instant(query["from"]), _instant(query["to"])
    _require(type(window) is dict and set(window) == {"from", "to"}
             and (_instant(window["from"]), _instant(window["to"])) == (start, end),
             "daily-response-window-mismatch")
    pagination = payload["pagination"]
    _require(type(pagination) is dict and set(pagination) == {"limit", "hasNext", "nextCursor"}
             and type(pagination["limit"]) is int and pagination["limit"] == PAGE_LIMIT
             and type(pagination["hasNext"]) is bool, "daily-invalid-pagination")
    cursor = pagination["nextCursor"]
    _require((_cursor(cursor) and bool(payload["results"])) if pagination["hasNext"] else cursor is None,
             "daily-invalid-next-cursor")
    for row in payload["results"]:
        opened = _observation(row)
        _require(start <= opened < end and opened <= observed,
                 "daily-observation-outside-window")
    return cursor


def _download(reader, path, mapping, first, last, series, pages):
    for side in SIDES:
        rows = {}
        start = first
        while start < last:
            end = min(start + timedelta(days=WINDOW_DAYS), last)
            query = {"interval": "1d", "from": _midnight(start), "to": _midnight(end), "side": side,
                     "format": "verbose", "limit": PAGE_LIMIT}
            cursors = set()
            for index in range(MAX_PAGES):
                payload = _get(reader, path, query)
                observed = _now()
                cursor = _page(payload, mapping, query, _instant(observed))
                times = []
                for row in payload["results"]:
                    key = _instant(row["time"])
                    _require(key not in rows, "daily-duplicate-observation")
                    rows[key] = {**row, "firstObservedAt": observed}
                    times.append(row["time"])
                _require(len(rows) <= MAX_BARS, "daily-history-too-large")
                pages.append({"side": side, "symbol": payload["symbol"], "from": query["from"], "to": query["to"],
                              "index": index, "observedAt": observed, "times": times, "hasNext": cursor is not None})
                if cursor is None:
                    break
                _require(cursor not in cursors, "daily-pagination-loop")
                cursors.add(cursor)
                query["cursor"] = cursor
            else:
                raise F.CollectionError("daily-page-budget-exhausted")
            start = end
        series[side] = [rows[key] for key in sorted(rows)]


def _nearby_days(times):
    return sorted({key.date() for key in times})


def _by_time(rows):
    return {_instant(row["time"]): row for row in rows}


def _row_signature(row):
    return tuple(row[field] for field in FIELDS)


def _changes(series, prior):
    result = {}
    times = {side: _by_time(series[side]) for side in SIDES}
    for side in SIDES:
        current = times[side]
        old = _by_time(prior["series"][side]) if prior else {}
        result[side] = {
            "added": len(current.keys() - old.keys()),
            "revisedTimes": [_stamp(key) for key in sorted(current.keys() & old.keys()) if _row_signature(current[key]) != _row_signature(old[key])],
            "missingTimes": [_stamp(key) for key in sorted(old.keys() - current.keys())],
        }
    days = _nearby_days(times["bid"].keys() | times["ask"].keys())
    return result, {
        "missingAskTimes": [_stamp(key) for key in sorted(times["bid"].keys() - times["ask"].keys())],
        "missingBidTimes": [_stamp(key) for key in sorted(times["ask"].keys() - times["bid"].keys())],
        "utcDateGaps": [{"after": day.isoformat(), "before": next_day.isoformat(), "calendarDays": (next_day - day).days - 1}
                        for day, next_day in zip(days, days[1:]) if (next_day - day).days > 1],
    }


def _first_seen_versions(receipt, first_seen, *, publish=False):
    seen_on_page = {(page["side"], opened): page["observedAt"] for page in receipt["pages"] for opened in page["times"]}
    for side in SIDES:
        for row in receipt["series"][side]:
            observed = seen_on_page[(side, row["time"])]
            key = (side, _row_signature(row))
            expected = first_seen.setdefault(key, observed)
            if publish:
                row["firstObservedAt"] = expected
            else:
                _require(row["firstObservedAt"] == expected, "daily-first-observed-mismatch")


def _filename(receipt, digest):
    identity = _instant(receipt["retrievedAt"]).strftime("%Y%m%dT%H%M%S%fZ")
    return f"{receipt['symbol']}-daily-{identity}-{digest}.json"


def _counts_match(receipt):
    daily = receipt["coverage"]["daily"]
    if daily is None:
        return not any(receipt["series"].values())
    if receipt["window"] is None:
        return False
    start, end = (_instant(receipt["window"][key]) for key in ("from", "to"))
    if not _covers_full_window(daily, start, end):
        return False
    for side in SIDES:
        rows = receipt["series"][side]
        if (len(rows) != daily["candles"] or _instant(rows[0]["time"]) != _instant(daily["firstCandle"])
                or _instant(rows[-1]["time"]) != _instant(daily["lastCandle"])):
            return False
    return True


def validate_receipt(receipt, *, now=None):
    """Validate retained normalized data and its bounded page/range inventory."""
    _require(type(receipt) is dict and set(receipt) == {"schemaVersion", "source", "symbol", "interpretation",
             "retention", "startedAt", "retrievedAt", "window", "coverage", "coverageVerified", "series",
             "pages", "changes", "coverageGaps", "priorSha256", "coverageCheckedAt"}
             and receipt["schemaVersion"] == SCHEMA and receipt["source"] == "etoro",
             "daily-invalid-receipt")
    now = now or _now()
    start, end = _instant(receipt["startedAt"]), _instant(receipt["retrievedAt"])
    _require(start <= end <= _instant(now), "daily-retrieval-clock-invalid")
    F.check_retention(receipt["retention"], now)
    F.check_retention(receipt["retention"], receipt["startedAt"])
    _require(isinstance(receipt["symbol"], str), "daily-invalid-receipt-symbol")
    F.validate_interpretation(receipt["interpretation"], receipt["symbol"])
    mapping = receipt["interpretation"]["instrumentMapping"]
    coverage, window = receipt["coverage"], receipt["window"]
    checked = receipt["coverageCheckedAt"]
    _require(type(checked) is dict and set(checked) == {"before", "after"}, "daily-invalid-coverage-check-time")
    before, after = _instant(checked["before"]), _instant(checked["after"])
    _require(start <= before <= after <= end, "daily-invalid-coverage-check-time")
    _require(type(coverage) is dict and set(coverage) == {"symbol", "daily"}, "daily-invalid-coverage")
    _display(coverage["symbol"], mapping, allow_empty=coverage["daily"] is None)
    if coverage["daily"] is not None:
        _check_daily_coverage(coverage["daily"], before)
        _require(window is not None, "daily-missing-window")
    series = receipt["series"]
    _require(type(series) is dict and set(series) == set(SIDES), "daily-invalid-series")
    windows = []
    if window is not None:
        _require(type(window) is dict and set(window) == {"from", "to"}, "daily-invalid-window")
        first, last = (_instant(window[key]).date() for key in ("from", "to"))
        _require(window == {"from": _midnight(first), "to": _midnight(last)}
                 and 0 < (last - first).days <= MAX_DAYS and last <= end.date() + timedelta(days=1),
                 "daily-invalid-window")
        while first < last:
            boundary = min(first + timedelta(days=WINDOW_DAYS), last)
            windows.append((_midnight(first), _midnight(boundary)))
            first = boundary
    pages = receipt["pages"]
    _require(type(pages) is list and len(pages) <= len(SIDES) * len(windows) * MAX_PAGES,
             "daily-invalid-page-inventory")
    page_iterator = iter(pages)
    last_observed = before
    for side in SIDES:
        observed_rows = {}
        if coverage["daily"] is not None:
            for lower, upper in windows:
                for index in range(MAX_PAGES):
                    page = next(page_iterator, None)
                    _require(type(page) is dict and set(page) == {"side", "symbol", "from", "to", "index", "observedAt", "times", "hasNext"}
                             and page["side"] == side and page["from"] == lower and page["to"] == upper
                             and type(page["index"]) is int and page["index"] == index
                             and type(page["times"]) is list and len(page["times"]) <= PAGE_LIMIT
                             and type(page["hasNext"]) is bool and (not page["hasNext"] or bool(page["times"])),
                             "daily-invalid-page-inventory")
                    observed = _instant(page["observedAt"])
                    _require(last_observed <= observed <= after, "daily-page-observed-time-invalid")
                    last_observed = observed
                    _display(page["symbol"], mapping, allow_empty=not page["times"])
                    lower_at, upper_at = _instant(lower), _instant(upper)
                    for value in page["times"]:
                        opened = _instant(value)
                        _require(opened not in observed_rows and lower_at <= opened < upper_at and opened <= observed,
                                 "daily-page-time-invalid")
                        observed_rows[opened] = (value, observed)
                    if not page["hasNext"]:
                        break
                else:
                    raise F.CollectionError("daily-unfinished-page-inventory")
        rows = series[side]
        _require(type(rows) is list and len(rows) <= MAX_BARS and len(rows) == len(observed_rows),
                 "daily-page-row-count-mismatch")
        for row, (key, (raw, observed)) in zip(rows, sorted(observed_rows.items())):
            _require(type(row) is dict and set(row) == {*FIELDS, "firstObservedAt"}, "daily-invalid-retained-row")
            _require(key == _observation({field: row[field] for field in FIELDS}) and row["time"] == raw
                     and key <= _instant(row["firstObservedAt"]) <= observed, "daily-row-provenance-mismatch")
    _require(next(page_iterator, None) is None, "daily-extra-page-inventory")
    _require(receipt["coverageVerified"] is _counts_match(receipt), "daily-coverage-verification-mismatch")
    if window is not None and _covers_full_window(coverage["daily"], _instant(window["from"]), _instant(window["to"])):
        _require(receipt["coverageVerified"], "daily-provider-coverage-count-or-span-mismatch")
    _require(receipt["priorSha256"] is None or isinstance(receipt["priorSha256"], str)
             and re.fullmatch(r"[0-9a-f]{64}", receipt["priorSha256"]), "daily-invalid-prior-reference")


def verify_journal(entries, symbol, *, now=None):
    """Read-only replay of receipts, first-observation provenance and revision states."""
    prior, previous_hash, first_seen = None, None, {}
    _require(len(entries) <= MAX_RECORDS, "daily-history-journal-limit")
    for name, digest, receipt in sorted(entries, key=lambda item: item[0]):
        validate_receipt(receipt, now=now)
        _require(isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest)
                 and hashlib.sha256(F._canonical(receipt)).hexdigest() == digest
                 and receipt["symbol"] == symbol and name == _filename(receipt, digest) and receipt["priorSha256"] == previous_hash,
                 "daily-receipt-chain-mismatch")
        if prior is not None:
            _require(receipt["interpretation"] == prior["interpretation"] and receipt["retention"] == prior["retention"]
                     and _instant(receipt["retrievedAt"]) > _instant(prior["retrievedAt"]),
                     "daily-receipt-source-or-clock-mismatch")
            _check_scope(receipt["window"], prior["window"])
        _first_seen_versions(receipt, first_seen)
        changes, gaps = _changes(receipt["series"], prior)
        _require(receipt["changes"] == changes and receipt["coverageGaps"] == gaps,
                 "daily-receipt-change-mismatch")
        prior, previous_hash = receipt, digest
    return prior, previous_hash, first_seen


def _check_scope(current, previous):
    if previous is not None:
        _require(current is not None and _instant(current["from"]) <= _instant(previous["from"])
                 and _instant(current["to"]) >= _instant(previous["to"]),
                 "daily-refresh-range-narrowed-use-separate-store")


def read_journal(root, symbol):
    entries = []
    total_bytes = 0
    for path in sorted(root.glob(f"{symbol}-daily-*.json")):
        _require(len(entries) < MAX_RECORDS, "daily-history-journal-limit")
        raw = F._private_read(path, MAX_RECORD_BYTES)
        total_bytes += len(raw)
        _require(total_bytes <= MAX_JOURNAL_BYTES, "daily-history-journal-size-limit")
        entries.append((path.name, hashlib.sha256(raw).hexdigest(), F._json(raw)))
    return entries


def collect(reader, *, mapping, interpretation, retention, root, started_at, bounds=None):
    """Publish only after both sides and both coverage reads have completed."""
    F.check_retention(retention, started_at)
    F.check_retention(retention, _now())
    symbol, instrument_id = mapping["symbol"], mapping["instrumentId"]
    F.validate_interpretation(interpretation, symbol)
    _require(interpretation["instrumentMapping"] == mapping, "resolved-instrument-differs-from-reviewed-mapping")
    root = Path(root).absolute()
    _require(root.resolve() == root, "daily-unsafe-store-path")
    path = f"/data/instruments/{instrument_id}/candles"
    with F._store_lock(root):
        entries = read_journal(root, symbol)
        prior, prior_hash, first_seen = verify_journal(entries, symbol)
        _require(len(entries) < MAX_RECORDS, "daily-history-journal-limit")
        if prior is not None:
            _require(prior["interpretation"] == interpretation and prior["retention"] == retention,
                     "daily-source-changed-use-separate-store")
        _require(not any(root.glob(f"{symbol}-retrieval-*.json")), "daily-use-separate-collector-store")
        coverage_payload = _get(reader, path + "/coverage")
        before = _now()
        coverage = _coverage(coverage_payload, mapping, _instant(before))
        daily = coverage["daily"]
        window = None
        series, pages = {side: [] for side in SIDES}, []
        if bounds is None:
            # Recheck the previous range if coverage shrinks. Old receipts
            # preserve the prior versions and the new one records missing rows.
            previous_window = prior["window"] if prior else None
            coverage_first = _instant(daily["firstCandle"]).date() if daily is not None else None
            coverage_end = _instant(daily["lastCandle"]).date() + timedelta(days=1) if daily is not None else None
            if previous_window is not None:
                previous_first = _instant(previous_window["from"]).date()
                previous_end = _instant(previous_window["to"]).date()
                coverage_first = min(coverage_first, previous_first) if coverage_first is not None else previous_first
                coverage_end = max(coverage_end, previous_end) if coverage_end is not None else previous_end
            if coverage_first is not None:
                bounds = (coverage_first.isoformat(), coverage_end.isoformat())
        if bounds is not None:
            first, last = validate_range(*bounds, _now())
            window = {"from": _midnight(first), "to": _midnight(last)}
        if prior is not None:
            _check_scope(window, prior["window"])
        if daily is not None:
            _download(reader, path, mapping, first, last, series, pages)
        coverage_payload = _get(reader, path + "/coverage")
        after = _now()
        repeated = _coverage(coverage_payload, mapping, _instant(after))
        _require(coverage == repeated, "daily-provider-coverage-changed-during-retrieval")
        retrieved_at = _now()
        changes, gaps = _changes(series, prior)
        receipt = {"schemaVersion": SCHEMA, "source": "etoro", "symbol": symbol, "interpretation": interpretation,
                   "retention": retention, "startedAt": started_at, "retrievedAt": retrieved_at,
                   "window": window, "coverage": coverage, "series": series, "pages": pages,
                   "changes": changes, "coverageGaps": gaps, "priorSha256": prior_hash,
                   "coverageCheckedAt": {"before": before, "after": after}}
        receipt["coverageVerified"] = _counts_match(receipt)
        if prior is not None:
            _require(_instant(retrieved_at) > _instant(prior["retrievedAt"]), "daily-retrieval-clock-invalid")
        _first_seen_versions(receipt, first_seen, publish=True)
        validate_receipt(receipt)
        raw = F._canonical(receipt)
        _require(len(raw) <= MAX_RECORD_BYTES, "daily-receipt-too-large")
        current_bytes = sum(path.lstat().st_size for path in root.glob("*-daily-*.json"))
        _require(current_bytes + len(raw) <= MAX_JOURNAL_BYTES, "daily-history-journal-size-limit")
        digest = hashlib.sha256(raw).hexdigest()
        F._exclusive(root / _filename(receipt, digest), receipt)
    return summary(receipt, digest)


def summary(receipt, digest):
    return {
        "status": "collected" if any(receipt["series"].values()) else "no-data",
        "datasetSha256": digest, "retrievedAt": receipt["retrievedAt"], "window": receipt["window"],
        "providerCoverage": receipt["coverage"]["daily"], "coverageVerified": receipt["coverageVerified"],
        "sourceReferences": {"candles": CANDLE_DOCS, "coverage": COVERAGE_DOCS},
        "coverageStatus": "provider-reports-no-daily-history" if receipt["coverage"]["daily"] is None
                          else "full-count-and-span-matched" if receipt["coverageVerified"] else "bounded-range-unconfirmed",
        "pages": len(receipt["pages"]),
        "sides": {side: {"count": len(rows), "firstCandle": rows[0]["time"] if rows else None,
                         "lastCandle": rows[-1]["time"] if rows else None,
                         "completeOHLCFields": sum(all(row[key] is not None for key in ("open", "high", "low", "close")) for row in rows),
                         "nullVolumes": sum(row["volume"] is None for row in rows),
                         "revised": len(receipt["changes"][side]["revisedTimes"]),
                         "missingPreviouslyObserved": len(receipt["changes"][side]["missingTimes"])}
                  for side, rows in receipt["series"].items()},
        "missingAsk": len(receipt["coverageGaps"]["missingAskTimes"]),
        "missingBid": len(receipt["coverageGaps"]["missingBidTimes"]),
        "utcDateGaps": len(receipt["coverageGaps"]["utcDateGaps"]),
        "sessionCompletion": "unverified",
    }


def packet(receipt):
    """Offline inspection uses the bid series only; both sides remain in the receipt."""
    meaning = receipt["interpretation"]
    source_rows = [row for row in receipt["series"]["bid"] if row["close"] is not None]
    # UTC open labels can repeat a date until the exchange-session mapping is known.
    # Omit ambiguous dates instead of choosing a candle or fabricating a session.
    counts = {}
    for row in source_rows:
        day = _instant(row["time"]).date()
        counts[day] = counts.get(day, 0) + 1
    observations = []
    for row in source_rows:
        day = _instant(row["time"]).date()
        if counts[day] == 1:
            observations.append({"date": day.isoformat(), "start": None, "end": None, "availableAt": None,
                                 **{key: float(row[key]) if row[key] is not None else None for key in F.PRICE_FIELDS}})
    return {"version": "autonomous-profit-shadow.v1", "source": "etoro", "symbol": receipt["symbol"],
            "classification": "observed-attested", "retention": receipt["retention"],
            "interpretation": {"identity": receipt["symbol"] + " ETF", "currency": meaning["currency"],
                               "sessionConvention": "unknown", "timestampMeaning": "provider-candle-open",
                               "adjustmentBasis": "unknown", "priceBasis": "bid",
                               "evidence": {"identity": {"status": "verified", "reference": meaning["interpretationEvidence"]},
                                            "currency": {"status": "verified", "reference": meaning["currencyEvidence"]},
                                            "priceBasis": {"status": "verified", "reference": CANDLE_DOCS},
                                            "timestampMeaning": {"status": "verified", "reference": CANDLE_DOCS}}},
            "observations": observations}
