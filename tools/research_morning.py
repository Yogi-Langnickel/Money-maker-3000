"""Private Melbourne daily research dispatcher. Execution routes are absent."""
from __future__ import annotations

import argparse
import fcntl
import json
import os
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

from money_maker_3000 import autonomous_research as private
from money_maker_3000 import daily_research as daily
from money_maker_3000 import etoro_spy_intraday_capture as capture
from money_maker_3000 import intraday_morning as morning
from money_maker_3000 import intraday_qualification as qualification
from money_maker_3000 import learning
from tools import kibot_daily as intake

OPS = Path(".local/continuous-20261220/operations")
CAPTURE = Path(".local/scheduled-spy-intraday-candidate")
UTC = timezone.utc


def due(now):
    """Most recent morning plus the latest useful acquisition slot after wake."""
    local = now.astimezone(morning.MELBOURNE)
    ny = now.astimezone(intake.NY)
    cutoff = morning.due_cutoff(now)
    slots = [("morning", cutoff)]
    preflight = datetime.combine(local.date(), time(9, 15), morning.MELBOURNE)
    if preflight <= now < preflight + timedelta(minutes=15):
        slots.append(("preflight", preflight.astimezone(UTC)))
    for offset in (1, 0):
        day = (ny.date() - timedelta(days=offset)).isoformat()
        if day not in intake.SESSIONS:
            continue
        for hour, name in ((20, "after-volume"), (8, "before-open")):
            target = intake.clock(day, hour, 15)
            deadline = intake.clock(day, 9, 30) if hour == 8 else target + timedelta(hours=12)
            if target <= now < deadline:
                slots.append((name, target.astimezone(UTC)))
    return sorted(slots, key=lambda pair: pair[1])


def intraday_status(repo, now, approved=None):
    # The collector's config parser validates rights, paths and calendar. It does
    # not open the named external profile or construct a market-data client.
    folder = repo / CAPTURE
    _, archive, calendar, sessions, calendar_sha, _ = capture._load_config(str(folder / "capture-config.json"), now)
    context = SimpleNamespace(calendar=calendar, calendar_sessions=sessions)
    historical = {}
    for path in [folder / "calendar.json", *folder.glob("calendar.first-*.json"),
                 *folder.glob("calendar.pre-extension-*.json")]:
        raw, _ = morning.private_bytes(path, morning.DOCUMENT_LIMIT)
        historical[morning.digest(raw)] = raw
    morning.require(calendar_sha in historical, "calendar-version-unavailable")
    cutoff = morning.due_cutoff(now)
    expected = morning.cutoff_sessions(calendar, sessions, cutoff)
    versions = {}
    complete = set()
    gaps = []
    late = []
    paths = sorted(archive.glob("candidate-*"))
    morning.require(len(paths) <= 4096, "candidate-archive-review-required")
    for path in paths:
        raw, _ = morning.private_bytes(path, capture.feed_collection.HTTP_RESPONSE_BODY_CAP)
        record = learning._json(raw)
        original = historical.get(record["metadata"]["calendarSha256"])
        morning.require(original is not None, "original-capture-calendar-required")
        candidate = qualification.read_candidate(path, original, context, now, diagnostic=True)
        day = candidate.session.date
        morning.require(candidate.receipt_sha == record["receiptSha256"]
                        and path.name == f"candidate-{day}-{record['contentSha256']}.json", "candidate-identity-drift")
        versions[day] = versions.get(day, 0) + 1
        if isinstance(candidate, qualification.CandidateGap):
            gaps.append({"date": day, "receiptSha256": candidate.receipt_sha,
                         "missingOneMinute": candidate.missing_minutes,
                         "missingFifteenMinutes": candidate.missing_native,
                         "mismatchedNativeOhlc": candidate.mismatched_native})
        else:
            complete.add(day)
        if candidate.observed > candidate.cutoff:
            late.append(day)
    due_days = [s.date for s in sessions if "2026-12-11" <= s.date and s.closes <= cutoff]
    result = {"source": "etoro", "symbol": "SPY", "intervals": ["1m", "15m-derived"],
              "cutoffUtc": morning.stamp(cutoff), "expectedSession": expected[-1].date if expected else None,
              "latestCandidate": max(versions, default=None), "candidateSessions": len(versions),
              "completeSessions": len(complete), "incompleteVersions": gaps,
              "candidateVersions": len(paths), "revisedSessions": sorted(d for d, n in versions.items() if n > 1),
              "missingSessions": [d for d in due_days if d not in versions], "lateVersions": sorted(late)}
    if approved is None:
        return {**result, "status": "unqualified", "fit": None, "eligibleSessions": 0,
                "blockers": ["reviewed-price-basis-adjustment-and-version-finality-required",
                             "approved-publication-and-73-contiguous-qualified-sessions-required"]}
    return {**result, "learner": morning.process(str(approved), cutoff, now), "status": "reviewed-config"}


