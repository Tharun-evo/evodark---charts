"""Broker-agnostic interfaces. The chart engine and the API layer only speak these shapes, so another broker
(Zerodha, Dhan, Upstox) or a licensed data vendor (incl. forex later) plugs in as a new adapter.

Canonical shapes
  instrument key : "<EXCH>:<TOKEN>"  e.g. "NSE:2885", "NFO:43219"
  Instrument     : {key, exch, token, symbol, name, type, expiry (YYYY-MM-DD|None), strike, option ('CE'|'PE'|None),
                    lot, tick, segment}
  Candle         : [t_unix_seconds, open, high, low, close, volume]   (t = bar open time, UTC epoch)
  Tick           : {key, ltp, t (exchange time, s), seq?, ltq?, atp?, vol?, open?, high?, low?, close (prev close)?,
                    tbq?, tsq?, oi?, depth?: {buy:[{price,qty,orders}], sell:[...]}, uc?, lc?, h52?, l52?, ltt?}
  Quote          : Tick + {chg, chgp, exch_time}
"""
from abc import ABC, abstractmethod


class ProviderError(Exception):
    def __init__(self, message, code=None, status=502):
        super().__init__(message)
        self.code, self.status = code, status


class MarketDataProvider(ABC):
    name = "base"

    @abstractmethod
    def search(self, query, exch=None, itype=None, limit=30): ...

    @abstractmethod
    def instrument(self, key): ...

    @abstractmethod
    def history(self, key, tf, start, end): ...           # list[Candle]

    @abstractmethod
    def quotes(self, keys, mode="FULL"): ...                # {key: Quote}

    def supported_timeframes(self):                         # native intervals in seconds
        return []


class BrokerAdapter(ABC):
    name = "base"

    @abstractmethod
    def profile(self): ...

    @abstractmethod
    def funds(self): ...

    @abstractmethod
    def order_book(self): ...

    @abstractmethod
    def trade_book(self): ...

    @abstractmethod
    def positions(self): ...

    @abstractmethod
    def holdings(self): ...

    @abstractmethod
    def place_order(self, order): ...

    @abstractmethod
    def modify_order(self, order): ...

    @abstractmethod
    def cancel_order(self, order_id, variety="NORMAL"): ...
