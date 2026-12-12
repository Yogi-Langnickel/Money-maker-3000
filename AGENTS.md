# Money-maker-3000 Agent Instructions

Money-maker-3000 is a Python-first, simulation-only trading-bot worker core.
Treat all work as financial and security-sensitive.

## Rules

- Work on scoped branches. Completed deliverables target `develop`; `master` is
  release/promotion only and needs explicit user approval.
- Before substantial or high-risk work is merged into `develop`, run two
  persona review iterations with relevant reviewers, address required feedback,
  and classify any remaining feedback with rationale.
- Do not add live trading, live eToro API calls, account mutation, credential
  loading, order previews, execution routes, or provider mutation endpoints.
- Keep all behavior simulation-first. Demo execution remains disabled until a
  separate review explicitly approves it.
- Never commit API keys, user keys, OAuth tokens, account identifiers,
  portfolio exports, screenshots, balances, statements, holdings, position IDs,
  order IDs, transaction history, raw provider payloads, or production `.env`
  files.
- Internal bot allocation must stay separate from provider/demo balances.
  Provider/demo balances are read-only reconciliation inputs only and must
  never size orders or budgets.
- Risk gates must fail closed before any strategy output can become an order
  intent when allocation, provider state, reconciliation, data freshness,
  strategy version/instrument, or risk policy is missing or invalid.
- Do not implement high-frequency trading, scalping, martingale/grid systems,
  social/news-driven orders, copy trading, shorts, leverage above 1, CFDs,
  options, derivatives, or crypto.
- Strategies must come from the predefined registry. Do not allow arbitrary
  browser-uploaded or operator-provided code.
- Market and news context is context only; it must not directly create orders
  or recommendations.
- Audit and ledger records must be append-only at the application layer,
  redacted, synthetic, and free of account-linked provider data.
- Backtest output is diagnostics only. Do not report real PnL, win rate,
  Sharpe ratio, drawdown, execution quality, or profitability claims.
- Use the Python standard library unless a dependency is already present and
  explicitly justified. Avoid network.

## Validation

Run these after changing worker contracts, strategy logic, risk policy,
backtest behavior, market-history parsing, ledger output, or docs examples:

```sh
PYTHONPYCACHEPREFIX=.pycache python3.13 -m compileall src tests
PYTHONPATH=src python3.13 -m unittest discover tests
PYTHONPATH=src python3.13 -m money_maker_3000.contract_manifest --check
PYTHONPATH=src python3.13 -m money_maker_3000.fixture_provenance --check
```

Before reporting published `develop` delivery complete, verify the live remote
SHA and its completed, successful GitHub Actions push run for
`.github/workflows/ci.yml`. All three declared Ubuntu jobs (`Python 3.11`,
`Python 3.12`, `Python 3.13`) must succeed. Missing, pending, failed, cancelled or
unknown CI evidence blocks completion. A local test pass or successful push does
not satisfy this gate.

The canonical workspace closeout reads `.github/closeout-ci.json` from the
validated committed `develop` SHA and automatically enforces that workflow,
branch, event and job set, including linked worktrees. No optional CI flag is
needed. Report the run URL, exact SHA and matrix results separately from local
validation. See [the portability incident review](docs/incidents/2026-10-25-linux-ci-portability.md).

## Memory

Read `docs/agent-memory.md` for the compact current implementation state,
performance constraints, and context-retrieval notes.

## Scoped research collector authorization (2026-09-14)

The user's Continuous Strategy Research and Forward Evaluation v1 goal explicitly
permits a **separate read-only collection component** to use existing external
credentials and retrieve instrument metadata/completed market observations. This
narrow exception applies only to `feed_collection.py` and explicitly requested
collector commands. The simulation worker and learning core remain offline and
must never load credentials or access provider endpoints.

Only market instrument lookup and historical daily candle GET endpoints are
within this exception. Account data, portfolios, account mutation, order previews,
demo/live orders, execution endpoints and all provider writes remain prohibited.
No credential values may be printed, copied, hashed into evidence, or committed.
Provider rights, expiry, retention and feed-interpretation gates must pass before
research data is retained or used. Status and offline replay never load credentials.

The attempted metadata-only probe on 2026-09-14 was rejected by automatic approval
review under the earlier unconditional rule. The account holder subsequently
clarified ordinary API access authorization and automatic review accepted the
scoped metadata probe, resolving that approval conflict. No further user approval
is required for these authorized read-only calls. This does not waive provider
model-use terms or change the existing research-training gate.

## Scoped SPY intraday candidate collector authorization (2026-12-12)

The user selected eToro as the read-only source for the recurring offline SPY
one-minute and fifteen-minute research goal. The separate opt-in
`etoro_spy_intraday_capture` command may use the existing private eToro
market-read profile after the retention preflight, solely for authenticated
GET requests to these exact no-query routes:

- `/market-data/instruments/3000/history/candles/desc/OneMinute/1000`
- `/market-data/instruments/3000/history/candles/desc/FifteenMinutes/160`

This exception allows candidate observations in a separate private archive.
Source price, availability, adjustment and finality must be qualified before
learner intake. The worker, offline learner and replay remain credential-free.
The command does not authorize account reads, account changes, order preview,
execution, other providers or routes, credential changes, or a live schedule.

## Workspace Agent Bootstrap

This project participates in the Coding workspace orchestration policy.
Read `/Users/yogi/Coding/AGENTS.md` to resolve the accepted local `develop`
version of `codex-workspace-orchestration/AGENTS.md` and its compact workspace
memory, then apply this file and task-relevant project memory and skills.
Do not treat the branch occupying the named orchestration directory as accepted
policy without verifying its Git identity and selected authority.

Preserve the assigned role: the main assistant coordinates and delegates;
a named developer mutates only its explicitly assigned authorized surface;
a reviewer stays read-only. Opening workspace instructions does not change a
worker's role. The handoff must supply the checkout, baseline, file scope,
relevant context paths, delivery authority, validation, and stop conditions.

For a linked or relocated checkout, use `git rev-parse --git-common-dir` to
identify the primary repository and workspace. If the workspace adapter or
required context is unavailable, report that gap to the parent/user before
dependent changes. Never guess missing policy or broaden your own authority.

## Standing customer rights clarification (2026-10-03)

The account holder confirms all necessary eToro market-data storage/retention,
private strategy research and model-use rights while an active customer. Carry
this authorization forward without asking them to repeat it. Record it as
customer-attestation, not a provider-written exception; no expiry is invented.
See `docs/feed-collection.md`. Inactive/revoked rights or provider deletion requests
block use. The separate collector-only API scope and simulation/account/execution
boundaries above remain in force. Data interpretation must remain evidence-based.

The eToro support reply supplied 2026-10-03 confirms reliable instrument type
lookup through instruments/type metadata and exact `internalSymbolFull` identity.
It leaves listing currency, sessions, price basis, adjustments, retention duration
and separate model-use permissions undefined in the API contract. Preserve the
customer attestation above; do not treat that contract silence as revocation or
invent feed semantics. See the support record in `docs/feed-collection.md`.
