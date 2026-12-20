# Continuous research operations (2026-12-20)

Resolve the current `refs/heads/develop` checkout with
`git worktree list --porcelain` every time. Verify its HEAD against the local
branch and inspect its status. The October checkout location is historical.

- [Kibot daily intake](kibot-daily.md) covers first versions and frozen studies.
- [Daily research](daily-research.md) covers forecasts and simulation replay.
- [Melbourne morning workflow](research-morning.md) covers dispatch and recovery.
- [SPY evidence](spy-evidence.md) covers quote and candle qualification.
- [Operations log](memory/operations.md) records the source and timing rules.

# CI portability and completion evidence (2026-10-25)

Research tests use a canonicalized system temporary base so private EvidenceStore
checks work without a macOS-specific directory or symlink ancestors. Published
completion requires the exact `develop` SHA's successful Ubuntu CI matrix;
`.github/closeout-ci.json` declares the automatic workspace closeout gate. Local
test counts and remote-SHA equality alone do not establish remote CI success.
See [the incident review](incidents/2026-10-25-linux-ci-portability.md).

# Autonomous economic and shadow research (2026-10-03)

See [autonomous-profit-shadow-v1.md](autonomous-profit-shadow-v1.md) for the complete frozen pipeline, private schemas, fixed prospective comparison, lifetime alpha allocation, recovery and observed-input limitations. New modules autonomous_research/economic_portfolio/shadow_portfolio/autonomous_recovery/autonomous_cli retain stdlib-only offline simulations and collector isolation. Explicit autonomous-cycle configuration may invoke only the existing separate permitted read-only collector; status/replay/snapshot/restore never load credentials. Source-native unknown semantics are retained under current rights but do not qualify economic/model research. No provider balances size capital.

The 2026-10-03 SPY pass retained 1,000 private observations. Economics
remained unevaluated because candle timing, session, price, adjustment and
availability conventions were unresolved. Preserve the ignored archives in
`data/etoro-autonomous-v1` and `.local/autonomous-profit-shadow-v1` during
worktree cleanup. See [the incident](incidents/autonomous-profit-shadow-correctness.md)
and [review](reviews/autonomous-profit-shadow-v1.md).

Both independent personas approved immutable v2 after all required corrections;
developer and coordinator independently passed 389 tests, compileall,
contract-manifest and fixture-provenance checks. Fixed prospective membership,
outcome horizon and original comparison identity survive withdrawal/restoration;
own model protocol governs incumbent cadence. Read-only recovery validates
verified producer publication remnants without deleting them; exclusive retry
repairs those remnants and rejects arbitrary hardlinks. Statistical finite-sample
assumptions and unverified observed feed meanings remain explicit constraints.
The October preservation instructions were specific to that branch and its
then-current changes. Check current Git state before any integration.

# Money-maker-3000 Agent Memory

- 2026-10-03 support clarification: search type fields may be omitted; use exact
  provider symbols and instruments -> instrumentTypeID -> instrument-types.
  Equal duplicate instrumentId keys identify one instrument; omit that redundant
  search projection and retain strict parsing. Rates date is ISO 8601 UTC; candle
  fromDate is ISO 8601 interval start, not exchange-session proof. API contract
  silence on currency/session/price basis/adjustments/history retention/model-use
  permissions does not revoke standing customer-attested rights. No rates route
  or new provider call was added. See `docs/feed-collection.md` support record.

- 2026-10-03 research consolidation: six retained offline research commits are
  reviewed together with current collector rights. Source withdrawal/restoration,
  semantic replay and sealed portability checks remain fail closed. Local-only
  hypothesis and signal-toolkit commands produce labelled simulated diagnostics;
  no provider/credential/account/execution path is introduced. RSI/ATR labels
  explicitly describe simple averages. Numeric overflow and adjustment mismatch
  reject cleanly; failed input artifacts retain safe scope only, with no rejected
  dataset hash. See `docs/reviews/2026-10-03-research-consolidation.md`.

