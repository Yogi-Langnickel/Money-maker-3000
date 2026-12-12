"""Offline SPY intraday diagnostics on complete exchange-calendar sessions."""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, localcontext
from typing import Any, Sequence
from zoneinfo import ZoneInfo

from money_maker_3000 import learning
from money_maker_3000.market_history import Bar

VERSION = "offline-spy-intraday-learning.v1"
SYMBOL = "SPY"
CSV_COLUMNS = (
    "symbol", "session_date", "bar_start_et", "bar_start_utc", "bar_end_utc",
    "open", "high", "low", "close", "volume",
)
MAX_SESSION_BYTES = 256 * 1024
MINUTE = timedelta(minutes=1)
UTC = timezone.utc
NEW_YORK = ZoneInfo("America/New_York")
TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)
PRICE = re.compile(r"[0-9]{1,13}(?:\.[0-9]{1,12})?")
VOLUME = re.compile(r"[0-9]{1,16}(?:\.[0-9]{1,12})?")
STRATEGY = "volatility-band-accumulator"
LOOKBACK_BARS = 10
DROP_TRIGGER_PCT = 2.0
HORIZON_SESSIONS = 5
SPLIT_MINIMUMS = {"train": 20, "validation": 10, "holdout": 10}


class IntradayLearningError(ValueError):
    """Fixed codes suitable for reporting without exposing private inputs."""


def _require(condition: bool, code: str) -> None:
    if not condition:
        raise IntradayLearningError(code)


@dataclass(frozen=True)
class IntradayBar:
    start_utc: datetime
    end_utc: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal


@dataclass(frozen=True)
class IntradaySession:
    session_date: str
    one_minute: tuple[IntradayBar, ...]
    fifteen_minute: tuple[IntradayBar, ...]


def _session_bounds(session_date: str, opens_at: datetime, closes_at: datetime) -> tuple[datetime, datetime]:
    code = "invalid-intraday-session-bounds"
    try:
        day = date.fromisoformat(session_date)
        _require(day.isoformat() == session_date and day.weekday() < 5, code)
        _require(isinstance(opens_at, datetime) and opens_at.utcoffset() is not None, code)
        _require(isinstance(closes_at, datetime) and closes_at.utcoffset() is not None, code)
        opens = opens_at.astimezone(NEW_YORK)
        closes = closes_at.astimezone(NEW_YORK)
        _require(opens.date() == closes.date() == day, code)
        _require(opens.time() == time(9, 30) and closes.time() in (time(13), time(16)), code)
        return opens.astimezone(UTC), closes.astimezone(UTC)
    except (TypeError, ValueError, OverflowError):
        raise IntradayLearningError(code) from None


def _timestamp(raw: str, *, utc: bool) -> datetime:
    code = "invalid-intraday-bar-timestamp"
    match = TIMESTAMP.fullmatch(raw)
    _require(match is not None, code)
    _require(not utc or match.group(1) in ("Z", "+00:00"), code)
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        raise IntradayLearningError(code) from None


def _minute_bar(row: list[str], session_date: str, expected_start: datetime) -> IntradayBar:
    _require(len(row) == len(CSV_COLUMNS) and row[:2] == [SYMBOL, session_date], "intraday-bar-scope-mismatch")
    local, start, end = (
        _timestamp(row[2], utc=False), _timestamp(row[3], utc=True), _timestamp(row[4], utc=True),
    )
    expected_local = expected_start.astimezone(NEW_YORK)
    _require(
        local.replace(tzinfo=None) == expected_local.replace(tzinfo=None)
        and local.utcoffset() == expected_local.utcoffset()
        and start == expected_start and end == expected_start + MINUTE,
        "intraday-bar-grid-mismatch",
    )
    _require(all(PRICE.fullmatch(value) for value in row[5:9]), "invalid-intraday-ohlc")
    opening, high, low, close = map(Decimal, row[5:9])
    _require(Decimal("1e-8") <= low <= min(opening, close) <= max(opening, close) <= high <= 10**12,
             "invalid-intraday-ohlc")
    _require(VOLUME.fullmatch(row[9]) is not None, "invalid-intraday-volume")
    volume = Decimal(row[9])
    _require(volume <= 10**15, "invalid-intraday-volume")
    return IntradayBar(start, end, opening, high, low, close, volume)


