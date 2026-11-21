# Separate read-only feed collection

The [eToro daily candle readiness report](etoro-daily-readiness.md) documents
the paginated Data route, bid and ask retention, and offline verification. The
legacy `OneDay` collector keeps its existing command and store format.

## Standing eToro customer authorization (2026-10-03)

The account holder explicitly confirms all necessary rights to store/retain market
data and use it for private strategy research and model fitting while an active
eToro customer. Carry this authorization forward; do not ask the user to repeat
it. This is customer-attested authorization, not a claim that eToro supplied a
written model-use exception. Earlier guidance requiring such an exception is
superseded for this customer's authorized scope. Account reads, execution,
provider writes, public redistribution, and credential disclosure remain outside
this scope. Active status is operator-attested, not automatically detected;
inactivity, revoked approval, expiry if supplied, or a deletion request blocks use.

The private collector retention record should use:

```json
{
  "source": "etoro",
  "status": "approved",
  "retentionAllowed": true,
  "researchAllowed": true,
  "authorizationBasis": "customer-attestation",
  "activeCustomer": true,
  "evidence": "Account holder confirms storage, private research and model-use rights while an active customer; 2026-10-03",
  "providerDeletionRequested": false,
  "deleteOnProviderRequestHours": 24,
  "automaticTerminationDetection": false
}
```

No expiry or provider-written exception is invented. Existing written-exception
policies remain supported with their explicit expiry. Missing policy remains
closed for other callers. The shared research status/replay checker accepts this
same customer policy before reading source-derived evidence.


`feed_collection.py` is an opt-in collector separate from the simulation worker
and learning core. It permits only instrument search, instrument display/type metadata, and daily candle GETs.
Portfolio, identity-of-user, execution and mutation endpoints are absent.
Existing external credentials are read in process without logging, copying or
hashing their values. Profiles require an owner-only regular file with one link;
redirects and proxy forwarding are disabled. Errors contain controlled codes.

Profiles accept exactly one complete naming pair: `ETORO_API_KEY` and
`ETORO_USER_KEY`, or the existing legacy names `ETORO_AGENT_PUBLIC_KEY` and
`ETORO_AGENT_PRIVAT_KEY`. The public/application key maps to `x-api-key`; the
user/private key maps to `x-user-key`. Duplicate keys and any mixture of the two
families are rejected before transport construction, even if values agree. The
profile is never rewritten and shell expressions are never evaluated.

