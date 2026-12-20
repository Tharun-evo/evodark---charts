# Acceptance matrix (2026-11-25, build night 1)

Statuses: Not started · In development · Implemented · Tested · Production ready · Blocked by external dependency.
"Tested" means verified by automated tests and/or in the running app against real Angel One data (evidence column).
Nothing is marked "Production ready": the app runs locally for private testing (see the bottom of this file).
Live-session check done on 25 Nov 2026 09:22–09:30 IST (see LIVE_CHECK section).

## Final acceptance criteria
| # | Criterion | Status | Evidence | Remaining limitation |
|---|---|---|---|---|
| 1 | Application launches | Tested | `./run.sh`, browser sweep: all 21 panels mount, no load errors | — |
| 2 | Angel One integration implemented | Tested | Live session 25 Nov 09:25 IST: all 9 diagnostics PASS incl. Option Greeks (179 rows) | — |
| 3 | Genuine market data received | Tested | NIFTY 1D last close 25,349.65 (matched an independent public chart), RELIANCE 1,351.00, heatmap 50/50 Nifty stocks, option chain spot/future/PCR/max pain | — |
| 4 | Historical candles load | Tested | 1m (44,363 bars after lazy loading), 3m, 5m, 15m, 1H, 2H, 4H, 1D, 1W, 1M load in the app; chunking per documented max days | Seconds bars only from live ticks (no history at Angel) |
| 5 | Live candles update | Tested (live) | 25 Nov 09:22–09:29 IST: RELIANCE & NIFTY 1m/5m last bar updated tick by tick and new bars opened at the minute boundary; 5s bars built from ticks (14 in 60 s); closed 1m bar compared with Angel One history (see LIVE_CHECK below) | Angel One throttles candle calls in market hours; handled with retries + cache |
| 6 | Symbol search | Tested | Search by symbol/name/token/type/exchange; RELIANCE → NSE, BSE, futures | — |
| 7 | Timeframe switching | Tested | 32 standard + custom intervals; session-anchored aggregation unit tests | — |
| 8 | Chart types | Tested | 21 of 22 types render on real data; synthetic types badged | Volume footprint: Blocked (no tick-by-tick trades at Angel) |
| 9 | Indicators calculate correctly | Tested | 41 indicators; hand-computed and independent reference tests; JS ↔ Python parity for rule engine | Ichimoku uses +26/−26 displacement (some platforms use 25) |
| 10 | Drawing tools | Tested | 60 tools; trend/fib/long placed with real mouse input; anchors, drag, styles, lock, hide, duplicate, delete, per-symbol storage | — |
| 11 | Multi-chart | Tested | 1/2/3/4/6/8/12 layouts; crosshair/time/symbol/interval/drawings sync | — |
| 12 | Replay without future leakage | Tested | Start at bar 200 → 201 bars; RSI identical with and without future data; prefix tests for every indicator | Tick-level replay: Blocked (no tick history) |
| 13 | Watchlists persist | Tested | Server-side per-user documents; survive reload | — |
| 14 | Alerts function | Tested | Price cross fires once (unit test), indicator alert fired on a real closed 5m bar | E-mail/Telegram need SMTP / bot token configured |
| 15 | Paper trading | Tested (live) | 25 Nov: MARKET 1 RELIANCE filled 1370.6 (LTP 1370.3 + 0.02% slippage), charges ₹0.58/leg, unrealised P&L moved with ticks, resting LIMIT stayed open, close filled and realised P&L net of charges recorded | Fixed: marketable LIMIT now fills at market price, not at the limit |
| 16 | Strategy testing | Tested | Builder example backtested on real RELIANCE 15m (10 trades, charges); 13 backtest unit tests (next-bar fills, stop-first, no look-ahead) | — |
| 17 | User accounts | Tested | Register, login, logout, reset, password change, sessions, roles | Email verification not enforced until SMTP is set |
| 18 | User data isolation | Tested | Cross-user read/update/delete tests for docs, alerts; feed entitlement tests | — |
| 19 | Credentials secure | Tested | No secret in static files or diagnostics; tokens scrubbed; keys encrypted per user | Key file on same disk as DB (use a KMS in production) |
| 20 | Error recovery | Tested | Browser WS reconnect + re-subscribe (2 s); Angel stream restart re-subscribes 16 keys; history errors shown with Retry | — |
| 21 | Automated tests pass | Tested | pytest 27/27, node:test 88/88 | — |
| 22 | Critical workflows verified in the running app | Tested | Browser pane sessions recorded in this build | Live market hours still to be checked |
| 23 | Known limitations documented | Done | This file, ANGEL_ONE.md, LICENSING.md | — |
| 24 | Deployment instructions | Done | DEPLOY.md | — |

