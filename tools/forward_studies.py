"""Private descriptive scorecards. No training, order intents or interim effects."""
from __future__ import annotations

from datetime import datetime
import fcntl
import json
from math import isfinite
import os
from pathlib import Path
import random
import re
from statistics import mean, pstdev

from money_maker_3000.autonomous_research import private_directory
from money_maker_3000.learning import load_dataset
from tools import kibot_daily as k

THEORIES = k.STUDY.parent / "daily-theories-20261212/plan.json"
PLAN = "23cc87ba6d0bad0957eb4610c8c2e29e948460ba23b1aa118070242012d04979"
TAIL = "f76187e24a573940b34d81fe976faeefcb4f598e9b590cbab08ed18f5706cefd"
SYMBOLS = k.SYMBOLS
TAIL_PRIOR = "2026-11-27"
# Both seed closes need independent regular-session verification. A receipt
# time or a corrected download cannot clear this protocol-specific hold.
UNVERIFIED_PRIOR_CLOSES = frozenset(SYMBOLS)
# These historical closes differ between the frozen and later vintages.
# Release each date and fund only by reviewed evidence for the frozen input.
DISPUTED_SEED_CLOSES = {"2025-11-28": frozenset(SYMBOLS), "2025-12-24": frozenset(SYMBOLS),
                        TAIL_PRIOR: UNVERIFIED_PRIOR_CLOSES}
UNVERIFIED_SEED_CLOSES = DISPUTED_SEED_CLOSES
HYPOTHESES = ("H6", "H7", "H8")
CLOSE_HOLD = {"status": "withheld", "reason": "unverified-close"}


def existing(path):
    if not path.exists():
        k.require(not path.is_symlink(), "unsafe-study-path")
        return None
    raw = k.read(path)
    data = json.loads(raw)
    k.require(k.encode(data) == raw and data["sha256"] == k.digest(k.encode(data["value"])),
              "invalid-study-record")
    return data["value"]


def freeze(path, value):
    k.publish(path, k.encode({"value": value, "sha256": k.digest(k.encode(value))}), True)
    return value


def load_inputs(report):
    bars = {}
    for s in SYMBOLS:
        entry = report["datasets"][s]
        series, manifest = load_dataset(entry["csvPath"], entry["manifestPath"])
        k.require(manifest["symbol"] == s and manifest["priceBasis"] == "unadjusted" and
                  manifest["source"] == "kibot", "study-source")
        bars[s] = {b.date: b for b in series}
    return bars


def fingerprint(series, dates):
    return k.digest(k.encode([series[d].to_dict() for d in dates]))


def tail_statistics(bars, dates):
    """H2/H3 are descriptive measures of unadjusted prices on exactly 60 sessions."""
    k.require(len(dates) == 60, "incomplete-tail-inventory")
    previous = TAIL_PRIOR
    overnight, intraday, ranked = [], [], []
    for day in dates:
        spy = bars["SPY"][day]
        overnight.append(100 * (spy.open / bars["SPY"][previous].close - 1))
        intraday.append(100 * (spy.close / spy.open - 1))
        spy_move, qqq_move = [100 * (bars[s][day].close / bars[s][previous].close - 1) for s in SYMBOLS]
        ranked.append((spy_move, day, qqq_move))
        previous = day
    worst = sorted(ranked)[:6]
    outside, inside = sorted(overnight)[2], sorted(intraday)[2]
    spy_mean, qqq_mean = mean(v[0] for v in worst), mean(v[2] for v in worst)
    return {"H2": {"overnightPct": outside, "intradayPct": inside, "supports": outside < inside, "rank": 3},
            "H3": {"spyPct": spy_mean, "qqqPct": qqq_mean, "supports": qqq_mean < spy_mean,
                   "selectedDates": [v[1] for v in worst]},
            "sensitivity": "withheld-issuer-or-exchange-actions-required-for-both-symbols"}


def unavailable(report, bars, dates, deadline):
    """Reconstruct the inventory at the fixed cutoff, including any downtime."""
    def admitted(symbol, day):
        seen = report["datasets"][symbol]["firstObservedAtUtc"].get(day)
        return (day in bars[symbol] and seen is not None and
                (deadline is None or datetime.fromisoformat(seen) < deadline))
    return [day for day in dates if not all(admitted(s, day) for s in SYMBOLS)]


