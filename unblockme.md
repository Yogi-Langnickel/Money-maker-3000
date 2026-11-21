# Current research blockers

Updated: 2026-11-22. This file describes what prevents training on the retained
private eToro datasets.

## Current status

The read-only Data candle collector verified the provider-advertised coverage
and retained both quote sides for SPY, QQQ and VAS.ASX. Each dataset passed the
offline cycle, snapshot, restore and replay checks. The [redacted readiness
report](docs/etoro-daily-readiness.md) records exact coverage, the older SPY
overlap, exchange and issuer samples, and reproduction commands.

The learning helper now finds the existing private offline configuration even
when it imports code from the separate clean `develop` checkout. To inspect one
of the new Data-route datasets, pass that instrument's private offline config
with `--config`. The default remains the existing private SPY configuration.

## What currently blocks training

The new route supplies bid and ask quote candles and documents the provider's
UTC open label. For all three instruments, the autonomous pipeline still needs
the exact quote session behind each candle, the corporate-action adjustment
rules and the time at which completed OHLC first became available for a
decision. The first-observed times record actual local receipt. The older SPY
source stays in its existing store with its original eligibility state.

After external evidence establishes the missing candle semantics, the
qualified intake can run its frozen retrospective evaluation against cash and
passive benchmarks when history is sufficient. Prospective scoring requires
new observations that arrive after a recorded forecast.

## Previous collector run

On 25 October 2026 AEDT the older collector had 1,015 SPY observations dated
2022-09-02 through 2026-10-23. Two offline passes matched and semantic replay
verified two input events with zero models, trials or shadow decisions.

Money Maker remains simulation-only. For policy, history and later stages, see
[feed collection](docs/feed-collection.md),
[autonomous research](docs/autonomous-profit-shadow-v1.md),
[research protocol](docs/continuous-research-protocol.md),
[conditional source portability](docs/strategy-portability.md) and the
[trading roadmap](docs/autonomous-trading-roadmap.md).