def _failure(exc):
    known = (intake.Blocked, morning.MorningError, learning.LearningError)
    return {"status": "blocked", "reason": str(exc) if isinstance(exc, known) else "verify-private-inputs-and-runtime"}


def offline(repo, now, *, include_intraday, approved=None):
    """Run independent lanes. A failed collection or study must not bury the other results."""
    ops = repo / OPS
    result = {}
    if include_intraday:
        try:
            result["intraday"] = intraday_status(repo, now, approved)
        except Exception as exc:
            result["intraday"] = _failure(exc)
    try:
        with intake.locked_status(repo) as report:
            result["intake"] = {k: report[k] for k in ("status", "archiveHead", "receiptCount",
                                                        "latestExpectedDate", "pendingVolumeDates", "providerSuspended")}
            result["intake"]["datasets"] = {s: {k: entry[k] for k in (
                "latestDate", "retrievedAtUtc", "missingDates", "lateDates", "correctedDates", "lastAttemptError")}
                for s, entry in report["datasets"].items()}
            try:
                pending = report["pendingVolumeDates"]
                waiting = bool(pending and not report["providerSuspended"] and
                               all(e["missingDates"] == pending and not e["lastAttemptError"]
                                   for e in report["datasets"].values()))
                latest = daily.run_daily(report, ops / "daily", repo / ".local/learning/skill-sessions", replay=waiting)
                if waiting:
                    result["intake"]["status"] = "waiting-for-vendor-completion"
                    result["daily"] = {"status": "waiting-for-vendor-completion", "pending": pending,
                                       "nextCheckUtc": morning.stamp(intake.clock(pending[-1], 20, 15)),
                                       "newPredictions": 0, "previousCycleReplay": latest}
                else:
                    result["daily"] = latest
            except Exception as exc:
                result["daily"] = _failure(exc)
    except Exception as exc:
        result["intake"] = _failure(exc)
        result["daily"] = result["studies"] = {"status": "blocked", "reason": "verify-intake-first"}
        return result
    try:
        from tools.forward_studies import run_studies

        result["studies"] = run_studies(repo, report, ops / "studies")
    except Exception as exc:
        result["studies"] = _failure(exc)
    return result


def collect(repo):
    """Launch the narrowly scoped collector separately, with no inherited credentials."""
    runtime = Path(__file__).resolve().parents[1]
    code = ("import sys,runpy; sys.path[:0]=[sys.argv.pop(1),sys.argv.pop(1)];"
            "runpy.run_module('tools.kibot_daily',run_name='__main__')")
    result = subprocess.run([sys.executable, "-I", "-B", "-S", "-c", code, str(runtime), str(runtime / "src"),
                             "--collect", "--root", str(repo)], cwd=runtime, env={}, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, timeout=120, check=False)
    return {"status": "complete" if result.returncode == 0 else "incomplete", "exitCode": result.returncode}


def preflight_needed(now, read_status, *, target=None):
    """Check a validated archive lazily, only between volume closure and the next open."""
    days = intake.expected(now)
    morning.require(days and len(days) < len(intake.SESSIONS), "calendar-extension-required")
    latest = days[-1]
    next_open = intake.clock(intake.SESSIONS[len(days)], 9, 30)
    if not intake.clock(latest, 20) <= now < next_open:
        return False

    report = read_status()
    morning.require(report["providerSuspended"] is not True, "guest-access-suspended")
    datasets = report["datasets"]
    morning.require(report["providerSuspended"] is False and report["latestExpectedDate"] == latest
                    and report["pendingVolumeDates"] == [] and type(datasets) is dict
                    and report["status"] in ("ready", "incomplete") and set(datasets) == set(intake.SYMBOLS),
                    "verify-intake-first")
    missing_latest = False
    for entry in datasets.values():
        missing = entry["missingDates"]
        # A valid prefix includes at least the first session and stops at its first gap.
        morning.require(type(missing) is list and missing == [d for d in days[1:] if d in missing],
                        "verify-intake-first")
        prefix_end = days[days.index(missing[0]) - 1] if missing else latest
        morning.require(entry["latestDate"] == prefix_end and (not missing or report["status"] == "incomplete"),
                        "verify-intake-first")
        missing_latest |= latest in missing
    if missing_latest and target is not None:
        # A crash can leave a durable acquisition without a dispatch receipt.
        for entry in datasets.values():
            attempt = entry["lastAttemptAtUtc"]
            morning.require(attempt is None or morning.utc(attempt) < target, "preflight-already-attempted")
    return missing_latest


