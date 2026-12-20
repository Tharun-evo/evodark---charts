# Crypto, forex and metals

| Source | What | Live speed | Account / key | Notes |
|---|---|---|---|---|
| **Binance** (public API) | ~400 crypto pairs (BTCUSDT, ETHUSDT, SOLUSDT…), USDT/USDC/FDUSD/BTC quotes, PAXG/XAUT gold tokens | every trade + best bid/ask, about 4–5 updates per second | none | 1-second history available; daily bars in UTC |
| **Kraken** (public API) | EURUSD, GBPUSD, AUDUSD, EURGBP (Kraken spot), PAXGUSD, XAUTUSD | on every trade / best bid-offer change (0.5–2 per second: thin market) | none | only 720 bars of history per interval; thin pairs (USDJPY…) left out because of wide spreads |
| **MetaTrader 5** (your terminal + MWS_Feed EA) | real XAUUSD, XAGUSD and every forex pair/CFD in Market Watch | 4 updates per second (250 ms) | your MT5 login (demo works) | bid prices like MT5 charts; tick volume; daily bars at the broker's server midnight |

## Turning on MT5 (one-time)
1. Open MetaTrader 5.
2. Market Watch: right-click → **Show All** (or add XAUUSD, XAGUSD and the pairs you want).
3. Navigator → Expert Advisors → **MWS → MWS_Feed** → drag it onto any one chart → OK. Algo Trading is not needed.
   MWS_Feed is read-only: it never places, changes or closes a trade.
4. In MWS Charts, search "XAUUSD", choose exchange MT5. The status shows "MT5 live".

The EA source is `MQL5/Experts/MWS/MWS_Feed.mq5` (compiled: 0 errors). It writes `MQL5/Files/mws/ticks.json`
4 times a second and answers history requests; the server reads them (`server/providers/mt5.py`).
MT5 must stay open (and the Mac awake) for live forex/metals.

## Licensing
Public exchange data and your own MT5 feed are fine for personal use. Showing them to other users or selling
access needs each provider's redistribution terms (Binance, Kraken, your MT5 broker).
