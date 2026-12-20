# Architecture

```
 Browser (plain ES modules, no build)                       Server (FastAPI, one process)
 ┌──────────────────────────────────────┐   REST /api/*    ┌───────────────────────────────────────────────┐
 │ app/main.js  shell, layouts, replay, │ ───────────────▶ │ main.py   routes, CSP, auth deps               │
 │   undo/redo, shortcuts, workspaces   │                  │ auth.py   scrypt, sessions, roles, CSRF header │
 │ app/cell.js  Chart + Feed + Drawings │   WS /ws         │ registry.py  which provider a user may use     │
 │ app/feed.js  history, live bars      │ ◀──────────────▶ │ hub.py    ref-counted subs, per-user fan-out   │
 │ core/chart.js  canvas engine         │                  │ alerts.py server-side alerts (tick + closed bar)│
 │ core/series.js chart types           │                  │ paper.py  paper OMS (limit/SL/bracket/OCO)     │
 │ indicators/  41 indicators           │                  │ trading.py live-order gate (off by default)    │
 │ drawings/    60 tools + manager      │                  │ screener.py universe.py options.py charges.py  │
 │ quant/       rules, backtest, script │                  │ ta.py     numpy indicators for alerts/screens  │
 │ app/panels/  21 lazy panels          │                  │ db.py     SQLite (WAL)                          │
 └──────────────────────────────────────┘                  │ providers/base.py   broker-agnostic interfaces  │
                                                           │ providers/angel/*   Angel One adapter            │
                                                           └──────────────┬────────────────────────────────┘
                                                                          │ HTTPS + WSS (rate-limited)
                                                                   Angel One SmartAPI
```

## Loose coupling
- The **chart engine** (`core/`) knows nothing about Angel One, the server or the DOM outside its container. It
  takes bar arrays and emits events. `Chart.upsertBar` updates the last bar and redraws through
  `requestAnimationFrame`, so ticks never re-render the page. Rendering covers only the visible bars.
- The **indicator engine** consists of pure functions over arrays and is shared by the chart, the backtester,
  the script runtime and the assistant. It is tested for no look-ahead: values computed on a prefix equal the
  full computation.
- The **market-data layer** (server) is reached only through the `MarketDataProvider` / `BrokerAdapter`
  interfaces (`providers/base.py`). Adding Zerodha, Dhan, Upstox or a licensed forex vendor means adding a new
  adapter plus a `registry.py` rule. Nothing in the chart engine changes.
- **Ticks**: there is one Angel One WebSocket per account. `hub.py` reference-counts subscriptions from browsers,
  alerts and paper orders, so Angel sees one subscription per instrument. Ticks are batched every 200 ms, and
  each browser receives only the keys it subscribed to and is entitled to.

## Replay without look-ahead
`Chart.setReplay(i)` rebuilds the display and every indicator from `bars[0..i]` only, so a future bar never
reaches any calculation. Other charts in a replay session cut at the last bar that has **closed** by the replay
time, so a higher-timeframe chart never shows a bar that would still be forming.

## Data storage (`docs/schema.sql`)
| Table | Purpose |
|---|---|
| users, sessions | accounts (scrypt hash), roles, verification and reset tokens (hashed), sessions (SHA-256 of the cookie) |
| docs, doc_versions | per-user JSON documents: workspace, watchlist, template, drawing_template, indicator_template, script (with versions and visibility), strategy, journal, portfolio, settings, replay, idea |
| alerts, alert_events | server-side alerts and their delivery log |
| paper_accounts, paper_orders, paper_fills | paper trading. `UNIQUE(user_id, client_id)` gives duplicate-order protection |
| broker_connections | per-user broker credentials, Fernet-encrypted |
| live_orders | every live-order request and the broker's verbatim response |
| audit | logins, orders, alert creation, admin actions |
| candles, candle_cover | historical candle cache and fetched-range bookkeeping |
| iv_history, oi_open | daily ATM IV (for IV rank) and first-seen OI per day (for OI change) |

Every user-owned query filters on `user_id` (see tests/py/test_api.py `test_user_isolation_*`).

## Scaling path (not built yet)
This is a single process with SQLite, which suits private use. For many users: Postgres; Redis pub/sub for tick
fan-out across several API workers; a dedicated market-data worker process that owns the broker sockets; a job
queue for alerts and screener warm-ups; Prometheus metrics and OpenTelemetry tracing. The module boundaries
above are where those pieces split.
