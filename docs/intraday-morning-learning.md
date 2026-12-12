# SPY intraday morning learning

The offline worker reads one approved SPY source from a private inbox. It checks
the latest scheduled core session in the 24 hours ending at 09:30
`Australia/Melbourne`, validates one-minute price OHLC, derives 15-minute bars
within that session, and runs the intraday learning protocol when enough
qualified history is available. The worker uses a dedicated local state file.
The [eToro capture template](intraday-morning-capture-launchd.plist.template)
schedules 09:20 Melbourne using its own label. It records a candidate outside
the training inbox. The 09:30 consumer depends on a qualified, durably
published inbox snapshot.

The [LaunchAgent template](intraday-morning-launchd.plist.template) schedules
09:30 every Melbourne calendar day. A Saturday run can process Friday's U.S.
session. Market closures and early closes come from the supplied exchange
calendar. The host must use `Australia/Melbourne` and maintain a logged-in
user session. Verify the timezone in System Settings before installation.
macOS can coalesce missed intervals after sleep. A wake-up run uses the
scheduled cutoff and current input evidence. See `man launchd.plist`.
[NYSE hours and calendars](https://www.nyse.com/trade/hours-calendars)

## Source qualification

Use one provider, feed and price basis per store. Confirm exact SPY USD
identity, regular-session price and adjustment basis, bar-start timestamps,
whether the latest version is complete, and the right to retain the inputs
and use them in private model development. Require evidence that the producer
received and retained the exact session snapshot before the cutoff. Record
revisions separately and keep the original receipt for audit. A retrospective
download shows what was available at retrieval time. Historical first
availability needs separate evidence.
[State Street SPY listing information](https://www.ssga.com/us/en/institutional/etfs/state-street-spdr-sp-500-etf-trust-spy)

A normal NYSE Arca core session ends at 16:00 Eastern Time. At 09:30 Melbourne,
that close is 90 to 210 minutes old depending on the two locations' daylight
saving offsets. Plan an authorized delivery check before the cutoff. Reserve
time for missing pages, late corrections and retries. A provider's advertised
delay gives a testable expectation. Measure delivery on the configured path
before enabling unattended runs.
[NYSE Arca core trading hours](https://www.nyse.com/trade/equities/extended-hours-trading)

The selected feed is eToro SPY, instrument 3000. Confirm whether the feed
reflects trades, an individual quote side, a midpoint or a provider-derived
series. Verify the adjustment policy and completed-version availability
before publishing a qualified inbox snapshot. Keep volume units unspecified
until verified. An earlier FirstRate sample covering 7 and 8 December 2026
remains a separate private research archive.
[Collector scope](../AGENTS.md)

The 11 December SPY read returned 390 of 390 expected core one-minute bars
and 26 of 26 expected native 15-minute bars. The OHLC of all 26 native bars
matched the corresponding aggregation of minutes. Volume matched in zero
of 26 windows. The native 15-minute result is a transport diagnostic. Use
the worker's 15-minute aggregation only from approved one-minute inputs.
The current public Core contract caps requests at 1,000 candles. Its
documented path takes direction, interval and count, with no date range or
cursor. A single limit-sized response spans fewer than three standard core
sessions even when it contains core bars exclusively. An extended backfill
would need a verified source with suitable coverage and availability evidence.
[Current Core candle contract](https://api-portal.etoro.com/api-reference/market-data/get-instrument-candle-history)

For an approved acquisition integration, check that the 09:20 candidate is
acquired through the approved read-only route and recorded under its actual
retrieval time. Verify the consumer can read an approved candidate's
provenance and exact bytes from the inbox by 09:30. Keep transport successes
and qualification failures visible under their own records. An acquisition
run must never treat native volume agreement, market-calendar completeness
or a capture timestamp as proof that the provider's exact bar version was
completed and available at an earlier decision time.

Trade OHLCV supports bar-based research. The separate H1 quote comparison
requires matching timestamped bid and ask observations, qualified coverage
around both order windows, and causal fill assumptions.

## 09:20 eToro candidate capture

The normal capture window starts at 09:20 inclusive and ends at 09:30
exclusive Melbourne time. The template passes `--recover-after-cutoff` so
a wake outside that window can recover the latest already-due 09:30 cutoff
if it is strictly less than 24 elapsed hours old. The current morning takes
priority during the normal window. macOS coalesces missed calendar intervals
after sleep, and the capture checks one cutoff per invocation.
[Apple scheduled jobs](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPSystemStartup/Chapters/ScheduledJobs.html)

Capture skips provider access when the selected cutoff has no applicable
core session. An eligible run uses the two exact authenticated GET routes
in the collector scope. It preserves timestamp labels and exact
numeric decimal values for the in-scope bars, plus retrieval metadata and
the SHA-256 of each response body as received. Capture reads the existing
market-read profile through the collector. Keep the profile path in the
private config and use a plist with no credentials in arguments or
environment variables.
[Collector scope](../AGENTS.md)

The capture template points Python to the trusted macOS system CA bundle
at `/etc/ssl/cert.pem`. Some Python builds have an empty default trust
store. Before activation, verify that the reviewed runtime loads system
trust anchors. The offline learner template needs no TLS configuration.

```sh
python=/ABSOLUTE/PATH/TO/python3.13
SSL_CERT_FILE=/etc/ssl/cert.pem "$python" -B -s -c 'import ssl; print(ssl.create_default_context().cert_store_stats()["x509_ca"])'
```

If this prints zero or errors, resolve the trusted local CA bundle path
before running capture. Keep certificate verification enabled.

| Capture config field | Value |
| --- | --- |
| `version` | `etoro-spy-intraday-candidate-capture.v1` |
| `source` | `{"provider":"etoro","symbol":"SPY","instrumentId":3000}` |
| `retention` | Current active-customer private research attestation |
| `profilePath` | Absolute path to the approved owner-only eToro market-read profile |
| `calendarPath` | Absolute path to the approved owner-only calendar file |
| `archivePath` | Absolute path to the owner-only candidate archive directory |
| `learnerInboxPath` | Absolute path to the dedicated learner inbox, disjoint from the candidate archive |

Review retention using the [collector policy](feed-collection.md). A
`candidate-captured` record describes a complete timestamp grid and
`partial-candidate` records describe missing expected bars. Verify the
observed times, interval coverage and candidate receipt digest. Both records
carry unqualified learner eligibility. The capture command does not publish
a qualified session to the inbox. Reports that include `cutoffUtc` record
`captureMode` as `scheduled-window`, `scheduled-recovery` or `manual-as-of`.
Recovery records the original cutoff and the actual retrieval.
`retrievedAfterCutoff` indicates a late observation. Manual invocation
without either option requires the normal window. For controlled manual diagnosis,
`--as-of` selects a previously due cutoff within 24 elapsed hours and is
mutually exclusive with `--recover-after-cutoff`.

## Review and publish an exact candidate

Use the offline handoff after an independent operator reviews both the
approved learner source profile and a provider statement about the completed
version of the exact archived candidate. Keep the original provider evidence,
review approval, candidate archive and learner config in separate owner-only
files outside the inbox and state directory. Preserve the exact calendar file
used by capture alongside the archive. The provider evidence must identify
the corresponding version and substantiate its completion instant. Verify
the source basis, adjustments, and completion evidence before approving.
Timestamp-grid coverage, matching 1-minute and 15-minute OHLC, response
retrieval and local file timestamps are insufficient completion evidence.

Create a private `money-maker-etoro-spy-intraday-approval.v1` JSON document with
these exact fields.

| Field | Value |
| --- | --- |
| `version` | `money-maker-etoro-spy-intraday-approval.v1` |
| `decision` | `approved` after independent review |
| `method` | `provider-exact-version-statement` |
| `candidateReceiptSha256` | The verified `receiptSha256` in the candidate archive |
| `sourceProfileSha256` | SHA-256 of the canonical learner `source` JSON object, using sorted keys, compact separators, ASCII escapes and no final newline |
| `completionEvidenceSha256` | SHA-256 of the separate original provider evidence file |
| `providerEvidenceReference` | A reviewed provider document or support reference that identifies the applicable statement |
| `providerCompletedAtUtc` | Provider-evidenced completion instant for the exact version, at or after core close and by the first archived interval response |
| `reviewedAtUtc` | Actual UTC review time, at or after the archived observations |

The approval records the operator's review. A digest identifies bytes. The
handoff checks those bytes against the approval without authenticating a
provider signature or interpreting a support statement. Keep the approval
and original evidence immutable. To withdraw a queued approval, remove its
private file before the handoff acquires the inbox lock or revoke the
applicable source policy.

```sh
repo=/ABSOLUTE/PATH/TO/REVIEWED/Money-maker-3000
python="$(python3.13 -B -c 'import sys; from pathlib import Path; print(Path(sys.executable).resolve())')"
qualification_module=money_maker_3000.intraday_qualification
learner_config=/ABSOLUTE/PATH/TO/learner-private.json
candidate=/ABSOLUTE/PATH/TO/archived-candidate.json
capture_calendar=/ABSOLUTE/PATH/TO/original-capture-calendar.json
approval=/ABSOLUTE/PATH/TO/exact-version-approval.json
evidence=/ABSOLUTE/PATH/TO/original-provider-evidence

PYTHONPATH="$repo/src" "$python" -B -s -m "$qualification_module" --check \
  --config "$learner_config" --candidate "$candidate" --capture-calendar "$capture_calendar" \
  --approval "$approval" --evidence "$evidence"
PYTHONPATH="$repo/src" "$python" -B -s -m "$qualification_module" --publish \
  --config "$learner_config" --candidate "$candidate" --capture-calendar "$capture_calendar" \
  --approval "$approval" --evidence "$evidence"
```

`--check` verifies the archive, approval, active retention and both candle
grids without writing to the inbox. The capture calendar's bytes must match
the receipt's SHA-256. The capture calendar and the current approved learner
calendar must select the same core session and time bounds for the original
cutoff. If the current calendar has been extended, pass the exact original
archive calendar. Both modes run offline and check retention against the
actual local clock after any wait on the inbox lock.

The handoff requires the derived 15-minute prices to match the archived
native OHLC and preserves the minute decimal values. Provider-reported volume
is outside the matching requirement and remains unused by training. Following
successful review, `--publish` creates the learner CSV, then publishes its
manifest as the intake marker. An interrupted run may leave the identical CSV
and can be retried. Existing bytes must match exactly for reuse.

The manifest records the reviewed local snapshot time. The learner further
checks each file's modification and metadata change time. A later publication
is late for the original morning even if the candidate was retrieved before
it. It can enter future historical intake under its actual availability. The
handoff remains a manual operator action while eToro's exact-version
completion evidence is outstanding. The capture and learning LaunchAgents
do not run this command or promote candidates automatically.

## Private inputs and state

Prepare an owner-only configuration file and dedicated owner-only inbox, state
and log directories. Supply absolute paths with no symlink components. Keep
the inbox, config and calendar outside the state directory. Review source and
calendar evidence before copying the corresponding manifest fields. The
following table describes the `money-maker-spy-intraday-morning.v1` config.

| Field | Value |
| --- | --- |
| `version` | `money-maker-spy-intraday-morning.v1` |
| `source` | Exact eToro source and evidence object described below |
| `retentionPolicy` | Current eToro customer-attestation policy from [collector policy](feed-collection.md), or `null` for explicit synthetic smoke |
| `calendarPath` | Absolute path to the reviewed NYSE Arca core-session calendar JSON |
| `inboxPath` | Absolute path to the private session inbox |
| `storePath` | Absolute path to a SQLite state file in a dedicated private state directory |

The worker verifies the retention policy using the actual clock before
opening the inbox or store, including for read-only status. An inactive
customer, revoked permission, an expired policy or a provider deletion
request blocks research. Record the existing authority and any applicable
expiry without inventing dates.
[Retention policy](feed-collection.md)

The source object has a stable lowercase `id`, `provider` set to `etoro`,
`classification` set to `observed-attested`, `symbol` set to `SPY`,
`currency` set to `USD` and `session` set to `us-core`. Set `basis` to
the evidenced value from `bid-quote`, `ask-quote`, `mid-quote`,
`last-trade` or `provider-derived`. Set `adjustmentBasis` to
`unadjusted`, `split-adjusted` or `split-and-distribution-adjusted`
as supported by the provider evidence. Set `volumeConvention` to
`provider-reported-unused`, `availabilityConvention` to
`completed-at-and-local-publication-attested` and `retention` to
`permitted-private-research`. Supply `reference`, `rightsReference`,
`sessionEvidence`, `priceBasisEvidence`, `adjustmentEvidence`,
`availabilityEvidence` and `finalityEvidence` with the reviewed references
for the exact feed.

The calendar uses version `money-maker-us-core-calendar.v1`, timezone
`America/New_York`, a `reference`, `firstDate`, `lastDate`, ordered
`sessions` and sorted `closedDates`. Each session supplies `date`,
`opensAtUtc` and `closesAtUtc`. Each weekday in the calendar span needs
either an exchange session or an explicit closure. The span must cover the
evaluation window.

The producer writes `YYYY-MM-DD.csv` and `YYYY-MM-DD.json` for each session.
Publish the manifest after the complete CSV is in place. Its version is
`money-maker-spy-intraday-session.v1`. The manifest includes `sessionDate`,
the exact config `source` object, the CSV's `sha256`,
`providerReceiptSha256`, `completionEvidenceSha256`,
`providerCompletedAtUtc` and the actual `observedAtUtc`.
Use lowercase SHA-256 hex for all hashes. The two evidence hashes bind the
operator-attested receipt and completion evidence for the exact bar version.
Keep those records private and available for review. The hashes alone only
identify the evidence bytes.

The evidenced provider completion time must be at or after core close and
no later than local observation. Effective local availability is the latest
of the reported observation and each file's local modification and metadata
change times. A later recapture of the same CSV and same completion evidence
can have a new observation timestamp and provider receipt hash. The state
retains the original accepted receipt, availability, completion instant and
completion evidence hash. Keep each completed minute of the exchange-defined
regular session in chronological order with this exact header.

```csv
symbol,session_date,bar_start_et,bar_start_utc,bar_end_utc,open,high,low,close,volume
```

Write offset-aware Eastern bar starts and UTC starts and ends. A standard
390-minute session yields 26 15-minute bars. A calendar-confirmed 210-minute
early close yields 14. Preserve the provider-reported finite nonnegative
decimal volume without claiming units that the provider has left undefined.
The feature and label calculations use prices. The SQLite state retains the
approved one-minute body and its receipt. The worker derives 15-minute bars
from those bytes and reports the session's interval counts in
`windowBarCounts`. Keep earlier snapshots and corrections in a separate
private evidence area so the worker can validate its expected session file.

## Learning protocol

Each interval has its own fixed volatility-band model using the final 10
completed bars within a qualifying session. The one-minute model sees the
last 10 minutes and the 15-minute model sees the last 150 minutes. Their
scores compare two predefined predictors with different lookback durations.
The protocol fixes a 2% drop threshold and tests whether the close is higher
after five subsequent contiguous exchange sessions. It uses chronological
60% training, 20% validation and 20% holdout partitions, with 20, 10 and 10
labeled origins required respectively. Outcomes that cross partitions are
purged. The first fit requires at least 73 qualified sessions. The worker
checks at most 120 scheduled sessions and takes the most recent contiguous
available history.
An approved archive can supply older prices if the applicable protocol's
availability evidence is verified. Treat each interval's Brier score against
its training-only prior as forecast error. Report the evaluated sample and
the cutoff next to the scores. Consecutive morning fits reuse much of the
same historical data and produce overlapping holdouts. Treat these outcomes
as retrospective diagnostics and reserve later outcomes for forward
confirmation.

## Command and outcome

Use the reviewed checkout and its resolved Python 3.13 executable. LaunchAgent
runs without a clock override. Read-only status can be run before or after
installation.

```sh
repo=/ABSOLUTE/PATH/TO/reviewed-Money-maker-3000
python=/ABSOLUTE/PATH/TO/python3.13
config=/ABSOLUTE/PATH/TO/private-intraday-morning-config.json
PYTHONPATH="$repo/src" "$python" -B -s -m money_maker_3000.intraday_morning status --config "$config"
```

| Outcome | Meaning |
| --- | --- |
| `not-run` | Status found no completed invocation in the store. |
| `market-closed` | The calendar shows no core session in scope. |
| `missing-session` | A scheduled session lacks qualified input by the cutoff. Check delivery time, manifest and calendar before retrying. |
| `late-session` | The expected session was valid and published locally after the cutoff. The worker journals the evidence and skips fitting for that cutoff. |
| `insufficient-history` | The worker found eligible input but has too few qualified sessions to fit. |
| `fitted` | The worker fitted and retained a model on qualified inputs. Verify its evidence in state. |
| `blocked` | A validation or state error prevented the run. Check the reported reason and private error log. |

The `run` command returns exit 1 for `missing-session`, `late-session`
and `blocked`. It returns exit 0 for `market-closed`,
`insufficient-history` and `fitted`. The optional `--as-of` selects a
previously due cutoff using a timezone-aware UTC timestamp.
`--allow-synthetic-smoke` explicitly accepts a fixture source in a separate
test configuration and store. Keep the scheduled command on the observed
configuration.

## Enable and verify a schedule

Before activating each requested local schedule, verify its reviewed Git
revision, Python path, configured source, private paths and host timezone.
Enable the learner after the source and qualification gates are ready.
Resolve every placeholder in a private copy of the relevant template.
Use the same reviewed checkout for
`WorkingDirectory` and `PYTHONPATH`. Validate the plist with
`plutil -lint`. Preserve any existing job with the same label for review
before making a change. Verify the capture and learner labels separately.
The example below loads only the learner label.

```sh
label=local.money-maker-3000.spy-intraday-morning
domain="gui/$(id -u)"
plist="$HOME/Library/LaunchAgents/$label.plist"
plutil -lint "$plist"
launchctl bootstrap "$domain" "$plist"
launchctl print "$domain/$label"
```

Record the rendered plist and review SHA alongside two actual scheduler runs.
Loaded job state shows installation. Manual commands and fixture runs show
program behavior.

1. At the next scheduled no-op morning, compare the LaunchAgent invocation and
   logged output with read-only status. Verify a `market-closed` outcome for
   the intended cutoff and record the timestamp, status, and exit code.
1. At a scheduled active morning, record the expected U.S. session and its
   verified receipt arrival time. Compare the invocation, exit code and
   worker output against the state record. Verify the run ID, the latest
   session's input digest and availability by cutoff, and the `1m` and
   `15m` model results. If history is insufficient, retain that result and
   wait for a scheduled active morning that reports `fitted`. Record a
   repeated run ID as replay.

An active morning can be Saturday Melbourne after a normal U.S. Friday
session. Check both clock offsets and the calendar when interpreting a skip.
If a trigger is late after wake, compare the recorded cutoff to wall-clock
execution and the input's availability. Keep the job loaded only under its
approved source and state configuration.

## Diagnose and pause

For a missing run, check `launchctl print`, the host timezone, GUI login,
sleep, and private stdout and stderr logs. For `missing-session`, check
producer delivery, file permissions, the receipt's observed time, the
calendar, and both files' identity and hashes. For `blocked`, preserve the
reported reason and state for diagnosis. Keep a late or revised snapshot
with its actual observation time even when it missed that morning's cutoff.

When authorized to pause, unload this label after checking for an active run.
Keep its logs and state for recovery. If the job should stay paused through
login, move the approved plist out of `~/Library/LaunchAgents` into the
private recovery location. Verify the job is absent. Restore the reviewed plist
and bootstrap it only after confirming the source and state are ready again.

```sh
launchctl bootout "$domain/$label"
launchctl print "$domain/$label"
```