def _aggregate(window: tuple[IntradayBar, ...]) -> IntradayBar:
    # Preserve the exact provider-reported sum without assuming a volume unit.
    with localcontext() as context:
        context.prec = 32
        volume = sum((bar.volume for bar in window), Decimal(0))
    return IntradayBar(
        window[0].start_utc, window[-1].end_utc, window[0].open,
        max(bar.high for bar in window), min(bar.low for bar in window),
        window[-1].close, volume,
    )


def parse_session(csv_bytes: bytes, session_date: str, opens_at: datetime, closes_at: datetime) -> IntradaySession:
    """Check one full session against authoritative, aware calendar bounds."""
    opens, closes = _session_bounds(session_date, opens_at, closes_at)
    _require(type(csv_bytes) is bytes and 0 < len(csv_bytes) <= MAX_SESSION_BYTES,
             "invalid-intraday-csv-size")
    expected_count = (closes - opens) // MINUTE
    try:
        rows = csv.reader(io.StringIO(csv_bytes.decode("ascii"), newline=""), strict=True)
        _require(tuple(next(rows, ())) == CSV_COLUMNS, "invalid-intraday-csv-header")
        one_minute = []
        for index, row in enumerate(rows):
            _require(index < expected_count, "intraday-session-row-count-mismatch")
            one_minute.append(_minute_bar(row, session_date, opens + index * MINUTE))
    except (UnicodeError, csv.Error):
        raise IntradayLearningError("invalid-intraday-csv") from None
    _require(len(one_minute) == expected_count, "intraday-session-row-count-mismatch")
    bars = tuple(one_minute)
    fifteen_minute = tuple(_aggregate(bars[index:index + 15]) for index in range(0, expected_count, 15))
    return IntradaySession(session_date, bars, fifteen_minute)


def _split_indices(count: int) -> tuple[dict[str, list[int]], int]:
    train_end, validation_end = count * 3 // 5, count * 4 // 5
    splits: dict[str, list[int]] = {name: [] for name in SPLIT_MINIMUMS}
    tail = range(count - HORIZON_SESSIONS)
    for index in tail:
        label = index + HORIZON_SESSIONS
        if index < train_end:
            if label < train_end:
                splits["train"].append(index)
        elif index < validation_end:
            if label < validation_end:
                splits["validation"].append(index)
        else:
            splits["holdout"].append(index)
    return splits, len(tail) - sum(map(len, splits.values()))


def _split_summary(dates: list[str], indices: list[int], labels: list[int]) -> dict[str, Any]:
    if not indices:
        return {"count": 0, "positives": 0, "firstFeatureDate": None, "lastFeatureDate": None,
                "firstLabelDate": None, "lastLabelDate": None}
    return {
        "count": len(indices), "positives": sum(labels),
        "firstFeatureDate": dates[indices[0]], "lastFeatureDate": dates[indices[-1]],
        "firstLabelDate": dates[indices[0] + HORIZON_SESSIONS],
        "lastLabelDate": dates[indices[-1] + HORIZON_SESSIONS],
    }


def _feature_state(bars: tuple[IntradayBar, ...], parameters: dict[str, Any]) -> str:
    window = [
        Bar(SYMBOL, bar.end_utc.isoformat(), float(bar.open), float(bar.high), float(bar.low),
            float(bar.close), 0.0, "intraday-session")
        for bar in bars[-LOOKBACK_BARS:]
    ]
    return learning._state(window, len(window) - 1, STRATEGY, parameters)