def tails(folder, report, bars, at):
    dates = report["sessions"][:60]
    path = folder / "tail-scorecard.json"
    prior = existing(path)
    deadline = k.clock(report["sessions"][60], 9, 30)
    missing = unavailable(report, bars, dates, deadline)
    elapsed = [d for d in missing if d <= report["latestExpectedDate"]]
    summary = {"matchedSessions": len(dates)-len(missing), "first": dates[0], "last": dates[-1],
               "missingElapsed": elapsed, "protocol": TAIL}
    if prior and prior["status"] == "withheld":
        k.require(prior["protocol"] == TAIL and "H2" not in prior and "H3" not in prior,
                  "invalid-withheld-tail-record")
        return prior

    absent = [s for s in SYMBOLS if TAIL_PRIOR not in bars[s]]
    unresolved = [s for s in SYMBOLS if s not in absent and s in UNVERIFIED_PRIOR_CLOSES]
    if absent or unresolved:
        summary.update(reason="unverified-prior-close", missingElapsedCount=len(elapsed),
                       invalidPriorCount=len(unresolved), missingPriorCount=len(absent), excludedCount=0,
                       priorClose={"date": TAIL_PRIOR, "affectedOutcome": dates[0],
                                   "unresolvedSymbols": unresolved, "missingSymbols": absent})
        if prior:
            # Preserve a conflicting scorecard without returning its results
            # or preventing independent study bindings.
            return {**summary, "status": "observing" if at < deadline else "withheld",
                    "conflictingScorecard": True}
    if missing or absent or unresolved:
        if at < deadline:
            return {**summary, "status": "observing"}
        k.require(not prior, "missing-frozen-tail-inputs")
        summary.setdefault("reason", "incomplete-at-next-open")
        return freeze(path, {**summary, "status": "withheld"})
    inputs = {s: fingerprint(bars[s], [TAIL_PRIOR, *dates]) for s in SYMBOLS}
    if prior:
        k.require(prior["protocol"] == TAIL and prior["inputSha256"] == inputs, "tail-input-drift")
        return prior
    return freeze(path, {**summary, "status": "scored", "inputSha256": inputs, "recordedAtUtc": k.stamp(at),
                         "archiveHead": report["archiveHead"], **tail_statistics(bars, dates)})


def groups(window):
    k.require(len(window) == 273, "insufficient-warmup")
    close = [b.close for b in window]
    changes = [y/x-1 for x, y in zip(close, close[1:])]
    vols = [pstdev(changes[i:i+20]) for i in range(253)]
    reference = sorted(vols[:-1])
    result = {"H6": 1 if vols[-1] > reference[188] else 0 if vols[-1] <= reference[62] else "excluded",
              "H7": int(close[-1] > close[-127]), "H8": "excluded"}
    if close[-1] < close[-2]:
        result["H8"] = "pending-overnight-rebuild"
    return result


def contrasts(pairs):
    """Descriptive central 95% ranges over chronological five-origin blocks."""
    k.require(len(pairs) == 60, "incomplete-theory-inventory")
    counts = [sum(g == i for g, _ in pairs) for i in (1, 0)]
    if min(counts) == 0 or any(g == "pending-overnight-rebuild" for g, _ in pairs):
        return {"counts": counts, "status": "withheld"}
    def delta(items):
        return mean(x for g, x in items if g == 1) - mean(x for g, x in items if g == 0)
    rng, samples = random.Random(0), []
    for _ in range(2000):
        block = [pairs[(start+i) % 60] for start in rng.choices(range(60), k=12) for i in range(5)]
        if {0, 1} <= {g for g, _ in block}:
            samples.append(delta(block))
    samples.sort()
    return {"counts": counts, "status": "scored", "difference": delta(pairs), "definedReplicates": len(samples),
            "descriptiveBlockRange": [samples[int(len(samples)*q)] for q in (.025, .975)] if samples else None}


def enroll(folder, sessions, at):
    path = folder / "enrollment.json"
    saved = existing(path)
    entered = datetime.fromisoformat(saved["enrolledAtUtc"]) if saved else at
    upcoming = [day for day in sessions if k.clock(day, 9, 30) > entered]
    k.require(upcoming and entered <= at, "extend-approved-calendar-or-check-clock")
    frozen = saved["calendar"] if saved else sessions
    k.require(frozen == sessions[:len(frozen)], "enrollment-calendar-drift")
    value = {"enrolledAtUtc": k.stamp(entered), "first": upcoming[0], "plan": PLAN, "calendar": frozen,
             "origins": 60, "step": 5, "primary": "SPY", "robustness": "QQQ", "inference": "none"}
    return freeze(path, value)


def origin_record(bars, report, day):
    values = {}
    for s in SYMBOLS:
        series = bars[s]
        dates = [d for d in series if d <= day][-273:]
        # The guest history response has no overnight rebuild marker. A clock
        # delay alone cannot attest that the daily volume version is complete.
        values[s] = {"groups": groups([series[d] for d in dates]),
                     "windowSha256": fingerprint(series, dates),
                     "firstObservedAtUtc": report["datasets"][s]["firstObservedAtUtc"][day]}
    return values


