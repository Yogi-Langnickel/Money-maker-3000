# Missing daily recheck over the Christmas closure

## Impact and cause

The scheduled 20:15 New York queries for 21–24 December 2026 each returned
SPY and QQQ history through the previous session. The first three gaps
filled at the next US pre-open check. As of 25 December Melbourne, both
24 December rows remained missing. No forecast deadline had been lost.
The responses leave the publication time uncertain.

At `61d08a0` the dispatcher required the 09:15 Melbourne preflight to fall
within six hours of the 20:00 New York volume cutoff. The first eligible
morning after the 24 December early close falls 21 hours and 15 minutes
past that cutoff. The next regular US pre-open check falls on 29 December
Melbourne. Tests covered slot selection and daylight saving changes but
did not exercise collection across a multi-day market closure.

## Correction and verification

The [preflight](../research-morning.md#weekend-and-holiday-preflight) now
checks the latest session against the validated archive until the next
scheduled open. It preserves the existing collector budget and the 09:30
offline run. The [dispatcher tests](../../tests/test_research_morning.py)
cover holiday retries, fresh and incomplete pairs, repeat dispatch, calendar
limits, invalid evidence, suspension, stop and delayed replay. Review also
identified a clock rollback that could dispatch early or leave a receipt
with impossible times. Tests now cover rollback before dispatch, during
replay and before publication, including a retry with the clock restored.

An offline 26 December 09:15:01 Melbourne simulation used the validated
24 December gap and a mock collector. The original code
made zero calls. The correction made one call and none on repeat dispatch.
This exercise supplies no market observations. Verify the installed version
and actual private receipts before claiming a scheduled recovery.

This learning is local to Money Maker’s Kibot calendar and morning workflow.
It requires no change to other projects.
