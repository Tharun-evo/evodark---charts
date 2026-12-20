"""Free public market data (no account, no key): Binance spot (crypto). Kraken spot (fiat pairs, gold tokens) is
switched off (see KRAKEN_FX); forex and metals live in providers/fx.py. Instruments, historical candles, quotes and live WebSocket streams with the same shapes as
the Angel One adapter, so charts, alerts, paper trading and the watchlist work unchanged.

Licensing: these are exchanges' public market-data APIs, fine for personal use. Showing them to other users or
selling access needs each exchange's redistribution terms (see docs/LICENSING.md).
Time zone: crypto/forex trade 24x7; daily/weekly/monthly bars follow UTC like the exchanges."""
import collections
import datetime as dt
import json
import threading
import time
import urllib.parse
import urllib.request

import websocket

from .base import MarketDataProvider, ProviderError

UA = {"User-Agent": "mws-charts/1.0"}
EXCH = ("BINANCE", "KRAKEN")
_lock = threading.Lock()
LIST, BY_KEY = [], {}
STATE = {"loaded": 0, "count": 0, "error": None}

# Kraken spot FX and the PAXG/XAUT gold tokens are no longer listed (Nov 2026 audit): Kraken's thin fiat order books
# print stray trades as wicks up to hundreds of pips that never traded interbank (EURUSD 1H: 83% of bars had a wick
# beyond Yahoo's by 5+ pips, max 880 pips). Forex, gold and silver now come from providers/fx.py (MT5 / OANDA / Yahoo).
# Add a pair back here only after it passes scripts/fx_audit.py.
KRAKEN_FX = {}
FX_NAMES = {"EUR": "Euro", "USD": "U.S. Dollar", "GBP": "British Pound", "JPY": "Japanese Yen", "AUD": "Australian Dollar",
            "CAD": "Canadian Dollar", "CHF": "Swiss Franc", "PAXG": "PAX Gold (1 troy oz)", "XAUT": "Tether Gold (1 troy oz)"}


def _get(url, timeout=20):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return json.loads(r.read())


# ------------------------------------------------------------------ instruments
def load(force=False):
    with _lock:
        if LIST and not force and time.time() - STATE["loaded"] < 12 * 3600:
            return len(LIST)
        out = []
        try:
            info = _get("https://api.binance.com/api/v3/exchangeInfo?permissions=SPOT", 40)
            vol = {t["symbol"]: float(t["quoteVolume"]) for t in _get("https://api.binance.com/api/v3/ticker/24hr", 40)}
            syms = [s for s in info["symbols"] if s["status"] == "TRADING" and s["quoteAsset"] in ("USDT", "USDC", "FDUSD", "BTC")]
            syms.sort(key=lambda s: -vol.get(s["symbol"], 0) * (1 if s["quoteAsset"] != "BTC" else 60000))
            for rank, s in enumerate(syms[:400]):
                f = {x["filterType"]: x for x in s["filters"]}
                tick = float(f.get("PRICE_FILTER", {}).get("tickSize", "0.01")); step = float(f.get("LOT_SIZE", {}).get("stepSize", "0.00001"))
                out.append({"key": f"BINANCE:{s['symbol']}", "exch": "BINANCE", "token": s["symbol"], "symbol": s["symbol"],
                            "display": s["symbol"], "name": f"{s['baseAsset']} / {s['quoteAsset']}", "type": "CRYPTO",
                            "expiry": None, "strike": None, "option": None, "lot": 1, "step": step, "tick": tick, "rank": rank})
        except Exception as e:
            STATE["error"] = f"binance: {str(e)[:120]}"
        try:
            pairs = _get("https://api.kraken.com/0/public/AssetPairs", 30)["result"] if KRAKEN_FX else {}
            for k, disp in KRAKEN_FX.items():
                p = pairs.get(k)
                if not p:
                    continue
                base, quote = p["wsname"].split("/")
                tick = 10 ** -int(p.get("pair_decimals", 5))
                gold = base in ("PAXG", "XAUT")
                out.append({"key": f"KRAKEN:{disp}", "exch": "KRAKEN", "token": k, "symbol": p["wsname"], "display": disp,
                            "name": f"{FX_NAMES.get(base, base)} / {FX_NAMES.get(quote, quote)} (Kraken spot)", "type": "COMMODITY" if gold else "FOREX",
                            "expiry": None, "strike": None, "option": None, "lot": 1, "step": float(p.get("lot_decimals") and 10 ** -int(p["lot_decimals"]) or 1e-8),
                            "tick": tick, "rank": 0 if disp == "EURUSD" else 5})
        except Exception as e:
            STATE["error"] = (STATE["error"] or "") + f" kraken: {str(e)[:120]}"
        if out:
            LIST[:] = out
            BY_KEY.clear()
            BY_KEY.update({x["key"]: x for x in out})
            STATE.update(loaded=time.time(), count=len(out))
        return len(LIST)