- 2026-10-03: The customer confirms all rights needed for eToro storage/retention,
  private strategy research and model use while active. Carry forward without
  repeated permission requests. Use explicit customer-attestation retention policy
  with activeCustomer true; do not invent written provider exception or expiry.
  See `docs/feed-collection.md` for the record, metadata repair and remaining
  currency/learner price-basis/portability constraints. Historical closed-rights
  notes are superseded for this customer. Account/execution/write boundaries stay.

Status: active
Created: 2026-05-15
Updated: 2026-12-20

## Current Truth

- Money-maker-3000 is now a Python-first simulation worker core under
  `src/money_maker_3000/`; the previous Node runtime scaffold is retired.
- The worker does not call eToro, load credentials, preview orders, place demo
  orders, place live orders, or expose execution routes.
- Use only registered strategies and allowed parameters. Risk gates must
  fail closed. Size simulations from internal allocation, never provider
  balances. See [worker details](memory/worker-details.md) for the registry,
  risk limits, data contracts, ledgers, leases and reconciliation.
- Do not report real PnL, win rate, drawdown, Sharpe ratio, execution quality,
  or profitability claims.

## Commands

- `PYTHONPYCACHEPREFIX=.pycache python3.13 -m compileall src tests`: compile the
  Python package and tests.
- `PYTHONPATH=src python3.13 -m unittest discover tests`: run the unittest suite.
- See [offline CLI examples](memory/worker-details.md#offline-cli-examples).
- `PYTHONPATH=src python3.13 -m money_maker_3000.contract_manifest --check`:
  verify the committed dashboard contract artifact matches `contracts.py`.
- `PYTHONPATH=src python3.13 -m money_maker_3000.fixture_provenance --check`:
  verify every committed market-history CSV and the generated provenance
  artifact match the canonical inventory.

## Performance And Context Notes

- Use standard library only unless a dependency is already present and reviewed.
- Keep CSV parsing streaming and reducer summaries single-pass.
- Keep cadence low-frequency only; current minimum evaluation interval is 240
  minutes.
- Period diagnostics may materialize the already parsed fixture bars within the
  `maxFixtureRows` cap to compute dashboard windows; do not use that as
  permission to persist or load account-linked data.
- Synthetic backtest run IDs, run-level correlation IDs, and nested
  `tradeLogEntry.correlationId` values include the same deterministic scenario
  suffix so generated ledger records can be appended without manual identity
  mutation. Ledger appends also hold the writer lock through duplicate identity
  checks to keep repeated worker attempts idempotent.
- Treat future provider rate limits as a budgeted resource before enabling any
  adapter.
- Treat local lease authorization as a snapshot. Future side effects must
  atomically recheck identity, epoch, fence, expiry, and kill switch while
  holding the stable lock. Do not use the local file as a multi-host
  coordination store.
- Keep local ledgers, generated reports, profiles, caches, and provider-like
  fixtures ignored.
- Use `.contextignore` to avoid loading generated ledgers, profiles, caches,
  reports, and build output during agent context retrieval.

## Read Next

- `docs/continuous-research-protocol.md` for the current frozen research cycle,
  immutable forward journal, source portability, collector rights gates, and
  private retention boundaries; `docs/reviews/continuous-research-v1.md` records
  the reviewed delivery checks.

- `docs/incidents/provider-http-classification.md` for the corrected distinction
  between a bounded Cloudflare 403 transport classification and unproven account
  entitlement. API access authorization, transport acceptance, and model-use or
  retention approval are separate gates. Collector timestamps normalize to UTC
  without retaining the original provider offset/string, so no eToro semantic
  portability finding is supported before future provenance.

- `AGENTS.md` for hard safety rules and validation commands.
- `docs/architecture.md` for Python module boundaries, allocation/risk,
  backtest, and ledger shape.
- `docs/provider-boundary-decisions.md` before provider, storage, portfolio,
  reconciliation, or execution work.
- `docs/bot-control-and-strategy-overview.md` for the simulation-only control
  model and predefined strategy catalog.
- `unblockme.md` before provider, git remote, or execution work.
