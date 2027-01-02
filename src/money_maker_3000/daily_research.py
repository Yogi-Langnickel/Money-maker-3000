"""Offline, first-vintage Kibot classification research and shadow diagnostics."""
from __future__ import annotations

import hashlib
import os
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import economic_portfolio as economic
from . import forward_evaluation as forward
from . import learning
from . import research_cycle as research
from .learning import _require as require
from .strategies import strategy_by_id

VERSION = "daily-research.v1"
RETENTION = {"policy": "source-terms"}
BASELINE = "2026-12-10"
SOURCE = "kibot"
MEANING = {
    "instrumentVerified": True, "trainingPermitted": True, "currency": "USD",
    "session": "US listing exchange regular session",
    "timestampMeaning": "Eastern business date, exact first local receipt",
    "priceType": "regular trade OHLC, vendor volume unused",
    "adjustments": "unadjusted, distributions excluded",
    "costs": "classification only; separate simulated 10/20 bp all-in stress",
    "evidence": "Kibot guest history, license and first-vintage intake receipts",
}


def _ny(day, time):
    return datetime.fromisoformat(day + "T" + time).replace(tzinfo=ZoneInfo("America/New_York"))


def _input(report, symbol, replay):
    """Consume the validated intake status directly, never caller-selected model data."""
    require(report["source"] == SOURCE and report["providerSuspended"] is False, "daily-source-suspended-or-invalid")
    entry = report["datasets"][symbol]
    require(entry["lastAttemptError"] is None, "daily-verify-latest-collection")
    changes = entry["correctedFields"]
    require(sorted(changes) == entry["correctedDates"] and all(fields == ["volume"] for fields in changes.values()),
            "daily-review-price-revisions-before-resuming")
    pending = report.get("pendingVolumeDates", [])
    waiting = (replay and pending == [report["latestExpectedDate"]] and entry["missingDates"] == pending)
    require(report["status"] in ("ready", "incomplete") and
            (waiting or (entry["missingDates"] == [] and entry["latestDate"] == report["latestExpectedDate"])),
            "daily-incomplete-or-stale")
    days = report["sessions"]
    require(days and days == sorted(set(days)) and all(learning._iso(d) for d in days)
            and days[0] == "2026-11-30" and entry["latestDate"] in days, "daily-calendar-invalid")
    end = days.index(entry["latestDate"])
    require(end + 1 < len(days), "daily-extend-approved-calendar")
    require(not waiting or days[end+1] == pending[0], "daily-missing-previous-vintage")
    early = set(report["earlyCloseDates"])
    require(early <= set(days), "daily-invalid-early-close")
    observed = entry["firstObservedAtUtc"]
    received = research.timestamp(entry["retrievedAtUtc"])
    now = research.timestamp(research.now())
    require(received <= now and received.date().isoformat() > days[end], "daily-receipt-not-scoreable")
    # A late start cannot claim a forecast for a session already underway.
    if not replay:
        require(now < _ny(days[end+1], "09:30") and now - _ny(days[end], "20:00") <= timedelta(days=4),
                "daily-forecast-window-closed")
    bars, manifest = learning.load_dataset(entry["csvPath"], entry["manifestPath"])
    require((manifest["source"], manifest["symbol"], manifest["priceBasis"], manifest["classification"])
            == (SOURCE, symbol, "unadjusted", "observed-attested"), "daily-ineligible-input")
    require([b.date for b in bars if b.date >= days[0]] == days[:end+1], "daily-calendar-gap")
    for day in days[:end+1]:
        require(_ny(day, "13:00" if day in early else "16:00") <= research.timestamp(observed[day]) <= received,
                "daily-invalid-first-receipt")
        if day > BASELINE:
            require(_ny(day, "20:00") <= research.timestamp(observed[day]), "daily-premature-intake")
    return bars, manifest


