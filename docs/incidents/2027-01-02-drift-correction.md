# Simulated exposure corrections and delayed exits

## Impact and cause

At `0e5c8ff6`, the simulator stored a corrective reduction as an ordinary
target allocation. In a synthetic book that bought at 100, closed at 110
and reopened at 95, the opening gap erased the excess exposure. The pending
correction bought another 79.87 simulated units of notional at 10 bp.
That could change fees, exposure and comparisons with passive.
Rounding near the target could also create a spurious correction. An entry
and close at 500 followed by an open at 550 caused a sale of 160 simulated
units even though the first close was exactly on target.

Repeated breaches also replaced the time of a pending exit. In a five-bar
example with delayed close reports, each new loss postponed the sale. The
book reached terminal liquidation at 72 despite an earlier eligible open
at 75. Existing tests covered rising prices and a single promptly reported
loss. They missed reversals and overlapping delayed observations.

A later loss could also suppress a reduction before the loss was
available. A late peak could trigger a sale using information the book
had yet to receive.

## Correction and recovery

The [v2 simulator](../../src/money_maker_3000/economic_portfolio.py) checks
the opening exposure before reducing a position and expires a correction
with no excess. Both close and open checks allow for rounding relative to
the position and target. Explicit forecasts retain their allocation authority. A risk
exit keeps the earliest eligible sale time and prevents reentry. Actions
compete only at eligible opens. Each drawdown compares an earlier peak
with a later low and waits for both observations.

[Daily diagnostics](../daily-research.md#simulated-portfolios) recalculate
with v2. Preserve earlier receipts and their recorded runtime commits.
For exact reproduction, use the runtime identified by that receipt.
[Autonomous protocols](../autonomous-profit-shadow-v1.md) retain their own
accounting through interrupted trials, score revisions and replay. Preserve
v1 results as historical evidence with these limitations. Do not rewrite
decisions, combine versions as independent evidence or infer Demo readiness.
Direct journal appends and replay now enforce the same advancing input
history as registration. Changing a version or end-date field cannot
authorize a second trial on the same packet.

## Regression checks

The [portfolio tests](../../tests/test_autonomous_profit_shadow.py) cover
gaps, delayed corrections, cash and stop priority, a later positive signal,
legacy replay and mixed protocol histories. The [daily tests](../../tests/test_daily_research.py)
check the accounting marker on both initial calculation and replay.
This lesson is local to Money Maker. Keep a pending action's direction and
availability explicit when deciding what may fill at the next open.

The full suite also exposed an expired synthetic retention fixture.
The collector tests now separate the rights used in ordinary publication
tests from fixed instants before, at and after expiry. Production retention
checks and authorizations are unchanged.
