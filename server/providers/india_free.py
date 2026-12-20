"""Free Indian market data (no API key): NSE / BSE stocks and the main indices from Yahoo Finance's public chart API.

Use it when a person has no Angel One SmartAPI account, or chooses "Free data" in Broker account -> Connection.
  * Search and symbol details come from the Angel One scrip master, which is a public file (no login needed).
  * Prices are DELAYED (usually a few minutes for NSE/BSE on Yahoo) and every chart/quote says so.
  * F&O, MCX and currency contracts are not available for free; they ask for the Angel One API instead.
"""
import concurrent.futures as cf
import threading
import time

from . import yahoo
from .base import MarketDataProvider, ProviderError
from .angel import instruments as I

SOURCE = "Free data (Yahoo Finance) · delayed"
NEEDS_API = ("F&O, MCX and currency contracts need live exchange data: connect your Angel One API "
             "(Broker account tab -> Connection) and choose 'Angel One API' as the price source")

# Angel One index token -> Yahoo Finance ticker (each checked against Yahoo, Dec 2026)
INDEX = {
    "99926000": "^NSEI", "99926009": "^NSEBANK", "99926037": "NIFTY_FIN_SERVICE.NS", "99926074": "NIFTY_MID_SELECT.NS",
    "99926017": "^INDIAVIX", "99926013": "^NSMIDCP", "99926012": "^CNX100", "99926033": "^CNX200", "99926004": "^CRSLDX",
    "99926011": "NIFTY_MIDCAP_100.NS", "99926014": "^NSEMDCP50", "99926060": "NIFTYMIDCAP150.NS", "99926032": "^CNXSC",
    "99926062": "NIFTYSMLCAP250.NS", "99926008": "^CNXIT", "99926029": "^CNXAUTO", "99926023": "^CNXPHARMA",
    "99926021": "^CNXFMCG", "99926030": "^CNXMETAL", "99926018": "^CNXREALTY", "99926020": "^CNXENERGY",
    "99926025": "^CNXPSUBANK", "99926047": "NIFTY_PVT_BANK.NS", "99926031": "^CNXMEDIA", "99926019": "^CNXINFRA",
    "99926022": "^CNXMNC", "99926024": "^CNXPSE", "99926026": "^CNXSERVICE", "99926036": "^CNXCONSUM",
    "99926035": "^CNXCMDT", "99919000": "^BSESN", "99919002": "BSE-100.BO",
}

# weeks and months are built from (corrected) daily bars, so the latest session is never missing
NATIVE = {k: v for k, v in yahoo.TF.items() if k not in ("1W", "1M")}

_q, _q_lock = {}, threading.Lock()
QUOTE_TTL = 20


def ticker(ins):
    """Yahoo ticker for an instrument, or None when there is no free source for it."""
    if not ins:
        return None
    ex, typ, tok = ins.get("exch"), ins.get("type"), str(ins.get("token"))
    if typ == "INDEX":
        return INDEX.get(tok)
    if ex == "NSE" and typ == "EQ":
        sym = ins.get("symbol") or ""
        for suf in ("-EQ", "-BE", "-BZ", "-SM", "-ST"):
            if sym.endswith(suf):
                sym = sym[: -len(suf)]
                break
        return f"{sym}.NS" if sym else None
    if ex == "BSE" and typ == "EQ":
        # Yahoo keeps only ~3 weeks of daily BSE history, so a company also listed on NSE uses its NSE price
        twin = _nse_twin(ins.get("name"))
        if twin:
            return twin
        return f"{ins.get('symbol')}.BO" if ins.get("symbol") else None
    return None


_twins = {"loaded": None, "map": {}}


def _nse_twin(name):
    if not name:
        return None
    if _twins["loaded"] != I.STATE.get("loaded"):
        m = {}
        for x in I.LIST:
            if x.get("exch") == "NSE" and x.get("type") == "EQ" and str(x.get("symbol", "")).endswith("-EQ"):
                m.setdefault(x.get("name"), x["symbol"][:-3] + ".NS")
        _twins.update(loaded=I.STATE.get("loaded"), map=m)
    return _twins["map"].get(name)


def supported(key):
    return ticker(I.get(key)) is not None


