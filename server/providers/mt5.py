"""MetaTrader 5 bridge (the owner's own MT5 terminal + MWS_Feed EA). Real broker prices for XAUUSD, XAGUSD, all
forex pairs and anything else in Market Watch, 4 updates a second, free. File-based: the EA writes
MQL5/Files/mws/ticks.json every 100 ms and answers history requests (req_*.txt -> hist_*.csv).

Prices: MT5 charts are bid-based, so `ltp` = bid (like MT5 / most forex charts); ask is shown as depth.
Times: MT5 server time is converted to UTC using the offset the EA reports. Daily bars start at the broker's
server midnight (usually 22:00/21:00 UTC, the New York close), exactly like the MT5 terminal."""
import collections
import json
import os
import threading
import time
import uuid
from pathlib import Path

from .base import MarketDataProvider, ProviderError

def find_files_dir():
    """MT5 'MQL5/Files' folder: MWS_MT5_FILES env, else the one where MWS_Feed is writing, else the newest install.
    Windows: %APPDATA%/MetaQuotes/Terminal/<id>/MQL5/Files or the portable Program Files folder; macOS: the Wine app."""
    if os.environ.get("MWS_MT5_FILES"):
        return Path(os.environ["MWS_MT5_FILES"])
    cands = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        cands += list(Path(appdata, "MetaQuotes", "Terminal").glob("*/MQL5/Files"))
    for pf in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), "C:/Program Files"):
        if pf:
            cands += list(Path(pf).glob("*/MQL5/Files"))
    cands += [Path.home() / "Library/Application Support/net.metaquotes.wine.metatrader5/drive_c/Program Files/MetaTrader 5/MQL5/Files"]
    cands += list((Path.home() / ".wine/drive_c/Program Files").glob("*/MQL5/Files"))
    live = [c for c in cands if (c / "mws" / "ticks.json").exists()]
    pool = live or [c for c in cands if c.exists()]
    if not pool:
        return cands[-1] if cands else Path.home() / "MQL5/Files"
    return max(pool, key=lambda c: (c / "mws" / "ticks.json").stat().st_mtime if (c / "mws" / "ticks.json").exists() else c.stat().st_mtime)


DIR = find_files_dir() / "mws"
STATE = {"symbols_mtime": 0, "server": None}
_lock = threading.Lock()
LIST, BY_KEY = [], {}
TF = {"1m": "M1", "2m": "M2", "3m": "M3", "5m": "M5", "10m": "M10", "15m": "M15", "20m": "M20", "30m": "M30", "1H": "H1", "2H": "H2",
      "3H": "H3", "4H": "H4", "6H": "H6", "8H": "H8", "12H": "H12", "1D": "D1", "1W": "W1", "1M": "MN1"}


def _kind(path, name):
    p = (path or "").lower()
    if "metal" in p or name.startswith(("XAU", "XAG", "XPT", "XPD")):
        return "COMMODITY"
    if "crypto" in p:
        return "CRYPTO"
    if "ind" in p or "stock" in p or "cfd" in p:
        return "INDEX"
    return "FOREX"


def load():
    f = DIR / "symbols.json"
    if not f.exists():
        return 0
    m = f.stat().st_mtime
    if m == STATE["symbols_mtime"] and LIST:
        return len(LIST)
    try:
        d = json.loads(f.read_text(errors="replace"))
    except ValueError:
        return len(LIST)
    out = []
    for s in d.get("symbols", []):
        out.append({"key": f"MT5:{s['s']}", "exch": "MT5", "token": s["s"], "symbol": s["s"], "display": s["s"], "name": s.get("d") or s["s"],
                    "type": _kind(s.get("p"), s["s"]), "expiry": None, "strike": None, "option": None, "lot": 1, "step": s.get("vs") or 0.01,
                    "tick": s.get("pt") or 0.00001, "contract": s.get("cs"), "path": s.get("p"), "rank": 0, "canon": s.get("c") or None})
    with _lock:
        LIST[:] = out
        BY_KEY.clear()
        BY_KEY.update({x["key"]: x for x in out})
    STATE.update(symbols_mtime=m, server=d.get("server"), demo=d.get("demo"))
    return len(out)