def bind(folder, bars, report, day, deadline, at):
    path = folder / f"origin-{day}.json"
    prior = existing(path)
    complete = all(day in bars[s] for s in SYMBOLS)
    if prior:
        recorded = datetime.fromisoformat(prior["recordedAtUtc"])
        k.require(prior["day"] == day and recorded <= at and prior["plan"] == PLAN, "invalid-origin")
        if prior["status"] == "bound":
            k.require(complete and recorded < deadline and prior["values"] == origin_record(bars, report, day)
                      and all(datetime.fromisoformat(v["firstObservedAtUtc"]) <= recorded
                              for v in prior["values"].values()), "origin-drift")
        else:
            k.require(prior["status"] == "missed" and recorded >= deadline, "invalid-missed-origin")
        return prior
    complete = complete and report["status"] == "ready" and all(
        report["datasets"][s]["lastAttemptError"] is None for s in SYMBOLS)
    if not complete and at < deadline:
        return None
    values = origin_record(bars, report, day) if complete and at < deadline else None
    created = k.now()  # sample after computing both groups
    ok = values is not None and created < deadline
    return freeze(path, {"day": day, "plan": PLAN, "recordedAtUtc": k.stamp(created),
                         "archiveHead": report["archiveHead"], "values": values if ok else None,
                         "status": "bound" if ok else "missed"})


def volume_time(value):
    try:
        instant = datetime.fromisoformat(value)
    except (ValueError, TypeError):
        raise k.Blocked("invalid-volume-time") from None
    k.require(value.endswith("Z") and value == k.stamp(instant), "invalid-volume-time")
    return instant


def pending_volume(rec):
    return rec["status"] == "bound" and any(
        v["groups"]["H8"] == "pending-overnight-rebuild" for v in rec["values"].values())


def volume_window(rec, head, opens, assessed):
    bound = volume_time(rec["recordedAtUtc"])
    first = {s: volume_time(rec["values"][s]["firstObservedAtUtc"]) for s in SYMBOLS}
    k.require(max(first.values()) <= bound < opens and bound <= assessed, "invalid-volume-origin")
    k.require(all(isinstance(h, str) and re.fullmatch("[0-9a-f]{64}", h) for h in (rec["archiveHead"], head)),
              "invalid-volume-archive")
    # The origin snapshot cannot contain a receipt obtained after binding.
    return first, bound if rec["archiveHead"] == head else assessed


def volume_observation(first, matching, start, cutoff):
    """A matching vintage includes the first receipt itself."""
    k.require(isinstance(matching, dict) and matching.keys() == first.keys(), "invalid-volume-symbols")
    repeats = 0
    for s in SYMBOLS:
        if matching[s] is None:
            return None
        latest = volume_time(matching[s])
        if not max(start, first[s]) <= latest <= cutoff:
            return None
        repeats += latest > first[s]
    return ("first-observation-no-provider-rebuild-marker", "mixed-observations-no-provider-rebuild-marker",
            "reconfirmed-no-provider-rebuild-marker")[repeats]


def sealed_volume_status(rec, prior, nxt, at):
    """Read the sealed observation without consulting a newer archive."""
    k.require(pending_volume(rec) and rec["plan"] == PLAN and prior["day"] == rec["day"]
              and prior["origin"] == k.digest(k.encode(rec)), "volume-origin-drift")
    start, opens = k.clock(nxt, 8), k.clock(nxt, 9, 30)
    assessed = volume_time(prior["recordedAtUtc"])
    k.require(assessed <= at, "invalid-volume-assessment")
    first, cutoff = volume_window(rec, prior["archiveHead"], opens, assessed)
    if "matchingVintageUtc" not in prior:
        if prior["status"] == "missed-preopen-recheck" and assessed >= opens:
            return prior["status"]
        # Old records omitted both clocks. A later intake cannot supply them.
        k.require(prior["status"] == "reconfirmed-no-provider-rebuild-marker" and start <= cutoff and assessed < opens,
                  "invalid-volume-assessment")
        return "legacy-preopen-observation-no-provider-rebuild-marker"
    reason = volume_observation(first, prior["matchingVintageUtc"], start, cutoff)
    k.require(assessed < opens and reason and reason == prior["status"], "invalid-volume-assessment")
    return reason


