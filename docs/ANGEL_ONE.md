# Angel One SmartAPI integration

Verified against the official documentation at https://smartapi.angelone.in/docs on 2026-11-25 (pages:
Historical, WebSocket Streaming 2.0, Market Data, Option Greeks, RateLimit). The docs site needs JavaScript, so
it was read in a browser rather than fetched as plain HTML.

## Configuration
- Credentials come from the existing file `~/Flow/market-lab/data/secrets.json` → `{"angel": {api_key,
  client_code, mpin, totp_secret}}` (mode 600). Override with `MWS_ANGEL_SECRETS`. They are read only on the
  server and never copied into the project, the browser, logs or API responses.
- A user can also connect their **own** Angel One account (Account → Broker). Those keys are encrypted with
  Fernet using `data/app_secret.key` (mode 600) and used only for that user's requests.

## Components (`server/providers/angel/`)
| File | What it does |
|---|---|
| `client.py` | TOTP login (`loginByPassword`), token refresh (`generateTokens`), logout, profile, RMS. Midnight-IST session expiry → re-login. Retries once after token errors. Sliding-window **rate limiter per endpoint**, kept below the documented limits because market-lab uses the same client code. Error ring buffer (token-like strings scrubbed). |
| `instruments.py` | Scrip master (`OpenAPIScripMaster.json`) downloaded at most every 18 h, expired derivatives dropped, strike ÷ 100 and tick ÷ 100 (paise), search by symbol / name / token / exchange / type / expiry / strike / option type. Keys are `EXCH:TOKEN`; tokens are re-read every day, never assumed permanent. |
| `history.py` | `getCandleData` chunked by the documented max days per interval (1m 30 d, 3m 60, 5m/10m 100, 15m/30m 200, 1H 400, 1D 2000). Cached in SQLite with coverage ranges; past days cached permanently, today always re-fetched. Bars validated (high ≥ max(open, close) etc.). No candle is ever synthesised. |
| `stream.py` | WebSocket 2.0 (`wss://smartapisocket.angelone.in/smart-stream`) with the 4 auth headers, LTP / Quote / SnapQuote modes, binary decoding per the documented byte layout (LTP 51 B, Quote 123 B, SnapQuote 379 B, best-5 depth, OI, circuits, 52-week), dynamic subscribe / unsubscribe, one mode per token, 1000-subscription quota enforced locally, `ping` every 25 s (doc: ≤ 30 s), reconnect with exponential back-off, re-subscription after reconnect, duplicate and out-of-order tick dropping, stale detection (no tick for 60 s), 200 ms batching to listeners. |
| `provider.py` | Adapter implementing the broker-agnostic `MarketDataProvider` + `BrokerAdapter` interfaces: quotes (FULL/OHLC/LTP, 50 tokens per call), option greeks, historical OI, order book, trade book, positions, holdings, RMS, GTT list, order placement / modify / cancel (only reachable through the live-order gate). |

## Timeframes
Native: 1m 3m 5m 10m 15m 30m 1H 1D. Built from native bars, aligned to the session open (09:15 IST NSE/BSE/F&O,
09:00 MCX/CDS): 2m 20m 45m, 2H 3H 4H 6H 8H 12H, 2D 3D (groups of trading days), 1W 2W 3W (Monday weeks), 1M 3M
6M 12M (calendar). Seconds bars (1s–45s) are built only from live ticks after the chart opens; Angel One has no
historical seconds data. Custom intervals (e.g. 7m, 90m) use the largest native divisor.

## Live bars
The browser builds the forming bar from ticks: volume = change in cumulative day volume; the daily bar uses the
day OHLC from the Quote packet. A tick only changes candles when it is **fresh** (exchange time within 3 minutes
of receipt) **and inside the session**, so after-hours snapshots and holidays never create or alter a candle.

## Rate limits used (per client code)
| Endpoint | Documented | Used here |
|---|---|---|
| getCandleData | 2/s, 40/min, 2000/h | 1/s, 30/min |
| market quote | 10/s, 500/min | 3/s, 300/min |
| optionGreek | 1/s | 1/s, 30/min |
| loginByPassword | 1/s | 1/s, 10/min |
| order place/modify/cancel | 9/s combined | 5/s each |
A 403 "rate" reply is reported as rate-limited; the admin screen shows calls per minute and local waits.

## Diagnostics
Admin → Angel One shows authentication, WebSocket state, subscriptions, last tick, reconnect history, failed
subscriptions, API errors, rate usage, historical-data stats and instrument-master state. **Diagnostics** runs
each component independently: secrets, instrument master, login, profile, quote, historical, option greeks,
WebSocket, and a check that no secret value appears in diagnostic output.

## Known limitations of the API (not faked)
- No tick-by-tick trade data or aggressor side, so there is no volume footprint, true bid/ask delta or
  liquidity heatmap. Up/Down Volume is labelled as a candle approximation.
- Only 5 depth levels.
- Option greeks: NSE only, and empty outside market hours (Angel returns "No Data Available").
- The quote API has no previous-day OI, so the option chain's OI change is measured from the first OI this
  server saw today.
- Index feeds carry no sequence number, so out-of-order detection uses exchange timestamps for them.
- Equity candles are as Angel One returns them; corporate-action adjustment is not documented, so there is no
  adjustment toggle.
- The WebSocket order-status feed and postback URL are not wired yet (order status is polled from the order
  book in the Broker panel).