_conn = {"mtime": 0, "flag": True}


def connected():
    """The EA wrote ticks in the last 5 s AND the terminal is logged in to the broker (EA v1.10 reports it)."""
    f = DIR / "ticks.json"
    try:
        m = f.stat().st_mtime
    except OSError:
        return False
    if time.time() - m >= 5:
        return False
    if m != _conn["mtime"]:
        try:
            head = f.read_text(errors="replace")[:200]
            _conn.update(mtime=m, flag='"connected":false' not in head)
        except OSError:
            pass
    return _conn["flag"]


def resolve(canon):
    """Broker symbol for a canonical name (XAUUSD -> XAUUSD / XAUUSD.m / XAUUSDm), or None when not offered."""
    load()
    hit = [i for i in LIST if i.get("canon") == canon]
    if hit:
        return hit[0]["token"]
    cands = [i["token"] for i in LIST if i["token"] == canon or (i["token"].upper().startswith(canon) and len(i["token"]) - len(canon) <= 5)]
    return min(cands, key=len) if cands else None


def get(key):
    if not key or not key.startswith("MT5:"):
        return None
    load()
    return BY_KEY.get(key)


def search(q, exch=None, itype=None, limit=30):
    if exch and exch != "MT5":
        return []
    load()
    q = (q or "").upper().replace("/", "").replace(" ", "")
    res = []
    for i in LIST:
        if itype and i["type"] != itype:
            continue
        if q and q not in i["display"].upper() and q not in i["name"].upper().replace(" ", ""):
            continue
        res.append(((0 if i["display"] == q else 1 if i["display"].startswith(q) else 2), i))
    res.sort(key=lambda r: r[0])
    return [r[1] for r in res[:limit]]


def _need():
    if not connected():
        raise ProviderError("MetaTrader 5 feed is not running: run scripts/start_mt5_feed.sh (or open MetaTrader 5, log in and attach the "
                            "MWS_Feed expert to any chart)", "MT5", 503)


class MT5Provider(MarketDataProvider):
    name = "mt5"

    def search(self, query, exch=None, itype=None, limit=30, **kw):
        return search(query, exch, itype, limit)

    def instrument(self, key):
        return get(key)

    def history(self, key, tf, start=None, end=None):
        _need()
        ins = get(key)
        if not ins:
            raise ProviderError("unknown MT5 symbol", "NOINST", 404)
        from .public import _base_tf, _secs, aggregate
        base, agg = _base_tf(tf, TF)
        count = 5000 if _secs(base) < 3600 else 3000
        if start:
            count = int(min(50000, max(100, (time.time() - start) / _secs(base) * 1.6)))
        rid = uuid.uuid4().hex[:10]
        (DIR / f"req_{rid}.tmp").write_text(f"{ins['token']},{TF[base]},{count}")
        (DIR / f"req_{rid}.tmp").rename(DIR / f"req_{rid}.txt")
        out = DIR / f"hist_{rid}.csv"
        t0 = time.time()
        while not out.exists():
            if time.time() - t0 > 15:
                try:
                    (DIR / f"req_{rid}.txt").unlink()
                except OSError:
                    pass
                raise ProviderError("MetaTrader 5 did not answer the history request (is MWS_Feed attached?)", "MT5", 504)
            time.sleep(0.05)
        lines = out.read_text(errors="replace").strip().split("\n")
        out.unlink()
        off = int(lines[0].split(",")[1]) if lines and lines[0].startswith("off") else 0
        bars = []
        for ln in lines[1:]:
            p = ln.split(",")
            if len(p) == 6:
                bars.append([int(p[0]) - off, float(p[1]), float(p[2]), float(p[3]), float(p[4]), float(p[5])])
        if agg:
            bars = aggregate(bars, tf)
        if start:
            bars = [b for b in bars if b[0] >= start]
        if end:
            bars = [b for b in bars if b[0] <= end]
        return {"bars": bars, "tf": tf, "native": base, "aggregated": agg, "from": bars[0][0] if bars else start, "to": end or time.time(),
                "source": f"MetaTrader 5 ({STATE.get('server') or 'terminal'}) via MWS_Feed — bid prices, tick volume", "tz_offset": off}

    def quotes(self, keys, mode="FULL"):
        _need()
        snap = STREAM_STATE.get("last") or {}
        return {k: snap[k] for k in keys if k in snap}