## Feature areas
| Feature | Implementation | Test result | Evidence | Remaining limitation |
|---|---|---|---|---|
| Angel One auth (TOTP, refresh, logout, expiry) | Implemented | Tested | live login; diagnostics | Refresh path exercised only when a token error occurs |
| WebSocket 2.0 (LTP/Quote/Snap, depth, OI, heartbeat, reconnect, dedupe, stale) | Implemented | Tested | packet layout tests per official offsets; live stream; restart | Order-status WebSocket not wired |
| Instrument master (NSE/BSE/NFO/BFO/MCX/CDS, expiry purge, search) | Implemented | Tested | 139,020 live instruments | — |
| Quotes (FULL, 50/batch), rate limiting | Implemented | Tested | heatmap/screener batches; limiter test | Shared client code with market-lab |
| Broker read (orders, trades, positions, holdings, RMS, GTT) | Implemented | Partly tested | Broker panel loads (admin account) | GTT create/modify not exposed in UI |
| Live order gate | Implemented | Tested (disabled path) | `test_live_trading_disabled_by_default` | Never sent a real order (by design) |
| Chart engine (scales log/%/indexed/inverted, panes, axes, crosshair, magnet, legend, countdown, bid/ask, hi/lo, sessions) | Implemented | Tested | browser checks; perf 2.6 ms visible render | Currency conversion, extended hours: not applicable to NSE / not provided |
| Compare symbols | Implemented | Partly tested | API path verified | — |
| Templates (chart, indicator, drawing defaults) | Implemented | Partly tested | save/apply paths | — |
| Undo/redo | Implemented | Tested | drawing add → undo → redo | — |
| Screener (quote filters + technical rules, warm cache, CSV) | Implemented | Tested | NIFTY50: 11 up-day filter; close>SMA200 & RSI>55 → 27 matches | NIFTY500 warm-up takes ~17 min at the rate limit |
| Heatmaps (stock/industry/volume, A/D) | Implemented | Tested | 50 tiles, 11 advances / 39 declines | Market-cap weighting needs licensed data |
| Options chain, PCR, max pain, IV rank, strategy payoff | Implemented | Tested (live) | NIFTY chain 25 Nov: Delta 0.509, IV 16.63, ATM IV 17.23%, PCR 0.82, max pain 25,600; 14 options-math tests | IV rank needs 20+ days of history (accumulating) |
| No-code strategy builder | Implemented | Tested | example loaded and run | Server alerts are single-timeframe |
| MWS Script language + editor + library | Implemented | Tested | 12 tests; RSI Cross ran in sandbox and plotted | Script alerts are not run server-side |
| Chart assistant (rule-based) | Implemented | Tested | trend/divergence answers on real bars; 7 tests | No LLM by design |
| Journal, portfolio | Implemented | Partly tested | panels load; stats unit-tested | Live-fill auto-journal needs order WebSocket |
| Fundamentals | Blocked by external dependency | — | — | Licensed fundamentals provider required |
| News, economic calendar | Blocked by external dependency | — | Panels show "not connected" | Licensed provider required |
| FII/DII, bulk/block deals, ASM/GSM, delivery % | Blocked by external dependency | — | — | Exchange data products/vendor |
| Order flow (footprint, true delta, liquidity heatmap, tick replay) | Blocked by external dependency | — | — | Tick-by-tick trades with aggressor side |
| Volume profile / TPO / session VP | Implemented | Tested | unit tests; renders | OHLC approximation, labelled |
| Community, marketplace payments, mobile apps, desktop wrapper | Not started (architecture only) | — | ROADMAP.md | — |
| Redis, horizontal scaling, metrics/tracing | Not started | — | ARCHITECTURE.md scaling path | Single process + SQLite today |
| Localization | Not started | — | — | English only |

## Performance (measured in the browser, M-series Mac)
| Test | Result |
|---|---|
| 44,363 real 1m bars, 10 indicators, draw visible range | 2.6 ms per frame |
| Same, draw all bars at once | 24 ms |
| Full recalculation of 10 indicators on a new tick | 28 ms (coalesced to one per frame) |
| 4 charts in a 2×2 layout | loads and syncs crosshair |

## Remaining work before commercial deployment
1. Market-data redistribution licence and a licensed platform feed (LICENSING.md).
2. Verify live-session behaviour (ticks → candles, paper fills, greeks) during NSE hours.
3. Postgres/Redis, a separate market-data worker, monitoring, automated backups, TLS deployment.
4. Penetration test; enforce email verification; production secret management.
5. Licensed fundamentals/news/calendar providers.

## LIVE_CHECK — NSE session, 25 Nov 2026, 09:22–09:33 IST
| Check | Result |
|---|---|
| Ticks | Angel One stream live, 16 subscriptions, last tick 0.4 s, not stale, 0 dropped |
| Live 1m / 5m candles | RELIANCE and NIFTY last bar updated tick by tick; new bars opened at each minute boundary |
| 5s bars | Built from ticks (14 bars in 60 s) |
| Closed 1m bar vs Angel One history | Before fix: volume exact, OHLC within ₹0.5 (RELIANCE) / ~3 pts (NIFTY) because WebSocket ticks are snapshots. **Fixed:** 15 s after each bar closes, the last 3 closed bars are replaced by Angel One's official candles. Re-checked 09:39: 09:36, 09:37, 09:38 bars match Angel history exactly (O, H, L, C, volume) |
| Paper MARKET | 1 RELIANCE filled 1370.6 at LTP 1370.3 (+0.02% slippage), charges ₹0.58 per leg |
| Paper LIMIT | Marketable limit used to fill at the limit price. **Fixed:** now fills at the market price. Resting limit stayed open, then cancelled |
| P&L / close | Unrealised P&L moved with ticks; close filled, realised P&L net of charges recorded |
| Option greeks | Diagnostics PASS (179 rows); NIFTY chain shows Delta 0.509, IV 16.63, ATM IV 17.23% |
| Price alert | Alert 0.2 above LTP fired after 39 s when the price crossed. **Fixed:** alert ids are no longer reused, so old log entries never attach to a new alert |
| Market depth | 5 bid + 5 ask levels live (SnapQuote); time & sales filled every second |
| Rate limit | During market hours Angel One intermittently refuses getCandleData for this account (403, even at 3 calls/min; no other local process uses it). **Fixed:** server retries up to 8× with short pauses, a 20 s cache stops duplicate calls, the browser retries chart loads instead of showing an error, bar correction runs only on the active chart. After the fix, 2 charts loaded in under 10 s |
