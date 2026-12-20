"""Server-side alerts: run whether or not a browser is open.

kinds
  price      {op: above|below|cross_up|cross_down, value}
  percent    {op: above|below, value}         change % vs previous close
  volume     {op: above, value}               day volume
  indicator  {tf, rule}                        rule = strategy-rule node (see ta.eval_cond), on CLOSED bars only
  strategy   {tf, entry}                       same, from the no-code builder
  watchlist  {keys:[...], op: above|below, value}  any symbol's % change crosses value
  portfolio  {metric: paper_equity|paper_unrealized, op: above|below, value}
  line       {t1, p1, t2, p2, extend_left, extend_right, op: cross|cross_up|cross_down}  price crossing a trend line;
             the line's value at time t is linear in TRADING time (see line_value)
repeat: once | every (re-arms after cooldown seconds). expires: epoch or null.
Duplicate protection: price alerts fire on a crossing (state remembers the side); indicator alerts remember the
bar time they fired on."""
import json
import threading
import time

from . import db, hub, notify, paper, registry
from . import ta
from .providers.angel import instruments as I

STATE = {"evaluations": 0, "fired": 0, "last_loop": None, "errors": []}
_lock = threading.Lock()
_now = time.time          # patched in tests

# ---------------------------------------------------------------- trend-line alerts
# Charts space bars evenly, so a line drawn on an NSE chart is straight in trading minutes, not wall-clock seconds:
# overnight and weekend gaps take no room. For NSE/BSE/NFO/BFO the clock only runs 09:15-15:30 IST on weekdays;
# 24x7 and broker-server markets (BINANCE, KRAKEN, MT5) and anything else use plain seconds.
IST = 19800
SESSION_OPEN, SESSION_CLOSE = 9 * 3600 + 15 * 60, 15 * 3600 + 30 * 60
SESSION_LEN = SESSION_CLOSE - SESSION_OPEN
INDIAN = ("NSE", "BSE", "NFO", "BFO")
_WEEKDAYS_BEFORE = [0, 1, 2, 2, 2, 3, 4]     # weekdays among the first r days of a week starting Thursday (1970-01-01)


def trading_clock(exch, t):
    """Monotonic 'trading seconds' for epoch t: equal steps per trading minute, flat outside the session."""
    if exch not in INDIAN:
        return float(t)
    local = t + IST
    day, sec = divmod(local, 86400)
    day = int(day)
    weeks, r = divmod(day, 7)
    before = weeks * 5 + _WEEKDAYS_BEFORE[r]
    weekday = r not in (2, 3)                  # Thu=0 Fri=1 Sat=2 Sun=3 Mon=4 Tue=5 Wed=6
    inday = min(max(sec - SESSION_OPEN, 0), SESSION_LEN) if weekday else 0
    return before * SESSION_LEN + inday


def line_value(p, exch, t):
    """Price of a trend line at time t, or None when t is outside the drawn segment and not extended that way."""
    t1, t2, p1, p2 = float(p["t1"]), float(p["t2"]), float(p["p1"]), float(p["p2"])
    if t2 < t1:
        t1, t2, p1, p2 = t2, t1, p2, p1
    if t < t1 and not p.get("extend_left"):
        return None
    if t > t2 and not p.get("extend_right"):
        return None
    c1, c2, c = trading_clock(exch, t1), trading_clock(exch, t2), trading_clock(exch, t)
    if c2 == c1:
        return None
    return p1 + (p2 - p1) * (c - c1) / (c2 - c1)


def _cross(op, prev, side):
    return ((op == "above" and side == "above" and prev == "below") or
            (op == "below" and side == "below" and prev == "above") or
            (op == "cross_up" and prev == "below" and side == "above") or
            (op == "cross_down" and prev == "above" and side == "below") or
            (op == "cross" and prev is not None and prev != side))


def _alerts_for_keys(keys):
    if not keys:
        return []
    marks = ",".join("?" * len(keys))
    return db.q(f"SELECT * FROM alerts WHERE status='active' AND key IN ({marks})", list(keys))


def _allowed(sid, uid):
    if sid.startswith("public:") or sid == "mt5":
        return True
    return sid == f"user{uid}" or (sid == "platform" and registry.can_use_platform(db.one("SELECT * FROM users WHERE id=?", (uid,)) or {"role": "user"}))


