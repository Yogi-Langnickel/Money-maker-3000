# Partial daily intake before the US open

## Impact and cause

On 29 December 2026 at 08:15 New York the scheduled check received QQQ
through 28 December while SPY still ended on 24 December. QQQ advanced
and the overall receipt correctly recorded a blocked dispatch. A separate
manual check at 08:47 received SPY through 28 December and an older QQQ
response. The first valid QQQ row stayed in place. No deadline was lost.
Nothing about these receipt times establishes the exact publication time.

At `cde9d67` a completed 08:15 receipt consumed the only remaining collection
slot before the open. The holiday preflight tests covered a longer gap but
missed staggered arrivals in this final window. The last complete cycle
also omitted activity in a partially successful dispatch.

## Correction and verification

The [opt-in retry](../research-morning.md#final-pre-open-retry) gives the
dispatcher one more opportunity at 09:00 New York. A durable attempt claim
bounds collection on late wake or interruption. The daily coordinator can
resume with valid rows already present. The original receipt stays intact
and per-fund counts distinguish partial work from a complete cycle.

In an isolated dispatcher reproduction with a simulated missing SPY row,
the baseline made zero further collection calls at 09:00 and 09:01. The
correction made one at 09:00 and none on repeat. [Regression tests](../../tests/test_research_morning.py)
cover mixed arrivals, crash recovery, cooldown, late and coalesced wakes,
stops, clock changes, enrollment and missed slots. Verify installation and
actual scheduled receipts separately. These checks supply no market data.

Review reproduced an intermediate clock step from 09:00:30 to 09:00:10.
Comparing each reading only to the slot start let a dispatch appear complete.
Checks now compare successive readings across the entire tick. Review also
found a reporting gap after the 09:15 retry cutoff. An absent retry receipt
is now visible as missed at that instant. The older slots retain their
24-hour grace period.

This learning is local to the Money Maker intake clock and archive protocol.
