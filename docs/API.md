# API reference

All endpoints return JSON. Auth = HttpOnly session cookie `mws_session` (set by `/api/auth/login`).
Every non-GET request must send `X-Requested-With: mws` (CSRF protection). Errors: `{detail, code?}` with HTTP 4xx/5xx.
Interactive schema: `/api/docs-ui` (OpenAPI at `/api/openapi.json`).

| Method | Path | Handler |
|---|---|---|
| GET | `/api/admin/angel` | admin_angel |
| POST | `/api/admin/angel/test` | admin_test |
| GET | `/api/admin/audit` | admin_audit |
| POST | `/api/admin/stream/{action}` | admin_stream |
| GET | `/api/admin/users` | admin_users |
| POST | `/api/admin/users/{uid}` | admin_user_update |
| GET | `/api/alerts` | alerts_list |
| POST | `/api/alerts` | alerts_create |
| GET | `/api/alerts/channels` | alert_channels |
| GET | `/api/alerts/events` | alert_events |
| DELETE | `/api/alerts/{aid}` | alerts_delete |
| PUT | `/api/alerts/{aid}` | alerts_update |
| POST | `/api/auth/forgot` | forgot |
| POST | `/api/auth/login` | login |
| POST | `/api/auth/logout` | logout |
| GET | `/api/auth/me` | me |
| POST | `/api/auth/password` | change_pw |
| POST | `/api/auth/profile` | update_profile |
| POST | `/api/auth/register` | register |
| POST | `/api/auth/reset` | reset |
| GET | `/api/auth/sessions` | my_sessions |
| GET | `/api/auth/verify` | verify |
| DELETE | `/api/broker/connect` | broker_disconnect |
| POST | `/api/broker/connect` | broker_connect |
| GET | `/api/broker/status` | broker_status |
| GET | `/api/broker/{what}` | broker_read |
| POST | `/api/charges` | charges_calc |
| GET | `/api/docs-ui` | swagger_ui_html |
| GET | `/api/docs/{kind}` | docs_list |
| POST | `/api/docs/{kind}` | docs_create |
| DELETE | `/api/docs/{kind}/{doc_id}` | docs_delete |
| GET | `/api/docs/{kind}/{doc_id}` | docs_get |
| PUT | `/api/docs/{kind}/{doc_id}` | docs_update |
| GET | `/api/docs/{kind}/{doc_id}/versions` | docs_versions |
| GET | `/api/events` | events_get (news + corporate events, see docs/NEWS_IMPACT.md) |
| GET | `/api/history` | history |
| GET | `/api/instruments/get` | instrument |
| GET | `/api/instruments/search` | search |
| GET | `/api/instruments/status` | instruments_status |
| GET | `/api/library/scripts` | library |
| GET | `/api/library/scripts/{doc_id}/use` | library_use |
| GET | `/api/live/orders` | live_orders |
| POST | `/api/live/place` | live_place |
| POST | `/api/live/preview` | live_preview |
| GET | `/api/market/heatmap` | heatmap |
| GET | `/api/market/indices` | indices |
| GET | `/api/oi_history` | oi_history |
| GET | `/api/openapi.json` | openapi |
| GET | `/api/options/chain` | opt_chain |
| GET | `/api/options/expiries` | opt_expiries |
| GET | `/api/options/underlyings` | opt_underlyings |
| POST | `/api/paper/close` | paper_close |
| GET | `/api/paper/fills` | paper_fills |
| GET | `/api/paper/orders` | paper_orders |
| POST | `/api/paper/orders` | paper_place |
| DELETE | `/api/paper/orders/{oid}` | paper_cancel |
| PUT | `/api/paper/orders/{oid}` | paper_modify |
| POST | `/api/paper/reset` | paper_reset |
| GET | `/api/paper/summary` | paper_summary |
| GET | `/api/paper/trades` | paper_trades |
| GET | `/api/quote` | quote |
| POST | `/api/screener/run` | screener_run |
| GET | `/api/screener/warm` | screener_warm_status |
| POST | `/api/screener/warm` | screener_warm |
| GET | `/api/status` | status |
| GET | `/api/timeframes` | timeframes |
| GET | `/api/universe/{name}` | universe_get |

## WebSocket `/ws`
Same-origin, session cookie required. Client → server:
```
{"op":"sub","keys":["NSE:2885"],"depth":false}   // depth:true = SnapQuote (best 5)
{"op":"unsub","keys":[...]}
{"op":"ping"}
```
Server → client: `{type:'hello', stream, state}`, `{type:'ticks', data:{key: tick}}` (batched every 200 ms, only changed keys),
`{type:'pong', feed, last_tick}`, `{type:'alert', message, price, ts, browser}`, `{type:'paper', event:'fill', ...}`.
Tick fields: `ltp, t (exchange s), seq, ltq, atp, vol (day), tbq, tsq, open, high, low, close (prev close), oi, depth{buy,sell}, uc, lc, h52, l52, rx (server receive s)`.

## Instrument keys
`EXCH:TOKEN` from the Angel One scrip master, e.g. `NSE:2885` (Reliance), `NSE:99926000` (Nifty 50), `NFO:<token>` for derivatives.

## History
`GET /api/history?key=&tf=&start=&end=` → `{bars:[[t,o,h,l,c,v]...], tf, native, aggregated, from, to, instrument, source}`; t = bar open (UTC epoch s).
