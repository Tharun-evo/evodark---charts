"""Forex & metals ("FX:" keys, e.g. FX:XAUUSD, FX:EURUSD): one symbol per pair, served from the best real source
available to the user, picked automatically and always named in the chart:

  1. MetaTrader 5   the owner's broker feed via MWS_Feed (real spot bid prices, ticks 10x a second) when it is live
  2. OANDA v20      the user's own OANDA API token (free practice account): real-time spot bid prices + streaming
  3. Yahoo Finance  no key: history and delayed quotes only; gold/silver are COMEX futures there (labelled)

Each chart's history and its live ticks come from the same source (ticks carry "src"; the chart ignores ticks from
any other source), so sources are never mixed inside one chart. Kraken spot FX and the PAXG/XAUT gold tokens were
removed from this section: Kraken's thin EURUSD book printed wicks hundreds of pips long that never traded
interbank (see docs/GLOBAL_MARKETS.md, audit)."""
import concurrent.futures
import json
import threading
import time

from . import mt5, oanda, yahoo
from .base import MarketDataProvider, ProviderError

CCY = {"EUR": "Euro", "USD": "U.S. Dollar", "GBP": "British Pound", "JPY": "Japanese Yen", "AUD": "Australian Dollar",
       "CAD": "Canadian Dollar", "CHF": "Swiss Franc", "NZD": "New Zealand Dollar", "XAU": "Gold (troy oz)", "XAG": "Silver (troy oz)"}
METALS = ["XAUUSD", "XAGUSD"]
MAJORS = ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD"]
MINORS = ["EURJPY", "GBPJPY", "EURGBP", "EURCHF", "EURAUD", "EURCAD", "EURNZD", "GBPCHF", "GBPAUD", "GBPCAD", "GBPNZD",
          "AUDJPY", "AUDNZD", "AUDCAD", "AUDCHF", "CADJPY", "CHFJPY", "NZDJPY", "NZDCAD", "NZDCHF", "CADCHF"]
ALL = METALS + MAJORS + MINORS


def _ins(canon, rank):
    b, q = canon[:3], canon[3:]
    metal = b in ("XAU", "XAG")
    tick = 0.01 if b == "XAU" else 0.001 if b == "XAG" or q == "JPY" else 0.00001
    return {"key": f"FX:{canon}", "exch": "FX", "token": canon, "symbol": canon, "display": canon,
            "name": f"{CCY[b].replace(' (troy oz)', '')} / {CCY[q]}" + (" (spot)" if metal else ""),
            "type": "COMMODITY" if metal else "FOREX", "expiry": None, "strike": None, "option": None, "lot": 1, "step": 0.01,
            "tick": tick, "contract": 100 if b == "XAU" else 5000 if b == "XAG" else 100000, "rank": rank,
            "group": "Metals" if metal else "Majors" if canon in MAJORS else "Minors"}


LIST = [_ins(c, i) for i, c in enumerate(ALL)]
BY_KEY = {i["key"]: i for i in LIST}


def get(key):
    return BY_KEY.get(key) if key and key.startswith("FX:") else None


def search(q, exch=None, itype=None, limit=30):
    if exch and exch != "FX":
        return []
    if itype and itype not in ("FOREX", "COMMODITY"):
        return []
    q = (q or "").upper().replace("/", "").replace(" ", "")
    alias = {"GOLD": "XAUUSD", "SILVER": "XAGUSD"}
    q = alias.get(q, q)
    res = []
    for i in LIST:
        if itype and i["type"] != itype:
            continue
        if q and q not in i["display"] and q not in i["name"].upper().replace(" ", ""):
            continue
        res.append(((0 if i["display"] == q else 1 if i["display"].startswith(q) else 2) + i["rank"] / 100, i))
    res.sort(key=lambda r: r[0])
    return [r[1] for r in res[:limit]]


# ------------------------------------------------------------------ source selection
def pick(uid, canon):
    """'mt5' | 'oanda' | 'yahoo' for this user and symbol, best first."""
    if mt5.connected() and mt5.resolve(canon):
        return "mt5"
    if oanda.creds(uid):
        return "oanda"
    return "yahoo"


def sources(uid):
    """What the user would get right now (for the Account panel / docs)."""
    st = oanda.status(uid)
    return {"mt5": mt5.connected(), "mt5_server": mt5.STATE.get("server"), "oanda": st, "active": pick(uid, "EURUSD"),
            "yahoo": True}


def _mt5_snapshot():
    try:
        d = json.loads((mt5.DIR / "ticks.json").read_text(errors="replace"))
    except (OSError, ValueError):
        return {}, 0
    return {t["s"]: t for t in d.get("t", [])}, d.get("off", 0)


_yq = {}
_yq_lock = threading.Lock()


def _yahoo_quote(canon):
    with _yq_lock:
        hit = _yq.get(canon)
    if hit and time.time() - hit[0] < 20:
        return hit[1]
    try:
        q = yahoo.quote(canon)
    except Exception:
        q = None
    with _yq_lock:
        _yq[canon] = (time.time(), q)
    return q


