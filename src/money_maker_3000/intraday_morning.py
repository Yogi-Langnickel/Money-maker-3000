"""Intake verified local SPY minute bars and fit offline at a Melbourne cutoff."""

import argparse
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from zoneinfo import ZoneInfo

from . import autonomous_research, intraday_learning, learning, signal_toolkit
from .feed_collection import CollectionError, check_retention

VERSION = "money-maker-spy-intraday-morning.v1"
CALENDAR_VERSION = "money-maker-us-core-calendar.v1"
SESSION_VERSION = "money-maker-spy-intraday-session.v1"
MELBOURNE = ZoneInfo("Australia/Melbourne")
NEW_YORK = ZoneInfo("America/New_York")
MORNING = time(9, 30)
DOCUMENT_LIMIT = 1024 * 1024
CSV_LIMIT = 256 * 1024
HISTORY_LIMIT = 120


class MorningError(ValueError):
    """A value-blind input or state error."""


def require(condition, reason):
    if not condition:
        raise MorningError(reason)


def keys(value, expected, reason):
    require(type(value) is dict and set(value) == set(expected.split()), reason)


def utc(value):
    require(type(value) is str and re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)", value
    ) is not None, "invalid-utc-timestamp")
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        raise MorningError("invalid-utc-timestamp") from None


def day(value):
    require(type(value) is str and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) is not None,
            "invalid-session-date")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise MorningError("invalid-session-date") from None


