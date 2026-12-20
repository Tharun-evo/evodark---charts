"""Angel One adapter: implements MarketDataProvider + BrokerAdapter on top of one AngelSession.
Order placement here is a thin, validated pass-through; the gate (live flag, explicit confirmation,
duplicate protection, audit) lives in server/trading.py and is the only caller."""
import datetime as dt
import time

from ..base import BrokerAdapter, MarketDataProvider, ProviderError
from . import client as C
from . import history as H
from . import instruments as I


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


class AngelProvider(MarketDataProvider, BrokerAdapter):
    name = "angelone"

    def __init__(self, session):
        self.sess = session

    # ----- market data -----
    def search(self, query, exch=None, itype=None, limit=30, **kw):
        return I.search(query, exch, itype, limit, **kw)

    def instrument(self, key):
        return I.get(key)

    def history(self, key, tf, start=None, end=None):
        return H.history(self.sess, key, tf, start, end)

    def supported_timeframes(self):
        from ... import timeframes as TF
        return TF.ALL

    def quotes(self, keys, mode="FULL"):
        """Batched market quotes: max 50 tokens per request (documented)."""
        out = {}
        keys = [k for k in dict.fromkeys(keys) if ":" in k]
        for i in range(0, len(keys), 50):
            grp = {}
            for k in keys[i:i + 50]:
                ex, tok = k.split(":", 1)
                grp.setdefault(ex, []).append(tok)
            d = self.sess.call("POST", C.P_QUOTE, {"mode": mode, "exchangeTokens": grp}) or {}
            for q in d.get("fetched") or []:
                key = f"{q.get('exchange')}:{q.get('symbolToken')}"
                prev = _num(q.get("close"))
                ltp = _num(q.get("ltp"))
                r = {"key": key, "symbol": q.get("tradingSymbol"), "ltp": ltp, "open": _num(q.get("open")),
                     "high": _num(q.get("high")), "low": _num(q.get("low")), "close": prev}
                if mode == "FULL":
                    depth = q.get("depth") or {}
                    r.update(chg=_num(q.get("netChange")), chgp=_num(q.get("percentChange")), atp=_num(q.get("avgPrice")),
                             vol=_num(q.get("tradeVolume")), oi=_num(q.get("opnInterest")), ltq=_num(q.get("lastTradeQty")),
                             uc=_num(q.get("upperCircuit")), lc=_num(q.get("lowerCircuit")), tbq=_num(q.get("totBuyQuan")),
                             tsq=_num(q.get("totSellQuan")), h52=_num(q.get("52WeekHigh")), l52=_num(q.get("52WeekLow")),
                             exch_time=q.get("exchFeedTime"), trade_time=q.get("exchTradeTime"),
                             depth={"buy": [{"price": x.get("price"), "qty": x.get("quantity"), "orders": x.get("orders")} for x in depth.get("buy") or []],
                                    "sell": [{"price": x.get("price"), "qty": x.get("quantity"), "orders": x.get("orders")} for x in depth.get("sell") or []]})
                elif ltp is not None and prev:
                    r.update(chg=ltp - prev, chgp=(ltp - prev) / prev * 100)
                out[key] = r
            for u in d.get("unfetched") or []:
                key = f"{u.get('exchange')}:{u.get('symbolToken')}"
                out[key] = {"key": key, "error": u.get("message"), "code": u.get("errorCode")}
        return out

    def option_greeks(self, name, expiry_iso):
        exp = dt.date.fromisoformat(expiry_iso).strftime("%d%b%Y").upper()
        try:
            rows = self.sess.call("POST", C.P_GREEKS, {"name": name.upper(), "expirydate": exp}) or []
        except ProviderError as e:
            return {"error": str(e), "rows": []}
        out = []
        for r in rows:
            out.append({"strike": _num(r.get("strikePrice")), "option": r.get("optionType"), "delta": _num(r.get("delta")),
                        "gamma": _num(r.get("gamma")), "theta": _num(r.get("theta")), "vega": _num(r.get("vega")),
                        "iv": _num(r.get("impliedVolatility")), "volume": _num(r.get("tradeVolume"))})
        return {"rows": out}

    def oi_history(self, key, tf="1D", days=30):
        from ... import timeframes as TF
        ins = I.get(key)
        end = time.time()
        body = {"exchange": ins["exch"], "symboltoken": ins["token"], "interval": TF.NATIVE.get(tf, "ONE_DAY"),
                "fromdate": H._fmt(end - days * 86400), "todate": H._fmt(end)}
        rows = self.sess.call("POST", C.P_OI, body) or []
        return [[int(dt.datetime.fromisoformat(r["time"]).timestamp()), r.get("oi")] for r in rows]

    # ----- broker (read) -----
    def profile(self):
        p = self.sess.call("GET", C.P_PROFILE) or {}
        return {"name": p.get("name"), "exchanges": p.get("exchanges"), "products": p.get("products"), "broker": "Angel One"}

    def funds(self):
        return self.sess.call("GET", C.P_RMS)

    def order_book(self):
        return self.sess.call("GET", C.P_ORDERBOOK) or []

    def trade_book(self):
        return self.sess.call("GET", C.P_TRADEBOOK) or []

    def positions(self):
        return self.sess.call("GET", C.P_POSITIONS) or []

    def holdings(self):
        return self.sess.call("GET", C.P_HOLDINGS) or {}

    def order_status(self, unique_order_id):
        return self.sess.call("GET", C.P_ORDER_DETAILS + unique_order_id)

    def gtt_list(self):
        return self.sess.call("POST", C.P_GTT_LIST, {"status": ["NEW", "ACTIVE"], "page": 1, "count": 50}) or []

    # ----- broker (write) — only called through server/trading.py -----
    def build_order(self, o):
        ins = I.get(o["key"])
        if not ins:
            raise ProviderError("unknown instrument", "NOINST", 400)
        return {"variety": o.get("variety", "NORMAL"), "tradingsymbol": ins["symbol"], "symboltoken": ins["token"],
                "transactiontype": o["side"], "exchange": ins["exch"], "ordertype": o["otype"],
                "producttype": {"MIS": "INTRADAY", "CNC": "DELIVERY", "NRML": "CARRYFORWARD"}.get(o.get("product", "MIS"), "INTRADAY"),
                "duration": "DAY", "price": str(o.get("price") or 0), "triggerprice": str(o.get("trigger") or 0),
                "quantity": str(int(o["qty"])), "ordertag": o.get("client_id", "")[:20]}

    def place_order(self, order):
        return self.sess.call("POST", C.P_PLACE, self.build_order(order), retry_auth=False)

    def modify_order(self, order):
        body = self.build_order(order)
        body["orderid"] = order["orderid"]
        return self.sess.call("POST", C.P_MODIFY, body, retry_auth=False)

    def cancel_order(self, order_id, variety="NORMAL"):
        return self.sess.call("POST", C.P_CANCEL, {"variety": variety, "orderid": order_id}, retry_auth=False)
