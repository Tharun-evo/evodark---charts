# EVODARK Rust migration: implementation plan and maps

## Goal and boundaries

Replace the Python/FastAPI server and JavaScript application with a Rust-based
application in controlled stages, while preserving the existing HTTP and
WebSocket contracts, SQLite data, local-first operation, and trading safety
gates. The work is a migration, not a one-shot rewrite: the current app remains
usable until each replacement passes parity and performance checks.

Runtime speed and latency are the optimization priorities. Do not assume Rust
will be faster for every workload. Record a reproducible baseline first, then
port measured hot paths and compare equivalent workloads on the same machine.

## Architecture map

```text
End state
┌─────────────────────────────┐
│ Browser: EVODARK Rust/WASM  │
│ UI, chart, indicators,      │
│ replay and script runtime   │
└──────────────┬──────────────┘
               │ REST /api/* + WebSocket /ws
┌──────────────▼──────────────┐
│ Rust application (Tokio)    │
│ Axum routes / auth / ACL    │
│ market-data providers       │
│ tick hub / alerts / paper   │
│ research / options / jobs   │
└───────┬───────────────┬─────┘
        │               │
┌───────▼────────┐  ┌───▼────────────────┐
│ SQLite (SQLx)  │  │ Broker/provider APIs│
│ existing schema│  │ Angel One, Yahoo,   │
│ and data file  │  │ MT5, OANDA, public  │
└────────────────┘  └────────────────────┘
```

### Current-to-target module map

| Current area | Rust target | Migration notes |
|---|---|---|
| `server/main.py`, `server/config.py` | `evodark-server` binary; `config` and `http` modules | Keep routes, status/error shapes, headers, and local bind defaults stable. |
| `server/auth.py`, `server/db.py`, `docs/schema.sql` | `auth`, `storage` modules; SQLx + SQLite | Preserve cookie/CSRF behavior, per-user query isolation, and schema compatibility. |
| `server/hub.py`, `server/ticks.py`, `server/alerts.py` | `market_stream`, `alerts` modules on Tokio | Preserve one upstream stream per account, subscription ref-counting, tick batching, and alert semantics. |
| `server/providers/*` | `providers` crate modules and typed broker traits | Port and test providers independently; isolate broker-specific errors and rate limits. |
| `server/paper.py`, `server/trading.py`, `server/charges.py` | `paper`, `trading`, `charges` modules | Keep real-order execution disabled by default; require parity for idempotency, sizing, fees, and audit records. |
| `server/options.py`, `server/screener.py`, `server/research.py`, `server/ta.py` | `options`, `screener`, `research`, `indicators` modules | Benchmark numerical and scan workloads; use typed inputs and explicit invalid-data errors. |
| `marketlab/` (NumPy/Pandas) | `research` and `market_lab` crates/modules | Port in small calculation groups; preserve fixtures, time zones, missing-data behavior, and no-look-ahead guarantees. |
| `marketlab/web/*` | Rust/WASM Market Lab views | Preserve the standalone dashboard routes and their data-stream behavior while migrating shared calculation APIs. |
| `web/js/core`, `web/js/indicators`, `web/js/quant` | Rust core compiled to WASM | Keep the current browser UI as a compatibility shell until each WASM API has parity tests. |
| `web/js/app`, `web/js/app/panels` | Rust/WASM UI, proposed Leptos client | Prototype one panel and chart interactions before choosing the final UI framework or porting all panels. |
| `run.bat`, `run.sh`, Python requirements | Cargo build/release packaging and platform launchers | Retain a simple one-command local startup and clear upgrade/rollback behavior. |

### Safe transition map

```text
Baseline + contract tests
          │
          ▼
Rust HTTP/DB compatibility service ──┐
          │                          │ old JS client unchanged
          ▼                          │
Rust providers + tick/alert parity ──┤
          │                          │
          ▼                          │
Rust numeric kernels → WASM core ────┤
          │                          │
          ▼                          │
Rust UI prototype → staged panels ───┘
          │
          ▼
Default to Rust only after parity, latency, recovery,
security and rollback acceptance gates all pass
```

## Phased implementation

1. **Inventory and baseline**
   - Capture the current Python and browser test results before changing runtime code.
   - Add representative, repeatable benchmarks for history/API response time,
     tick-to-browser delivery, indicator calculations, screener scans, and
     backtests. Record hardware, input sizes, warm/cold state, p50/p95, CPU, and
     memory.
   - Freeze the existing REST routes, WebSocket messages, auth/CSRF rules,
     SQLite schema, and market-data fixture behavior as compatibility contracts.

2. **Rust service foundation**
   - Create a Cargo workspace with a server binary and small domain crates:
     `domain`, `storage`, `providers`, and `api`.
   - Select Axum/Tokio, SQLx with SQLite, Serde, and structured tracing after a
     short Windows/macOS/Linux build spike.
   - Implement health/status and read-only routes first. Run the existing
     JavaScript client against the Rust service before moving writes or streams.
   - Keep Python available as a temporary compatibility service until route
     parity is demonstrated.

3. **Stateful and streaming parity**
   - Port authentication, session handling, user-scoped document access,
     alerts, paper orders, and provider interfaces in that order.
   - Preserve WebSocket protocol and the one-upstream-subscription/ref-count
     invariant; test reconnects, cancellation, stale ticks, and multi-user
     isolation.
   - Do not enable live order placement during migration. Keep the existing
     explicit safety gate and require a separate release decision for any live
     trading behavior.

4. **Measured compute and research**
   - Port the slowest measured indicator, screener, backtest, and Market Lab
     workloads first; retain JS/Python reference implementations during parity
     testing.
   - Test prefixes and replay boundaries for look-ahead leakage, as well as
     NaN/missing bars, timezone/session edges, and floating-point tolerances.
   - Add a WASM boundary only for browser-side calculations shown by profiling
     to benefit; avoid copying full bar arrays on every tick.

5. **Rust/WASM client and cutover**
   - Prototype a Leptos client view, chart canvas interaction, and one lazy
     panel. Verify bundle size, input latency, accessibility, and browser
     support before deciding whether to proceed with that framework.
   - Port shell and panels incrementally while keeping the route/API contract.
     Retire the JavaScript implementation only after feature and persistence
     parity is accepted.
   - Ship a reversible release: back up SQLite, keep the last known-good
     launcher/runtime, and document rollback before Rust becomes the default.

## Performance and correctness gates

- Compare old and new implementations with the same fixtures, machine, and
  workload. Set numeric latency/throughput targets after the baseline is
  captured; do not claim a speedup from language choice alone.
- Require equivalent API responses, database effects, order calculations, and
  WebSocket event ordering where ordering is part of the current contract.
- Require no regression in tick-to-client p95 latency, startup reliability,
  peak memory, or test coverage for critical paths at each cutover.
- Run Rust unit/integration tests, cross-language golden tests, browser tests,
  and migration tests against copies of real-schema databases. Never use live
  credentials or the active user database in benchmarks.
- Keep secrets out of fixtures and logs. Preserve encrypted broker-secret
  compatibility; do not change the secret format until a tested, reversible
  re-encryption path and recovery procedure exist.

## Delivery order

The first implementation increment should establish benchmark and contract
fixtures, then add a small Rust health/status service. It should not attempt to
port the chart UI, broker integrations, and trading flows in one change.
