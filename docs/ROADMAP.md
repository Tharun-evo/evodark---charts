# Roadmap

## Next (private beta)
- Wire Angel One WebSocket order-status feed into the Broker panel and the journal (auto-recording live fills).
- Enforce email verification once SMTP is configured; 2FA (TOTP) for app accounts.
- Server-side multi-timeframe strategy alerts (currently single-timeframe on the server; MTF in the browser tester).
- Indicator alerts for any registry indicator (port remaining indicators to `server/ta.py` or run the JS engine in a worker process).
- Localization (Hindi first), number-format settings (lakh/crore vs million).

## Commercial readiness
- Licensed platform data vendor adapter (real-time or delayed) and the entitlement model per plan.
- Postgres + Redis pub/sub, separate market-data worker, job queue, metrics and tracing, automated backups.
- Subscription billing, plan limits (charts per layout, alerts, indicators), admin reporting.
- Licensed fundamentals, news and economic-calendar adapters; corporate-action-adjusted history.
- Additional broker adapters: Zerodha Kite Connect, Dhan, Upstox (interface ready in `server/providers/base.py`).

## Community & ecosystem
- Public ideas and chart publishing (docs kind `idea` exists), comments, likes, follows, moderation queue.
- Script marketplace with reviews; protected scripts executed server-side so source stays private.
- Plugin SDK for custom panels and data adapters (the panel contract in `web/js/app/panels/CONTRACT.md` is the seed).

## Platforms
- Desktop wrapper (Tauri/Electron) with multi-window and global shortcuts; PWA with offline read-only workspace.
- Mobile layouts and touch drawing gestures; push notifications.

## Later
- Forex / crypto through licensed providers as new `MarketDataProvider` adapters.
- Tick-level replay and order-flow tools once a provider supplies trade-by-trade data with aggressor side.
