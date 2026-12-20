"""Publish independently reviewed eToro SPY candidates to the offline learner."""

from __future__ import annotations

import argparse
import csv
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import fcntl
import io
import json
import os
import re

from . import autonomous_research, feed_collection, intraday_learning, intraday_morning, signal_toolkit
from . import etoro_spy_intraday_capture as capture

VERSION = "money-maker-etoro-spy-intraday-qualification.v1"
APPROVAL_VERSION = "money-maker-etoro-spy-intraday-approval.v1"
EVIDENCE_LIMIT = 4 * 1024 * 1024


@dataclass(frozen=True)
class ValidatedCandidate:
    session: intraday_morning.CoreSession
    cutoff: datetime
    receipt_sha: str
    observed: datetime
    first_response: datetime
    body: bytes


@dataclass(frozen=True)
class CandidateGap:
    """Archive diagnostics only. Deliberately lacks a publishable CSV body."""
    session: intraday_morning.CoreSession
    cutoff: datetime
    receipt_sha: str
    observed: datetime
    missing_minutes: int
    missing_native: int
    mismatched_native: int


def valid_sha(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def read_input(path, limit, reason):
    try:
        return intraday_morning.private_bytes(path, limit)[0]
    except (OSError, autonomous_research.EconomicError):
        raise intraday_morning.MorningError(reason) from None


def request_times(metadata, session, now):
    morning = intraday_morning
    requests = metadata["requests"]
    morning.require(type(requests) is list and len(requests) == len(capture.INTERVALS),
                    "invalid-candidate-requests")
    prior = session.closes
    times = []
    for item, path, (interval, _, _) in zip(requests, feed_collection.SPY_INTRADAY_PATHS,
                                           capture.INTERVALS, strict=True):
        morning.keys(item, "method interval path startedAtUtc retrievedAtUtc responseBodySha256",
                     "invalid-candidate-request")
        morning.require(item["method"] == "GET" and item["path"] == path and item["interval"] == interval
                        and valid_sha(item["responseBodySha256"]), "invalid-candidate-request")
        started, retrieved = morning.utc(item["startedAtUtc"]), morning.utc(item["retrievedAtUtc"])
        morning.require(prior <= started <= retrieved <= now, "invalid-candidate-request-time")
        times.append(retrieved)
        prior = retrieved
    morning.require(morning.utc(metadata["firstObservedAtUtc"]) == times[-1],
                    "candidate-first-observation-mismatch")
    return times[0], times[-1]


def ordered_bars(rows, interval, minutes, cap, session, coverage, *, diagnostic=False):
    morning = intraday_morning
    duration = timedelta(minutes=minutes)
    expected = (session.closes - session.opens) // duration
    morning.require(type(rows) is list and (len(rows) == expected or diagnostic and len(rows) < expected),
                    "incomplete-candidate-session")
    status = coverage[interval]
    morning.keys(status, "responseBars coreBars expectedCoreBars missingCoreBars", "invalid-candidate-coverage")
    morning.require(all(type(value) is int for value in status.values())
                    and len(rows) <= status["responseBars"] <= cap
                    and status["coreBars"] == len(rows) and status["expectedCoreBars"] == expected
                    and status["missingCoreBars"] == expected - len(rows), "invalid-candidate-coverage")
    bars = {}
    for row in rows:
        morning.keys(row, "instrumentID fromDate open high low close volume", "invalid-candidate-bar")
        start = morning.utc(row["fromDate"])
        morning.require(type(row["instrumentID"]) is int and row["instrumentID"] == capture.SOURCE["instrumentId"]
                        and session.opens <= start < session.closes
                        and (start - session.opens) % duration == timedelta(0)
                        and (not bars or start > next(reversed(bars))), "candidate-bar-grid-or-instrument-mismatch")
        for field in capture.FIELDS:
            pattern = intraday_learning.VOLUME if field == "volume" else intraday_learning.PRICE
            morning.require(type(row[field]) is str and pattern.fullmatch(row[field]) is not None,
                            "candidate-decimal-outside-learner-contract")
        opening, high, low, close, volume = (Decimal(row[field]) for field in capture.FIELDS)
        morning.require(0 < low <= min(opening, close) <= max(opening, close) <= high <= 10**12
                        and volume <= 10**15, "invalid-candidate-ohlcv")
        bars[start] = row
    return bars


def session_csv(session, minute_bars):
    morning = intraday_morning
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(intraday_learning.CSV_COLUMNS)
    for start, row in minute_bars.items():
        writer.writerow((
            "SPY", session.date, start.astimezone(morning.NEW_YORK).isoformat(),
            morning.stamp(start), morning.stamp(start + timedelta(minutes=1)),
            *(row[field] for field in capture.FIELDS),
        ))
    return output.getvalue().encode("ascii")


def read_candidate(path, capture_calendar_raw, config, now, *, diagnostic=False):
    morning = intraday_morning
    raw = read_input(path, feed_collection.HTTP_RESPONSE_BODY_CAP, "candidate-file-unavailable")
    record = feed_collection._json(raw)
    morning.keys(record, "version content contentSha256 metadata receiptSha256", "invalid-candidate-record")
    signed = {key: value for key, value in record.items() if key != "receiptSha256"}
    content, metadata = record["content"], record["metadata"]
    morning.require(record["version"] == capture.VERSION and raw == feed_collection._canonical(record)
                    and record["contentSha256"] == morning.digest(feed_collection._canonical(content))
                    and record["receiptSha256"] == morning.digest(feed_collection._canonical(signed)),
                    "candidate-digest-or-canonical-bytes-mismatch")
    morning.keys(content, "source cutoffUtc sessionDate sessionOpensAtUtc sessionClosesAtUtc sourceBars",
                 "invalid-candidate-content")
    morning.keys(metadata, "requests firstObservedAtUtc calendarSha256 coverage crossCheck learnerEligibility limitations",
                 "invalid-candidate-metadata")
    morning.require(content["source"] == capture.SOURCE and type(content["source"]["instrumentId"]) is int
                    and metadata["learnerEligibility"] == "unqualified" and metadata["limitations"] == capture.LIMITATIONS
                    and valid_sha(metadata["calendarSha256"]), "invalid-candidate-source")
    morning.require(morning.digest(capture_calendar_raw) == metadata["calendarSha256"],
                    "candidate-capture-calendar-digest-mismatch")
    cutoff = morning.utc(content["cutoffUtc"])
    morning.require(morning.due_cutoff(cutoff) == cutoff, "invalid-candidate-cutoff")
    capture_calendar = feed_collection._json(capture_calendar_raw)
    original_sessions = morning.cutoff_sessions(capture_calendar, morning.read_calendar(capture_calendar), cutoff)
    sessions = morning.cutoff_sessions(config.calendar, config.calendar_sessions, cutoff)
    morning.require(len(sessions) == 1 and original_sessions == sessions, "candidate-session-outside-approved-calendar")
    session = sessions[0]
    morning.require(content["sessionDate"] == session.date
                    and morning.utc(content["sessionOpensAtUtc"]) == session.opens
                    and morning.utc(content["sessionClosesAtUtc"]) == session.closes,
                    "candidate-session-outside-approved-calendar")
    first_response, observed = request_times(metadata, session, now)
    intervals = "OneMinute FifteenMinutes"
    morning.keys(content["sourceBars"], intervals, "invalid-candidate-intervals")
    morning.keys(metadata["coverage"], intervals, "invalid-candidate-coverage")
    minute, native = (
        ordered_bars(content["sourceBars"][interval], interval, minutes, cap, session, metadata["coverage"],
                     diagnostic=diagnostic)
        for interval, minutes, cap in capture.INTERVALS
    )
    comparison = capture._comparison(minute, native)
    morning.keys(metadata["crossCheck"], "alignedNative15mBars exactOhlcMatches exactReportedVolumeMatches",
                 "invalid-candidate-cross-check")
    morning.require(all(type(value) is int for value in metadata["crossCheck"].values())
                    and metadata["crossCheck"] == comparison, "candidate-native-and-derived-ohlc-mismatch")
    missing_minutes, missing_native = (metadata["coverage"][k]["missingCoreBars"]
                                       for k in ("OneMinute", "FifteenMinutes"))
    mismatches = comparison["alignedNative15mBars"] - comparison["exactOhlcMatches"]
    if diagnostic and (missing_minutes or missing_native or mismatches):
        return CandidateGap(session, cutoff, record["receiptSha256"], observed,
                            missing_minutes, missing_native, mismatches)
    morning.require(comparison["alignedNative15mBars"] == comparison["exactOhlcMatches"] == len(native),
                    "candidate-native-and-derived-ohlc-mismatch")
    body = session_csv(session, minute)
    # Check the normalized bytes through the same loader used by the learner.
    parsed = intraday_learning.parse_session(body, session.date, session.opens, session.closes)
    for bar, (start, row) in zip(parsed.fifteen_minute, native.items(), strict=True):
        morning.require(bar.start_utc == start and (bar.open, bar.high, bar.low, bar.close)
                        == tuple(Decimal(row[field]) for field in capture.FIELDS[:4]),
                        "candidate-native-and-derived-ohlc-mismatch")
    return ValidatedCandidate(session, cutoff, record["receiptSha256"], observed, first_response, body)


def approve(path, evidence_path, candidate, source, now):
    morning = intraday_morning
    raw = read_input(path, morning.DOCUMENT_LIMIT, "reviewed-approval-unavailable")
    approval = feed_collection._json(raw)
    morning.keys(approval, "version decision method candidateReceiptSha256 sourceProfileSha256 "
                 "completionEvidenceSha256 providerEvidenceReference providerCompletedAtUtc reviewedAtUtc",
                 "invalid-qualification-approval")
    morning.require(approval["version"] == APPROVAL_VERSION and approval["decision"] == "approved"
                    and approval["method"] == "provider-exact-version-statement"
                    and morning.reference(approval["providerEvidenceReference"]), "invalid-qualification-approval")
    morning.require(approval["candidateReceiptSha256"] == candidate.receipt_sha
                    and approval["sourceProfileSha256"] == signal_toolkit.digest(source),
                    "approval-candidate-or-source-mismatch")
    reviewed, completed = morning.utc(approval["reviewedAtUtc"]), morning.utc(approval["providerCompletedAtUtc"])
    morning.require(candidate.session.closes <= completed <= candidate.first_response
                    <= candidate.observed <= reviewed <= now, "invalid-reviewed-completion-chronology")
    evidence = read_input(evidence_path, EVIDENCE_LIMIT, "provider-completion-evidence-unavailable")
    morning.require(bool(evidence.strip()) and approval["completionEvidenceSha256"] == morning.digest(evidence),
                    "provider-completion-evidence-digest-mismatch")
    manifest = {
        "version": morning.SESSION_VERSION,
        "sessionDate": candidate.session.date,
        "source": source,
        "sha256": morning.digest(candidate.body),
        "providerReceiptSha256": candidate.receipt_sha,
        "completionEvidenceSha256": approval["completionEvidenceSha256"],
        "providerCompletedAtUtc": morning.stamp(completed),
        "observedAtUtc": morning.stamp(reviewed),
    }
    return manifest, morning.digest(raw)


def match_output(path, expected):
    if not intraday_morning.existing(path):
        return False
    saved = autonomous_research.private_read(path, max(len(expected), intraday_morning.DOCUMENT_LIMIT),
                                            allow_producer_orphan=True)
    intraday_morning.require(saved == expected, "immutable-inbox-session-conflict")
    return True


def output_state(csv_path, manifest_path, body, manifest_bytes):
    has_body = match_output(csv_path, body)
    has_manifest = match_output(manifest_path, manifest_bytes)
    intraday_morning.require(has_body or not has_manifest, "inbox-manifest-without-body")
    return has_body, has_manifest


@contextmanager
def inbox_lock(inbox, *, publish):
    # Lock the existing directory so a check can share the publication lock
    # without creating a lock file or observing the halfway-written pair.
    descriptor = os.open(inbox, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX if publish else fcntl.LOCK_SH)
        yield
    finally:
        os.close(descriptor)


def _now():
    return datetime.now(timezone.utc)


def qualify(config_path, candidate_path, approval_path, evidence_path, capture_calendar_path, *,
            publish=False, clock=_now):
    morning = intraday_morning
    now = clock()
    inputs = tuple(map(morning.safe_path, (config_path, candidate_path, approval_path, evidence_path)))
    original_calendar_path = morning.safe_path(capture_calendar_path)
    config_raw = read_input(inputs[0], morning.DOCUMENT_LIMIT, "qualification-config-unavailable")
    config = morning.load_config(config_path, now)
    morning.require(read_input(inputs[0], morning.DOCUMENT_LIMIT, "qualification-config-unavailable") == config_raw,
                    "qualification-config-changed")
    calendar_path = morning.safe_path(feed_collection._json(config_raw)["calendarPath"])
    protected_inputs = (*inputs, calendar_path)
    morning.require(len(set(protected_inputs)) == len(protected_inputs) and original_calendar_path not in inputs and all(
        not path.is_relative_to(root)
        for path in (*protected_inputs, original_calendar_path)
        for root in (config.inbox, config.store.parent)
    ), "overlapping-qualification-paths")

    with inbox_lock(config.inbox, publish=publish):
        acquired = clock()
        morning.require(acquired >= now and morning.load_config(config_path, acquired) == config
                        and read_input(inputs[0], morning.DOCUMENT_LIMIT, "qualification-config-unavailable") == config_raw,
                        "qualification-config-or-clock-changed")
        # Read authorization only after taking the lock so a withdrawn
        # approval or evidence file cannot be reused after a publication wait.
        capture_calendar_raw = read_input(original_calendar_path, morning.DOCUMENT_LIMIT,
                                          "candidate-capture-calendar-unavailable")
        candidate = read_candidate(inputs[1], capture_calendar_raw, config, acquired)
        manifest, approval_sha = approve(inputs[2], inputs[3], candidate, config.source, acquired)
        manifest_bytes = signal_toolkit.canonical(manifest)
        morning.validate_observation(manifest_bytes, candidate.body, config, candidate.session, acquired)
        csv_path = config.inbox / (candidate.session.date + ".csv")
        manifest_path = config.inbox / (candidate.session.date + ".json")
        has_body, has_manifest = output_state(csv_path, manifest_path, candidate.body, manifest_bytes)
        checked = clock()
        morning.require(checked >= acquired and morning.load_config(config_path, checked) == config
                        and read_input(inputs[0], morning.DOCUMENT_LIMIT, "qualification-config-unavailable") == config_raw,
                        "qualification-config-or-clock-changed")
        if publish:
            for path, raw, exists in ((csv_path, candidate.body, has_body),
                                      (manifest_path, manifest_bytes, has_manifest)):
                if exists:
                    autonomous_research.recover_publication_link(path, raw)
                else:
                    autonomous_research.write_once(path, raw)
        available = None
        if publish or has_manifest:
            dates = [morning.utc(manifest["observedAtUtc"])]
            for path in (csv_path, manifest_path):
                stat = path.stat(follow_symlinks=False)
                dates.append(datetime.fromtimestamp(max(stat.st_mtime, stat.st_ctime), timezone.utc))
            available = max(dates)

    return {
        "version": VERSION,
        "status": ("already-published" if has_manifest else "published" if publish else "qualified"),
        "sessionDate": candidate.session.date,
        "candidateCutoffUtc": morning.stamp(candidate.cutoff),
        "candidateObservedAtUtc": morning.stamp(candidate.observed),
        "captureCalendarSha256": morning.digest(capture_calendar_raw),
        "operatorReviewedAtUtc": manifest["observedAtUtc"],
        "providerCompletedAtUtc": manifest["providerCompletedAtUtc"],
        "providerReceiptSha256": candidate.receipt_sha,
        "approvalSha256": approval_sha,
        "completionEvidenceSha256": manifest["completionEvidenceSha256"],
        "csvSha256": manifest["sha256"],
        "durablyAvailableAtUtc": morning.stamp(available) if available is not None else None,
        "lateForCandidateCutoff": (available or checked) > candidate.cutoff,
        "boundary": {"providerCalls": "blocked", "execution": "blocked", "accountData": "absent"},
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Verify the archived inputs and inbox without writing.")
    mode.add_argument("--publish", action="store_true", help="Publish an explicitly approved session.")
    parser.add_argument("--config", required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--capture-calendar", required=True, help="Exact calendar file used for the archived capture.")
    parser.add_argument("--approval", required=True)
    parser.add_argument("--evidence", required=True)
    args = parser.parse_args(argv)
    try:
        result = qualify(args.config, args.candidate, args.approval, args.evidence, args.capture_calendar,
                         publish=args.publish)
    except (intraday_morning.MorningError, intraday_learning.IntradayLearningError,
            autonomous_research.EconomicError, feed_collection.CollectionError) as error:
        result = {"version": VERSION, "status": "blocked", "reason": str(error)}
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RuntimeError):
        result = {"version": VERSION, "status": "blocked", "reason": "private-input-or-state-unavailable"}
    print(json.dumps(result, sort_keys=True, indent=2, allow_nan=False))
    return int(result["status"] == "blocked")


if __name__ == "__main__":
    raise SystemExit(main())
