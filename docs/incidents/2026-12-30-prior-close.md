# Verification of the first H2 and H3 outcome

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