def get(key):
    if not key or key.split(":", 1)[0] not in EXCH:
        return None
    if not LIST:
        load()
    return BY_KEY.get(key)


def search(q, exch=None, itype=None, limit=30):
    if exch and exch not in EXCH:
        return []
    if itype and itype not in ("CRYPTO", "FOREX", "COMMODITY"):
        return []
    if not LIST:
        load()
    q = (q or "").upper().replace("/", "").replace(" ", "")
    res = []
    for i in LIST:
        if exch and i["exch"] != exch:
            continue
        if itype and i["type"] != itype:
            continue
        hay = i["display"] + " " + i["name"].upper().replace(" ", "")
        if q and q not in hay:
            continue
        score = (0 if i["display"] == q else 1 if i["display"].startswith(q) else 3) + i["rank"] / 100
        res.append((score, i))
    res.sort(key=lambda r: r[0])
    return [r[1] for r in res[:limit]]


# ------------------------------------------------------------------ timeframes (UTC)
UNIT = {"s": 1, "m": 60, "H": 3600, "D": 86400, "W": 604800}
BIN_TF = {"1s": "1s", "1m": "1m", "3m": "3m", "5m": "5m", "15m": "15m", "30m": "30m", "1H": "1h", "2H": "2h", "4H": "4h",
          "6H": "6h", "8H": "8h", "12H": "12h", "1D": "1d", "3D": "3d", "1W": "1w", "1M": "1M"}
KRA_TF = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "1H": 60, "4H": 240, "1D": 1440, "1W": 10080}


def _secs(tf):
    n, u = int(tf[:-1]), tf[-1]
    return n * 2592000 if u == "M" else n * UNIT[u]