PROVIDER = MT5Provider()
STREAM_STATE = {}


class MT5Stream:
    """Polls ticks.json 20x a second and emits only symbols whose tick time changed (EA writes 10x a second)."""

    def key_of(self, sym):
        return f"MT5:{sym}"

    def __init__(self, on_ticks=None):
        self.on_ticks = on_ticks
        self.subs = {}
        self.last = {}
        self.lock = threading.RLock()
        self.running = False
        self.status = {"state": "stopped", "connected_at": None, "ticks": 0, "dropped_dupe": 0, "dropped_old": 0, "last_tick_at": None,
                       "last_tick_key": None, "errors": collections.deque(maxlen=50), "reconnects": collections.deque(maxlen=50),
                       "failed_subs": collections.deque(maxlen=50), "last_pong": None, "bytes": 0}
        self._ms = {}
        if type(self) is MT5Stream:
            STREAM_STATE["last"] = self.last

    def start(self):
        if self.running:
            return
        self.running = True
        threading.Thread(target=self._loop, daemon=True, name="mt5-feed").start()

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
        s = dict(self.status)
        for k in ("errors", "reconnects", "failed_subs"):
            s[k] = list(s[k])[-20:]
        s["subscriptions"] = len(self.subs)
        s["stale"] = not connected()
        return s

    def _loop(self):
        f = DIR / "ticks.json"
        mtime = 0
        while self.running:
            time.sleep(0.05)
            try:
                if not f.exists():
                    self.status["state"] = "MT5 not running"
                    continue
                m = f.stat().st_mtime
                if m == mtime:
                    if time.time() - m > 5:
                        self.status["state"] = "MT5 feed stopped"
                    continue
                mtime = m
                d = json.loads(f.read_text(errors="replace"))
            except (ValueError, OSError):
                continue
            if d.get("connected") is False:              # terminal open but not logged in: its prices are stale
                self.status["state"] = "MT5 not logged in"
                continue
            if self.status["state"] != "live":
                self.status.update(state="live", connected_at=time.time())
                load()
            off = d.get("off", 0)
            batch = {}
            for t in d.get("t", []):
                key = self.key_of(t["s"])
                if not key:
                    continue
                ms = t.get("ms", 0)
                if self._ms.get(key) == ms:
                    continue
                self._ms[key] = ms
                tick = {"key": key, "ltp": t["b"], "t": ms / 1000 - off, "open": t["o"], "high": t["h"], "low": t["lo"], "close": t["pc"],
                        "vol": t["v"], "cvol": t["v"], "bid": t["b"], "ask": t["a"], "rx": time.time(), "src": "mt5",
                        "depth": {"buy": [{"price": t["b"], "qty": None, "orders": None}], "sell": [{"price": t["a"], "qty": None, "orders": None}]}}
                with self.lock:
                    self.last[key] = tick
                if key in self.subs:
                    batch[key] = tick
            if batch:
                self.status["ticks"] += len(batch)
                self.status["last_tick_at"] = time.time()
                self.status["last_tick_key"] = next(iter(batch))
                if self.on_ticks:
                    try:
                        self.on_ticks(batch)
                    except Exception as e:
                        self.status["errors"].append({"ts": time.time(), "msg": str(e)[:100]})


def stream_for(key):
    return "mt5" if key and key.startswith("MT5:") else None


def make_stream(on_ticks):
    return MT5Stream(on_ticks)
