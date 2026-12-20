"""Angel One SmartAPI WebSocket Streaming 2.0 client (one connection, dynamic subscriptions).

Verified against https://smartapi.angelone.in/docs/WebSocket2 (2026-11-25):
  * up to 3 concurrent connections per client code (market-lab uses one; we use one)
  * 1000 token-mode subscriptions per session; duplicates ignored
  * heartbeat: send text "ping" at least every 30 s, server answers "pong"
  * binary little-endian packets: LTP 51 bytes, Quote 123 bytes, SnapQuote 379 bytes; prices in paise
"""
import collections
import json
import struct
import threading
import time

import websocket

from . import instruments as I
from ... import ticks as TICKS

WS_URL = "wss://smartapisocket.angelone.in/smart-stream"
MODES = {"LTP": 1, "QUOTE": 2, "SNAP": 3}
MAX_SUBS = 1000
EXCH_NAME = {1: "NSE", 2: "NFO", 3: "BSE", 4: "BFO", 5: "MCX", 7: "NCX", 13: "CDS"}


def parse(b):
    """Decode one binary tick. Returns dict or raises."""
    mode, ex = b[0], b[1]
    token = b[2:27].split(b"\x00", 1)[0].decode()
    seq, t_ms, ltp = struct.unpack_from("<qqq", b, 27)
    div = 10000000.0 if ex == 13 else 100.0
    exch = EXCH_NAME.get(ex, str(ex))
    tick = {"key": f"{exch}:{token}", "mode": mode, "seq": seq, "t": t_ms / 1000.0, "ltp": ltp / div}
    if mode >= 2 and len(b) >= 123:
        ltq, atp, vol = struct.unpack_from("<qqq", b, 51)
        tbq, tsq = struct.unpack_from("<dd", b, 75)
        o, h, l, c = struct.unpack_from("<qqqq", b, 91)
        tick.update(ltq=ltq, atp=atp / div, vol=vol, tbq=tbq, tsq=tsq, open=o / div, high=h / div, low=l / div, close=c / div)
    if mode == 3 and len(b) >= 379:
        ltt, oi = struct.unpack_from("<qq", b, 123)
        buy, sell = [], []
        for k in range(10):
            flag, qty, price, orders = struct.unpack_from("<hqqh", b, 147 + 20 * k)
            row = {"price": price / div, "qty": qty, "orders": orders}
            (buy if flag == 1 else sell).append(row)
        uc, lc, h52, l52 = struct.unpack_from("<qqqq", b, 347)
        tick.update(ltt=ltt / 1000.0 if ltt > 10 ** 11 else ltt, oi=oi, depth={"buy": buy, "sell": sell},
                    uc=uc / div, lc=lc / div, h52=h52 / div, l52=l52 / div)
    return tick


