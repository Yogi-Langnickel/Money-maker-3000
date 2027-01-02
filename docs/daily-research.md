# Daily SPY and QQQ research

The offline coordinator consumes the current output of `tools.kibot_daily.status`.
Keep one private store per source, instrument and strategy. The source is Kibot
unadjusted regular-session trade prices. The [morning dispatcher](research-morning.md)
keeps acquisition outside the simulation worker.

## Evidence and gates

- Each instrument uses its first admissible local daily versions. Validate the
  entire contiguous schedule and exact CSV against the manifest. Missing rows,
  a suspended source, changed OHLC or a collection failure block new work for
  the affected instrument. Volume-only revisions remain visible and do not
  change either model. Never interpret local receipt as first publication.
- A new forecast needs the latest expected date, its completed vendor window
  at 20:00 New York, its actual receipt and an open forecast window before the
  next scheduled core open. At most one forecast per date and frozen model
  enters the journal. The writer checks the deadline after locking, at
  creation and immediately before publication. A prior post-open timestamp
  blocks the journal before scoring. No retrospective catch-up forecasts.
- The December 10 legacy skill plans are identified by the exact normalized
  CSV prefixes and original 60/20/20 dates. The cached models, completion
  records and plans must all match. Original holdout diagnostics are retained.
- Each [continuous protocol](continuous-research-protocol.md) imports the prior
  model as incumbent. Three purged expanding windows select two challengers by
  development Brier. Report reserved scores and train-only prior error as
  retrospective diagnostics. The imported incumbent can overlap the reserve.
- The existing forward journal scores five-observation labels. Brier comparison
  uses 60 matched outcomes with its fixed 0.005 and block bootstrap gates.
  A completed comparison and 60 genuinely later observations are required for
  a successor. Replacements affect only the diagnostic reference. The report
  also groups prospective errors by the strategy state recorded at prediction.
- OHLC changes to the first-vintage archive require review before further
  research or reliance on prior conclusions. The journal keeps every original
  prediction. The daily coordinator never substitutes newer prices or applies
  an unreviewed revised feature window.

## Reading a model handoff

The top-level `experimentId`, `models`, `referenceModelId`, `modelDisposition`
and `checkpoints` all describe the active experiment. Each challenger starts
at zero matched outcomes. Replay counts eligible pairs even before a durable
checkpoint exists. A `checkpoint-publication-pending` result means enough
pairs exist but the journal has no published comparison for that challenger.
Only the writer can complete publication.

From the second experiment onward, `predecessor` records the immediately
preceding experiment ID, incumbent and selected reference IDs, disposition
and completed comparisons. A supported replacement can therefore appear
beside an active experiment that retains its imported reference. The import
receives a new model ID bound to the successor protocol. The coordinator
checks the original model's training provenance against that import.
Before repairing a reference or relying on a checkpoint, the daily reader
checks each revision's paired scores, fixed dates and availability events.
For each complete comparison it verifies the recorded interval against
the deterministic bootstrap using the exact 120 saved score identities.

See the [handoff incident](incidents/2026-12-30-daily-handoff.md) for
recovery checks. Preserve the original journal and earlier receipts.

## Simulated portfolios

For each frozen model, the first eligible forecast after its known history and
successive decisions at least five sessions and four hours apart bind the
forecast identity and actual decision time. A durable decision must precede
the next core open. A stop file in the daily store or its parent blocks new
decisions. The simulator replays all qualified decision segments deterministically.
The reported terminal cash includes the hypothetical cost of liquidating on
the last observed close. No liquidation instruction is sent.

The [economic simulator](autonomous-profit-shadow-v1.md) applies the existing
10,000-unit book, 20% reserve, 80% exposure target, 0.55 threshold, 10% loss
and 15% liquidation-equity drawdown stops. Compare candidate, passive and cash
books at 10 bp each way and 20 bp stress. These are assumed all-in transaction
costs including slippage. Qualified execution spreads are unavailable. A
short session below the 240-minute minimum or a late mark breaks the series.
Restart with independent capital at a subsequent eligible decision. Never join
the results across gaps. The source omits cash distributions and split corrections.

Read `shadow.accountingVersion` alongside each simulation. Current daily reports
use `economic-portfolio.v2` for all segments, including recalculations from
earlier decisions. Older daily receipts without that field retain v1 results.
The [accounting correction](incidents/2027-01-02-drift-correction.md) can change
simulated fills and costs. The simulation version affects every book digest
even when its amounts agree. Use the original runtime for exact historical
reproduction and keep the original receipts and decisions unchanged.

These diagnostics cannot pass the autonomous economic checkpoint. Its approved
source list and historical availability contract remain in force. The required
105 prospective portfolio observations, round trips, dependence tests and
multiple-comparison rules remain unchanged. No recommendation or Demo authority
follows from any diagnostic.

## Read-only replay

From the private checkout, preserve the original inventory and model directories.
The following recomputes each frozen selection from the exact input prefix and
validates the journal, without creating forecasts or decisions.

```sh
PYTHONPATH=src python3.13 -B - <<'PY'
from pathlib import Path
from tools.kibot_daily import status
from money_maker_3000.daily_research import run_daily

repo = Path.cwd()
report = run_daily(status(repo), repo / ".local/continuous-20261220/operations/daily",
                   repo / ".local/learning/skill-sessions", replay=True)
print(report["status"], report["blocked"])
PY
```

If a research attempt was interrupted before the experiment record became
durable, preserve the directory for review. Retrying a completed registration
or a partial forecast publication reuses immutable evidence. No automatic
retry may choose a different grid after observing part of a holdout.
