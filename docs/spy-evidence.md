# Offline SPY quote and candle evidence

`tools/spy_evidence.py` accepts already isolated observations from one SPY research pilot. It has no access to provider credentials, execution, the qualification inbox or learner state. The collector is separate and local. Verify active [retention authority](feed-collection.md), source identity, archive digests and the exchange calendar before supplying observations. Keep receipts, version history, quote rows and experiment plans private.

## Clock and source contracts

[WebSocket instrument rates](https://api-portal.etoro.com/core/websocket/topics) and [candle updates](https://api-portal.etoro.com/core/websocket/notifications/market-data-feeds-candles/instrument-candles) use separate topics. Require the exact public topic and message type. A candle interval end describes the bar window. The documentation does not establish a final-version timestamp. Compare each supported 1m or 15m update to each matching native REST snapshot separately by interval and UTC start. Report observed OHLC and volume matches, changes and missing rows. An update before interval end can be provisional.

A December rates experiment recorded parse failures without retaining the original date strings. A scoped follow-up identified a timezone-free millisecond wire form. The official eToro MCP `getRates` specification at API v1.473.0 explicitly describes its date as UTC. Only that exact v2 SPY form receives a contract-derived UTC label. It remains excluded from freshness and timing. All other timestamps require explicit offsets. Reject unknown offsets, crossed quotes, invalid dates and malformed numbers. Keep provider and receipt clocks separately to nanosecond precision where supplied.

## Observation protocol

The pilot accepts stream messages only after both authentication and subscription acknowledgments. A complete window needs a usable quote received inside the target interval, no gap over 15 seconds including the window edges, and at least one matching push for every expected 1m and 15m bar. This 15-second gap rule follows the earlier stream interruption threshold. Report the missing bar counts separately from missing REST versions. Activity during the one-minute setup and shutdown buffers alone cannot qualify a window.

The exchange calendar determines the first and last 15 minutes of the core session and the matching windows five sessions later. Include holidays, shortened sessions and timezone transitions. Quotes require both sides, a provider time in the half-open window, age between zero and two seconds, and no delayed flag. Conflicting same-time prices are excluded. Report the first qualifying observed ask and corresponding later bid by local receipt. Receipts outside the window are ineligible for pairing. When events in a batch share a receipt timestamp, the journal order decides which arrived first. Serialize provider nanoseconds as decimal strings for lossless interchange. A first receipt over two seconds into a window is flagged late. These are coverage checks. A missing delay flag cannot certify a realtime fill.

For the separate price diagnostic, require all four comparable prices, including the midpoint and last execution. Use the first qualifying event at or after the bar start and the last strictly before its end, within two seconds of the boundary. Record exact and half-cent matches. Report counts only. Do not infer a price basis, finality, adjustment rules, economic decisions or profitability. The existing [intraday qualification](intraday-morning-learning.md) and frozen hypothesis gates still apply.

The separate local report schedule reads the journal and REST archive at 09:40 Melbourne on each of eight pilot mornings, ending 5 January 2027. Each dated snapshot preserves the observation clock, prior missing reports, paired coverage, interrupted or partial windows and version comparisons. The offline report never retries a collection or replaces an earlier snapshot.

Run the offline tests from the project root.

```sh
PYTHONPATH=src python3.13 -m unittest discover tests -p test_spy_evidence.py
```