def _quote(key):
    with _q_lock:
        hit = _q.get(key)
    if hit and time.time() - hit[0] < QUOTE_TTL:
        return hit[1]
    ins = I.get(key)
    sym = ticker(ins)
    q = None
    if sym:
        try:
            q = yahoo.quote_sym(sym, SOURCE)
        except Exception:
            q = None
    if q:
        q = {**q, "key": key, "symbol": ins.get("symbol"), "src": "free", "delayed": True}
    with _q_lock:
        _q[key] = (time.time(), q)
    return q


class FreeIndiaProvider(MarketDataProvider):
    name = "free"

    def search(self, query, exch=None, itype=None, limit=30, **kw):
        return I.search(query, exch, itype, limit, **kw)

    def instrument(self, key):
        return I.get(key)

    def supported_timeframes(self):
        from ... import timeframes as TF
        return [t for t in TF.ALL if not t.endswith("s")]

    def history(self, key, tf, start=None, end=None):
        ins = I.get(key)
        if not ins:
            raise ProviderError(f"unknown instrument {key}", "NOINST", 404)
        sym = ticker(ins)
        if not sym:
            raise ProviderError(NEEDS_API, "NEEDS_API", 403)
        if tf.endswith("s"):
            raise ProviderError("Seconds charts need live ticks: use 1m or higher with free data", "TF", 400)
        r = yahoo.history_sym(sym, tf, start, end, SOURCE, native=NATIVE, fill_daily=True)
        r["src"] = "free"
        if ins.get("exch") == "BSE" and sym.endswith(".NS"):
            r["source"] = "Free data (Yahoo Finance, NSE price) · delayed"
        return r

    def quotes(self, keys, mode="FULL"):
        keys = [k for k in dict.fromkeys(keys) if ":" in k]
        out = {}
        ok = [k for k in keys if supported(k)]
        for k in keys:
            if k not in ok:
                out[k] = {"key": k, "error": NEEDS_API, "code": "NEEDS_API"}
        with cf.ThreadPoolExecutor(8) as ex:
            for k, q in zip(ok, ex.map(_quote, ok)):
                out[k] = q or {"key": k, "error": "Free data has no price for this symbol right now", "code": "NODATA"}
        return out


PROVIDER = FreeIndiaProvider()


class FreeIndiaStream:
    """Polls free quotes every 5 s for the symbols on screen. Ticks are marked delayed (src 'free')."""

    def __init__(self, on_ticks=None):
        self.on_ticks = on_ticks
        self.subs, self.last = {}, {}
        self.lock = threading.RLock()
        self.running = False
        self.status = {"state": "stopped", "connected_at": None, "ticks": 0, "last_tick_at": None, "errors": []}

    def start(self):
        if not self.running:
            self.running = True
            threading.Thread(target=self._loop, daemon=True, name="india-free").start()

    def stop(self):
        self.running = False

    def subscribe(self, keys, mode="QUOTE"):
        with self.lock:
            for k in keys:
                if supported(k):
                    self.subs[k] = 1
        return keys

    def unsubscribe(self, keys):
        with self.lock:
            for k in keys:
                self.subs.pop(k, None)

    def snapshot(self, keys=None):
        with self.lock:
            return dict(self.last) if keys is None else {k: self.last[k] for k in keys if k in self.last}

    def health(self):
        return {**self.status, "errors": self.status["errors"][-20:], "subscriptions": len(self.subs), "stale": False}

    def _loop(self):
        self.status.update(state="live", connected_at=time.time())
        while self.running:
            with self.lock:
                keys = list(self.subs)
            batch = {}
            if keys:
                with cf.ThreadPoolExecutor(8) as ex:
                    res = list(zip(keys, ex.map(_quote, keys)))
                for k, q in res:
                    if not q or q.get("ltp") is None:
                        continue
                    prev = self.last.get(k)
                    if prev and prev["ltp"] == q["ltp"] and prev.get("t") == q.get("t"):
                        continue
                    tick = {**q, "rx": time.time()}
                    with self.lock:
                        self.last[k] = tick
                    batch[k] = tick
            if batch and self.on_ticks:
                self.status["ticks"] += len(batch)
                self.status["last_tick_at"] = time.time()
                try:
                    self.on_ticks(batch)
                except Exception as e:
                    self.status["errors"].append({"ts": time.time(), "msg": str(e)[:100]})
            time.sleep(5)
