# Verification of historical closes in the frozen studies

## Impact and cause

The [frozen study](../kibot-daily.md#frozen-comparisons) needs verified
regular-session closes on 27 November 2026. A source recheck raised
unresolved questions about both funds on that early close. The scheduled
receipt inventory starts on 30 November. At `47a9c9a`, checks covered all
60 scheduled deliveries but skipped qualification of the preceding bars
in the historical seed. Tests assumed that a present seed bar was valid.
No actual H2 or H3 statistic had been recorded when this was identified.

With 60 generated deliveries, a missing prior bar caused a lookup error.
An unverified bar reached the statistics function even without a receipt.
The same reproduction now observes until the existing deadline and
withholds both comparisons if either required prior close remains unresolved.

## Recovery and verification

Keep both original inputs and corrections. No scheduled refresh, receipt,
file deletion or date substitution clears the hold. Any release requires a
reviewed code change tied to evidence for the exact frozen versions of both
funds before the deadline. Preserve a withheld decision on replay. If a
conflicting score exists, preserve the file, flag it for review and suppress
its results. Continue independent observation collection. Check dependencies
on disputed inputs before interpreting any other study.

[Generated tests](../../tests/test_forward_studies.py) cover full delivery,
missing prior bars, late receipts, the exact deadline, immutable replay and
independent origin binding. Tests for an eligible inventory isolate the
date-specific hold using a mock. This incident is local to Money Maker's
frozen prior-session requirement.

## Exposure in H6 and H7

A later history recheck identified three disputed closes per fund in the
first H6 window. In the frozen schedule beginning on 21 December 2026,
the first origin has the following session lags.

| Close | Lag | H6 origins | H7 origins |
| --- | ---: | --- | --- |
| 28 November 2025 | 266 | 1–2 | None |
| 24 December 2025 | 248 | 1–5 | None |
| 27 November 2026 | 16 | 1–52 | 23 |

Each step adds five sessions. H6 uses all 273 closes through the origin,
including lag 272. H7 uses the origin and lag 126 only. H8 uses later
closes for its down-day test. Its volume history and overnight rebuild
requirement remain separate. The counts measure exposure to an unresolved
input. They do not establish a change in a group or outcome.

At `28fb455`, a generated extension and 60 complete synthetic records
allowed both H6 and H7 to score despite those dependencies. Replay could
also return a conflicting sealed score. The original tests covered late
receipts but never combined a complete inventory with an unresolved seed
close. No eligible live endpoint had elapsed.

[The scorer](../../tools/forward_studies.py) now maps disputed closes to
the scheduled origins for each fund. Review the exact frozen versions
before clearing any date. If a required close remains unresolved at the
fixed deadline, withhold that hypothesis without computing its outcomes.
A newer download or missing row cannot lift a hold. Preserve a prior
withheld decision. Suppress any conflicting scorecard and investigate the
original file without overwriting it. On replay, verify the deadline,
maturity inventory, volume eligibility, group counts and permitted score
fields before returning any results. A partial or withheld label alone
cannot authorize a stored statistic. The generated tests cover the lag
boundaries, complete inventory, deadline, immutable replay, premature
volume results and separation of an independent volume comparison. This safeguard is specific to the
frozen Money Maker studies.
