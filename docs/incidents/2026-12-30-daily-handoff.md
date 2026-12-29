# Daily model handoff reporting

## Impact and cause

At `77b1878d`, two generated histories each supplied 60 matched outcomes
for both challengers. The first handoff reported the new models alongside
the preceding experiment's completed comparisons. A retry reported zero
matched outcomes for each new challenger. Replay omitted both pending
comparisons. On the rising path, the predecessor replaced its incumbent,
so the displayed decision also changed on retry.

The coordinator changed the active experiment and reference ID during
registration but carried the previous disposition and comparisons forward
in memory. Replay counted only published checkpoints and identified each
challenger by its position in that filtered list. A missing first comparison
could shift the second result to the wrong model. The earlier test forced
completion and checked the successor ID without a persisted checkpoint.

Independent review also found that a changed interval with a new content
digest and a consistent verdict could pass the structural checks. A false
supported verdict could cause the recovery routine to write an unwarranted
replacement. The daily reader now checks the interval against the bound
paired scores before reference repair and on replay.

## Recovery and regression coverage

Read the [active and predecessor summaries](../daily-research.md#reading-a-model-handoff)
from the same journal. Preserve old receipts as observed. If the selected
reference, imported model, training provenance or completed comparison
cannot be verified, retain the journal for review. Do not manufacture a
missing comparison or change a recorded forecast.

The [daily tests](../../tests/test_daily_research.py) generate 60 forecast
dates per path and exercise real scoring and fixed comparisons. They check
retention, replacement, retry, replay, subsequent progress and incomplete
or inconsistent evidence. Rehashed false verdicts and reordered score IDs
must fail before a new reference is written. The trials provide software evidence
only. This finding concerns Money Maker's daily coordinator and its private
report consumers.
