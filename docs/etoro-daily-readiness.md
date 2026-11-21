# eToro daily candle readiness

## Observed run

On 22 November 2026 AEDT, the private collector fetched the full advertised 1d
range for each instrument. Both sides matched the advertised counts and first
and last timestamps. Coverage remained stable across two reads for each
instrument. Times in the table are UTC candle open labels and retrieval times.

| Instrument | Bid / ask rows | First / last open label | Pages | Retrieval completed (UTC) | Readiness |
| --- | ---: | --- | ---: | --- | --- |
| SPY | 2,044 / 2,044 | 2018-08-05 21:00 / 2026-11-19 22:00 | 26 | `2026-11-21T13:49:28.835084Z` | Ineligible |
| QQQ | 2,045 / 2,045 | 2018-08-05 21:00 / 2026-11-19 22:00 | 26 | `2026-11-21T13:50:33.763671Z` | Ineligible |
| VAS.ASX | 225 / 225 | 2026-01-01 22:00 / 2026-11-19 22:00 | 4 | `2026-11-21T13:51:04.798061Z` | Ineligible |

All rows contain four OHLC fields. There are no unpaired bid or ask timestamps.
Volume is absent on 1,189 rows per side for each US ETF and is present throughout
the VAS.ASX receipt. SPY has 463, QQQ has 462 and VAS.ASX has 46 breaks of more
than one UTC calendar day between adjacent labels. These breaks include weekends
and holidays. A provider label can straddle an exchange date, so the counts
cannot identify missing sessions. The private versions contain per-page receipt
times, first-observation times for exact row versions and revision comparisons.
Each instrument's first retained receipt establishes its own revision baseline.

The initial SPY attempt stopped at coverage parsing because the live response
included `10m` among nine interval labels and the catalog omitted `10m`. The
retry validated the exact `1d` coverage entry and then completed both sides.
The failed attempt left no current daily dataset. The coverage endpoint reported
the three daily intervals were last loaded at `2026-11-21T05:40:43.068075Z`.

The eToro Data route supplies separate daily bid and ask quote candles keyed by
candle open time. The collector checks provider coverage, follows the cursor
within bounded UTC windows, and records when each exact quote version was first
seen by this collector. Retrieval and provider load times establish when specific
values were observed. The API contract leaves the candle close, quote sampling
rules and final publication time undefined. [Candle contract][candles] and
[coverage contract][coverage].

## Identity and listing currency