def fire(a, message, price=None):
    now = time.time()
    with _lock:
        cur = db.one("SELECT status, last_trigger, cooldown, repeat FROM alerts WHERE id=?", (a["id"],))
        if not cur or cur["status"] != "active":
            return
        if cur["last_trigger"] and now - cur["last_trigger"] < max(5, cur["cooldown"] or 60):
            return
        new_status = "triggered" if cur["repeat"] == "once" else "active"
        db.run("UPDATE alerts SET last_trigger=?, status=? WHERE id=?", (now, new_status, a["id"]))
    channels = json.loads(a.get("channels") or '["app"]')
    delivered = {"app": "stored"}
    user = db.one("SELECT email FROM users WHERE id=?", (a["user_id"],))
    text = f"{a.get('symbol') or a['key']}: {message}"
    if a.get("message"):
        text += f" — {a['message']}"
    if "email" in channels and user:
        try:
            delivered["email"] = notify.send_email(user["email"], "MWS Charts alert", text)
        except Exception as e:
            delivered["email"] = f"failed: {str(e)[:80]}"
    if "telegram" in channels:
        st = json.loads(a.get("state") or "{}")
        try:
            delivered["telegram"] = notify.send_telegram(st.get("telegram_chat"), text) if st.get("telegram_chat") else "no chat id"
        except Exception as e:
            delivered["telegram"] = f"failed: {str(e)[:80]}"
    if "webhook" in channels and a.get("webhook"):
        try:
            delivered["webhook"] = notify.send_webhook(a["webhook"], {"alert": a["id"], "symbol": a.get("symbol"), "key": a["key"],
                                                                        "message": message, "price": price, "ts": now})
        except Exception as e:
            delivered["webhook"] = f"failed: {str(e)[:80]}"
    eid = db.run("INSERT INTO alert_events(alert_id,user_id,ts,message,price,delivered) VALUES (?,?,?,?,?,?)",
                 (a["id"], a["user_id"], now, text, price, json.dumps(delivered)))
    STATE["fired"] += 1
    try:
        sound = json.loads(a.get("params") or "{}").get("sound")
    except (TypeError, ValueError):
        sound = None
    hub.push_user(a["user_id"], {"type": "alert", "id": eid, "alert": a["id"], "message": text, "price": price, "ts": now,
                                 "browser": "browser" in channels, "symbol": a.get("symbol") or a["key"], "condition": message,
                                 "sound": sound})


def _expired(a):
    if a.get("expires") and a["expires"] < time.time():
        db.run("UPDATE alerts SET status='expired' WHERE id=?", (a["id"],))
        return True
    return False


def on_ticks(sid, batch):
    """Fast path: price / percent / volume alerts on every tick batch."""
    rows = _alerts_for_keys(batch.keys())
    for a in rows:
        if a["kind"] not in ("price", "percent", "volume", "line") or not _allowed(sid, a["user_id"]) or _expired(a):
            continue
        t = batch[a["key"]]
        p = json.loads(a["params"])
        st = json.loads(a.get("state") or "{}")
        STATE["evaluations"] += 1
        ltp = t.get("ltp")
        if ltp is None:
            continue
        if a["kind"] == "price":
            val, op = float(p["value"]), p.get("op", "cross")
            side = "above" if ltp >= val else "below"
            prev = st.get("side")
            if prev != side:
                st["side"] = side
                db.run("UPDATE alerts SET state=? WHERE id=?", (json.dumps(st), a["id"]))
            hit = ((op == "above" and side == "above" and prev in (None, "below") and prev is not None) or
                   (op == "below" and side == "below" and prev == "above") or
                   (op == "cross_up" and prev == "below" and side == "above") or
                   (op == "cross_down" and prev == "above" and side == "below") or
                   (op == "cross" and prev is not None and prev != side))
            # 'above'/'below' also fire immediately if the condition already holds when first seen
            if prev is None and ((op == "above" and side == "above") or (op == "below" and side == "below")):
                hit = True
            if hit:
                fire(a, f"price {ltp:g} {'crossed above' if side == 'above' else 'crossed below'} {val:g}", ltp)
        elif a["kind"] == "line":
            val = line_value(p, a["key"].split(":")[0], _now())
            prev = st.get("side")
            side = None if val is None else ("above" if ltp >= val else "below")
            if side != prev:                          # outside the segment the side is forgotten: no stale crossing
                st["side"] = side
                db.run("UPDATE alerts SET state=? WHERE id=?", (json.dumps(st), a["id"]))
            if side and prev and _cross(p.get("op", "cross"), prev, side):
                fire(a, f"price {ltp:g} {'crossed above' if side == 'above' else 'crossed below'} trend line ({val:.2f})", ltp)
        elif a["kind"] == "percent":
            prevc = t.get("close")
            if not prevc:
                continue
            chg = (ltp - prevc) / prevc * 100
            val = float(p["value"])
            if (p.get("op") == "above" and chg >= val) or (p.get("op") == "below" and chg <= val):
                fire(a, f"change {chg:+.2f}% (threshold {val:+g}%)", ltp)
        elif a["kind"] == "volume":
            v = t.get("vol")
            if v and v >= float(p["value"]):
                fire(a, f"day volume {int(v):,} above {int(float(p['value'])):,}", ltp)
    # watchlist alerts: their key is "WATCHLIST"; check membership
    for a in db.q("SELECT * FROM alerts WHERE status='active' AND kind='watchlist'"):
        if not _allowed(sid, a["user_id"]) or _expired(a):
            continue
        p = json.loads(a["params"])
        st = json.loads(a.get("state") or "{}")
        done = set(st.get("done", []))
        for k in p.get("keys", []):
            t = batch.get(k)
            if not t or not t.get("close") or k in done:
                continue
            chg = (t["ltp"] - t["close"]) / t["close"] * 100
            val = float(p["value"])
            if (p.get("op") == "above" and chg >= val) or (p.get("op") == "below" and chg <= val):
                ins = I.get(k)
                done.add(k)
                st["done"] = sorted(done)
                db.run("UPDATE alerts SET state=? WHERE id=?", (json.dumps(st), a["id"]))
                a2 = dict(a, symbol=ins["display"] if ins else k)
                db.run("UPDATE alerts SET last_trigger=NULL WHERE id=?", (a["id"],))
                fire(a2, f"watchlist member moved {chg:+.2f}%", t["ltp"])