def _fit_interval(
    bars_by_session: list[tuple[IntradayBar, ...]], indices: dict[str, list[int]],
    labels: dict[str, list[int]], parameters: dict[str, Any],
) -> dict[str, Any]:
    state = {
        name: [_feature_state(bars_by_session[index], parameters) for index in partition]
        for name, partition in indices.items()
    }
    fit = learning._fit(state["train"], labels["train"], STRATEGY)
    table = fit["states"]
    metrics: dict[str, Any] = {
        "model": fit,
        "oneClassTraining": fit["positives"] in (0, fit["support"]),
        "constantTrainingFeature": sum(item["support"] > 0 for item in table.values()) == 1,
        "sparseTrainingStates": [key for key, item in table.items() if item["usesPrior"]],
        "fallbackCounts": {},
    }
    for name in ("validation", "holdout"):
        states = [table[key] for key in state[name]]
        metrics[f"{name}Brier"] = learning._score([item["probabilityUp"] for item in states], labels[name])
        metrics[f"baseline{name.title()}Brier"] = learning._score(
            [fit["priorProbabilityUp"]] * len(states), labels[name],
        )
        metrics["fallbackCounts"][name] = {
            "priorFallbackCount": sum(item["usesPrior"] for item in states),
            "unseenStateCount": sum(item["support"] == 0 for item in states),
        }
    metrics["validationBeatsPrior"] = metrics["validationBrier"] < metrics["baselineValidationBrier"]
    return metrics


def fit_sessions(sessions: Sequence[IntradaySession]) -> dict[str, Any]:
    """Fit once per interval on a contiguous calendar prefix supplied by intake.

    Time ordering is checked here. The caller owns calendar membership, gaps,
    provider provenance and historical availability.
    """
    _require(all(isinstance(session, IntradaySession) for session in sessions), "invalid-intraday-session")
    dates = [session.session_date for session in sessions]
    _require(all(previous < current for previous, current in zip(dates, dates[1:])),
             "invalid-intraday-session-order")
    _require(all(
        len(session.one_minute) in (210, 390)
        and len(session.fifteen_minute) == len(session.one_minute) // 15
        and session.one_minute[-1].close == session.fifteen_minute[-1].close
        for session in sessions
    ), "invalid-intraday-session")

    parameters = {"lookbackDays": LOOKBACK_BARS, "dropTriggerPct": DROP_TRIGGER_PCT}
    count = len(sessions)
    indices, purged = _split_indices(count)
    closes = [session.one_minute[-1].close for session in sessions]
    labels = {
        name: [int(closes[index + HORIZON_SESSIONS] > closes[index]) for index in partition]
        for name, partition in indices.items()
    }
    splits = {name: _split_summary(dates, partition, labels[name]) for name, partition in indices.items()}
    suitable = all(splits[name]["count"] >= minimum for name, minimum in SPLIT_MINIMUMS.items())
    intervals = {}
    for interval, bars in (
        ("1m", [session.one_minute for session in sessions]),
        ("15m", [session.fifteen_minute for session in sessions]),
    ):
        metrics = _fit_interval(bars, indices, labels, parameters) if suitable else {
            "model": None, "validationBrier": None, "baselineValidationBrier": None,
            "holdoutBrier": None, "baselineHoldoutBrier": None,
        }
        intervals[interval] = {"barCount": sum(map(len, bars)), "observationCount": count, **metrics}
    return {
        "version": VERSION,
        "status": "fitted" if suitable else "insufficient-history",
        "symbol": SYMBOL, "sessionCount": count,
        "firstSessionDate": dates[0] if dates else None, "lastSessionDate": dates[-1] if dates else None,
        "protocol": {
            "observation": "one-per-completed-core-session-at-close",
            "label": "strictly-higher-core-close-after-five-subsequent-sessions",
            "horizonSessions": HORIZON_SESSIONS, "splitPercentages": [60, 20, 20],
            "minimumSplitCounts": dict(SPLIT_MINIMUMS),
            "strategy": STRATEGY, "lookbackBars": LOOKBACK_BARS, "dropTriggerPct": DROP_TRIGGER_PCT,
            "candidateCountPerInterval": 1, "validationUsedForSelection": False,
            "minimumStateSupport": learning.MIN_STATE_SUPPORT,
            "volumeUsedForFeaturesOrLabels": False,
        },
        "splits": splits, "purgedEndpointCount": purged,
        "unlabeledTailCount": min(HORIZON_SESSIONS, count), "intervals": intervals,
        "boundary": dict(learning.BOUNDARY),
        "limitations": [
            "retrospective-only-historical-first-publication-unverified",
            "operator-input-provenance-required",
            "overlapping-labels-are-dependent",
            "single-chronological-holdout",
            "no-trading-or-profitability-evidence",
        ],
    }