def bucket(t, tf):
    n, u = int(tf[:-1]), tf[-1]
    if u in "smHD":
        step = n * UNIT[u]
        return t - t % step
    d = dt.datetime.fromtimestamp(t, dt.timezone.utc)
    if u == "W":
        mon = (d - dt.timedelta(days=d.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        wk = int(mon.timestamp()) // 604800
        return int(mon.timestamp()) - (wk % n) * 604800 if n > 1 else int(mon.timestamp())
    idx = d.year * 12 + d.month - 1
    idx -= idx % n
    return int(dt.datetime(idx // 12, idx % 12 + 1, 1, tzinfo=dt.timezone.utc).timestamp())


def aggregate(bars, tf):
    out, cur = [], None
    for t, o, h, l, c, v in bars:
        b = bucket(t, tf)
        if cur and cur[0] == b:
            cur[2] = max(cur[2], h); cur[3] = min(cur[3], l); cur[4] = c; cur[5] += v
        else:
            if cur:
                out.append(cur)
            cur = [b, o, h, l, c, v]
    if cur:
        out.append(cur)
    return out


def _base_tf(tf, native):
    if tf in native:
        return tf, False
    want = _secs(tf)
    best = None
    for b in native:
        s = _secs(b)
        if s <= want and want % s == 0 and (best is None or s > _secs(best)):
            best = b
    if best is None:
        raise ProviderError(f"{tf} is not available for this market", "TF", 400)
    return best, True


def _binance_1s(symbol, start, end):
    """Real 1-second klines in [start, end] (at most 24 windows of 1000 s, requested in parallel), ascending."""
    import concurrent.futures as cf
    wins, b = [], end
    while b > start and len(wins) < 24:
        a = max(start, b - 999)
        wins.append((a, b))
        b = a - 1

    def one(w):
        q = urllib.parse.urlencode({"symbol": symbol, "interval": "1s", "limit": 1000, "startTime": w[0] * 1000, "endTime": w[1] * 1000 + 999})
        return _get("https://api.binance.com/api/v3/klines?" + q)
    try:
        with cf.ThreadPoolExecutor(12) as ex:
            pages = list(ex.map(one, wins))
    except Exception as e:
        raise ProviderError(f"Binance history: {str(e)[:100]}", "NET", 503)
    seen, out = set(), []
    for rows in pages:
        for r in rows or []:
            t = r[0] // 1000
            if t >= start and t not in seen:
                seen.add(t)
                out.append([t, float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])])
    out.sort(key=lambda x: x[0])
    return out


class PublicProvider(MarketDataProvider):
    name = "public"

    def __init__(self):
        self._cache = {}

    def search(self, query, exch=None, itype=None, limit=30, **kw):
        return search(query, exch, itype, limit)

    def instrument(self, key):
        return get(key)

    def history(self, key, tf, start=None, end=None):
        ins = get(key)
        if not ins:
            raise ProviderError("unknown instrument", "NOINST", 404)
        ck = (key, tf, int(start or 0) // 30, int(end or 0) // 30)
        hit = self._cache.get(ck)
        if hit and time.time() - hit[0] < 5:
            return hit[1]
        end = int(end or time.time())
        if ins["exch"] == "BINANCE":
            base, agg = _base_tf(tf, BIN_TF)
            sec = _secs(base)
            want = 1500 * (_secs(tf) // sec if agg else 1)
            start = int(start) if start else end - min(want, 24000 if base == "1s" else 5000) * sec
            bars, cursor = [], end * 1000
            if base == "1s":                                      # seconds charts: up to 24 x 1000 one-second klines, fetched in parallel
                bars = _binance_1s(ins["token"], max(start, end - 24000), end)
            for _ in range(0 if base == "1s" else 6):             # up to 6000 bars, newest first
                q = urllib.parse.urlencode({"symbol": ins["token"], "interval": BIN_TF[base], "limit": 1000, "endTime": cursor})   # newest 1000 before cursor
                try:
                    rows = _get("https://api.binance.com/api/v3/klines?" + q)
                except Exception as e:
                    raise ProviderError(f"Binance history: {str(e)[:100]}", "NET", 503)
                if not rows:
                    break
                bars = [[r[0] // 1000, float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])] for r in rows if r[0] // 1000 >= start] + bars
                if len(rows) < 1000 or rows[0][0] // 1000 <= start:
                    break
                cursor = rows[0][0] - 1
            source = "Binance public market data"
        else:
            base, agg = _base_tf(tf, KRA_TF)
            try:
                r = _get(f"https://api.kraken.com/0/public/OHLC?pair={ins['token']}&interval={KRA_TF[base]}" + (f"&since={int(start)}" if start else ""))
            except Exception as e:
                raise ProviderError(f"Kraken history: {str(e)[:100]}", "NET", 503)
            if r.get("error"):
                raise ProviderError(f"Kraken: {r['error']}", "KRAKEN", 502)
            rows = next(v for k, v in r["result"].items() if k != "last")
            bars = [[int(x[0]), float(x[1]), float(x[2]), float(x[3]), float(x[4]), float(x[6])] for x in rows]
            bars = [b for b in bars if (not start or b[0] >= start) and b[0] <= end]
            source = "Kraken public market data (last 720 bars per interval)"
        if agg:
            bars = aggregate(bars, tf)
        res = {"bars": bars, "tf": tf, "native": base, "aggregated": agg, "from": bars[0][0] if bars else start, "to": end, "source": source, "utc_sessions": True}
        self._cache[ck] = (time.time(), res)
        if len(self._cache) > 300:
            self._cache.clear()
        return res

    def quotes(self, keys, mode="FULL"):
        out = {}
        bk = [get(k) for k in keys if k.startswith("BINANCE:")]
        kk = [get(k) for k in keys if k.startswith("KRAKEN:")]
        if any(bk):
            syms = json.dumps([i["token"] for i in bk if i], separators=(",", ":"))
            for t in _get("https://api.binance.com/api/v3/ticker/24hr?symbols=" + urllib.parse.quote(syms)):
                key = f"BINANCE:{t['symbol']}"; ltp = float(t["lastPrice"]); prev = float(t["openPrice"])
                out[key] = {"key": key, "symbol": t["symbol"], "ltp": ltp, "open": prev, "high": float(t["highPrice"]), "low": float(t["lowPrice"]),
                            "close": prev, "chg": ltp - prev, "chgp": float(t["priceChangePercent"]), "vol": float(t["volume"]),
                            "atp": float(t["weightedAvgPrice"]), "depth": {"buy": [{"price": float(t["bidPrice"]), "qty": float(t["bidQty"]), "orders": None}],
                                                                           "sell": [{"price": float(t["askPrice"]), "qty": float(t["askQty"]), "orders": None}]},
                            "exch_time": dt.datetime.fromtimestamp(t["closeTime"] / 1000).strftime("%d-%b-%Y %H:%M:%S"), "note": "24h rolling statistics"}
        if any(kk):
            r = _get("https://api.kraken.com/0/public/Ticker?pair=" + ",".join(i["token"] for i in kk if i))["result"]
            tok2key = {i["token"]: i["key"] for i in kk if i}
            for tok, t in r.items():
                key = tok2key.get(tok) or next((v for k2, v in tok2key.items() if k2 in tok or tok in k2), None)
                if not key:
                    continue
                ltp, op = float(t["c"][0]), float(t["o"])
                out[key] = {"key": key, "symbol": key.split(":")[1], "ltp": ltp, "open": op, "high": float(t["h"][1]), "low": float(t["l"][1]),
                            "close": op, "chg": ltp - op, "chgp": (ltp / op - 1) * 100 if op else None, "vol": float(t["v"][1]), "atp": float(t["p"][1]),
                            "depth": {"buy": [{"price": float(t["b"][0]), "qty": float(t["b"][2]), "orders": None}], "sell": [{"price": float(t["a"][0]), "qty": float(t["a"][2]), "orders": None}]},
                            "note": "change vs today's UTC open"}
        return out


PROVIDER = PublicProvider()


# ------------------------------------------------------------------ live streams
class _BaseStream:
    """Same interface as the Angel One Stream (subscribe/unsubscribe/snapshot/health/start/stop/last/status)."""
    URL = ""

    def __init__(self, on_ticks=None):
        self.on_ticks = on_ticks
        self.subs = {}
        self.lock = threading.RLock()
        self.ws = None
        self.running = False
        self.last = {}
        self.status = {"state": "stopped", "connected_at": None, "ticks": 0, "dropped_dupe": 0, "dropped_old": 0, "last_tick_at": None,
                       "last_tick_key": None, "errors": collections.deque(maxlen=50), "reconnects": collections.deque(maxlen=50),
                       "failed_subs": collections.deque(maxlen=50), "last_pong": None, "bytes": 0}
        self._pending = set()
        self._plock = threading.Lock()

    def start(self):
        if self.running:
            return
        self.running = True
        threading.Thread(target=self._loop, daemon=True, name=self.__class__.__name__).start()
        threading.Thread(target=self._flush_loop, daemon=True).start()

    def stop(self):
        self.running = False
        try:
            self.ws and self.ws.close()
        except Exception:
            pass

    def snapshot(self, keys=None):
        with self.lock:
            return dict(self.last) if keys is None else {k: self.last[k] for k in keys if k in self.last}

    def health(self):
        s = dict(self.status)
        for k in ("errors", "reconnects", "failed_subs"):
            s[k] = list(s[k])[-20:]
        s["subscriptions"] = len(self.subs)
        s["stale"] = bool(self.status["last_tick_at"] and time.time() - self.status["last_tick_at"] > 60)
        return s

    def _emit(self, key, upd):
        with self.lock:
            cur = dict(self.last.get(key) or {"key": key})
            cur.update(upd)
            cur["rx"] = time.time()
            self.last[key] = cur
        self.status["ticks"] += 1
        self.status["last_tick_at"] = time.time()
        self.status["last_tick_key"] = key
        with self._plock:
            self._pending.add(key)

    def _flush_loop(self):
        while self.running:
            time.sleep(0.2)                                       # 5 batches per second
            with self._plock:
                keys, self._pending = self._pending, set()
            if keys and self.on_ticks:
                with self.lock:
                    batch = {k: dict(self.last[k]) for k in keys if k in self.last}
                try:
                    self.on_ticks(batch)
                except Exception as e:
                    self.status["errors"].append({"ts": time.time(), "msg": f"listener: {str(e)[:100]}"})

    def subscribe(self, keys, mode="QUOTE"):
        new = []
        with self.lock:
            for k in keys:
                m = 3 if mode == "SNAP" else 2
                if self.subs.get(k, 0) >= m:
                    continue
                self.subs[k] = m
                new.append(k)
        if new and self.status["state"] == "live":
            self._send_sub(new, True)
        return new

    def unsubscribe(self, keys):
        gone = []
        with self.lock:
            for k in keys:
                if self.subs.pop(k, None):
                    gone.append(k)
        if gone and self.status["state"] == "live":
            self._send_sub(gone, False)

    def _loop(self):
        wait = 1
        while self.running:
            def on_open(ws):
                self.status.update(state="live", connected_at=time.time())
                with self.lock:
                    keys = list(self.subs)
                if keys:
                    self._send_sub(keys, True)
            self.ws = websocket.WebSocketApp(self.URL, on_open=on_open, on_message=lambda ws, m: self._on_message(m),
                                             on_error=lambda ws, e: self.status["errors"].append({"ts": time.time(), "msg": str(e)[:160]}))
            started = time.time()
            self.ws.run_forever(ping_interval=20, ping_timeout=10)
            if not self.running:
                break
            self.status["state"] = "reconnecting"
            self.status["reconnects"].append({"ts": time.time(), "after_s": round(time.time() - started, 1)})
            if time.time() - started > 60:
                wait = 1
            time.sleep(wait)
            wait = min(wait * 2, 30)


class BinanceStream(_BaseStream):
    """aggTrade (every trade, for price + volume), kline_1d (UTC day OHLCV), depth10@100ms in depth mode."""
    URL = "wss://stream.binance.com:9443/stream"

    def __init__(self, on_ticks=None):
        super().__init__(on_ticks)
        self._id = 0
        self.cvol = collections.defaultdict(float)

    def _streams(self, key):
        s = key.split(":", 1)[1].lower()
        out = [f"{s}@aggTrade", f"{s}@kline_1d", f"{s}@bookTicker"]
        if self.subs.get(key) == 3:
            out.append(f"{s}@depth10@100ms")
        return out

    def _send_sub(self, keys, on):
        params = [x for k in keys for x in (self._streams(k) if on else [f"{k.split(':', 1)[1].lower()}@{x}" for x in ("aggTrade", "kline_1d", "bookTicker", "depth10@100ms")])]
        for i in range(0, len(params), 150):
            self._id += 1
            try:
                self.ws.send(json.dumps({"method": "SUBSCRIBE" if on else "UNSUBSCRIBE", "params": params[i:i + 150], "id": self._id}))
            except Exception as e:
                self.status["errors"].append({"ts": time.time(), "msg": f"send: {str(e)[:100]}"})

    def _on_message(self, msg):
        self.status["bytes"] += len(msg)
        try:
            j = json.loads(msg)
        except ValueError:
            return
        d, st = j.get("data"), j.get("stream", "")
        if not d:
            return
        sym = st.split("@", 1)[0].upper()
        key = f"BINANCE:{sym}"
        if "@aggTrade" in st:
            q = float(d["q"])
            self.cvol[key] += q
            self._emit(key, {"ltp": float(d["p"]), "t": d["T"] / 1000, "ltq": q, "cvol": self.cvol[key], "seq": d["a"]})
        elif "@kline" in st:
            k = d["k"]
            self._emit(key, {"open": float(k["o"]), "high": float(k["h"]), "low": float(k["l"]), "close": float(k["o"]), "vol": float(k["v"]),
                             "ltp": float(k["c"]), "t": d["E"] / 1000, "cvol": self.cvol[key]})
        elif "@bookTicker" in st:
            self._emit(key, {"bid": float(d["b"]), "ask": float(d["a"]), "bidq": float(d["B"]), "askq": float(d["A"]), "cvol": self.cvol[key]})
        elif "@depth" in st:
            bids, asks = d.get("bids", []), d.get("asks", [])
            self._emit(key, {"depth": {"buy": [{"price": float(p), "qty": float(q), "orders": None} for p, q in bids[:10]],
                                       "sell": [{"price": float(p), "qty": float(q), "orders": None} for p, q in asks[:10]]},
                             "tbq": sum(float(q) for _, q in bids), "tsq": sum(float(q) for _, q in asks), "cvol": self.cvol[key]})


class KrakenStream(_BaseStream):
    """trade (every trade) + ticker (bid/ask, 24h stats) + book depth 10 in depth mode (Kraken WebSocket v2)."""
    URL = "wss://ws.kraken.com/v2"

    def __init__(self, on_ticks=None):
        super().__init__(on_ticks)
        self.cvol = collections.defaultdict(float)
        self.books = {}

    def _ws(self, key):
        i = get(key)
        return i["symbol"] if i else None

    def _send_sub(self, keys, on):
        syms = [s for s in (self._ws(k) for k in keys) if s]
        if not syms:
            return
        chans = ["trade", "ticker"] + (["book"] if any(self.subs.get(k) == 3 for k in keys) else [])
        for ch in chans:
            p = {"channel": ch, "symbol": syms}
            if ch == "book":
                p["depth"] = 10
            if ch == "ticker" and on:
                p["event_trigger"] = "bbo"          # update on every best bid/offer change, not only on trades
            try:
                self.ws.send(json.dumps({"method": "subscribe" if on else "unsubscribe", "params": p}))
            except Exception as e:
                self.status["errors"].append({"ts": time.time(), "msg": f"send: {str(e)[:100]}"})

    def _key(self, wsname):
        for i in LIST:
            if i["exch"] == "KRAKEN" and i["symbol"] == wsname:
                return i["key"]
        return None

    def _on_message(self, msg):
        self.status["bytes"] += len(msg)
        try:
            j = json.loads(msg)
        except ValueError:
            return
        ch = j.get("channel")
        for d in j.get("data") or []:
            key = self._key(d.get("symbol"))
            if not key:
                continue
            if ch == "trade":
                q = float(d["qty"])
                self.cvol[key] += q
                ts = dt.datetime.fromisoformat(d["timestamp"].replace("Z", "+00:00")).timestamp()
                self._emit(key, {"ltp": float(d["price"]), "t": ts, "ltq": q, "cvol": self.cvol[key], "seq": d.get("trade_id")})
            elif ch == "ticker":
                upd = {"vol": float(d["volume"]), "high": float(d["high"]), "low": float(d["low"]), "cvol": self.cvol[key]}
                if d.get("last"):
                    upd["ltp"] = float(d["last"])
                if d.get("change") is not None and d.get("last"):
                    upd["close"] = upd["open"] = float(d["last"]) - float(d["change"])
                upd["t"] = (self.last.get(key) or {}).get("t") or time.time()
                upd["bid"], upd["ask"] = d.get("bid"), d.get("ask")
                self._emit(key, upd)
            elif ch == "book":
                bk = self.books.setdefault(key, {"bids": {}, "asks": {}})
                if j.get("type") == "snapshot":
                    bk["bids"].clear(); bk["asks"].clear()
                for side in ("bids", "asks"):
                    for lv in d.get(side) or []:
                        p, q = float(lv["price"]), float(lv["qty"])
                        if q == 0:
                            bk[side].pop(p, None)
                        else:
                            bk[side][p] = q
                b = sorted(bk["bids"].items(), reverse=True)[:10]
                a = sorted(bk["asks"].items())[:10]
                self._emit(key, {"depth": {"buy": [{"price": p, "qty": q, "orders": None} for p, q in b], "sell": [{"price": p, "qty": q, "orders": None} for p, q in a]},
                                 "tbq": sum(q for _, q in b), "tsq": sum(q for _, q in a), "cvol": self.cvol[key]})


def stream_for(key):
    return "public:binance" if key.startswith("BINANCE:") else "public:kraken" if key.startswith("KRAKEN:") else None


def make_stream(sid, on_ticks):
    return BinanceStream(on_ticks) if sid == "public:binance" else KrakenStream(on_ticks)
