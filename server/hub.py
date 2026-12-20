"""Tick distribution. Each Angel One stream (the platform one, or a user's own) feeds the browsers that are
allowed to see it. Browsers subscribe instrument keys over /ws; server-side consumers (alerts, paper trading)
ask for keys too. Subscriptions are reference-counted so Angel One sees one subscription per instrument."""
import asyncio
import collections
import json
import threading
import time

from . import registry
from .providers.angel.stream import Stream

STREAMS = {}                  # stream id ("platform" | "user<id>") -> Stream
_lock = threading.RLock()
CLIENTS = set()
WANT = collections.defaultdict(lambda: collections.Counter())   # stream id -> Counter(key -> refs)
MODE = collections.defaultdict(dict)                              # stream id -> key -> mode
LISTENERS = []                # callables(stream_id, batch)
LOOP = {"loop": None}
STATS = {"sent_msgs": 0, "clients_peak": 0}


def stream_id_for(user):
    if registry.active_source(user) == "free":
        return "india:free"
    if registry.user_broker(user["id"]):
        return f"user{user['id']}"
    if registry.can_use_platform(user):
        return "platform"
    return None


def sid_for_key(c_sid, key, uid=None):
    """Public markets (crypto/forex/MT5) have shared streams; everything else uses the client's broker stream.
    FX: keys go to the best forex source for this user (fx:mt5 | fx:oanda:<uid> | fx:yahoo, providers/fx.py)."""
    from .providers import public, mt5, fx
    return public.stream_for(key) or mt5.stream_for(key) or fx.stream_for(key, uid) or c_sid


def get_stream(sid, create=True):
    with _lock:
        s = STREAMS.get(sid)
        if s or not create:
            return s
        if sid and sid.startswith("public:"):
            from .providers import public
            s = public.make_stream(sid, on_ticks=lambda batch, sid=sid: _dispatch(sid, batch))
            STREAMS[sid] = s
            s.start()
            return s
        if sid and sid.startswith("fx:"):
            from .providers import fx
            s = fx.make_stream(sid, on_ticks=lambda batch, sid=sid: _dispatch(sid, batch))
            STREAMS[sid] = s
            s.start()
            return s
        if sid == "india:free":
            from .providers import india_free
            s = india_free.FreeIndiaStream(on_ticks=lambda batch, sid=sid: _dispatch(sid, batch))
            STREAMS[sid] = s
            s.start()
            return s
        if sid == "mt5":
            from .providers import mt5
            s = mt5.make_stream(on_ticks=lambda batch, sid=sid: _dispatch(sid, batch))
            STREAMS[sid] = s
            s.start()
            return s
        if sid == "platform":
            p = registry.platform()
        else:
            p = registry.user_broker(int(sid[4:]))
        if not p:
            return None
        s = Stream(p.sess, on_ticks=lambda batch, sid=sid: _dispatch(sid, batch))
        STREAMS[sid] = s
        s.start()
        return s


def _dispatch(sid, batch):
    for fn in list(LISTENERS):
        try:
            fn(sid, batch)
        except Exception:
            pass
    loop = LOOP["loop"]
    if not loop:
        return
    public = sid.startswith("public:") or sid in ("mt5", "fx:mt5", "fx:yahoo")
    owner = sid[9:] if sid.startswith("fx:oanda:") else None       # a user's own OANDA token: only their tabs
    for c in list(CLIENTS):
        if owner is not None and str(c.user["id"]) != owner:
            continue
        if c.sid != sid and not public and owner is None:
            continue
        mine = {k: v for k, v in batch.items() if k in c.keys}
        if mine:
            loop.call_soon_threadsafe(c.push, {"type": "ticks", "data": mine})


def want(sid, keys, mode="QUOTE", add=True):
    s = get_stream(sid)
    if not s:
        return
    with _lock:
        cnt = WANT[sid]
        newly, gone = [], []
        for k in keys:
            if add:
                cnt[k] += 1
                cur = MODE[sid].get(k)
                if cnt[k] == 1 or (mode == "SNAP" and cur != "SNAP"):
                    newly.append(k)
                    MODE[sid][k] = "SNAP" if mode == "SNAP" or cur == "SNAP" else mode
            else:
                if cnt[k] > 0:
                    cnt[k] -= 1
                    if cnt[k] == 0:
                        del cnt[k]
                        MODE[sid].pop(k, None)
                        gone.append(k)
    by_mode = collections.defaultdict(list)
    for k in newly:
        by_mode[MODE[sid][k]].append(k)
    for m, ks in by_mode.items():
        s.subscribe(ks, m)
    if gone:
        s.unsubscribe(gone)


