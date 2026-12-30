# Daily SPY and QQQ intake and forward studies

The [scheduled dispatcher](research-morning.md) uses a separate, two-symbol
[anonymous guest collector](https://www.kibot.com/api/api-access.html).
Kibot allows scheduled access to a few daily US stocks or ETFs. Its
[license](https://www.kibot.com/license.html) allows private model development
and archival with original notices. Keep bodies, receipts, approval, model
inputs and reports private. Guest intraday samples exclude SPY and QQQ.

## Operation

From the repository root, run either command with the private store present.

```sh
PYTHONPATH=src python3.13 -B tools/kibot_daily.py --status
PYTHONPATH=src python3.13 -B tools/kibot_daily.py --collect
```

Status replays without network or mutation. Callers that record decisions
use `locked_status` to keep the archive stable until their writes finish.
The prefix retrieval time includes any gap filled later than the last row.
Each row retains its own first observation and latest matching receipt.

Collection issues at most two
sequential [history requests](https://www.kibot.com/api/history-request.html)
per invocation. It uses a fixed HTTPS host, system CA bundle, unadjusted
daily stocks, the literal public guest identity and exact symbol attachment
filenames. One failure ends the batch. A duplicate within 30 minutes skips
the symbol, except for a transport failure with a five-second minimum delay.
Quota or access refusals suspend future acquisitions pending review.
See the [service limits](https://www.kibot.com/api/rate-limits-and-throttling.html).

The ignored `data/private/market-history/kibot-continuous/` directory requires
owner-only permissions and an approved `approval.json`. The current approval
binds nine paths to SHA-256 digests. They cover the frozen calendar and
protocol, two earlier paired intake receipts, the December learning manifests,
their provenance and the original notice. Preserve the original archives.
A missing approval, changed seed or conflicting artifact blocks use. Restoring
the exact approved files and rerunning collection can finish interrupted
publication. Never re-pin changed data to make a check pass.

Each capture journal entry binds the previous digest, query range, symbol,
request and observation clocks and exact ASCII body or failure code. Replay
checks sequence, digests, private file permissions and data shape. Receipts
keep duplicate reads and revised observations. The CSV preserves the exact
December prefix, then each first admissible session through the first gap.
Revisions never overwrite an earlier vintage. `correctedFields` lists fields
changed in any later observation. `lateDates` identifies initial receipts at or
after the next regular open. Missing, pending and non-session rows have
separate lists. A local receipt dates that version only. No earlier availability
or irreversibility is assumed. The annual extension requires both the
[NYSE](https://www.nyse.com/trade/hours-calendars) and
[Nasdaq](https://www.nasdaq.com/market-activity/stock-market-holiday-schedule)
schedules before the last reviewed session in 2027.

## Frozen comparisons

The separate offline study store under
`.local/continuous-20261220/operations/studies/` holds enrollment, origin,
maturity and scorecard files. The study code independently checks the current
intake report and original private plans. It does not select training inputs
or trading actions. Every result is descriptive. After an interruption,
both studies use actual first receipt times for every required session and
symbol. Data first received at or after the opening immediately following
the study window cannot repair a missed evaluation deadline.

- H2 and H3 use the first 60 matched scheduled sessions starting on
  30 November 2026. H2 needs the preceding SPY close. H3 needs both prior
  closes. The [27 November verification hold](incidents/2026-12-30-prior-close.md)
  affects the first outcome and prevents both comparisons. Keep the original
  window through 25 February 2027. Even with all 60 sessions delivered, an
  unresolved input at 09:30 New York on 26 February freezes a withheld
  result. Compute the third-lowest overnight and intraday observations and
  six weakest SPY sessions only if the full inventory passes verification.
  Corporate-action sensitivity remains withheld pending issuer or exchange
  evidence for both funds over the entire period.
- H6 through H8 enroll at the first future common open and take every fifth
  origin for 60 origins. A group must be bound before the following open.
  Retain misses and never replace a date. Freeze outcomes five sessions later.
  The 300-step span extends beyond the current calendar. Extensions must
  preserve the complete original calendar prefix.
- `unverifiedCloses` reports which scheduled origins use disputed seed
  prices. Each list starts counting from origin 1 and includes future
  dependencies. The [seed review](incidents/2026-12-30-prior-close.md#exposure-in-h6-and-h7)
  identifies three closes affecting H6 and one affecting H7. These holds
  leave all group bindings, maturity records and eligibility checks in place.
  If a required close remains unresolved at the next core open after the
  final outcome, withhold the affected comparison for both funds. Continue
  to evaluate unrelated hypotheses under their own rules.
- [Kibot daily volume](https://www.kibot.com/quality/extended-hours-coverage.html)
  includes extended and overnight activity. The 20:00 New York cutoff marks
  the end of the volume window. The next 08:15 New York check may be the
  [first observation](#reading-the-h8-volume-check) for either fund.
  The guest endpoint supplies no overnight rebuild marker. H8 cannot score
  affected down-session observations until that specific completion
  requirement can be verified prospectively.
- The comparison requires at least ten observations in each SPY primary group
  and all scheduled inputs. QQQ is a robustness check. Differences are in
  percentage points. Central descriptive ranges use 2,000 deterministic
  circular moving-block resamples of five chronological origins. No
  inferential significance or profitability claim is made. A final H6–H8
  summary reports `scored` for three scored primary comparisons, `partial`
  for one or two, and `withheld` for none. A partial study gives a partial
  dispatch receipt unless another lane blocks the run.

### Reading the H2 and H3 summary

`matchedSessions` counts paired deliveries in the frozen window that meet
the receipt cutoff. `missingElapsed` lists elapsed sessions missing a usable
delivery by that cutoff. During the hold, `missingElapsedCount` counts those
dates. `priorClose` separately identifies the affected outcome and lists
missing and unresolved symbols. `missingPriorCount` counts absent prior bars
and `invalidPriorCount` counts present bars whose regular-session close remains
unverified. `excludedCount` stays zero because no date is dropped. A
`conflictingScorecard` flag requires review of the preserved study file
before relying on any result.

### Reading the H8 volume check

For each affected origin, `H8Unverified` reports whether the collector
observed the frozen vintage again for each fund. Both funds need a matching
receipt from 08:00 New York through the assessment, before the next 09:30
open. A complete assessment records the matching receipt times by fund in
`matchingVintageUtc`. Compare each with the same fund's `firstObservedAtUtc`
in the bound origin. An unchanged archive can already include repeats
at binding. A receipt after binding requires a new archive head.

| Status | Evidence at assessment |
| --- | --- |
| `first-observation-no-provider-rebuild-marker` | Both clocks equal each fund's first receipt. |
| `mixed-observations-no-provider-rebuild-marker` | One fund has a later match. |
| `reconfirmed-no-provider-rebuild-marker` | Both funds have later matches. |
| `legacy-preopen-observation-no-provider-rebuild-marker` | The [old record](incidents/2026-12-31-volume.md) lacks matching receipt times. |
| `waiting-for-preopen-recheck` | The check is incomplete and the window remains open. |
| `missed-preopen-recheck` | The open passed without a complete assessment. |

Later receipts never change a sealed assessment. Even two repeat matches
leave the overnight rebuild unverified.