def receipt_status(value):
    if any(not isinstance(v, dict) or v.get("status") in ("blocked", "incomplete", "partial")
           for v in value.values()):
        return "blocked"
    studies = value.get("studies", {})
    if not isinstance(studies, dict):
        return "blocked"
    if any(isinstance(study, dict) and study.get("status") in ("withheld", "blocked")
           for study in studies.values()):
        return "partial"
    if value.get("daily", {}).get("status") == "waiting-for-vendor-completion":
        if value["daily"].get("previousCycleReplay", {}).get("status") != "complete":
            return "blocked"
        return "waiting-for-vendor-completion"
    intraday = value.get("intraday", {})
    if (intraday.get("status") == "unqualified" or
            intraday.get("learner", {}).get("status", "market-closed") not in ("fitted", "market-closed")):
        return "partial"
    return "complete"


def missed_slots(receipts, started, now):
    """Report earlier unsatisfied windows since installation without backdating a run."""
    missing = []
    for i in range((now.date()-started.date()).days+3):
        day = now.date() + timedelta(days=1-i)
        targets = [("morning", datetime.combine(day, time(9, 30), morning.MELBOURNE)),
                   ("preflight", datetime.combine(day, time(9, 15), morning.MELBOURNE))]
        if day.isoformat() in intake.SESSIONS:
            targets.extend([("before-open", intake.clock(day.isoformat(), 8, 15)),
                            ("after-volume", intake.clock(day.isoformat(), 20, 15))])
        for name, target in targets:
            target = target.astimezone(UTC)
            if started <= target < now - timedelta(hours=24):
                path = receipts / f"{target.strftime('%Y%m%dT%H%M%SZ')}-{name}.json"
                if not morning.existing(path):
                    missing.append(path.name)
    return sorted(missing)


def _enrollment(path, now, *, repair=False):
    raw = private.private_read(path, 64, allow_producer_orphan=True)
    enrolled = morning.utc(raw.decode())
    morning.require(enrolled <= now and morning.stamp(enrolled).encode() == raw, "invalid-enrollment-or-clock")
    if repair:
        private.recover_publication_link(path, raw)
    return enrolled


def _receipt(path, now, *, repair=False):
    raw = private.private_read(path, 8 * 1024 * 1024, allow_producer_orphan=True)
    doc = learning._json(raw)
    morning.keys(doc, "version runtimeSha slot dispatch preEnrollmentSlot lateBySeconds missedSlots "
                 "targetUtc startedUtc finishedUtc status results", "invalid-dispatch-receipt")
    target = morning.utc(doc["targetUtc"])
    started = morning.utc(doc["startedUtc"])
    slot = doc["slot"]
    morning.require(doc["version"] == "research-morning.v1" and slot in
                    ("preflight", "morning", "after-volume", "before-open")
                    and path.name == f"{target.strftime('%Y%m%dT%H%M%SZ')}-{slot}.json"
                    and target <= started <= morning.utc(doc["finishedUtc"]) <= now
                    and doc["dispatch"] in ("launchd", "manual") and type(doc["preEnrollmentSlot"]) is bool
                    and type(doc["lateBySeconds"]) is int and doc["lateBySeconds"] == int((started-target).total_seconds())
                    and type(doc["missedSlots"]) is list and type(doc["results"]) is dict
                    and doc["status"] == receipt_status(doc["results"]) and learning._canonical(doc) == raw,
                    "receipt-identity-mismatch")
    if repair:
        private.recover_publication_link(path, raw)
    return doc