def stamp(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def digest(value):
    return sha256(value).hexdigest()


def due_cutoff(as_of):
    local = as_of.astimezone(MELBOURNE)
    scheduled = datetime.combine(local.date(), MORNING, MELBOURNE)
    if local < scheduled:
        scheduled = datetime.combine(local.date() - timedelta(days=1), MORNING, MELBOURNE)
    return scheduled.astimezone(timezone.utc)


def safe_path(value):
    require(type(value) is str and value and "\0" not in value, "invalid-private-path")
    path = Path(value)
    require(path.is_absolute() and ".." not in path.parts and path.resolve() == path, "invalid-private-path")
    return path


def existing(path):
    return path.exists() or path.is_symlink()


def private_bytes(path, limit):
    before = path.stat(follow_symlinks=False)
    raw = autonomous_research.private_read(path, limit)
    after = path.stat(follow_symlinks=False)
    fields = ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns")
    require(all(getattr(before, field) == getattr(after, field) for field in fields),
            "input-changed-during-read")
    published = max(after.st_mtime, after.st_ctime)
    return raw, datetime.fromtimestamp(published, timezone.utc)


def reference(value):
    return (type(value) is str and 1 <= len(value) <= 1024 and value == value.strip()
            and value.casefold() not in ("unknown", "unverified", "pending", "n/a"))


@dataclass(frozen=True)
class CoreSession:
    date: str
    opens: datetime
    closes: datetime


@dataclass(frozen=True)
class MorningConfig:
    source: dict
    calendar: dict
    calendar_sessions: tuple
    inbox: Path
    store: Path


def read_calendar(document):
    keys(document, "version timezone reference firstDate lastDate sessions closedDates", "invalid-calendar-schema")
    require(document["version"] == CALENDAR_VERSION and document["timezone"] == NEW_YORK.key
            and reference(document["reference"]), "unapproved-calendar")
    first, last = day(document["firstDate"]), day(document["lastDate"])
    days = (last - first).days
    require(0 <= days <= 3660 and type(document["sessions"]) is list and type(document["closedDates"]) is list
            and len(document["sessions"]) + len(document["closedDates"]) <= 3661, "invalid-calendar-coverage")
    sessions = []
    for item in document["sessions"]:
        keys(item, "date opensAtUtc closesAtUtc", "invalid-calendar-session")
        business_date = day(item["date"])
        opens, closes = utc(item["opensAtUtc"]), utc(item["closesAtUtc"])
        ny_open, ny_close = opens.astimezone(NEW_YORK), closes.astimezone(NEW_YORK)
        require(first <= business_date <= last and business_date.weekday() < 5
                and ny_open.date() == ny_close.date() == business_date
                and ny_open.time() == time(9, 30) and ny_close.time() in (time(13), time(16))
                and (not sessions or sessions[-1].date < item["date"]), "invalid-calendar-session")
        sessions.append(CoreSession(item["date"], opens, closes))
    closed = [day(value) for value in document["closedDates"]]
    expected = {first + timedelta(days=offset) for offset in range(days + 1)}
    expected = {value for value in expected if value.weekday() < 5}
    provided = [day(session.date) for session in sessions] + closed
    require(sorted(set(closed)) == closed and len(provided) == len(expected) and set(provided) == expected,
            "incomplete-calendar-weekday-coverage")
    return tuple(sessions)


def load_config(config_path, now, *, allow_synthetic=False):
    raw, _ = private_bytes(safe_path(config_path), DOCUMENT_LIMIT)
    document = learning._json(raw)
    keys(document, "version source retentionPolicy calendarPath inboxPath storePath", "invalid-config-schema")
    require(document["version"] == VERSION, "invalid-config-version")
    source = document["source"]
    keys(source, "id provider classification symbol currency session sessionEvidence basis priceBasisEvidence "
         "adjustmentBasis adjustmentEvidence volumeConvention availabilityConvention availabilityEvidence "
         "finalityEvidence reference rightsReference retention", "invalid-source-schema")
    identity = (source["provider"], source["classification"])
    require(identity == ("etoro", "observed-attested") or allow_synthetic and identity == ("fixture", "synthetic"),
            "unsupported-source-classification")
    evidence_fields = ("reference", "rightsReference", "sessionEvidence", "priceBasisEvidence",
                       "adjustmentEvidence", "availabilityEvidence", "finalityEvidence")
    require(type(source["id"]) is str and re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,79}", source["id"]) is not None
            and source["symbol"] == "SPY" and source["currency"] == "USD" and source["session"] == "us-core"
            and source["basis"] in ("bid-quote", "ask-quote", "mid-quote", "last-trade", "provider-derived")
            and source["adjustmentBasis"] in ("unadjusted", "split-adjusted", "split-and-distribution-adjusted")
            and source["volumeConvention"] == "provider-reported-unused"
            and source["availabilityConvention"] == "completed-at-and-local-publication-attested"
            and source["retention"] == "permitted-private-research"
            and all(reference(source[field]) for field in evidence_fields), "unapproved-source")
    policy = document["retentionPolicy"]
    if source["classification"] == "synthetic":
        require(policy is None, "synthetic-retention-policy-must-be-null")
    else:
        try:
            check_retention(policy, stamp(now))
        except CollectionError as error:
            raise MorningError(str(error)) from None
    inbox, store, calendar_path = map(safe_path, (document["inboxPath"], document["storePath"], document["calendarPath"]))
    require(not inbox.is_relative_to(store.parent) and not store.is_relative_to(inbox)
            and not calendar_path.is_relative_to(store.parent)
            and not Path(config_path).is_relative_to(store.parent), "overlapping-private-paths")
    autonomous_research.private_directory(inbox)
    autonomous_research.private_directory(store.parent)
    calendar = learning._json(private_bytes(calendar_path, DOCUMENT_LIMIT)[0])
    return MorningConfig(source, calendar, read_calendar(calendar), inbox, store)


def compare_calendar(previous, current):
    first, last = previous["firstDate"], previous["lastDate"]
    require(current["firstDate"] <= first and current["lastDate"] >= last
            and [row for row in current["sessions"] if first <= row["date"] <= last] == previous["sessions"]
            and [value for value in current["closedDates"] if first <= value <= last] == previous["closedDates"],
            "frozen-calendar-changed")


