# Melbourne morning research

Use a logged-in macOS user session with the system timezone set to
`Australia/Melbourne`. One private LaunchAgent owns this dispatcher. Keep the
separate eToro collector, quote experiments and existing jobs intact.

## Daily schedule

| Local clock | Action |
| --- | --- |
| 09:15 Melbourne | Check whether a newly closed daily vintage is available. Do not request unfinished rows. |
| 09:30 Melbourne | Validate archived SPY candidates, run approved intraday intake when configured, and run the offline daily coordinator and studies. |
| 20:15 New York on core session dates | Acquire both daily histories after the vendor window and process the resulting evidence. |
| 08:15 New York before scheduled opens | Recheck publication, corrections and outstanding forecasts before the open. |

The dispatcher maps the two US windows onto 10:15, 11:15 or 12:15 and 22:15,
23:15 or 00:15 in Melbourne. The calendar and timezone guards choose the
applicable slots. An initial load or wake can recover the latest due morning
and current provider window. The receipt shows dispatch origin, actual start,
delay and whether the target predates enrollment. Count only observed scheduled
runs as on-time operational evidence. Missed slots remain visible.

Use a private reviewed runtime copied from the verified Git commit, with the
interpreter in isolated mode and every source file verified against the pinned
manifest before dispatch. Keep the private launch configuration and rollback
copy under `.local/continuous-20261220/operations/`. The staged command passes
`--tick`, the absolute repository root and the verified runtime SHA. Collection
runs only in a separate process with a cleared environment. It uses bounded
guest access. The worker never opens an eToro credential profile. Rollback
unloads only this label and removes only the byte-matched installed plist,
preserving the staged copy, runtime and all evidence.

A read-only status check accepts an interrupted publication only when the
remaining temporary link is the exact matching producer inode. The next
serialized dispatch repairs that link after validating the record. Other
hardlinks block the run. The dispatcher holds the intake reader lock through
daily journal publication, then releases it before invoking the studies.

## Status and recovery

```sh
PYTHONPATH=src python3.13 -B -m tools.research_morning --repo "$PWD" --status
```

Inspect the named private receipts under `operations/receipts/`. Each includes
lane-specific results and failures. The latest summary includes elapsed slots
without receipts, outstanding dispatches and both stop indicators.

- `waiting-for-vendor-completion` reports the next eligible check and, where
  available, the prior [daily research](daily-research.md) replay. The US
  regular close precedes the vendor volume cutoff. Never label a partial
  daily row complete at the Melbourne deadline.
- `unqualified` retains original-calendar candidate counts and coverage.
  Coherent gaps and native OHLC mismatches are reported per exact receipt.
  These versions never enter training. Digest, identity and calendar drift
  block the lane. A later complete version can still be evaluated.
  Only supply `--approved-intraday-config` after independent qualification,
  publication and [inbox validation](intraday-morning-learning.md). The default
  schedule leaves it absent. Candidate files cannot train a model directly.
- `blocked` or `partial` calls for inspection of each reported reason. Preserve
  failures, including prior versions. A failed study does not disable the
  other research paths. New slots retry without rewriting old receipts.
- A `STOP` file under the operations directory blocks dispatch. A `STOP` in
  its `daily` subdirectory suspends new daily simulation decisions. Verify
  the cause before explicitly clearing a stop. Retain every completed receipt
  and investigate interrupted experiments before allowing another fit.

Supply an approved calendar extension before coverage ends. A scheduled trigger,
successful process exit or replay is insufficient proof of qualified input,
forward scoring or economic readiness.