def _legacy(root, entry, bars, manifest, strategy):
    """Resolve exactly the legacy helper's December plan, never scan other sources."""
    n = next((i+1 for i, bar in enumerate(bars) if bar.date == BASELINE), 0)
    require(n > 0, "daily-missing-legacy-prefix")
    raw = learning._read(entry["csvPath"], learning.MAX_BYTES)
    require(hashlib.sha256(raw).hexdigest() == manifest["sha256"], "daily-input-changed")
    prefix = b"".join(raw.splitlines(keepends=True)[:n+1])
    plan = {
        "version": "money-maker-learning-session.v1", "pipelineVersion": learning.VERSION,
        "datasetSha256": hashlib.sha256(prefix).hexdigest(), "symbol": manifest["symbol"],
        "sourceSha256": learning._digest(SOURCE), "priceBasis": manifest["priceBasis"],
        "classification": manifest["classification"], "strategy": strategy, "horizonBars": 5,
        "trainEnd": bars[n * 3 // 5 - 1].date, "validationEnd": bars[n * 4 // 5 - 1].date,
        "datasetRows": n, "datasetFirstDate": bars[0].date, "datasetLastDate": BASELINE,
        "provider": SOURCE, "retention": RETENTION, "subscriptionVerification": "operator-attestation-only",
    }
    folder = Path(root) / learning._digest(plan)
    require(not any(p.is_symlink() for p in (folder, *folder.parents)), "daily-unsafe-legacy-directory")
    saved = learning._json(learning._read(folder / "plan.json", learning.MAX_JSON_BYTES))
    require(plan == saved, "daily-legacy-plan-mismatch")
    artifact = learning.load_artifact(folder / "model.json")
    completed = learning._json(learning._read(folder / "report.json", learning.MAX_JSON_BYTES))
    require(completed == {"version": plan["version"], "planSha256": folder.name, "modelSha256": artifact["sha256"]}
            and all(artifact["model"][k] == plan[k] for k in
                    ("strategy", "symbol", "priceBasis", "sourceSha256", "classification", "horizonBars"))
            and all(artifact["report"][k] == plan[k] for k in
                    ("datasetSha256", "trainEnd", "validationEnd", "datasetRows", "datasetFirstDate", "datasetLastDate")),
            "daily-legacy-model-mismatch")
    incumbent = research.import_learning_model(folder / "model.json", manifest, RETENTION, MEANING)
    require(incumbent["importedArtifactSha256"] == artifact["sha256"], "daily-legacy-input-changed")
    return incumbent, {k: artifact["report"][k] for k in
                       ("splits", "holdoutBrier", "baselineHoldoutBrier", "validationBeatsPrior",
                        "purgedEndpointCount", "oneClassTraining", "constantTrainingFeature")}


def _enabled(root):
    require(not os.path.lexists(root / "STOP") and not os.path.lexists(root.parent / "STOP"), "daily-operator-stop")


def _book(rows, signals, cost):
    policy = dict(economic.POLICY, costBps=cost)
    books = {}
    for name in ("candidate", "passive", "cash"):
        result = economic.simulate(rows, signals if name == "candidate" else [], policy, passive=name == "passive")
        books[name] = {k: result[k] for k in ("simulatedNetReturn", "simulatedMaxDrawdown",
                                             "simulatedCosts", "riskStopped")}
        books[name]["simulatedFillCount"] = len(result["ledger"])
        books[name]["replaySha256"] = learning._digest(result)
    return {"allInBpsEachWay": cost, **books}


def _shadow(store, forecasts, models, bars, report, entry, replay, active_ids):
    """Only newly published, prospectively available forecasts can enter a book."""
    days = report["sessions"]
    early = set(report["earlyCloseDates"])
    observed = entry["firstObservedAtUtc"]
    index = {day: i for i, day in enumerate(days)}
    end = index[bars[-1].date]
    by_date = {bar.date: bar for bar in bars}
    saved = [r["payload"] for r in store.records("reference") if r["payload"].get("type") == "daily-shadow.v1"]
    decisions = {}
    for event in sorted(saved, key=lambda item: item["createdAt"]):
        learning._keys(event, {"type", "forecastId", "createdAt", "policy", "source", "retention"})
        f = forecasts[event["forecastId"]]
        day, model = f["asOfDate"], f["modelId"]
        moment = research.timestamp(event["createdAt"])
        require(event["policy"] == economic.POLICY and event["source"] == SOURCE and event["retention"] == RETENTION
                and f["evidenceType"] == "genuine-forward" and day > models[model]["knownHistoryEnd"]
                and day not in early and research.timestamp(f["createdAt"]) <= moment < _ny(days[index[day]+1], "09:30")
                and moment <= research.timestamp(research.now()), "daily-invalid-shadow-decision")
        history = decisions.setdefault(model, [])
        require(not history or (index[day] - history[-1][0] >= 5
                and moment - research.timestamp(history[-1][1]) >= timedelta(hours=4)), "daily-duplicate-shadow-decision")
        history.append((index[day], event["createdAt"], f["probabilityUp"]))
    created = 0
    if not replay and days[end] not in early:
        for identity, f in forecasts.items():
            model = f["modelId"]
            if (model not in active_ids or f["asOfDate"] != days[end] or f["asOfDate"] <= models[model]["knownHistoryEnd"]
                    or f["evidenceType"] != "genuine-forward"):
                continue
            history = decisions.setdefault(model, [])
            if history and end - history[-1][0] < 5:
                continue
            _enabled(store.root.parent)
            stamp = research.now()
            moment = research.timestamp(stamp)
            require(research.timestamp(f["createdAt"]) <= moment < _ny(days[end+1], "09:30")
                    and (not history or moment - research.timestamp(history[-1][1]) >= timedelta(hours=4)),
                    "daily-shadow-deadline-or-clock")
            store.put("reference", {"type": "daily-shadow.v1", "forecastId": identity, "createdAt": stamp,
                                    "policy": economic.POLICY, "source": SOURCE, "retention": RETENTION})
            history.append((end, stamp, f["probabilityUp"]))
            created += 1
    segments = []
    for model, history in sorted(decisions.items()):
        # Never stretch a 210-minute session to pass the simulator's 240-minute minimum.
        # A missed receipt before the following open also breaks the causal path.
        start = None
        for i in range(history[0][0]+1, end+2):
            gap = i > end or days[i] in early or research.timestamp(observed[days[i]]) >= _ny(days[i+1], "09:30")
            if not gap:
                if start is None and any(j == i-1 for j, _, _ in history):
                    start = i
                continue
            if start is None:
                continue
            rows = [{**by_date[d].to_dict(), "start": _ny(d, "09:30").isoformat(),
                     "end": _ny(d, "16:00").isoformat(), "availableAt": observed[d]} for d in days[start:i]]
            signals = [{"index": j-start, "availableAt": stamp, "probabilityUp": p}
                       for j, stamp, p in history if start-1 <= j < i-1]
            segments.append({"modelId": model, "first": days[start], "last": days[i-1],
                             "base": _book(rows, signals, 10), "stress": _book(rows, signals, 20)})
            start = None
    return {"accountingVersion": economic.VERSION,
            "newDecisions": created, "decisions": len(saved)+created, "policy": dict(economic.POLICY),
            "segments": segments, "breaks": [d for d in days[:end+1] if d in early or
                                             research.timestamp(observed[d]) >= _ny(days[index[d]+1], "09:30")],
            "simulated": True, "observedSpreads": "unavailable", "qualifiedEconomicDecisions": 0,
            "limitation": "disjoint-first-vintage-diagnostics-only-no-autonomous-checkpoint"}


def _verify_checkpoints(store, experiments):
    """Verify the original paired evidence of every revision before any reference repair."""
    records = store.records("checkpoint")
    if not records:
        return
    rosters = {e["payload"]["protocolId"]: [m["id"] for m in e["payload"]["models"]] for e in experiments}
    scores = {r["id"]: r for r in store.records("score")}
    forward.availability_events(store)  # Validate event chains before checking individual revisions.
    events = {r["id"]: r for r in store.records("reference") if r["payload"].get("type") == "outcome-availability"}
    for record in records:
        c = record["payload"]
        reason = ("fixed-research-comparison-no-trading" if c["pairingComplete"]
                  else "original-checkpoint-evidence-unavailable-or-revised")
        require(type(c["revision"]) is int and c["revision"] >= 0 and type(c["completedPairs"]) is int
                and c["reason"] == reason, "daily-invalid-checkpoint-summary")
        incumbent, challenger = c["incumbentId"], c["challengerId"]
        ids = rosters[c["protocolId"]]
        require(incumbent == ids[0] and challenger in ids[1:], "daily-invalid-comparison")
        # Record IDs identify the evidence set even when publication timestamps coincide.
        bound = [scores[key] for key in c["scoreIds"]]
        available = {events[key]["payload"]["forecastId"]: events[key] for key in c["availabilityEventIds"]}
        created = research.timestamp(c["createdAt"])
        require(len(bound) == 120 and all(research.timestamp(r["payload"]["createdAt"]) <= created for r in bound)
                and all(research.timestamp(r["payload"]["recordedAt"]) <= created for r in available.values()),
                "daily-checkpoint-evidence-drift")
        latest, _, usable = forward.paired_inputs(bound, available, incumbent, challenger)
        dates = c["checkpointDates"]
        evidence = forward.checkpoint_evidence(latest, available, dates, incumbent, challenger)
        require(evidence == (c["scoreIds"], c["availabilityEventIds"]) and c["completedPairs"] == len(usable)
                and (c["revision"] > 0 or dates == usable), "daily-checkpoint-evidence-drift")
        if c["pairingComplete"]:
            differences = [latest[incumbent, d]["payload"]["brier"] - latest[challenger, d]["payload"]["brier"]
                           for d in dates]
            expected = forward.paired_block_interval(differences)
            require(learning._canonical(c["interval"]) == learning._canonical(expected),
                    "daily-checkpoint-interval-drift")


def _comparison(store, experiment, *, pending_repair=False):
    """Read one protocol under the journal lock, including unpublished pair counts."""
    payload = experiment["payload"]
    incumbent, *challengers = [ref["id"] for ref in payload["models"]]
    require(challengers, "daily-no-complete-candidate-grid")
    protocol = payload["protocolId"]
    records = {r["id"]: r["payload"] for r in store.records("checkpoint") if r["payload"]["protocolId"] == protocol}
    require(all(c["incumbentId"] == incumbent and c["challengerId"] in challengers for c in records.values()),
            "daily-invalid-comparison")
    summary = []
    for challenger in challengers:
        latest, availability, usable = forward.checkpoint_inputs(store, incumbent, challenger)
        chain = [c for c in records.values() if c["challengerId"] == challenger]
        if chain:
            c = max(chain, key=lambda item: item["revision"])
            dates = c["checkpointDates"]
            evidence = forward.checkpoint_evidence(latest, availability, dates, incumbent, challenger)
            require(evidence == (c["scoreIds"], c["availabilityEventIds"])
                    and c["completedPairs"] == sum(day in usable for day in dates)
                    and (c["revision"] > 0 or dates == usable[:60]), "daily-checkpoint-evidence-drift")
        else:
            c = {"status": "inconclusive", "completedPairs": min(len(usable), 60),
                 "reason": "awaiting-fixed-checkpoint" if len(usable) < 60 else "checkpoint-publication-pending"}
        summary.append({"challengerId": challenger, **{k: c[k] for k in
                        ("status", "completedPairs", "interval", "reason", "revision") if k in c}})

    references = [r["payload"] for r in store.records("reference")
                  if "checkpointId" in r["payload"] and r["payload"]["protocolId"] == protocol]
    replacements = [r for r in references if r["type"] == "incumbent-replacement"]
    retractions = [r for r in references if r["type"] == "replacement-retracted-after-correction"]
    require(len(references) == len(replacements) + len(retractions) and len(retractions) <= len(replacements) <= 1,
            "daily-invalid-reference")
    reference = incumbent
    if replacements:
        event, = replacements
        owner = records[event["checkpointId"]]
        require(owner["status"] == "supported" and event["modelId"] == owner["challengerId"]
                and event["previousModelId"] == incumbent, "daily-invalid-reference")
        reference = event["modelId"]
        if retractions:
            reversal, = retractions
            correction = records[reversal["checkpointId"]]
            require(reversal["modelId"] == incumbent and correction["challengerId"] == reference
                    and correction["status"] != "supported" and correction["revision"] > owner["revision"],
                    "daily-invalid-reference")
            reference = incumbent
        elif not pending_repair:
            require(any(c["challengerId"] == reference and c["status"] == "supported" for c in summary),
                    "daily-invalid-reference")
    elif not pending_repair:
        require(all(c["status"] != "supported" for c in summary), "daily-missing-replacement")
    return {"experimentId": experiment["id"], "incumbentModelId": incumbent, "referenceModelId": reference,
            "modelDisposition": "retained" if reference == incumbent else "replaced", "checkpoints": summary}


def _lineage(store, protocols, experiments, prior):
    """Bind each imported incumbent to the preceding decision before advancing the journal."""
    models = forward.registered_models(store)
    forward.validate_checkpoint_records(store, models)
    _verify_checkpoints(store, experiments)
    predecessor = None
    for i, experiment in enumerate(experiments):
        payload = experiment["payload"]
        protocol = protocols[payload["protocolId"]]
        if i:
            previous = experiments[i-1]
            predecessor = _comparison(store, previous)
            before = protocols[previous["payload"]["protocolId"]]
            require(all(c["completedPairs"] == 60 and "revision" in c for c in predecessor["checkpoints"])
                    and protocol["manifest"]["rowCount"] >= before["manifest"]["rowCount"] + 60
                    and research.timestamp(protocol["createdAt"]) > research.timestamp(before["createdAt"]),
                    "daily-incomplete-predecessor")
            prior = models[predecessor["referenceModelId"]]
        require(payload["models"], "daily-no-complete-candidate-grid")
        incumbent = payload["models"][0]
        expected = research.incumbent_provenance(prior)
        require(incumbent["candidateIndex"] is None and protocol["incumbentModelSha256"] == learning._digest(expected)
                and research.incumbent_provenance(models[incumbent["id"]]) == expected, "daily-incorrect-incumbent")
    return predecessor


def _register(store, bars, manifest, strategy, incumbent):
    protocol = research.freeze_protocol(bars, manifest, strategy, RETENTION, MEANING, incumbent_model=incumbent)
    return research.run_experiment(store, bars, protocol, incumbent=incumbent)


def _state_scores(store, forecasts):
    """Regimes are the originally recorded, causal strategy states. No post-hoc thresholds."""
    latest = {}
    for event in store.records("score"):
        score = event["payload"]
        key = score["forecastId"]
        if key not in latest or latest[key]["revision"] < score["revision"]:
            latest[key] = score
    availability = forward.availability_events(store)
    groups = {}
    for key, score in latest.items():
        if (score["evidenceType"] == "genuine-forward" and not score["featureRowsRevised"]
                and availability.get(key, {}).get("payload", {}).get("state") != "unavailable"):
            f = forecasts[key]
            groups.setdefault((f["modelId"], f["state"]), []).append(score)
    return [{"modelId": model, "state": state, "count": len(scores),
             "brier": sum(s["brier"] for s in scores) / len(scores),
             "baselineBrier": sum(s["baselineBrier"] for s in scores) / len(scores)}
            for (model, state), scores in sorted(groups.items())]


def _cycle(report, bars, manifest, strategy, root, legacy_root, replay):
    symbol = manifest["symbol"]
    entry = report["datasets"][symbol]
    prior, baseline = _legacy(legacy_root, entry, bars, manifest, strategy)
    store = research.EvidenceStore(root / f"{symbol}-{strategy}", create=not replay)
    store.authorize(SOURCE, RETENTION, create=not replay)
    with store.locked(read_only=replay):
        protocols = {r["id"]: r["payload"] for r in store.records("protocol")}
        experiments = sorted(store.records("experiment"), key=lambda r: protocols[r["payload"]["protocolId"]]["createdAt"])
        require(len(protocols) == len(experiments), "daily-interrupted-experiment-review-required")
        forward.validate_forward_journal(store)
        predecessor = _lineage(store, protocols, experiments, prior)
        if not replay and experiments and store.records("checkpoint"):
            _comparison(store, experiments[-1], pending_repair=True)
        old = {r["id"]: r["payload"] for r in store.records("forecast")}
        require(all(f["asOfDate"] <= bars[-1].date for f in old.values()), "daily-input-regressed")
        deadlines = {day: _ny(nxt, "09:30") for day, nxt in zip(report["sessions"], report["sessions"][1:])}
        require(all(f["asOfDate"] in deadlines and research.timestamp(f["createdAt"]) < deadlines[f["asOfDate"]]
                    for f in old.values()), "daily-stored-forecast-after-open")
    for attempt in experiments:
        protocol = protocols[attempt["payload"]["protocolId"]]
        prefix = bars[:protocol["manifest"]["rowCount"]]
        require(protocol["interpretation"] == MEANING and protocol["strategy"] == strategy
                and protocol["rowsSha256"] == learning._digest([bar.to_dict() for bar in prefix]),
                "daily-frozen-prefix-changed")
        if replay:
            research.semantic_replay(store, prefix, protocol["manifest"], attempt, retention=RETENTION)
    if not replay:
        _enabled(root)
        if not experiments:
            experiments.append(_register(store, bars, manifest, strategy, prior))
        scoring = forward.score_matured(store, bars, manifest, retention=RETENTION, retrieved_at=entry["retrievedAtUtc"])
    else:
        require(experiments, "daily-no-frozen-experiment")
        scoring = {"matured": 0, "revised": 0}
    experiment = experiments[-1]
    candidates = experiment["payload"]["models"]
    require(len(candidates) >= 2, "daily-no-complete-candidate-grid")
    if not replay:
        for challenger in candidates[1:]:
            forward.evaluate_checkpoint(store, experiment["payload"]["protocolId"], candidates[0]["id"],
                                        challenger["id"], source=SOURCE, retention=RETENTION)
    with store.locked(read_only=True):
        models = forward.registered_models(store)
        forward.validate_checkpoint_records(store, models)
        if not replay:
            _verify_checkpoints(store, experiments)
        comparison = _comparison(store, experiment)
    if not replay and all(c["completedPairs"] == 60 and "revision" in c for c in comparison["checkpoints"]):
        last = max(models[r["id"]]["knownHistoryEnd"] for r in candidates)
        if sum(b.date > last for b in bars) >= 60:
            _enabled(root)
            experiment = _register(store, bars, manifest, strategy, models[comparison["referenceModelId"]])
            require(experiment["payload"]["models"], "daily-successor-incomplete")
            predecessor = comparison
            with store.locked(read_only=True):
                comparison = _comparison(store, experiment)
    active = experiment["payload"]
    ids = [r["id"] for r in active["models"]]
    predictions = {"created": 0, "reused": 0}
    if not replay:
        _enabled(root)
        days = report["sessions"]
        require(research.timestamp(research.now()) < _ny(days[days.index(bars[-1].date)+1], "09:30"),
                "daily-forecast-window-closed")
        predictions = forward.record_predictions(
            store, bars, manifest, ids, retention=RETENTION, retrieved_at=entry["retrievedAtUtc"],
            completed_at=_ny(bars[-1].date, "20:00").isoformat(), deadline=deadlines[bars[-1].date].isoformat())
    status = forward.status(store, source=SOURCE, retention=RETENTION)
    with store.locked(read_only=replay):
        protocol = next(r["payload"] for r in store.records("protocol") if r["id"] == active["protocolId"])
        models = forward.registered_models(store)
        forecasts = {r["id"]: r["payload"] for r in store.records("forecast")}
        shadow = _shadow(store, forecasts, models, bars, report, entry, replay, ids)
        status["prospectiveByStrategyState"] = _state_scores(store, forecasts)
    latest = [{"forecastId": identity, **{k: f[k] for k in
              ("createdAt", "modelId", "probabilityUp", "priorProbabilityUp", "usesPrior", "state", "evidenceType")}}
              for identity, f in forecasts.items() if f["asOfDate"] == bars[-1].date]
    reserve = bars[:protocol["manifest"]["rowCount"]]
    labels = [int(reserve[i+5].close > reserve[i].close)
              for i in range(len(reserve)-5) if reserve[i].date >= protocol["reservedStart"]]
    summaries = []
    for ref in active["models"]:
        model = models[ref["id"]]
        summaries.append({"id": ref["id"], "role": ref["role"], "parameters": model["parameters"],
                          "trainingEnd": model["trainingEnd"], "selectionEnd": model["selectionEnd"],
                          "holdoutBrier": ref["reservedMetrics"]["brier"],
                          "baselineHoldoutBrier": learning._score([model["fit"]["priorProbabilityUp"]]*len(labels), labels)})
    winner = active["candidates"][active["selectedCandidate"]]
    return {
        "source": SOURCE, "symbol": symbol, "strategy": strategy, "strategyVersion": strategy_by_id(strategy)["version"],
        "modelVersion": active["version"], "featureVersion": protocol["featureVersion"], "models": summaries,
        "status": "replayed" if replay else "complete", "legacy": baseline, "latestDate": entry["latestDate"],
        "firstObservedAtUtc": entry["firstObservedAtUtc"][entry["latestDate"]], "retrievedAtUtc": entry["retrievedAtUtc"],
        "eligibility": "classification-only-first-admissible-vintage", "correctedDates": entry["correctedDates"],
        "lateDates": entry["lateDates"], "missingDates": entry["missingDates"], "freshness": "replay" if replay else "current-before-next-open",
        "experimentId": experiment["id"], "trainingStart": bars[0].date,
        "candidateDispositions": [{"candidateIndex": c["index"],
                                    "status": ("selected-for-forward-comparison" if c["index"] in
                                               {r["candidateIndex"] for r in active["models"]} else "rejected-development")}
                                   for c in active["candidates"]],
        "selectedDevelopmentWindows": winner["windows"], "reservedStart": protocol["reservedStart"],
        "reservedEnd": reserve[-1].date, "evaluationContext": active["evaluationContext"],
        "modelDisposition": comparison["modelDisposition"], "referenceModelId": comparison["referenceModelId"],
        "checkpoints": comparison["checkpoints"], **({"predecessor": predecessor} if predecessor else {}),
        "predictions": predictions, "latestPredictions": latest, "scoring": scoring,
        "forward": status, "shadow": shadow,
    }


def run_daily(intake_report, store_root, legacy_root, *, replay=False):
    """Take a fresh tools.kibot_daily.status() result under the scheduler's intake lock."""
    results, blocked = [], []
    try:
        require(type(replay) is bool, "daily-invalid-mode")
        research.retention_check(SOURCE, RETENTION)
        root = research.EvidenceStore(Path(store_root), create=not replay)
        with root.locked(read_only=replay):
            if not replay:
                _enabled(root.root)
            for symbol in ("SPY", "QQQ"):
                try:
                    bars, manifest = _input(intake_report, symbol, replay)
                except (ValueError, TypeError, KeyError, IndexError, OSError, OverflowError) as exc:
                    blocked.append({"symbol": symbol, "reason": _reason(exc)})
                    continue
                for strategy in learning.STATES:
                    try:
                        results.append(_cycle(intake_report, bars, manifest, strategy, root.root, legacy_root, replay))
                    except (ValueError, TypeError, KeyError, IndexError, OSError, OverflowError) as exc:
                        blocked.append({"symbol": symbol, "strategy": strategy, "reason": _reason(exc)})
    except (ValueError, TypeError, KeyError, IndexError, OSError, OverflowError) as exc:
        blocked.append({"reason": _reason(exc)})
    return {"version": VERSION, "mode": "replay" if replay else "cycle", "source": SOURCE,
            "status": ("partial" if results else "blocked") if blocked else "complete",
            "results": results, "blocked": blocked, "boundary": dict(learning.BOUNDARY)}


def _reason(exc):
    return str(exc) if isinstance(exc, (learning.LearningError, economic.EconomicError)) else "daily-verify-private-evidence"
