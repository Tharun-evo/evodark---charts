# Licensing and commercial restrictions

**This is not legal advice.** Confirm every point with Angel One, the exchanges and a lawyer before charging users.

## Market data
- The platform feed uses one person's Angel One SmartAPI account. SmartAPI is offered for that account
  holder's own use. Showing that feed to other people usually counts as redistribution, which needs a data
  licence from the exchanges (NSE / BSE / MCX data vending, through an authorised vendor) and Angel One's consent.
- The code enforces this. Only admins (the account owner) get the platform feed. Set `MWS_SHARE_PLATFORM_FEED=1`
  only after a redistribution licence is in place.
- Multi-user architecture:
  A. **Personal broker connection.** Each user connects their own Angel One account. Their keys are encrypted,
     used only for their own requests and streams, and never visible to anyone else.
  B. **Platform-wide data.** This needs a licensed commercial feed (an exchange-authorised data vendor). Add it as
     a new `MarketDataProvider` adapter in `server/providers/`. The chart engine needs no change.
- Delayed display (15 min) is cheaper to license than real-time. The adapter would add the delay server-side.

## Other data the product would need (not included, not scraped)
| Feature | Needs |
|---|---|
| Fundamentals (financials, ratios, holdings) | Licensed fundamentals provider |
| News | Licensed news API with redistribution rights |
| Economic calendar | Licensed calendar API |
| FII/DII flows, bulk/block deals, ASM/GSM, delivery % | NSE/BSE data products or an authorised vendor |
| Corporate actions / dividends / IPO calendar | Exchange corporate-action feed or a vendor |
| Index constituents | Currently read from NSE's public index CSV files. Check the NSE terms of use before commercial use. |

## Brokers
- Live order routing for other users requires the user's own broker authorisation (their API keys, or an OAuth
  flow where the broker offers one). It may also bring regulatory obligations, such as SEBI rules on algo
  orders through APIs and broker empanelment of algo providers. Live trading is off by default.

## Trademarks
- The product name, logo and icons are original. No third-party logos, icons, artwork or proprietary code are
  used. "TradingView" was used only as a general reference for familiar workflows.

## Crypto, forex and metals
Binance and Kraken public market data and the owner's own MetaTrader 5 feed are for personal use. Redistribution or paid access needs each provider's terms (see docs/GLOBAL_MARKETS.md).
