"""Angel One SmartAPI live feed: logs in with the TOTP secret of the credentials MWS Charts hands it (set_creds:
the signed-in user's own stored keys, or the server-wide secrets; fresh every morning),
opens one WebSocket 2.0 connection, subscribes every stock and index the dashboard shows, and keeps the
latest tick of each in HUB. Market data only: this module never places orders.
Nothing secret is printed or logged."""
import base64
import hashlib
import hmac
import json
import struct
import threading
import time
import urllib.request

import websocket

from marketlab import gate as G
from marketlab.sm import market as M

DIR = M.DATA / "angel"
DIR.mkdir(exist_ok=True)
TOKENS = DIR / "tokens.json"
SCRIP_URL = "https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json"
LOGIN_URL = "https://apiconnect.angelone.in/rest/auth/angelbroking/user/v1/loginByPassword"
WS_URL = "wss://smartapisocket.angelone.in/smart-stream"
INDEX_TOKENS = {"NIFTY": ("NSE", "99926000"), "BANKNIFTY": ("NSE", "99926009"), "FINNIFTY": ("NSE", "99926037"),
                "MIDCPNIFTY": ("NSE", "99926074"), "SENSEX": ("BSE", "99919000")}
EXCH = {"NSE": 1, "BSE": 3}

HUB = {}            # symbol -> {"ltp", "open", "high", "low", "prev", "vol", "t"}
MIN = {}            # symbol -> {minute_start_epoch: last price in that minute}  (today's 1-minute closes from live ticks)
_MIN_DAY = {"d": None}
STATUS = {"state": "off", "since": None, "ticks": 0, "error": None, "subscribed": 0, "login": None}
_SESSION = {}
_LOCK = threading.Lock()
REQUIRED = ("api_key", "client_code", "mpin", "totp_secret")
CREDS = {"creds": None, "owner": None}
CURRENT = {"ws": None}                       # the open WebSocket, closed on server shutdown      # set by marketlab.app from MWS Charts' credential store; held in memory only


def set_creds(creds, owner):
    """Bind the feed to one Angel One account ("platform" or "user<id>"). None unbinds it."""
    ok = creds and all(str(creds.get(k, "")).strip() for k in REQUIRED)
    with _LOCK:
        new_owner = owner if ok else None
        if new_owner != CREDS["owner"]:         # another account's ticks are not shown to the next one
            HUB.clear()
            MIN.clear()
        CREDS.update(creds={k: str(creds[k]).strip() for k in REQUIRED} if ok else None, owner=new_owner)
        _SESSION.clear()


def enabled():
    return bool(CREDS["creds"])


def _secrets():
    s = CREDS["creds"]
    if not s:
        raise RuntimeError("no Angel One credentials")
    return dict(s)