| eToro symbol | Listing confirmed by fund or exchange | Currency evidence |
| --- | --- | --- |
| SPY | State Street SPDR S&P 500 ETF Trust, NYSE Arca | [State Street's SPY listing table][spy] records USD. |
| QQQ | Invesco QQQ Trust, Series 1, Nasdaq | [Invesco's shareholder filing][qqq-sec] identifies QQQ, Nasdaq and USD reporting. [eToro's QQQ description][qqq-etoro] explicitly identifies the fund as USD denominated. |
| VAS.ASX | Vanguard Australian Shares Index ETF, ASX code VAS | [Vanguard's VAS listing table][vas] records ASX Limited and AUD. [eToro's VAS.ASX listing][vas-etoro] displays the matching product in AUD. |

The live eToro lookup matched the exact symbols, ETF type and instrument names.
The `NYSE` and `Sydney` metadata labels were reconciled against the issuer
listings for SPY and VAS.ASX. Listing currency evidence identifies the underlying
listing. The candle schema has no independent denomination field.

## Reference samples

Session times below are exchange evidence. The US times refer to the core equity
sessions. The ASX table distinguishes continuous trading from the closing auction.

| Instruments | Exchange-local date | Event and exchange reference in UTC |
| --- | --- | --- |
| SPY, QQQ | 2025-03-07 / 2025-03-10 | After the 9 March change to daylight time, core hours shift from 14:30–21:00 to 13:30–20:00. [NIST daylight-saving rules][nist], [NYSE Arca hours][arca], [Nasdaq hours][nasdaq-hours]. |
| SPY, QQQ | 2025-10-31 / 2025-11-03 | After the 2 November change to standard time, core hours shift from 13:30–20:00 to 14:30–21:00. [NIST daylight-saving rules][nist], [NYSE Arca hours][arca], [Nasdaq hours][nasdaq-hours]. |
| SPY, QQQ | 2025-11-27 / 2025-11-28 | Thanksgiving closed. Friday core trading closes at 18:00, with late sessions ending at 22:00. [ICE's 2025 market calendar][ice], [Nasdaq's Thanksgiving notice][nasdaq-early]. |
| VAS.ASX | 2026-10-02 / 2026-10-05 | The continuous opening window moves from 23:59:45 on 1 October through 00:00 on 2 October to 22:59:45–23:00 on 4 October. Continuous trading ends at 06:00 and 05:00 respectively. [ASX daylight-saving notice][asx-dst], [ASX equity market change effective June 2025][asx-open], [ASX cash market hours][asx-hours]. |
| VAS.ASX | 2025-12-24 / 2026-01-26 | On Christmas Eve continuous trading ends at 03:00 and the closing auction starts at approximately 03:10. Australia Day 2026 is closed. [ASX ETF Christmas session schedule][asx-early-schedule], [2026 ASX Trade calendar][asx-calendar]. |

| Instrument | Prior trading date | Ex-distribution date | Issuer evidence |
| --- | --- | --- | --- |
| SPY | 2025-12-18 | 2025-12-19 | [State Street distribution history][spy-x]. |
| QQQ | 2025-12-19 | 2025-12-22 | [Invesco distribution history][qqq]. QQQ also converted from a unit investment trust to an open-end ETF on 20 December. [Invesco 2025 Form 10-K][qqq-conversion]. |
| VAS.ASX | 2026-06-30 | 2026-07-01 | [Vanguard's final distribution announcement][vas-x]. |

The audit tests the UTC date, exchange-local date and next UTC date independently.
Each join is a hypothesis about the trading date. Both quote sides have matching
open labels in these samples.

| Instruments and event | Observed open labels and comparison |
| --- | --- |
| SPY, QQQ March clock change | Next UTC date pairs 6 March 22:00 and 9 March 21:00 UTC with the sample Friday and Monday. Both labels are 17:00 New York time before the respective exchange sessions. |
| SPY, QQQ November clock change | The 31 October session has no label under any of the three joins. The next-date candidate for 3 November opens 2 November at 22:00 UTC. The direct date has a 3 November 22:00 UTC label. |
| SPY, QQQ early close | There is a 27 November 22:00 UTC label and no direct 28 November label. The next-date join pairs that label with the Friday early close and also pairs a 26 November label with the closed Thursday. The API does not show whether the Friday candle includes quotes after the 18:00 UTC core close. |
| VAS.ASX October clock change | Sydney-local dates pair 1 October 21:00 and 4 October 21:00 UTC with the Friday and Monday. The labels are 07:00 and 08:00 Sydney time, before continuous trading. |
| VAS.ASX early close and holiday | The 2025 Christmas early close is before the available history. The 2026 calendar's scheduled early closes, 24 and 31 December, are after the last label. A 26 January 2026 22:00 UTC label converts to 27 January in Sydney, consistent with Australia Day being closed. [2026 ASX Trade calendar][asx-calendar]. |

17:00 New York time accounts for 2,037 SPY and 2,038 QQQ candle labels per side.
Each has seven labels at 19:00 or 20:00. The VAS.ASX sample has 127 labels at
07:00, 39 at 08:00 and 59 at 09:00 Sydney time per side. Observed clock patterns
alone leave the contents and end of the price interval unresolved.

SPY's ex-date open was flat against the prior close on both sides using the
next-date join. QQQ's ex-date open was higher on both sides using the same
join. The direct UTC and exchange-local join could not form a complete pair for
either US fund. On VAS.ASX the July 1 Sydney-local date open moved down on bid
and up on ask against the prior close. The direction observations do not identify
the feed's dividend or split adjustments. Market moves, quote differences and
session boundaries affect the same comparison.

## SPY overlap with the older feed

The older private `OneDay` version remains separate. Its 20 November 2026
07:17:59 UTC retrieval has 1,034 available rows from 2 September 2022 to
19 November 2026. Equality is exact over decimal representations. The audit
counts matches separately on each side and field.

| Candidate date join | Common dates per side | Exact open timestamp matches per side | Bid O / H / L / C equal | Ask O / H / L / C equal |
| --- | ---: | ---: | --- | --- |
| Same UTC label date | 798 | 0 | 2 / 0 / 1 / 0 | 0 / 0 / 0 / 0 |
| Following UTC date for Data-route labels | 1,033 | 0 | 1,033 / 1,033 / 1,033 / 1,024 | 0 / 0 / 0 / 0 |

The shifted comparison strongly supports a date-label offset between the two
routes for SPY and shows close agreement with the Data route's bid values. The
nine close differences and the Thanksgiving sample warrant preserving the
separate source histories and keeping the shift out of training and scoring.

## Offline replay and eligibility

Two cycles matched for each instrument. Each snapshot contained one collector
receipt and one input event. Restoring into an isolated private directory
preserved receipt bytes and reproduced the original status and semantic replay.
Replay verified one collector version and one input event per instrument with
zero models, trials and shadow decisions. A Python socket audit hook denied
network use throughout the proof.

The existing [input eligibility rules](autonomous-profit-shadow-v1.md#input-meaning-and-causality)
report three unresolved facts for all three datasets.

- `sessionConvention-unverified` covers what quote session each 1d candle spans,
  including overnight, extended-hours, auction and early-close treatment.
- `adjustmentBasis-unverified` covers adjustments for splits, distributions and
  revisions to older prices.
- `completed-ohlc-availability-unverified` covers the provider's completion
  signal and when each completed version was available to a decision. Every
  retained version has a local first-observed time, which bounds when this
  collector saw it. The evidence does not identify a final OHLC publication time.

All three cycles returned `input-ineligible` and `not-evaluated`. No frozen
evaluation against cash and passive benchmarks ran. No forecasts were scored.

## Reproduce the comparison

Run the existing collector with `--daily-history` for the provider-advertised
window or with `--daily-from` and `--daily-to` for a bounded UTC-date window.
Use a separate owner-only collector root for each instrument and preserve the
older SPY collector root. Reuse the existing active customer retention policy
and reviewed per-instrument interpretation. The collector needs the existing
private profile through its normal CLI.

```sh
PYTHONPATH=src python3.13 -m money_maker_3000.feed_collection \
  --daily-history --symbol SPY --profile PRIVATE_PROFILE \
  --policy PRIVATE_POLICY --interpretations PRIVATE_SPY_INTERPRETATION \
  --output-root PRIVATE_SPY_DAILY_ROOT
```

Select the exact receipt time from the redacted result. The audit reads and
verifies the immutable receipt chain. For SPY, point it to the retained older
content-addressed dataset, with its collector lock still present. The audit joins
common unambiguous UTC dates, repeats the comparison using the next UTC date
for Data-route labels, and reports exact timestamp and per-field equality counts.

```sh
PYTHONPATH=src python3.13 tools/etoro_daily_readiness.py \
  --symbol SPY --daily-root PRIVATE_SPY_DAILY_ROOT \
  --retrieved-at RECEIPT_UTC_TIME --legacy-spy-version PRIVATE_OLD_SPY_VERSION
```

For QQQ and VAS.ASX, use the same command with the corresponding symbol and
root and omit the legacy option. For offline status, cycle and replay, point the
[learning helper](../tools/money-maker-learn/SKILL.md) at the intended symbol's
private `autonomous-profit-shadow.v1` configuration and keep its `collection`
field null. The [research and recovery commands](autonomous-profit-shadow-v1.md)
take the same configuration. Snapshot and restore operate on isolated private
directories.

[candles]: https://api-portal.etoro.com/api-reference/data/get-price-candles-for-an-instrument
[coverage]: https://api-portal.etoro.com/api-reference/data/get-where-price-candles-exist-for-an-instrument
[spy]: https://www.ssga.com/us/en/institutional/etfs/state-street-spdr-sp-500-etf-trust-spy
[spy-x]: https://www.ssga.com/au/en_gb/institutional/etfs/state-street-spdr-sp-500-etf-spy
[qqq]: https://www.invesco.com/us/en/financial-products/etfs/invesco-qqq-trust-series-1.html
[qqq-sec]: https://www.sec.gov/Archives/edgar/data/1067839/000119312526250483/R2.htm
[qqq-etoro]: https://www.etoro.com/cs-cz/markets/qqq
[qqq-conversion]: https://www.sec.gov/Archives/edgar/data/914208/000091420826000079/ivz-20251231.htm
[vas]: https://www.vanguard.com.au/adviser/invest/etf?portId=8205
[vas-etoro]: https://www.etoro.com/markets/vas.asx
[vas-x]: https://www.marketindex.com.au/data-api/api/v1/announcements/XASX%3AVDH%3A2A1681693/pdf/inline/final-distribution-announcement
[nist]: https://www.nist.gov/pml/time-and-frequency-division/popular-links/daylight-saving-time-dst
[arca]: https://www.nyse.com/trade/hours-calendars
[nasdaq-hours]: https://m.nasdaqtrader.com/content/TechnicalSupport/nasdaq_sys_hours.pdf
[ice]: https://ir.theice.com/press/news-details/2024/NYSE-Group-Announces-2025-2026-and-2027-Holiday-and-Early-Closings-Calendar/default.aspx
[nasdaq-early]: https://www.nasdaqtrader.com/TraderNews.aspx?id=ETA2025-92
[asx-dst]: https://asxonline.com/content/asxonline/public/notices/2026/september/1041.26.09.html
[asx-calendar]: https://asxonline.com/content/dam/asxonline/public/notices/2025/august/asxtrade2026.pdf
[asx-open]: https://www.asx.com.au/blog/listed-at-asx/changes-to-equity-market-structure
[asx-hours]: https://www.asx.com.au/markets/market-resources/trading-hours-calendar/cash-market-trading-hours
[asx-early-schedule]: https://asxonline.com/content/dam/asxonline/public/notices/2025/november/asx-trade-xmas.pdf