def init_store(path, read_only):
    if not existing(path):
        if read_only:
            return None
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
    info = path.stat(follow_symlinks=False)
    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
            and info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o600, "unsafe-state-file")
    connection = sqlite3.connect(path.as_uri() + ("?mode=ro" if read_only else "?mode=rw"), uri=True, timeout=20)
    try:
        connection.execute("BEGIN" if read_only else "BEGIN IMMEDIATE")
    except sqlite3.Error:
        connection.close()
        raise
    return connection


def pin_profile(connection, config, read_only):
    table_names = {row[0] for row in connection.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")}
    require(not table_names or table_names == {"profile", "observations", "runs"}, "unexpected-state-schema")
    if not table_names:
        if read_only:
            return False
        connection.execute("CREATE TABLE profile (id INTEGER PRIMARY KEY CHECK(id = 1), "
                           "source BLOB NOT NULL, calendar BLOB NOT NULL)")
        connection.execute("CREATE TABLE observations (date TEXT PRIMARY KEY, manifest BLOB NOT NULL, "
                           "body BLOB NOT NULL, effective_at TEXT NOT NULL, imported_at TEXT NOT NULL, digest TEXT NOT NULL)")
        connection.execute("CREATE TABLE runs (cutoff TEXT NOT NULL, id TEXT NOT NULL, "
                           "payload BLOB NOT NULL, PRIMARY KEY (cutoff, id))")
    profile = connection.execute("SELECT source, calendar FROM profile WHERE id = 1").fetchone()
    source = signal_toolkit.canonical(config.source)
    calendar = signal_toolkit.canonical(config.calendar)
    if profile is None:
        require(not read_only, "uninitialized-state")
        connection.execute("INSERT INTO profile VALUES (1, ?, ?)", (source, calendar))
        return True
    require(profile[0] == source, "frozen-source-profile-changed")
    if profile[1] != calendar:
        compare_calendar(learning._json(profile[1]), config.calendar)
        if not read_only:
            connection.execute("UPDATE profile SET calendar = ? WHERE id = 1", (calendar,))
    return True


def cutoff_sessions(calendar, calendar_sessions, cutoff):
    """Return sessions entirely contained in the scheduled 24-hour window."""
    start = cutoff - timedelta(hours=24)
    require(calendar["firstDate"] <= start.astimezone(NEW_YORK).date().isoformat()
            <= cutoff.astimezone(NEW_YORK).date().isoformat() <= calendar["lastDate"],
            "cutoff-outside-approved-calendar")
    in_window = [item for item in calendar_sessions if start < item.closes <= cutoff]
    require(len(in_window) <= 1 and all(item.opens >= start for item in in_window),
            "unexpected-core-session-window")
    return in_window


def scope(config, cutoff):
    if not cutoff_sessions(config.calendar, config.calendar_sessions, cutoff):
        return []
    return [item for item in config.calendar_sessions if item.closes <= cutoff][-HISTORY_LIMIT:]


def validate_observation(raw, body, config, session, now):
    document = learning._json(raw)
    keys(document, "version sessionDate source sha256 providerCompletedAtUtc observedAtUtc "
         "providerReceiptSha256 completionEvidenceSha256", "invalid-inbox-manifest")
    require(document["version"] == SESSION_VERSION and document["sessionDate"] == session.date
            and document["source"] == config.source, "inbox-source-or-session-mismatch")
    require(document["sha256"] == digest(body), "inbox-body-digest-mismatch")
    # These digests bind the operator-attested evidence references. The manifest
    # is archived verbatim and does not claim a provider signature.
    for field in ("providerReceiptSha256", "completionEvidenceSha256"):
        value = document[field]
        require(type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None,
                "invalid-inbox-provider-evidence-digest")
    completed_at = utc(document["providerCompletedAtUtc"])
    reported_at = utc(document["observedAtUtc"])
    require(session.closes <= completed_at <= reported_at <= now, "invalid-completed-session-observation-time")
    try:
        parsed = intraday_learning.parse_session(body, session.date, session.opens, session.closes)
    except ValueError:
        raise MorningError("incomplete-or-invalid-minute-session") from None
    return parsed, reported_at, (completed_at, document["completionEvidenceSha256"])


def observation_digest(raw, body, effective_at, imported_at):
    return signal_toolkit.digest([digest(raw), digest(body), effective_at, imported_at])


def validate_stored(record, config, session, now):
    raw, body, effective_at, imported_at, stored_digest = record
    require(stored_digest == observation_digest(raw, body, effective_at, imported_at), "observation-integrity-mismatch")
    parsed, reported_at, completion = validate_observation(raw, body, config, session, now)
    require(reported_at <= utc(effective_at) <= utc(imported_at) <= now, "invalid-persisted-observation-time")
    return parsed, completion


def load_observation(connection, config, session, now):
    old = connection.execute("SELECT manifest, body, effective_at, imported_at, digest FROM observations WHERE date = ?",
                             (session.date,)).fetchone()
    manifest_path = config.inbox / (session.date + ".json")
    body_path = config.inbox / (session.date + ".csv")
    manifest_exists, body_exists = existing(manifest_path), existing(body_path)
    if not manifest_exists or not body_exists:
        if old is not None and not manifest_exists and not body_exists:
            parsed, _ = validate_stored(old, config, session, now)
            return parsed, old[2], old[3], old[4]
        require(not manifest_exists and not body_exists, "incomplete-inbox-pair")
        return None
    raw, manifest_mtime = private_bytes(manifest_path, DOCUMENT_LIMIT)
    body, body_mtime = private_bytes(body_path, CSV_LIMIT)
    parsed, reported_at, completion = validate_observation(raw, body, config, session, now)
    if old is not None:
        _, frozen_completion = validate_stored(old, config, session, now)
        require(old[1] == body, "revised-observation-conflicts-with-frozen-session")
        require(completion == frozen_completion, "revised-provider-completion-conflicts-with-frozen-session")
        return parsed, old[2], old[3], old[4]
    # A later local publication is late even when collection predates cutoff.
    effective_at = max(reported_at, manifest_mtime, body_mtime)
    require(effective_at <= now, "inbox-observation-after-run")
    imported_at = stamp(now)
    effective_at = stamp(effective_at)
    identity = observation_digest(raw, body, effective_at, imported_at)
    connection.execute("INSERT INTO observations VALUES (?, ?, ?, ?, ?, ?)",
                       (session.date, raw, body, effective_at, imported_at, identity))
    return parsed, effective_at, imported_at, identity


def verify_receipt(connection, row, cutoff):
    identity, payload = row
    require(identity == digest(payload), "run-receipt-integrity-mismatch")
    result = learning._json(payload)
    require(result["cutoffUtc"] == stamp(cutoff), "run-receipt-cutoff-mismatch")
    for item in result["observations"]:
        saved = connection.execute("SELECT manifest, body, effective_at, imported_at, digest FROM observations "
                                   "WHERE date = ?", (item["sessionDate"],)).fetchone()
        require(saved is not None and saved[4] == item["digest"] and saved[4] == observation_digest(*saved[:4]),
                "run-observation-integrity-mismatch")
    return {**result, "runId": identity}


def current_receipt(connection, cutoff):
    row = connection.execute("SELECT id, payload FROM runs WHERE cutoff = ? ORDER BY rowid DESC LIMIT 1",
                             (stamp(cutoff),)).fetchone()
    return verify_receipt(connection, row, cutoff) if row else None


def base_result(cutoff, config):
    return {
        "version": VERSION,
        "symbol": "SPY",
        "cutoffUtc": stamp(cutoff),
        "cutoffMelbourne": cutoff.astimezone(MELBOURNE).isoformat(),
        "windowStartUtcExclusive": stamp(cutoff - timedelta(hours=24)),
        "expectedSessionDate": None,
        "sourceClassification": config.source["classification"],
        "sourceProfileSha256": signal_toolkit.digest(config.source),
        "calendarSha256": signal_toolkit.digest(config.calendar),
        "windowBarCounts": None,
        "observations": [],
        "fit": None,
        "boundary": {"providerCalls": "blocked", "execution": "blocked", "accountData": "absent"},
    }


def evaluate(connection, config, sessions, cutoff, now):
    result = base_result(cutoff, config)
    if not sessions:
        return {**result, "status": "market-closed"}
    result["expectedSessionDate"] = sessions[-1].date
    accepted = []
    outcome = None
    for session in reversed(sessions):
        observation = load_observation(connection, config, session, now)
        if observation is None:
            break
        if utc(observation[1]) > cutoff:
            if not accepted:
                accepted.append((session, *observation))
                outcome = "late-session"
            break
        accepted.append((session, *observation))
    if not accepted:
        return {**result, "status": "missing-session"}
    accepted.reverse()
    latest = accepted[-1][1]
    result["windowBarCounts"] = {"1m": len(latest.one_minute), "15m": len(latest.fifteen_minute)}
    result["observations"] = [
        {"sessionDate": session.date, "digest": identity, "observedAtUtc": effective_at,
         "importedAtUtc": imported_at, "lateForCutoff": utc(effective_at) > cutoff}
        for session, _, effective_at, imported_at, identity in accepted
    ]
    if outcome == "late-session":
        return {**result, "status": outcome}
    fit = intraday_learning.fit_sessions([item[1] for item in accepted])
    require(fit["status"] in ("insufficient-history", "fitted"), "invalid-intraday-fit-status")
    return {**result, "status": fit["status"], "fit": fit}


def process(config_path, as_of, now, *, read_only=False, allow_synthetic=False):
    require(as_of <= now, "as-of-after-run-clock")
    cutoff = due_cutoff(as_of)
    config = load_config(config_path, now, allow_synthetic=allow_synthetic)
    sessions = scope(config, cutoff)
    connection = init_store(config.store, read_only)
    if connection is None:
        return {**base_result(cutoff, config), "status": "not-run"}
    with closing(connection), connection:
        if not pin_profile(connection, config, read_only):
            return {**base_result(cutoff, config), "status": "not-run"}
        saved = current_receipt(connection, cutoff)
        if read_only:
            return saved or {**base_result(cutoff, config), "status": "not-run"}
        if saved is not None and saved["status"] in ("fitted", "market-closed", "late-session"):
            by_date = {item.date: item for item in sessions}
            for record in saved["observations"]:
                require(load_observation(connection, config, by_date[record["sessionDate"]], now) is not None,
                        "run-observation-missing")
            return saved
        result = evaluate(connection, config, sessions, cutoff, now)
        payload = signal_toolkit.canonical(result)
        identity = digest(payload)
        connection.execute("INSERT OR IGNORE INTO runs VALUES (?, ?, ?)", (stamp(cutoff), identity, payload))
        return {**result, "runId": identity}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("run", "status"))
    parser.add_argument("--config", required=True)
    parser.add_argument("--as-of", help="Select a previously due cutoff with a UTC timestamp.")
    parser.add_argument("--allow-synthetic-smoke", action="store_true", help="Explicitly allow generated fixtures.")
    args = parser.parse_args(argv)
    try:
        now = datetime.now(timezone.utc)
        result = process(args.config, utc(args.as_of) if args.as_of else now, now, read_only=args.command == "status",
                         allow_synthetic=args.allow_synthetic_smoke)
    except MorningError as error:
        result = {"version": VERSION, "status": "blocked", "reason": str(error)}
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        result = {"version": VERSION, "status": "blocked", "reason": "private-input-or-state-unavailable"}
    print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
    return int(result["status"] == "blocked"
               or args.command == "run" and result["status"] in ("missing-session", "late-session"))


if __name__ == "__main__":
    raise SystemExit(main())