class Client:
    def __init__(self, ws, user):
        self.ws, self.user = ws, user
        self.sid = stream_id_for(user)
        self.keys = set()
        self.snap = set()
        self.key_sid = {}
        self.q = asyncio.Queue(maxsize=500)

    def push(self, msg):
        if self.q.full():                       # slow client: drop oldest so it never blocks the feed
            try:
                self.q.get_nowait()
            except asyncio.QueueEmpty:
                pass
        self.q.put_nowait(msg)

    def _groups(self, keys):
        g = collections.defaultdict(list)
        ks = self.key_sid                                  # FX source chosen at subscribe time, reused to unsubscribe
        for k in keys:
            sid = ks.get(k) or sid_for_key(self.sid, k, self.user["id"])
            if sid and k.startswith("FX:"):
                ks[k] = sid
            if sid:
                g[sid].append(k)
        return g

    def subscribe(self, keys, snap=False):
        keys = [k for k in keys if isinstance(k, str) and ":" in k][:200]
        new = [k for k in keys if k not in self.keys]
        self.keys.update(new)
        for sid, ks in self._groups(new).items():
            want(sid, ks, "QUOTE", True)
        if snap:
            s2 = [k for k in keys if k not in self.snap]
            self.snap.update(s2)
            for sid, ks in self._groups(s2).items():
                want(sid, ks, "SNAP", True)
        for sid, ks in self._groups(keys).items():
            s = get_stream(sid)
            cur = s.snapshot(ks) if s else None
            if cur:
                self.push({"type": "ticks", "data": cur})

    def unsubscribe(self, keys):
        gone = [k for k in keys if k in self.keys]
        for k in gone:
            self.keys.discard(k)
        for sid, ks in self._groups(gone).items():
            want(sid, ks, add=False)
        sg = [k for k in keys if k in self.snap]
        for k in sg:
            self.snap.discard(k)
        for sid, ks in self._groups(sg).items():
            want(sid, ks, add=False)
        for k in gone + sg:
            if k not in self.keys and k not in self.snap:
                self.key_sid.pop(k, None)

    def close(self):
        self.unsubscribe(list(self.keys | self.snap))


async def serve(ws, user):
    LOOP["loop"] = asyncio.get_running_loop()
    c = Client(ws, user)
    CLIENTS.add(c)
    STATS["clients_peak"] = max(STATS["clients_peak"], len(CLIENTS))
    s = get_stream(c.sid) if c.sid else None
    await ws.send_text(json.dumps({"type": "hello", "stream": c.sid or None,
                                   "state": s.status["state"] if s else "not connected"}))

    async def sender():
        while True:
            msg = await c.q.get()
            await ws.send_text(json.dumps(msg, separators=(",", ":")))
            STATS["sent_msgs"] += 1

    task = asyncio.create_task(sender())
    try:
        while True:
            raw = await ws.receive_text()
            try:
                m = json.loads(raw)
            except ValueError:
                continue
            op = m.get("op")
            if op == "sub":
                c.subscribe(m.get("keys") or [], bool(m.get("depth")))
            elif op == "unsub":
                c.unsubscribe(m.get("keys") or [])
            elif op == "ping":
                st = get_stream(c.sid, False) if c.sid else None
                c.push({"type": "pong", "t": time.time(), "feed": st.status["state"] if st else None,
                        "last_tick": st.status["last_tick_at"] if st else None})
    except Exception:
        pass
    finally:
        task.cancel()
        CLIENTS.discard(c)
        c.close()


def push_user(uid, msg):
    """Send a message (alert fired, order update) to every open tab of one user."""
    loop = LOOP["loop"]
    if not loop:
        return
    for c in list(CLIENTS):
        if c.user["id"] == uid:
            loop.call_soon_threadsafe(c.push, msg)


def latest(sid, key):
    if key.startswith("FX:"):                      # whichever forex source is live (own OANDA stream only for its user)
        for fs in ("fx:mt5", f"fx:oanda:{sid[4:]}" if sid.startswith("user") else None, "fx:yahoo"):
            s = STREAMS.get(fs) if fs else None
            if s and s.last.get(key):
                return s.last.get(key)
        return None
    s = STREAMS.get(sid_for_key(sid, key))
    return s.last.get(key) if s else None