def check_volume(folder, rec, report, nxt, at):
    """Seal one pre-open assessment. No observation proves volume finality."""
    if not pending_volume(rec):
        return None
    day = rec["day"]
    path = folder / f"volume-{day}.json"
    prior = existing(path)
    if prior is not None:
        return sealed_volume_status(rec, prior, nxt, at)
    opens = k.clock(nxt, 9, 30)
    first, cutoff = volume_window(rec, report["archiveHead"], opens, at)
    record = {"day": day, "origin": k.digest(k.encode(rec)), "recordedAtUtc": k.stamp(at),
              "archiveHead": report["archiveHead"], "status": "missed-preopen-recheck"}
    if at < opens:
        matching = {s: report["datasets"][s]["latestMatchingVintageUtc"].get(day) for s in SYMBOLS}
        reason = volume_observation(first, matching, k.clock(nxt, 8), cutoff)
        if report["status"] != "ready" or not reason:
            return "waiting-for-preopen-recheck"
        record.update(status=reason, matchingVintageUtc=matching)
    return freeze(path, record)["status"]


def unverified_closes(bars, first, disputed=None):
    """One-based scheduled origins exposed to each unresolved seed close."""
    disputed = UNVERIFIED_SEED_CLOSES if disputed is None else disputed
    holds = {}
    for s in SYMBOLS:
        # Include scheduled sessions before enrollment even during an intake
        # gap. An absent disputed seed row cannot clear its own hold.
        history = sorted(d for d in set(bars[s]) | set(k.SESSIONS) | set(DISPUTED_SEED_CLOSES) if d < first)
        for day, symbols in disputed.items():
            if s not in symbols:
                continue
            lag = len(history) - history.index(day)
            for n in range(1, 61):
                offset = lag + 5 * (n - 1)
                if offset <= 272:
                    holds.setdefault("H6", {}).setdefault(day, {}).setdefault(s, []).append(n)
                if offset == 126:
                    holds.setdefault("H7", {}).setdefault(day, {}).setdefault(s, []).append(n)
    return holds


def outcome(h, bars, dates):
    close = [bars[d].close for d in dates]
    if h == "H6":
        return 100 * pstdev([y/x-1 for x, y in zip(close, close[1:])])
    if h == "H7":
        return 100 * int(close[-1] > close[0])
    k.require(h == "H8", "unknown-hypothesis")
    return 100 * (close[-1]/close[0]-1)


def comparison_plan(records, holds):
    """Derive eligibility without inspecting any outcome, including on replay."""
    k.require(len(records) == 60, "incomplete-theory-inventory")
    result = {}
    for h in HYPOTHESES:
        if h in holds:
            result[h] = CLOSE_HOLD.copy()
            continue
        result[h] = {}
        for s in SYMBOLS:
            groups = [rec["values"][s]["groups"][h] for rec in records]
            counts = [groups.count(arm) for arm in (1, 0)]
            if s == "SPY" and min(counts) < 10:
                result[h] = {"status": "withheld", "reason": "insufficient-primary-group"}
                break
            eligible = min(counts) > 0 and "pending-overnight-rebuild" not in groups
            if s == "SPY" and not eligible:
                result[h] = {"status": "withheld", "reason": "missing-inputs"}
                break
            result[h][s] = {"counts": counts, "status": "scored" if eligible else "withheld"}
    scored = sum("SPY" in comparison for comparison in result.values())
    result["status"] = "scored" if scored == len(HYPOTHESES) else "partial" if scored else "withheld"
    return result


def final_theories(records, bars, sessions):
    result = comparison_plan(records, unverified_closes(bars, sessions[0]))
    for h in HYPOTHESES:
        for s in SYMBOLS:
            if result[h].get(s, {}).get("status") == "scored":
                pairs = [(rec["values"][s]["groups"][h], outcome(h, bars[s], sessions[i:i+6]))
                         for i, rec in zip(range(0, 300, 5), records)]
                result[h][s] = contrasts(pairs)
    return result


def valid_contrast(entry):
    def numeric(value):
        return type(value) in (int, float) and isfinite(value)

    n = entry["definedReplicates"]
    bounds = entry["descriptiveBlockRange"]
    if not numeric(entry["difference"]) or type(n) is not int or not 0 <= n <= 2000:
        return False
    if n == 0:
        return bounds is None
    return (isinstance(bounds, list) and len(bounds) == 2 and all(map(numeric, bounds))
            and bounds[0] <= bounds[1])