class Stream:
    def __init__(self, session, on_ticks=None, log=print):
        self.sess, self.on_ticks, self.log = session, on_ticks, log
        self.subs = {}                     # key -> mode
        self.lock = threading.RLock()
        self.ws = None
        self.thread = None
        self.running = False
        self.last = {}                     # key -> latest merged tick
        self.last_seq = {}
        self.status = {"state": "stopped", "connected_at": None, "ticks": 0, "dropped_dupe": 0, "dropped_old": 0,
                       "last_tick_at": None, "last_tick_key": None, "errors": collections.deque(maxlen=50),
                       "reconnects": collections.deque(maxlen=50), "failed_subs": collections.deque(maxlen=50),
                       "last_pong": None, "bytes": 0}
        self._pending = []
        self._plock = threading.Lock()

    # ---------- public ----------
    def start(self):
        if self.running:
            return
        self.running = True
        self.thread = threading.Thread(target=self._loop, name="angel-ws", daemon=True)
        self.thread.start()
        threading.Thread(target=self._flush_loop, name="angel-ws-flush", daemon=True).start()

    def stop(self):
        self.running = False
        try:
            if self.ws:
                self.ws.close()
        except Exception:
            pass
        self.status["state"] = "stopped"

    def subscribe(self, keys, mode="QUOTE"):
        m = MODES[mode]
        add = []
        with self.lock:
            for k in keys:
                if self.subs.get(k, 0) >= m:
                    continue
                if k not in self.subs and len(self.subs) >= MAX_SUBS:
                    self.status["failed_subs"].append({"ts": time.time(), "key": k, "reason": "1000 subscription limit"})
                    continue
                old = self.subs.get(k)
                if old:
                    self._send(0, old, [k])          # one mode per token, as Angel recommends
                self.subs[k] = m
                add.append(k)
        if add:
            self._send(1, m, add)
        return add

    def unsubscribe(self, keys):
        by_mode = collections.defaultdict(list)
        with self.lock:
            for k in keys:
                m = self.subs.pop(k, None)
                if m:
                    by_mode[m].append(k)
        for m, ks in by_mode.items():
            self._send(0, m, ks)

    def snapshot(self, keys=None):
        with self.lock:
            if keys is None:
                return dict(self.last)
            return {k: self.last[k] for k in keys if k in self.last}

    def health(self):
        s = dict(self.status)
        for k in ("errors", "reconnects", "failed_subs"):
            s[k] = list(s[k])[-20:]
        s["subscriptions"] = len(self.subs)
        s["by_mode"] = collections.Counter({1: "LTP", 2: "QUOTE", 3: "SNAP"}[m] for m in self.subs.values())
        now = time.time()
        s["stale"] = bool(self.status["last_tick_at"] and now - self.status["last_tick_at"] > 60)
        return s

    # ---------- internals ----------
    def _send(self, action, mode, keys):
        groups = collections.defaultdict(list)
        for k in keys:
            ex, tok = k.split(":", 1)
            et = I.ws_exchange(ex)
            if et is None:
                self.status["failed_subs"].append({"ts": time.time(), "key": k, "reason": f"exchange {ex} not streamable"})
                continue
            groups[et].append(tok)
        if not groups:
            return
        msg = json.dumps({"correlationID": "mwscharts1", "action": action,
                          "params": {"mode": mode, "tokenList": [{"exchangeType": e, "tokens": t} for e, t in groups.items()]}})
        try:
            if self.ws and self.status["state"] == "live":
                self.ws.send(msg)
        except Exception as e:
            self.status["errors"].append({"ts": time.time(), "msg": f"send failed: {str(e)[:100]}"})

    def _resubscribe_all(self):
        with self.lock:
            by_mode = collections.defaultdict(list)
            for k, m in self.subs.items():
                by_mode[m].append(k)
        for m, ks in by_mode.items():
            for i in range(0, len(ks), 200):
                self._send(1, m, ks[i:i + 200])

    def _on_message(self, ws, msg):
        if isinstance(msg, str):
            if msg == "pong":
                self.status["last_pong"] = time.time()
                return
            try:
                j = json.loads(msg)
                if j.get("errorCode"):
                    self.status["failed_subs"].append({"ts": time.time(), "key": None,
                                                        "reason": f"{j.get('errorCode')} {j.get('errorMessage')}"})
            except ValueError:
                self.status["errors"].append({"ts": time.time(), "msg": msg[:120]})
            return
        self.status["bytes"] += len(msg)
        try:
            k = parse(msg)
        except Exception:
            return
        key = k["key"]
        # duplicate / out-of-order handling: index feeds have no sequence number, so fall back to timestamps
        prev = self.last.get(key)
        if prev:
            if k["t"] < prev.get("t", 0) - 1:
                self.status["dropped_old"] += 1
                return
            if k["seq"] and k["seq"] == self.last_seq.get(key) and k["ltp"] == prev.get("ltp") and k.get("vol") == prev.get("vol"):
                self.status["dropped_dupe"] += 1
                return
        self.last_seq[key] = k["seq"]
        with self.lock:
            cur = dict(prev or {})
            cur.update(k)
            cur["rx"] = time.time()
            self.last[key] = cur
        self.status["ticks"] += 1
        self.status["last_tick_at"] = time.time()
        TICKS.add(key, k["t"], k["ltp"], k.get("vol"), cur["rx"])     # tick recorder (server/ticks.py), written in batches
        self.status["last_tick_key"] = key
        with self._plock:
            self._pending.append(key)

    def _flush_loop(self):
        """Batch changed keys every 200 ms so listeners are not called per packet."""
        while self.running:
            time.sleep(0.2)
            with self._plock:
                keys, self._pending = set(self._pending), []
            if keys and self.on_ticks:
                with self.lock:
                    batch = {k: dict(self.last[k]) for k in keys if k in self.last}
                try:
                    self.on_ticks(batch)
                except Exception as e:
                    self.status["errors"].append({"ts": time.time(), "msg": f"listener: {str(e)[:100]}"})

    def _ping(self, ws):
        while self.running and self.ws is ws and self.status["state"] == "live":
            time.sleep(25)
            try:
                ws.send("ping")
            except Exception:
                return

    def _loop(self):
        wait = 2
        while self.running:
            try:
                headers = self.sess.ws_headers()
            except Exception as e:
                self.status.update(state="auth error")
                self.status["errors"].append({"ts": time.time(), "msg": f"login: {str(e)[:120]}"})
                time.sleep(min(wait, 60))
                wait = min(wait * 2, 120)
                continue

            def on_open(ws):
                self.status.update(state="live", connected_at=time.time())
                self._resubscribe_all()
                threading.Thread(target=self._ping, args=(ws,), daemon=True).start()

            def on_error(ws, e):
                self.status["errors"].append({"ts": time.time(), "msg": str(e)[:160]})

            self.ws = websocket.WebSocketApp(WS_URL, header=[f"{k}: {v}" for k, v in headers.items()],
                                             on_open=on_open, on_message=self._on_message, on_error=on_error)
            started = time.time()
            self.ws.run_forever(ping_interval=0)
            if not self.running:
                break
            self.status["state"] = "reconnecting"
            self.status["reconnects"].append({"ts": time.time(), "after_s": round(time.time() - started, 1)})
            if time.time() - started > 60:
                wait = 2
            time.sleep(wait)
            wait = min(wait * 2, 60)
        self.status["state"] = "stopped"