def _totp(secret):
    sec = secret.replace(" ", "").upper()
    key = base64.b32decode(sec + "=" * (-len(sec) % 8))
    h = hmac.new(key, struct.pack(">Q", int(time.time()) // 30), hashlib.sha1).digest()
    o = h[-1] & 15
    return str((struct.unpack(">I", h[o:o + 4])[0] & 0x7fffffff) % 1000000).zfill(6)


def login():
    s = _secrets()
    headers = {"Content-Type": "application/json", "Accept": "application/json", "X-UserType": "USER", "X-SourceID": "WEB",
               "X-ClientLocalIP": "127.0.0.1", "X-ClientPublicIP": "127.0.0.1", "X-MACAddress": "00:00:00:00:00:00", "X-PrivateKey": s["api_key"]}
    body = json.dumps({"clientcode": s["client_code"], "password": s["mpin"], "totp": _totp(s["totp_secret"])}).encode()
    r = json.loads(urllib.request.urlopen(urllib.request.Request(LOGIN_URL, data=body, headers=headers), timeout=20).read())
    if not r.get("status") or not (r.get("data") or {}).get("feedToken"):
        raise RuntimeError(f"login refused: {r.get('message')} {r.get('errorcode')}")
    _SESSION.update(jwt=r["data"]["jwtToken"], feed=r["data"]["feedToken"], api_key=s["api_key"], client=s["client_code"],
                    day=M.now_ist().date(), owner=CREDS["owner"])
    STATUS["login"] = int(time.time())


def token_map(symbols):
    """NSE cash symbol -> Angel token, from Angel's instrument list (refreshed once a day)."""
    if not TOKENS.exists() or time.time() - TOKENS.stat().st_mtime > 20 * 3600:
        d = json.loads(urllib.request.urlopen(SCRIP_URL, timeout=120).read())
        m = {x["symbol"][:-3]: x["token"] for x in d if x.get("exch_seg") == "NSE" and str(x.get("symbol", "")).endswith("-EQ")}
        TOKENS.write_text(json.dumps(m))
    m = json.loads(TOKENS.read_text())
    out = {k: v for k, v in INDEX_TOKENS.items()}
    for s in symbols:
        if s in m:
            out[s] = ("NSE", m[s])
    return out


def _parse(b):
    """WebSocket 2.0 binary tick (little-endian). Prices arrive in paise."""
    mode = b[0]
    token = b[2:27].split(b"\x00", 1)[0].decode()
    t_ms, ltp = struct.unpack_from("<qq", b, 35)
    tick = {"token": token, "ltp": ltp / 100, "t": t_ms / 1000}
    if mode >= 2 and len(b) >= 123:
        vol = struct.unpack_from("<q", b, 67)[0]
        o, h, l, c = struct.unpack_from("<qqqq", b, 91)
        tick.update(vol=vol, open=o / 100, high=h / 100, low=l / 100, prev=c / 100)
    return tick


class Feed:
    def __init__(self, symbols, log=print):
        self.symbols, self.log = symbols, log
        self.by_token, self.ws, self.stop = {}, None, False
        self.owner = CREDS["owner"]

    def _subscribe(self, ws):
        tm = token_map(self.symbols)
        self.by_token = {tok: sym for sym, (ex, tok) in tm.items()}
        groups = {}
        for sym, (ex, tok) in tm.items():
            groups.setdefault(EXCH[ex], []).append(tok)
        lst = [{"exchangeType": k, "tokens": v} for k, v in groups.items()]
        ws.send(json.dumps({"correlationID": "marketlab01", "action": 1, "params": {"mode": 2, "tokenList": lst}}))
        STATUS["subscribed"] = len(tm)
        self.log(f"live feed: subscribed {len(tm)} symbols")

    def _on_message(self, ws, msg):
        if isinstance(msg, str):
            return                               # "pong" or an error text
        try:
            k = _parse(msg)
        except Exception:
            return
        sym = self.by_token.get(k.pop("token"))
        if not sym:
            return
        with _LOCK:
            cur = HUB.get(sym, {})
            cur.update({kk: v for kk, v in k.items() if v or kk == "ltp"})
            cur["seq"] = STATUS["ticks"]
            HUB[sym] = cur
            # record the 1-minute close from live ticks (exchange time, session hours only)
            t = k.get("t") or time.time()
            if abs(time.time() - t) < 300 and k.get("ltp"):
                ist = M.now_ist()
                if _MIN_DAY["d"] != ist.date():
                    MIN.clear(); _MIN_DAY["d"] = ist.date()
                mins = ist.hour * 60 + ist.minute
                if 555 <= mins <= 930:
                    MIN.setdefault(sym, {})[int(t) // 60 * 60] = k["ltp"]
        STATUS["ticks"] += 1

    def _ping(self):
        while not self.stop and self.ws:
            G.sleep(25)
            try:
                if not G.active() or self.owner != CREDS["owner"]:   # nobody watching, server stopping or creds changed
                    self.stop = True
                    self.ws.close()
                    return
                self.ws.send("ping")
            except Exception:
                return

    def run_once(self):
        if _SESSION.get("day") != M.now_ist().date() or _SESSION.get("owner") != CREDS["owner"]:
            login()
        headers = [f"Authorization: Bearer {_SESSION['jwt']}", f"x-api-key: {_SESSION['api_key']}",
                   f"x-client-code: {_SESSION['client']}", f"x-feed-token: {_SESSION['feed']}"]

        def on_open(ws):
            STATUS.update(state="live", since=int(time.time()), error=None)
            self._subscribe(ws)
            threading.Thread(target=self._ping, daemon=True).start()

        def on_error(ws, e):
            STATUS["error"] = str(e)[:160]

        self.ws = websocket.WebSocketApp(WS_URL, header=headers, on_open=on_open, on_message=self._on_message, on_error=on_error)
        CURRENT["ws"] = self.ws
        self.ws.run_forever()
        CURRENT["ws"] = None
        STATUS["state"] = "reconnecting" if G.active() else "idle"


def run(symbols_fn, log=print):
    """Keep the feed up while the Lab is open: log in each morning, reconnect with back-off, pick up new symbols
    daily. Idle (nobody watching) closes the WebSocket; the next Lab request opens it again."""
    wait = 2
    while G.wait_active():
        if not enabled():
            STATUS["state"] = "no keys"
            G.wait_wake()                       # until a signed-in user with Angel One keys opens the Lab
            continue
        try:
            Feed(symbols_fn(), log).run_once()
            wait = 2
        except Exception as e:
            STATUS.update(state="error", error=str(e)[:160])
            log(f"live feed error: {str(e)[:120]}")
            _SESSION.pop("day", None)
        if not G.active():
            STATUS["state"] = "idle"
            continue
        G.sleep(wait)
        wait = min(wait * 2, 120)


def minute_closes(sym):
    """Today's 1-minute closes for `sym` built from Angel One live ticks: {minute_epoch: close}, or {}."""
    with _LOCK:
        return dict(MIN.get(sym) or {})


def snapshot(since=-1):
    """Ticks changed after sequence number `since` (all of them when since < 0)."""
    with _LOCK:
        if since < 0:
            return {s: dict(v) for s, v in HUB.items()}
        return {s: dict(v) for s, v in HUB.items() if v.get("seq", 0) > since}