def consistent_scorecard(prior, summary, records, missing, at, deadline, bars):
    """Check the sealed inventory and allowed result fields without rescoring."""
    try:
        recorded = datetime.fromisoformat(prior["recordedAtUtc"])
        original = prior["unverifiedCloses"]
        if k.encode(original) != k.encode(summary["unverifiedCloses"]) and k.encode(original) != k.encode(
                unverified_closes(bars, summary["first"], DISPUTED_SEED_CLOSES)):
            return False
        if recorded > at or (original and recorded < deadline) or recorded < k.clock(summary["last"], 20):
            return False
        expected = {**summary, "plan": PLAN, "recordedAtUtc": k.stamp(recorded), "unverifiedCloses": original}
        if missing or summary["matured"] < 60:
            return recorded >= deadline and k.encode(prior) == k.encode({
                **expected, "status": "withheld", "reason": "missing-or-late-origins-or-outcomes",
                "missingAtDeadline": missing})
        # A later release cannot promote a comparison withheld at its deadline.
        plan = comparison_plan(records, original)
        for h in HYPOTHESES:
            for s in SYMBOLS:
                if plan[h].get(s, {}).get("status") == "scored":
                    entry = prior[h][s]
                    if not valid_contrast(entry):
                        return False
                    for key in ("difference", "definedReplicates", "descriptiveBlockRange"):
                        plan[h][s][key] = entry[key]
        return k.encode(prior) == k.encode({**expected, **plan})
    except (KeyError, ValueError, TypeError, OverflowError):
        return False


def theories(folder, report, bars, at):
    sessions = report["sessions"]
    enrollment = enroll(folder, sessions, at)
    days = sessions[sessions.index(enrollment["first"]):]
    deadline = k.clock(days[301], 9, 30) if len(days) >= 302 else None
    missing = unavailable(report, bars, days[:301], deadline)
    records = []
    matured = 0
    volume = {}
    for i in range(0, 300, 5):
        if i+1 >= len(days) or days[i] > report["latestExpectedDate"]:
            break
        rec = bind(folder, bars, report, days[i], k.clock(days[i+1], 9, 30), at)
        if not rec:
            break
        records.append(rec)
        check = check_volume(folder, rec, report, days[i+1], k.now())
        if check:
            volume[days[i]] = check
        segment = days[i:i+6]
        if len(segment) == 6 and rec["status"] == "bound" and not any(d in missing for d in segment):
            freeze(folder / f"maturity-{days[i]}.json", {
                "originSha256": k.digest(k.encode(rec)), "end": days[i+5],
                "inputSha256": {s: fingerprint(bars[s], segment) for s in SYMBOLS},
                "received": {s: report["datasets"][s]["firstObservedAtUtc"][days[i+5]] for s in SYMBOLS}})
            matured += 1
    missed = [rec["day"] for rec in records if rec["status"] == "missed"]
    holds = unverified_closes(bars, days[0])
    summary = {"first": days[0], "boundOrigins": len(records)-len(missed), "missedOrigins": missed,
               "unverifiedCloses": holds,
               "matured": matured, "H8Unverified": volume,
               "H8Blocker": "verified-overnight-volume-rebuild-required-before-next-open",
               "differenceUnits": "percentage-points",
               "calendarExtensionRequired": len(days) < 302, "last": days[300] if len(days) >= 301 else None}
    final = folder / "theory-scorecard.json"
    prior = existing(final)
    waiting = deadline is None or (at < deadline and (matured < 60 or bool(holds)))
    if prior is not None:
        k.require(prior["plan"] == PLAN, "theory-plan-drift")
        # Never expose a conflicting score, even from a valid sealed file.
        if waiting or not consistent_scorecard(prior, summary, records, missing, at, deadline, bars):
            return {**summary, "status": "observing" if waiting else "withheld",
                    "reason": "conflicting-theory-scorecard", "conflictingScorecard": True}
        return prior
    if waiting:
        return {**summary, "status": "observing"}
    result = {"status": "withheld", "reason": "missing-or-late-origins-or-outcomes",
              "missingAtDeadline": missing}
    if matured == 60 and not missing:
        result = final_theories(records, bars, days)
    return freeze(final, {**summary, **result, "plan": PLAN, "recordedAtUtc": k.stamp(at)})


def run_studies(repo_root, intake_report, store_root):
    repo = Path(repo_root)
    k.read(repo / THEORIES, PLAN)
    k.read(repo / k.PROTOCOL, TAIL)
    folder = private_directory(store_root, create=True)
    fd = os.open(folder, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        k.require(intake_report == k.status(repo), "intake-changed")
        k.require(not intake_report["providerSuspended"], "studies-source-suspended")
        bars = load_inputs(intake_report)
        at = k.now()
        return {"H2H3": tails(folder, intake_report, bars, at),
                "H6H7H8": theories(folder, intake_report, bars, at)}
    finally:
        os.close(fd)