class FXProvider(MarketDataProvider):
    """Bound to one user (their OANDA token, if any)."""
    name = "fx"

    def __init__(self, uid=None):
        self.uid = uid

    def search(self, query, exch=None, itype=None, limit=30, **kw):
        return search(query, exch, itype, limit)

    def instrument(self, key):
        return get(key)

    def history(self, key, tf, start=None, end=None):
        ins = get(key)
        if not ins:
            raise ProviderError("unknown forex symbol", "NOINST", 404)
        canon = ins["token"]
        src = pick(self.uid, canon)
        if src == "mt5":
            sym = mt5.resolve(canon)
            r = mt5.PROVIDER.history(f"MT5:{sym}", tf, start, end)
            r["source"] = f"MetaTrader 5 · {mt5.STATE.get('server') or 'broker'} {sym} · spot bid, real time"
        elif src == "oanda":
            r = oanda.history(oanda.creds(self.uid), canon, tf, start, end)
        else:
            r = yahoo.history(canon, tf, start, end)
        r["src"] = src
        r["source"] = "Source: " + r["source"]
        return r

    def quotes(self, keys, mode="FULL"):
        canons = {k: get(k)["token"] for k in keys if get(k)}
        by = {}
        for k, c in canons.items():
            by.setdefault(pick(self.uid, c), []).append((k, c))
        out = {}
        if by.get("mt5"):
            snap, off = _mt5_snapshot()
            for k, c in by["mt5"]:
                t = snap.get(mt5.resolve(c))
                if t:
                    out[k] = {"key": k, "symbol": c, "ltp": t["b"], "bid": t["b"], "ask": t["a"], "open": t["o"], "high": t["h"], "low": t["lo"],
                              "close": t["pc"] or None, "chg": t["b"] - t["pc"] if t["pc"] else None,
                              "chgp": (t["b"] / t["pc"] - 1) * 100 if t["pc"] else None, "t": t["ms"] / 1000 - off, "src": "mt5",
                              "note": "MetaTrader 5 broker feed (bid)"}
        if by.get("oanda"):
            try:
                q = oanda.quotes(oanda.creds(self.uid), [c for _, c in by["oanda"]])
            except ProviderError:
                q = {}
            for k, c in by["oanda"]:
                if c in q:
                    out[k] = {"key": k, "symbol": c, **q[c], "note": "OANDA (bid)"}
        if by.get("yahoo"):
            with concurrent.futures.ThreadPoolExecutor(8) as ex:
                res = dict(zip([k for k, _ in by["yahoo"]], ex.map(_yahoo_quote, [c for _, c in by["yahoo"]])))
            for k, c in by["yahoo"]:
                if res.get(k):
                    out[k] = {"key": k, "symbol": c, **res[k], "delayed": True}
        return out


_providers = {}


def provider(uid):
    p = _providers.get(uid)
    if p is None:
        p = _providers[uid] = FXProvider(uid)
    return p


PROVIDER = FXProvider(None)


# ------------------------------------------------------------------ live streams
class FXMT5Stream(mt5.MT5Stream):
    """The MT5 file feed re-keyed to FX:<canonical> (XAUUSD.m -> FX:XAUUSD)."""

    def key_of(self, sym):
        for i in mt5.LIST:
            if i["token"] == sym:
                return f"FX:{i['canon']}" if i.get("canon") else None
        return None


class YahooStream:
    """No-key fallback: polls Yahoo every 5 s for subscribed symbols. Ticks are marked delayed (src 'yahoo')."""

    def __init__(self, on_ticks=None):
        self.on_ticks = on_ticks
        self.subs, self.last = {}, {}
        self.lock = threading.RLock()
        self.running = False
        self.status = {"state": "stopped", "connected_at": None, "ticks": 0, "dropped_dupe": 0, "dropped_old": 0, "last_tick_at": None,
                       "last_tick_key": None, "errors": [], "reconnects": [], "failed_subs": [], "last_pong": None, "bytes": 0}

    def start(self):
        if not self.running:
            self.running = True
            threading.Thread(target=self._loop, daemon=True, name="fx-yahoo").start()

    def stop(self):
        self.running = False

    def subscribe(self, keys, mode="QUOTE"):
        with self.lock:
            for k in keys:
                self.subs[k] = 2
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
        self.status.update(state="live (delayed, polling 5 s)", connected_at=time.time())
        while self.running:
            with self.lock:
                keys = list(self.subs)
            batch = {}
            for k in keys:
                ins = get(k)
                q = _yahoo_quote(ins["token"]) if ins else None
                if not q:
                    continue
                prev = self.last.get(k)
                if prev and prev["ltp"] == q["ltp"] and prev["t"] == q["t"]:
                    continue
                tick = {"key": k, **q, "rx": time.time(), "delayed": True}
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


def stream_for(key, uid=None):
    ins = get(key)
    if not ins:
        return None
    src = pick(uid, ins["token"])
    return "fx:mt5" if src == "mt5" else f"fx:oanda:{uid}" if src == "oanda" else "fx:yahoo"


def make_stream(sid, on_ticks):
    if sid == "fx:mt5":
        return FXMT5Stream(on_ticks)
    if sid.startswith("fx:oanda:"):
        return oanda.OandaStream(int(sid[9:]), on_ticks)
    return YahooStream(on_ticks)