def tick(repo, runtime_sha, *, approved=None):
    """launchd may coalesce intervals. Each slot has one serialized, durable receipt."""
    ops = private.private_directory(repo / OPS)
    receipts = private.private_directory(ops / "receipts", create=True)
    fd = os.open(ops, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        started = datetime.now(UTC)
        origin = ops / "enrolled.txt"
        if not morning.existing(origin):
            private.write_once(origin, morning.stamp(started).encode())
        enrolled = _enrollment(origin, started, repair=True)
        for path in receipts.glob("*.json"):
            if path.lstat().st_nlink > 1:
                _receipt(path, started, repair=True)
        missed = missed_slots(receipts, enrolled, started)
        summaries = []
        for name, target in due(started):
            path = receipts / f"{target.strftime('%Y%m%dT%H%M%SZ')}-{name}.json"
            if morning.existing(path):
                doc = _receipt(path, started, repair=True)
                morning.require(doc["targetUtc"] == morning.stamp(target) and doc["slot"] == name,
                                "receipt-identity-mismatch")
                continue
            morning.require(not morning.existing(ops / "STOP"), "operator-stop")
            now = datetime.now(UTC)
            morning.require(target <= started <= now, "dispatch-clock-regression")
            results = {}
            if name == "preflight":
                try:
                    # Release the archive read lock before the collector takes its exclusive lock.
                    if preflight_needed(now, lambda: intake.status(repo), target=target):
                        morning.require(now <= datetime.now(UTC) < target + timedelta(minutes=15),
                                        "preflight-window-closed")
                        morning.require(not morning.existing(ops / "STOP"), "operator-stop")
                        results["collection"] = collect(repo)
                    else:
                        results["collection"] = {"status": "no-new-closed-vintage"}
                except Exception as exc:
                    results["collection"] = _failure(exc)
            else:
                if name != "morning":
                    try:
                        results["collection"] = collect(repo)
                    except Exception as exc:
                        results["collection"] = _failure(exc)
                results.update(offline(repo, datetime.now(UTC), include_intraday=name == "morning", approved=approved))
            status = receipt_status(results)
            finished = datetime.now(UTC)
            morning.require(now <= finished, "dispatch-clock-regression")
            doc = {"version": "research-morning.v1", "runtimeSha": runtime_sha, "slot": name,
                   "dispatch": "launchd" if os.getppid() == 1 and sys.platform == "darwin" else "manual",
                   "preEnrollmentSlot": target < enrolled, "lateBySeconds": max(0, int((now-target).total_seconds())),
                   "missedSlots": missed,
                   "targetUtc": morning.stamp(target), "startedUtc": morning.stamp(now),
                   "finishedUtc": morning.stamp(finished), "status": status, "results": results}
            private.write_once(path, learning._canonical(doc))
            summaries.append({"slot": name, "status": status, "receipt": path.name})
        return summaries
    finally:
        os.close(fd)


def status(repo):
    """Operator summary. No collection, learning, provider or credential access."""
    ops = private.private_directory(repo / OPS)
    enrolled = _enrollment(ops / "enrolled.txt", datetime.now(UTC))
    receipts = private.private_directory(ops / "receipts")
    now = datetime.now(UTC)
    latest = {}
    for kind in ("preflight", "morning", "after-volume", "before-open"):
        paths = sorted(receipts.glob("*-" + kind + ".json"))
        if paths:
            doc = _receipt(paths[-1], now)
            morning.require(doc["slot"] == kind and morning.utc(doc["finishedUtc"]) <= now,
                            "invalid-receipt-or-clock")
            latest[kind] = {"receipt": paths[-1].name, **{key: doc[key] for key in
                             ("status", "targetUtc", "finishedUtc", "runtimeSha", "dispatch", "lateBySeconds")}}
    missing = missed_slots(receipts, enrolled, now)
    due_now = [name for name, target in due(now) if target >= enrolled and
               not morning.existing(receipts / f"{target.strftime('%Y%m%dT%H%M%SZ')}-{name}.json")]
    return {"latest": latest, "missedSlots": missing, "dueWithoutReceipt": due_now,
            "operatorStop": morning.existing(ops / "STOP"), "dailyStop": morning.existing(ops / "daily/STOP")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--tick", action="store_true")
    mode.add_argument("--status", action="store_true")
    parser.add_argument("--runtime-sha")
    parser.add_argument("--approved-intraday-config", type=Path)
    args = parser.parse_args()
    try:
        morning.require(args.repo.resolve() == args.repo, "unsafe-research-root")
        if args.status:
            print(json.dumps(status(args.repo)))
            return 0
        morning.require(args.runtime_sha and len(args.runtime_sha) == 40
                        and all(ch in "0123456789abcdef" for ch in args.runtime_sha), "runtime-pin-required")
        summaries = tick(args.repo, args.runtime_sha, approved=args.approved_intraday_config)
        print(json.dumps(summaries))
        return int(any(item["status"] == "blocked" for item in summaries))
    except Exception as exc:
        print(json.dumps(_failure(exc)))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