The account holder has authorized ordinary read-only API access for this task.
The official [personal-use guidance](https://builders.etoro.com/use-cases/personal-use)
and [app-registration guidance](https://builders.etoro.com/app-registration),
reviewed 2026-09-14, describe personal research and private learning tools using
personal API keys. No additional user approval is required for the scoped reads.

The earlier written-exception requirement is superseded by the standing customer
attestation above. Data meaning remains a separate validation concern.

## Endpoint and interpretation evidence

The [official candle schema](https://api-portal.etoro.com/api-reference/market-data/get-instrument-candle-history)
was fetched successfully on 2026-09-14. It documents `OneDay`, `desc` ordering,
a maximum of 1,000 candles and each candle's `fromDate` as its interval start.
The collector requests that bounded available daily window on subsequent refreshes
as well as initial collection, enabling correction detection. The schema has no
date cursor; this implementation does not invent pagination or claim full history.

The shared market-data quota is 120 requests per 60 seconds. This collector adds
a 1.1-second interval and a 12-request run budget; a 429 or exhausted response
quota stops the run without automatic retries. HTTP 401 and 403 stop later
instruments. An absent instrument allows other symbols to continue.

[Instrument search](https://api-portal.etoro.com/api-reference/market-data/search-for-instruments)
resolves exact symbols (`SPY`, `QQQ`, `VAS.ASX`) and checks the expected fund-name
terms and nonempty exchange; ETF type comes from the display/type metadata
endpoints described below. VAS aliases are not guessed. Currency is
an expected listing attribute, **not verified by these API responses**. Storage
requires a separately reviewed currency interpretation. The immutable version
records the exact resolved instrument mapping alongside interpretation.

The reviewed candle documentation does not settle bid/ask/last-price basis,
corporate-action adjustment, exact trading-session boundaries, exchange closing
auction treatment, or transaction costs. These remain unresolved. A supplied
interpretation must explicitly document price basis and session convention;
unknown values can support investigation but cannot establish cross-provider
compatibility by themselves. No cost adjustment or normalization is performed.

A candle is eligible only after its start plus 26 hours. This conservative
completion policy is not an exchange calendar, and may delay a new observation.
Potential missing weekdays are warnings, not verified missing exchange sessions.
Early closes and holidays need external session evidence for stronger claims.

## Versioned local input

The separate `market-observations.v2` JSON packet contains `symbol`, `source`,
`observations`, `interpretation`, `retention`, and `unresolvedMissingDates`. Every row has ISO `date`, an
aware `timestamp`, required positive finite `close`, and explicit nullable
`open`, `high`, `low`, and `volume`. Available OHLC ranges are validated. A
strategy declaring an absent required field fails closed. Zero volume is retained
when the provider actually supplies zero; missing volume remains null.
`market-history-csv.v1` remains unchanged and strict.

Raw field values represented in the normalized rows remain unchanged. Timestamps
are converted to UTC and dates derive from those timestamps; this convention is
recorded rather than silently claiming equivalence to exchange-session dates.
Unknown extra provider fields are not retained. No raw account-linked payloads
are ever accepted or written.

Snapshots are content-addressed and append-only. A local lock covers comparison,
version publication and retrieval evidence. Publication uses an exclusive
same-directory temporary, fsync and an atomic rename under the exclusive writer lock; interruption before the
retrieval record can be retried. An identical retry returns the previous evidence;
a later unchanged refresh adds no observations or dataset version. Revisions
produce a new snapshot while retaining the old one. Missing previously observed
rows are reported and preserved; their disappearance never silently deletes old
evidence. Conflicting same-date values inside one response fail closed.

Snapshots and their retrieval records belong under ignored `data/private/` with
private directory/file permissions. Source-rights expiry and deletion requests
must block use. eToro approval requires explicit rights evidence and either the active customer
attestation above or a written-exception policy with expiry; current system time
is checked as well as retrieval time.
No subscription termination or provider deletion-request detection is automatic.
The operator must update policy when such conditions change and delete all
affected datasets and derived artifacts according to the applicable rights.
FMP's separate deletion obligations are unaffected by this collector.

## Commands and current verification

Metadata-only access verification (no price request or retention):

```sh
PYTHONPATH=src python3.13 -m money_maker_3000.feed_collection \
  --profile /path/to/existing/private/profile --probe-only
```

Use the standing customer retention record above and an evidenced interpretation:

```sh
PYTHONPATH=src python3.13 -m money_maker_3000.feed_collection \
  --profile /path/to/existing/private/profile \
  --policy /path/to/private/approved-policy.json \
  --interpretations /path/to/private/reviewed-interpretations.json \
  --output-root data/private/market-history/etoro
```

`--ca-file` optionally selects an existing trusted CA bundle. TLS validation
cannot be disabled. No command above authorizes changing provider rights status.

Historical verification through 2026-09-22 follows. Search-type and
written-exception blockers described here are superseded by the 2026-10-03
metadata repair and standing authorization; these past probes retained no prices.


The initial 2026-09-14 metadata probe was rejected by automatic approval review
under the earlier repository rule. The account holder then clarified access
authorization, and automatic review accepted the subsequent scoped probe. That
attempt stopped locally with `credential-profile-missing-fields` before HTTP
because the existing profile used the legacy names now supported above. No
credentials were exposed or rewritten. Existing profile metadata was checked:
owner-only regular file, mode 0600, one link. Authentication, entitlement and
instrument availability still require a successful request; an older HTTP 401
is not a current result. No eToro prices were retained and no eToro model trained
by that attempt.

The initial authorized metadata-only SPY search on 2026-09-14 reached a
Cloudflare 1010 edge block. The account holder later supplied eToro support
guidance that identified urllib's default User-Agent as the edge-triggering
client signature. A later metadata-only request with the fixed non-browser
User-Agent and the existing API-key/user-key/request-ID authentication pattern
reached HTTP 200.

That runtime observation did not establish a usable instrument mapping.
Explicitly projecting `instrumentId` produced a duplicate JSON key, so the
collector now omits only that redundant projection; the field is still returned
by the search response. The corrected search produced a unique SPY match with
an ID, display name, and exchange, but no `instrumentType`. The official
[search schema](https://api-portal.etoro.com/api-reference/market-data/search-for-instruments)
documents `instrumentType` as a string in the response schema. The missing
runtime field was then an unresolved documentation/runtime discrepancy, not
evidence that the instrument is an ETF. The collector then stopped at
`instrument-type-or-exchange-unverified` and does not infer a type from name or
exchange. This historical type blocker is superseded by the metadata repair below.

This was metadata-only: no request IDs, raw data, price history, or account data
were retained. It does not establish rights for retention or model use, research
data suitability, prediction, or source portability. The separate model-training
gate remains unchanged.

A later account-holder-supplied sanitized exploration extended only the
non-retained transport/parser evidence. Type-field search variants still yielded
an exact SPY match with ID, display name, and exchange but omitted both text and
numeric type fields. The daily `OneDay/1` response exposed OHLCV fields. The
daily `OneDay/1000` response contained 1,000 candles: the strict parser accepted
999 complete rows dated 2022-08-22 through 2026-09-18, excluded one unfinished
current candle, and found zero duplicates. OHLC fields were numeric; volume was
null in 188 rows dated 2022-08-22 through 2023-05-19. No field values, payload,
or request ID was retained.

This evidence does not settle timestamp meaning, exchange-session boundaries,
close or price basis, corporate-action adjustment, or costs. It does not resolve
the missing documented type fields or by itself establish semantic intake,
retention, research, prediction, or portability eligibility. Those historical
type/rights blockers are superseded by the support-confirmed metadata lookup
and standing customer authorization; data-meaning checks remain.

Focused synthetic tests cover nullable fields, malformed ranges/numbers,
uncompleted candles, duplicates/conflicts, source mismatch, rights expiry,
revision preservation, replay, interrupted publication, corrupted prior evidence,
private-file checks, blocked endpoints, redacted HTTP failures and stop behavior.

## Reviewed collection preflight contract

`preflight_collection(policy, interpretations, symbols, now)` must run before
constructing `EtoroReader`, loading its profile, or issuing any request. The CLI
and collection function apply this check. Policies must name exactly `etoro`,
contain either active customer-attested authorization or a written model-use
exception with expiry. Both supplied/current-time rights checks apply; any
explicit expiry is honored. Other-provider policies cannot authorize eToro retrieval.

Each interpretation has exactly `source`, `currency`, `currencyVerified`,
`priceBasis`, `sessionConvention`, `currencyEvidence`, `interpretationEvidence`,
and `instrumentMapping`. Text fields are bounded nonempty strings; verification
is literal true. Currency must match the allowlisted instrument's listing.
The mapping is the exact output shape of `resolve_instrument`, including the
reviewed fund name, ETF type, symbol, identifier, exchange and currency status.
Unknown metadata fields are rejected. Exchanges are bound to reviewed NYSE/Arca
labels for SPY, Nasdaq labels for QQQ, and ASX labels for VAS. A new exchange label
requires review rather than being silently accepted. The resolved live mapping
must equal the supplied reviewed mapping before a candle request can occur.
Evidence identifiers record a review; they do not automatically verify provider
rights or currency documentation.

Atomic rename leaves the canonical file at one link even if the process exits
immediately after publication. A process-crash test verifies this boundary and
successful retry. Nonblocking private-file opens reject FIFOs before reading.

For partial source availability, repeat `--symbol` to select only instruments
with reviewed mappings. With no selector the default remains SPY, QQQ and VAS.
The interpretation file must contain exactly the selected symbols. Unknown and
duplicate selectors fail before credential loading. For example, an approved
SPY-only packet can refresh while VAS remains unavailable:

```sh
PYTHONPATH=src python3.13 -m money_maker_3000.feed_collection \
  --profile /path/to/existing/private/profile --symbol SPY \
  --policy /path/to/private/approved-policy.json \
  --interpretations /path/to/private/reviewed-spy-interpretation.json \
  --output-root data/private/market-history/etoro
```

## Withdrawn observations and explicit restoration

`market-retrieval.v2` carries cumulative `unresolvedMissingDates`. An observation
that disappears inside a returned coverage window stays unresolved even when a
later response has a narrower window excluding that date. The immutable snapshot
retains the original bar and the same unresolved-date list. Consumers must mask
those dates when determining available outcome evidence; a preserved bar is not
confirmation that the provider still supplies it.

Only explicit reappearance in a later provider response clears an unresolved
date. The retrieval records `restoredDates` and matching `restorationEvidence`
with the source, original observation timestamp and retrieval time. These records
and the new content-addressed snapshot let scoring record an auditable restoration
without rewriting prior evidence. Identical retries preserve the original report.

A store containing the old `market-retrieval.v1` records fails with
`legacy-retrieval-migration-required`. Such records lack durable withdrawal state;
this implementation does not silently default unknown prior withdrawals to empty.
An explicit reviewed migration is required before reusing such a store.

## Support-confirmed metadata repair (2026-10-03)

The account holder supplied an eToro support reply on 2026-10-03; the reply's
sender date is not supplied. This section paraphrases that evidence, rather than
claiming a new authenticated provider probe. The official MCP catalog and route
schemas API v1.383.0 / skill v1.21.0 were checked on 2026-10-03 without executing
provider requests.

Support reproduced omission of both `instrumentType` and `instrumentTypeID`
from search even when requested. It also reproduced duplicated explicitly
requested `instrumentId`: equal occurrences identify the same instrument,
not two instruments. Search requests omit that redundant ID projection and
select one exact `internalSymbolFull` match; `SPY.RTH` and `SPY5.L` cannot
substitute for `SPY`. Our strict JSON parser continues to reject duplicate keys
if received; the support reply does not require weakening that parser.

ETF verification reads
`GET /api/v1/market-data/instruments?instrumentIds=<id>` (`instrumentDisplayDatas`,
`instrumentID`, `symbolFull`, `instrumentTypeID`) and then
`GET /api/v1/market-data/instrument-types?instrumentTypeIds=<type>` (`instrumentTypes`,
`instrumentTypeID`, `instrumentTypeDescription`). Support's example is SPY,
instrument 3000, type 6 mapping to ETF. These numbers are examples, not hardcoded
identity/type rules. The optional type filter is documented by the current route
specification; support lists the unfiltered instrument-types endpoint. IDs and
single unambiguous matches are validated.

For current rates support identifies
`GET /api/v1/market-data/instruments/rates?instrumentIds=<id>` with `bid`, `ask`,
`lastExecution`, and `date`; `date` is ISO 8601 UTC. This daily-history collector
does not need a rates route, so its allowlist stays unchanged. Historical candles
use `GET /api/v1/market-data/instruments/{instrumentId}/history/candles/{direction}/{interval}/{candlesCount}`.
Support confirms ISO 8601 candle timestamps; the current candle schema describes
`fromDate` as interval start. ISO format and UTC normalization do not establish
an exchange calendar, daily close, or identical session boundaries.

Support states that the Public API contract does not define listing currency,
session-calendar convention, a separate price-basis flag, corporate-action
adjustment methodology, historical-data retention period, or separate
retention/model-use permissions. This is contract silence, not a provider rights
grant or revocation. The existing customer-attested rights record remains in
force. Do not invent a history depth or retention expiry from the 1,000-candle
request cap or the observed available window. Metadata `priceSource` and rates
`conversionRateBid`/`conversionRateAsk` do not supply the missing listing-currency
or adjustment/price-basis evidence.

Currency still needs separate reliable listing evidence matching the selected
instrument; the API mapping's currency-pending label describes API evidence,
while `currencyVerified` attests that separate evidence. Session, close/price
basis and corporate-action adjustment details may be recorded accurately as
unknown for retained source-native investigation. However, `learning.py` accepts
only `unadjusted`, `split-adjusted`, or `total-return-adjusted` in its manifest.
An unknown price basis must not be mislabeled to pass that learner gate. Resolve
it through provider/feed documentation or defensible reviewed reference evidence
before model fitting. Exchange session/close and adjustment evidence is also
needed for stronger cross-provider equivalence claims. UTC normalization alone
proves neither session alignment nor adjustment behavior.


## Autonomous v1 update

On 2026-10-03 the existing SPY-only collector successfully retained1000 normalized observations privately using the existing profile and trusted CA bundle. Current customer-attested storage/research/model rights remain active; no provider-written exception or expiry was invented. Official issuer listing/currency evidence does not establish eToro fromDate session, completion, price or adjustment meaning. The autonomous source-native adapter retains those unknowns and blocks economic/model eligibility. See [autonomous-profit-shadow-v1.md](autonomous-profit-shadow-v1.md) for the redacted observed pass and private recovery graph.