def _slow_loop():
    """Indicator / strategy / portfolio alerts, evaluated on closed bars every 20 s."""
    while True:
        time.sleep(20)
        STATE["last_loop"] = time.time()
        try:
            for a in db.q("SELECT * FROM alerts WHERE status='active' AND kind IN ('indicator','strategy','portfolio')"):
                if _expired(a):
                    continue
                try:
                    _eval_slow(a)
                except Exception as e:
                    STATE["errors"] = (STATE["errors"] + [{"ts": time.time(), "alert": a["id"], "error": str(e)[:160]}])[-30:]
        except Exception:
            pass


def _eval_slow(a):
    p = json.loads(a["params"])
    STATE["evaluations"] += 1
    if a["kind"] == "portfolio":
        s = paper.summary(a["user_id"])
        v = s["equity"] if p.get("metric") == "paper_equity" else s["unrealized"]
        val = float(p["value"])
        if (p.get("op") == "above" and v >= val) or (p.get("op") == "below" and v <= val):
            fire(a, f"paper {p.get('metric')} {v:,.2f} {p.get('op')} {val:,.2f}", None)
        return
    user = db.one("SELECT * FROM users WHERE id=?", (a["user_id"],))
    prov = registry.provider_for(user, a["key"])
    tf = p.get("tf", "5m")
    from . import timeframes as TF
    span = TF.seconds(tf) * 400
    h = prov.history(a["key"], tf, time.time() - max(span, 5 * 86400), None)
    bars = h["bars"]
    if len(bars) < 3:
        return
    # last CLOSED bar only: drop the forming bar
    if bars[-1][0] + TF.seconds(tf) > time.time():
        bars = bars[:-1]
    rule = p.get("rule") or p.get("entry")
    sig = ta.eval_cond(rule, bars)
    st = json.loads(a.get("state") or "{}")
    if sig[-1] and st.get("bar") != bars[-1][0]:
        st["bar"] = bars[-1][0]
        db.run("UPDATE alerts SET state=? WHERE id=?", (json.dumps(st), a["id"]))
        fire(a, f"{a['kind']} condition true on {tf} bar closing {bars[-1][4]:g}", bars[-1][4])


def start():
    hub.LISTENERS.append(on_ticks)
    threading.Thread(target=_slow_loop, name="alerts-slow", daemon=True).start()


def resubscribe_all():
    """On server start, make sure every active alert's instrument is streaming."""
    for a in db.q("SELECT DISTINCT user_id, key, kind, params FROM alerts WHERE status='active'"):
        user = db.one("SELECT * FROM users WHERE id=?", (a["user_id"],))
        if not user:
            continue
        sid = hub.stream_id_for(user)
        if not sid:
            continue
        keys = [a["key"]] if a["kind"] != "watchlist" else json.loads(a["params"]).get("keys", [])
        keys = [k for k in keys if ":" in k]
        if keys:
            hub.want(sid, keys, "QUOTE", True)
