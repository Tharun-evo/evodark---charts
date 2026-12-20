"""Paper trading with virtual capital (TradingView-style paper account). Orders fill only against real prices from the
live feed (or a fresh quote for market orders when the feed has no tick yet). Nothing here ever reaches a broker.

Fill rules (stated in the UI):
  MARKET  -> last traded price +/- slippage (default 0.02%) at submission.
  LIMIT   -> marketable on submission: fills at the current price (price improvement, like an exchange).
             Resting: fills when the price trades through the limit. A buy limit fills at the limit when the price
             moved down through it between two ticks, and at min(limit, LTP) when the first price seen (market open,
             gap) is already beyond it; mirror image for sells.
  SL-M    -> (stop) triggers when LTP crosses the trigger, fills at LTP +/- slippage.
  SL      -> (stop-limit) triggers at the trigger, then behaves as a LIMIT at `price`.
  Bracket -> sl/tp on an entry: on fill, creates OCO exit orders (SL-M at sl, LIMIT at tp). Exits are reduce-only
             and follow the position size; when one fills the sibling is cancelled.

Accounting (average-price method, like TradingView and Indian brokers' position P&L):
  value per point   k = contract multiplier x FX rate to INR (1 for Indian instruments)
  adds              avg = (avg*|q| + price*|add|) / |q + add|
  reduce / close    realised += (exit - avg) * closed_qty * direction * k
  reversal          a fill larger than the position closes it and opens the remainder at the fill price
  charges           per fill leg via charges.py, converted to INR, attributed pro-rata to closed quantity
  balance           = starting capital + realised - all charges
  equity            = balance + unrealised
  available funds   = equity - margin used by positions - margin reserved by working entry orders
Margins are estimates (see margin_for); MIS positions on NSE/BSE/NFO/BFO are squared off at 15:20 IST on the first
tick or request after that time (CDS 16:45, MCX 23:25)."""
import datetime as dt
import re
import threading
import time

from fastapi import HTTPException

from . import charges, db, hub
from .providers.angel import instruments as I

SLIPPAGE = 0.0002
GLOBAL = ("BINANCE", "KRAKEN", "MT5", "FX")
USD_LIKE = {"USD", "USDT", "USDC", "FDUSD", "BUSD"}
INDEX_NAMES = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50", "SENSEX", "BANKEX", "SENSEX50"}
SQUARE_OFF = {"NSE": 920, "BSE": 920, "NFO": 920, "BFO": 920, "CDS": 1005, "MCX": 1405}   # minutes after 00:00 IST
DEFAULT_FX_USD = 88.0
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
OPEN_ST = ("OPEN", "TRIGGERED")
MARGIN_NOTE = ("Margins are estimates: equity MIS 20% (5x), CNC 100%; futures ~12% (index) / 20% (stock) / 10% (MCX) / 3% "
               "(currency) of notional as a SPAN+exposure approximation; option buys pay the premium, option sells use the "
               "futures rate on strike x qty; crypto spot 100%; MT5 CFDs 1% (1:100).")
_lock = threading.RLock()
_last = {}            # (uid, key) -> last price evaluated by on_price (to tell "crossed" from "gapped")
_sq_checked = {}      # uid -> last time square-off was checked from the tick path
_migrated = {"path": None}


def _migrate():
    from . import config
    path = str(getattr(config, "DATA", "")) + str(id(db.conn()))
    if _migrated["path"] == path:
        return
    for sql in ("ALTER TABLE paper_accounts ADD COLUMN fx_usd REAL", "ALTER TABLE paper_fills ADD COLUMN fx REAL",
                "ALTER TABLE paper_fills ADD COLUMN mult REAL"):
        try:
            db.run(sql)
        except Exception:
            pass
    _migrated["path"] = path


# ---------------------------------------------------------------- account
def account(uid):
    _migrate()
    a = db.one("SELECT * FROM paper_accounts WHERE user_id=?", (uid,))
    if not a:
        db.run("INSERT INTO paper_accounts(user_id,cash,initial,created,fx_usd) VALUES (?,?,?,?,?)",
               (uid, 1_000_000, 1_000_000, time.time(), DEFAULT_FX_USD))
        a = db.one("SELECT * FROM paper_accounts WHERE user_id=?", (uid,))
    if not a.get("fx_usd"):
        a["fx_usd"] = DEFAULT_FX_USD
    return a


def reset(uid, capital=1_000_000):
    with _lock:
        account(uid)
        db.run("DELETE FROM paper_orders WHERE user_id=?", (uid,))
        db.run("DELETE FROM paper_fills WHERE user_id=?", (uid,))
        db.run("UPDATE paper_accounts SET cash=?, initial=? WHERE user_id=?", (capital, capital, uid))
        for k in [k for k in _last if k[0] == uid]:
            _last.pop(k, None)
        db.audit(uid, "paper_reset", {"capital": capital})


def set_settings(uid, body):
    account(uid)
    if "fx_usd" in body:
        fx = float(body["fx_usd"])
        if not (1 <= fx <= 1000):
            raise HTTPException(400, "USD/INR rate must be between 1 and 1000")
        db.run("UPDATE paper_accounts SET fx_usd=? WHERE user_id=?", (fx, uid))
        db.audit(uid, "paper_settings", {"fx_usd": fx})
    return account(uid)


# ---------------------------------------------------------------- instrument helpers
def is_global(ins):
    return ins.get("exch") in GLOBAL


def quote_ccy(ins):
    ex = ins.get("exch")
    if ex not in GLOBAL:
        return "INR"
    if ex == "BINANCE":
        nm = ins.get("name") or ""
        if "/" in nm:
            return nm.split("/")[-1].strip().upper()
        for q in ("USDT", "USDC", "FDUSD", "BTC"):
            if ins.get("symbol", "").endswith(q):
                return q
        return "USDT"
    if ex == "KRAKEN":
        s = ins.get("symbol") or ""
        if "/" in s:
            return s.split("/")[-1].upper()
        return (ins.get("display") or "")[-3:].upper() or "USD"
    m = re.match(r"^([A-Z]{3})([A-Z]{3})", (ins.get("display") or "").upper())
    return m.group(2) if m else "USD"


def mult_for(ins):
    if ins.get("exch") in ("MT5", "FX"):
        return float(ins.get("contract") or 1.0)
    return 1.0


def fx_rate(uid, ins, acct=None):
    """Quote currency -> INR. Indian instruments 1; USD-quoted via the account's USD/INR setting; other currencies via
    a live cross from the feed when one is available (None when not)."""
    ccy = quote_ccy(ins)
    if ccy == "INR":
        return 1.0
    usd = (acct or account(uid))["fx_usd"]
    if ccy in USD_LIKE:
        return usd
    for key, inv in ((f"FX:{ccy}USD", False), (f"FX:USD{ccy}", True), (f"BINANCE:{ccy}USDT", False), (f"KRAKEN:{ccy}USD", False), (f"KRAKEN:USD{ccy}", True)):
        px = _ltp(uid, key)
        if px:
            return usd / px if inv else usd * px
    return None


def _underlying_rate(ins):
    if ins["exch"] == "MCX":
        return 0.10
    if ins["exch"] == "CDS":
        return 0.03
    return 0.12 if (ins.get("name") or "").upper() in INDEX_NAMES else 0.20


def margin_for(ins, product, qty, price, k=1.0):
    """Estimated margin (INR) to hold `qty` (signed) at `price`. k = multiplier x FX."""
    q = abs(qty)
    if not q:
        return 0.0
    notional = q * price * k
    ex, t = ins.get("exch"), ins.get("type")
    if ex in ("BINANCE", "KRAKEN"):
        return notional
    if ex in ("MT5", "FX"):
        return notional * 0.01
    if t == "OPT":
        if qty > 0:
            return notional                                       # option buyer pays the premium
        return _underlying_rate(ins) * q * (ins.get("strike") or price) * k
    if t == "FUT":
        return _underlying_rate(ins) * notional
    return notional * (0.2 if product == "MIS" else 1.0)


def _norm_product(ins, product):
    if is_global(ins):
        return product if product in ("MIS", "NRML") else "NRML"
    if ins["type"] in ("FUT", "OPT"):
        return "MIS" if product == "MIS" else "NRML"
    if product == "NRML":
        return "CNC"
    return product if product in ("MIS", "CNC") else "MIS"


# ---------------------------------------------------------------- validation
def validate(o):
    ins = I.get(o.get("key", ""))
    if not ins:
        raise HTTPException(400, "Unknown instrument")
    if o.get("side") not in ("BUY", "SELL"):
        raise HTTPException(400, "Side must be BUY or SELL")
    if o.get("otype") == "STOP":
        o["otype"] = "SL-M"
    if o.get("otype") not in ("MARKET", "LIMIT", "SL", "SL-M"):
        raise HTTPException(400, "Order type must be MARKET, LIMIT, SL or SL-M")
    global_mkt = is_global(ins)
    try:
        qty = float(o.get("qty"))
    except (TypeError, ValueError):
        raise HTTPException(400, "Quantity must be a number")
    if not global_mkt:
        if abs(qty - round(qty)) > 1e-9:
            raise HTTPException(400, "Quantity must be a whole number")
        qty = int(round(qty))
    if qty <= 0 or qty > 10_000_000:
        raise HTTPException(400, "Quantity out of range")
    if global_mkt:
        step = ins.get("step") or 1e-8
        qty = round(round(qty / step) * step, 10)
        if qty <= 0:
            raise HTTPException(400, f"Quantity is below the minimum step {step}")
    if ins["type"] in ("FUT", "OPT") and qty % (ins.get("lot") or 1) != 0:
        raise HTTPException(400, f"Quantity must be a multiple of the lot size ({ins['lot']})")
    tick = ins.get("tick") or 0.05
    for f in ("price", "trigger", "sl", "tp"):
        v = o.get(f)
        if v in (None, "", 0):
            o[f] = None
            continue
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise HTTPException(400, f"{f} must be a number")
        if v <= 0:
            raise HTTPException(400, f"{f} must be positive")
        if global_mkt:
            v = round(round(v / tick) * tick, 10)
        elif abs(round(v / tick) * tick - v) > max(1e-9, tick * 1e-6):
            raise HTTPException(400, f"{f} {v} is not a multiple of the tick size {tick}")
        o[f] = v
    if o["otype"] == "MARKET":
        o["price"] = o["trigger"] = None
    if o["otype"] == "LIMIT":
        o["trigger"] = None
    if o["otype"] == "SL-M":
        o["price"] = None
    if o["otype"] in ("LIMIT", "SL") and not o.get("price"):
        raise HTTPException(400, "Limit price required")
    if o["otype"] in ("SL", "SL-M") and not o.get("trigger"):
        raise HTTPException(400, "Trigger (stop) price required")
    o["qty"] = qty
    o["product"] = _norm_product(ins, o.get("product"))
    return ins


def _check_brackets(o, ref):
    """sl/tp of an entry must sit on the right side of the entry price."""
    if not ref:
        return
    buy = o["side"] == "BUY"
    if o.get("sl") and ((buy and o["sl"] >= ref) or (not buy and o["sl"] <= ref)):
        raise HTTPException(400, f"Stop loss must be {'below' if buy else 'above'} the entry price ({ref:g})")
    if o.get("tp") and ((buy and o["tp"] <= ref) or (not buy and o["tp"] >= ref)):
        raise HTTPException(400, f"Take profit must be {'above' if buy else 'below'} the entry price ({ref:g})")


def _check_stop_side(o, ltp):
    if ltp and o["otype"] in ("SL", "SL-M") and o.get("trigger"):
        buy = o["side"] == "BUY"
        if buy and o["trigger"] <= ltp:
            raise HTTPException(400, f"Buy stop must be above the current price ({ltp:g}); use a limit order to buy below the market")
        if not buy and o["trigger"] >= ltp:
            raise HTTPException(400, f"Sell stop must be below the current price ({ltp:g}); use a limit order to sell above the market")


# ---------------------------------------------------------------- prices / session
def _ltp(uid, key, user=None):
    for sid in (f"user{uid}", "platform"):
        t = hub.latest(sid, key)
        if t and t.get("ltp"):
            return t["ltp"]
    return None


def market_open(exch, now=None):
    """Regular session check (IST). Exchange holidays are not known here; on a holiday no ticks arrive, so resting
    orders simply do not fill."""
    t = dt.datetime.fromtimestamp(now or time.time(), IST)
    wd, m = t.weekday(), t.hour * 60 + t.minute
    if exch in ("BINANCE", "KRAKEN"):
        return True                      # crypto and Kraken spot FX trade 24x7
    if exch in ("MT5", "FX"):            # forex/metals: Mon ~02:30/03:30 IST to Sat ~03:30 IST (DST-dependent)
        if wd == 6:
            return False
        if wd == 5:
            return m < 210
        if wd == 0:
            return m >= 150
        return True
    if wd >= 5:
        return False
    if exch == "MCX":
        return 540 <= m <= 1430
    if exch == "CDS":
        return 540 <= m <= 1020
    return 555 <= m < 930


def _cutoff_ts(exch, ts):
    """Square-off time (epoch) on the IST day of `ts`."""
    d = dt.datetime.fromtimestamp(ts, IST)
    mins = SQUARE_OFF[exch]
    return dt.datetime(d.year, d.month, d.day, mins // 60, mins % 60, tzinfo=IST).timestamp()


def _ensure_sub(user, key):
    sid = hub.stream_id_for(user)
    try:
        hub.want(hub.sid_for_key(sid, key) if sid else hub.sid_for_key(None, key), [key], "QUOTE", True)
    except Exception:
        pass


# ---------------------------------------------------------------- book keeping (pure)
def new_pos(key, symbol=None):
    return {"key": key, "symbol": symbol, "qty": 0, "avg": 0.0, "realized": 0.0, "charges": 0.0, "open_charges": 0.0,
            "product": None, "opened": None, "fills": 0}


def apply_fill(p, side, qty, price, chg=0.0, k=1.0, ts=0.0, product=None):
    """Apply one fill to position state `p` (average-price method). Returns the closed trade segments."""
    q = qty if side == "BUY" else -qty
    P = p["qty"]
    p["charges"] += chg
    p["fills"] += 1
    out = []
    if P == 0 or (P > 0) == (q > 0):
        new = P + q
        p["avg"] = price if P == 0 else (p["avg"] * abs(P) + price * abs(q)) / abs(new)
        p["qty"] = new
        p["open_charges"] += chg
        if P == 0:
            p["opened"], p["product"] = ts, product
        return out
    m = min(abs(q), abs(P))
    d = 1 if P > 0 else -1
    gross = (price - p["avg"]) * m * d * k
    entry_ch = p["open_charges"] * m / abs(P)
    exit_ch = chg * m / abs(q)
    p["open_charges"] -= entry_ch
    p["realized"] += gross
    out.append({"side": "LONG" if d > 0 else "SHORT", "qty": m, "entry": p["avg"], "exit": price, "entry_ts": p["opened"],
                "exit_ts": ts, "gross": gross, "charges": entry_ch + exit_ch, "net": gross - entry_ch - exit_ch,
                "product": p["product"]})
    if abs(q) <= abs(P):
        p["qty"] = P + q
        if abs(p["qty"]) < 1e-12:
            p["qty"], p["avg"], p["open_charges"], p["opened"] = 0, 0.0, 0.0, None
    else:                                                     # reversal: remainder opens the opposite position
        rem = abs(q) - m
        p["qty"] = rem if q > 0 else -rem
        p["avg"] = price
        p["open_charges"] = chg * rem / abs(q)
        p["opened"], p["product"] = ts, product
    return out


def _k(f):
    return (f.get("mult") or 1.0) * (f.get("fx") or 1.0)


def _book(uid, key=None):
    sql, args = "SELECT * FROM paper_fills WHERE user_id=?", [uid]
    if key:
        sql += " AND key=?"
        args.append(key)
    fills = db.q(sql + " ORDER BY ts, id", args)
    pos, trades_ = {}, []
    for f in fills:
        p = pos.setdefault(f["key"], new_pos(f["key"], f["symbol"]))
        for t in apply_fill(p, f["side"], f["qty"], f["price"], f["charges"] or 0.0, _k(f), f["ts"], f["product"]):
            t.update(key=f["key"], symbol=f["symbol"])
            trades_.append(t)
    return pos, trades_


def _pos_qty(uid, key):
    return _book(uid, key)[0].get(key, {"qty": 0})["qty"]


def _opening_part(pos_qty, side, qty):
    q = qty if side == "BUY" else -qty
    if pos_qty == 0 or (pos_qty > 0) == (q > 0):
        return qty
    return max(0.0, abs(q) - abs(pos_qty))


# ---------------------------------------------------------------- positions / summary
def positions(uid, only_open=False, keys=None):
    acct = account(uid)
    pos, _ = _book(uid)
    out = []
    for p in pos.values():
        if only_open and not p["qty"]:
            continue
        if keys and p["key"] not in keys:
            continue
        ins = I.get(p["key"]) or {"exch": "NSE", "type": "EQ", "key": p["key"]}
        ltp = _ltp(uid, p["key"])
        fx = fx_rate(uid, ins, acct) or 0.0
        mult = mult_for(ins)
        k = mult * fx
        p["side"] = "LONG" if p["qty"] > 0 else "SHORT" if p["qty"] < 0 else "FLAT"
        p["ltp"] = ltp
        p["mult"], p["fx"], p["ccy"] = mult, fx, quote_ccy(ins)
        p["unrealized"] = round((ltp - p["avg"]) * p["qty"] * k, 2) if (ltp and p["qty"]) else 0.0
        cost = abs(p["qty"]) * p["avg"] * k
        p["pnl_pct"] = round(p["unrealized"] / cost * 100, 3) if cost else 0.0
        p["value"] = round(abs(p["qty"]) * (ltp or p["avg"]) * k, 2)
        p["margin"] = round(margin_for(ins, p["product"], p["qty"], ltp or p["avg"], k), 2) if p["qty"] else 0.0
        p["avg"] = round(p["avg"], 10)
        p["realized"] = round(p["realized"], 2)
        p["charges"] = round(p["charges"], 2)
        p["open_charges"] = round(p["open_charges"], 2)
        p["exch"] = ins.get("exch")
        out.append(p)
    return out


def _reserved(uid, pos_by_key, exclude=None):
    """Margin reserved by working entry orders (the opening part of each)."""
    tot = 0.0
    acct = account(uid)
    for o in db.q("SELECT * FROM paper_orders WHERE user_id=? AND status IN ('OPEN','TRIGGERED') AND parent_id IS NULL", (uid,)):
        if o["id"] == exclude:
            continue
        ins = I.get(o["key"])
        if not ins:
            continue
        open_q = _opening_part(pos_by_key.get(o["key"], 0), o["side"], o["qty"])
        if not open_q:
            continue
        ref = o["price"] or o["trigger"] or _ltp(uid, o["key"]) or 0
        k = mult_for(ins) * (fx_rate(uid, ins, acct) or 0)
        tot += margin_for(ins, o["product"], open_q if o["side"] == "BUY" else -open_q, ref, k)
    return tot


def _funds(uid, exclude=None):
    acct = account(uid)
    pos = positions(uid)
    _, tr = _book(uid)
    realized = sum(p["realized"] for p in pos)
    chg = sum(p["charges"] for p in pos)
    unreal = sum(p["unrealized"] for p in pos)
    balance = acct["initial"] + realized - chg
    equity = balance + unreal
    used = sum(p["margin"] for p in pos if p["qty"])
    reserved = _reserved(uid, {p["key"]: p["qty"] for p in pos}, exclude)
    return {"initial": acct["initial"], "balance": round(balance, 2), "equity": round(equity, 2), "realized": round(realized, 2),
            "unrealized": round(unreal, 2), "charges": round(chg, 2), "margin_used": round(used, 2), "reserved": round(reserved, 2),
            "available": round(equity - used - reserved, 2), "positions": pos, "trades": tr, "fx_usd": acct["fx_usd"]}


def stats(trades_, initial):
    n = len(trades_)
    wins = [t["net"] for t in trades_ if t["net"] > 0]
    losses = [t["net"] for t in trades_ if t["net"] <= 0]
    gw, gl = sum(wins), -sum(losses)
    eq = peak = initial
    dd = ddp = 0.0
    for t in sorted(trades_, key=lambda x: x["exit_ts"] or 0):
        eq += t["net"]
        peak = max(peak, eq)
        if eq - peak < dd:
            dd = eq - peak
            ddp = (eq - peak) / peak * 100 if peak else 0.0
    return {"trades": n, "wins": len(wins), "losses": len(losses), "win_rate": round(len(wins) / n * 100, 2) if n else None,
            "profit_factor": round(gw / gl, 3) if gl else (None if not gw else float("inf")), "gross_profit": round(gw, 2),
            "gross_loss": round(-gl, 2), "net": round(gw - gl, 2), "avg_win": round(gw / len(wins), 2) if wins else 0.0,
            "avg_loss": round(-gl / len(losses), 2) if losses else 0.0, "largest_win": round(max(wins), 2) if wins else 0.0,
            "largest_loss": round(min(losses), 2) if losses else 0.0, "expectancy": round((gw - gl) / n, 2) if n else 0.0,
            "max_drawdown": round(dd, 2), "max_drawdown_pct": round(ddp, 3)}


def summary(uid, quote_fn=None):
    squareoff(uid, quote_fn=quote_fn)
    f = _funds(uid)
    tr = f.pop("trades")
    st = stats(tr, f["initial"])
    if st["profit_factor"] == float("inf"):
        st["profit_factor"] = None
        st["profit_factor_inf"] = True
    f.update(cash=f["balance"], stats=st, return_pct=round((f["equity"] / f["initial"] - 1) * 100, 3) if f["initial"] else 0.0,
             notes={"margin": MARGIN_NOTE, "fx": f"Global symbols are converted at USD/INR {f['fx_usd']:g} (editable in Account Summary)."})
    return f


def trades(uid):
    _, tr = _book(uid)
    for t in tr:
        for k in ("gross", "charges", "net"):
            t[k] = round(t[k], 2)
        t["entry"] = round(t["entry"], 10)
    return tr


# ---------------------------------------------------------------- orders
def order(uid, oid):
    return db.one("SELECT * FROM paper_orders WHERE id=? AND user_id=?", (oid, uid))


def _reject(oid, why):
    db.run("UPDATE paper_orders SET status='REJECTED', reject_reason=?, updated=? WHERE id=?", (why, time.time(), oid))
    o = db.one("SELECT user_id, symbol, key FROM paper_orders WHERE id=?", (oid,))
    if o:
        db.audit(o["user_id"], "paper_reject", {"id": oid, "symbol": o["symbol"], "reason": why})
        _push(o["user_id"], {"event": "reject", "order": oid, "key": o["key"], "symbol": o["symbol"], "reason": why})


def _push(uid, msg):
    try:
        hub.push_user(uid, {"type": "paper", **msg})
    except Exception:
        pass


def _need_funds(uid, ins, o, ref, exclude=None):
    """Raise when the opening part of `o` needs more margin than is available."""
    pos_q = _pos_qty(uid, ins["key"])
    open_q = _opening_part(pos_q, o["side"], o["qty"])
    if ins["type"] == "EQ" and o["product"] == "CNC" and o["side"] == "SELL" and open_q > 0:
        raise HTTPException(400, "Short selling is not allowed in delivery (CNC); use Intraday (MIS)")
    if not open_q or not ref:
        return
    fx = fx_rate(uid, ins)
    if fx is None:
        raise HTTPException(400, f"No {quote_ccy(ins)}->INR conversion rate is available from the feed for this symbol")
    k = mult_for(ins) * fx
    need = margin_for(ins, o["product"], open_q if o["side"] == "BUY" else -open_q, ref, k)
    need += charges.leg(o["side"], open_q, ref, charges.segment_for(ins["type"], o["product"], ins["exch"]), mult=mult_for(ins))["total"] * fx
    av = _funds(uid, exclude)["available"]
    if need > av + 1e-6:
        raise HTTPException(400, f"Insufficient funds: this order needs about ₹{need:,.2f} margin, available ₹{max(av, 0):,.2f}")


def place(user, o, quote_fn=None):
    uid = user["id"]
    o = dict(o)
    ins = validate(o)
    squareoff(uid, quote_fn=quote_fn)
    cid = str(o.get("client_id") or "")[:64] or None
    if o.get("parent_id"):
        o["parent_id"] = None                 # brackets are created by the server only
    with _lock:
        if cid and db.one("SELECT id FROM paper_orders WHERE user_id=? AND client_id=?", (uid, cid)):
            raise HTTPException(409, "Duplicate order (same client id) ignored")
        now = time.time()
        oid = db.run("INSERT INTO paper_orders(user_id,key,symbol,side,qty,otype,price,trigger,product,status,created,updated,"
                     "client_id,sl,tp,parent_id,note) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (uid, ins["key"], ins["display"], o["side"], o["qty"], o["otype"], o.get("price"), o.get("trigger"),
                      o["product"], "OPEN", now, now, cid, o.get("sl"), o.get("tp"), None, o.get("note")))
        db.audit(uid, "paper_order", {"id": oid, "symbol": ins["display"], **{k: o.get(k) for k in ("key", "side", "qty", "otype", "price", "trigger", "sl", "tp", "product")}})
    _ensure_sub(user, ins["key"])
    is_open = market_open(ins["exch"])
    if o["otype"] == "MARKET" and not is_open:
        _reject(oid, "Market is closed: a paper market order cannot fill. Use a LIMIT order (it fills when the market trades through it).")
        return order(uid, oid)
    ex = ins["exch"]
    if o["product"] == "MIS" and ex in SQUARE_OFF and time.time() >= _cutoff_ts(ex, time.time()) and \
            _opening_part(_pos_qty(uid, ins["key"]), o["side"], o["qty"]):
        _reject(oid, "Intraday (MIS) orders are blocked after the square-off time; use CNC/NRML")
        return order(uid, oid)
    px = _ltp(uid, ins["key"])
    if px is None and o["otype"] == "MARKET" and quote_fn:
        try:
            px = (quote_fn([ins["key"]]).get(ins["key"]) or {}).get("ltp")
        except Exception:
            px = None
    try:
        _check_stop_side(o, px if is_open else None)
        ref = o["price"] or o["trigger"] or px
        _check_brackets(o, o["price"] if o["otype"] in ("LIMIT", "SL") else o["trigger"] if o["otype"] == "SL-M" else px)
        _need_funds(uid, ins, o, ref, exclude=oid)
    except HTTPException as e:
        _reject(oid, e.detail)
        return order(uid, oid)
    if o["otype"] == "MARKET":
        if px is None:
            _reject(oid, "No live price available to fill a market order")
        else:
            _fill(oid, px * (1 + SLIPPAGE if o["side"] == "BUY" else 1 - SLIPPAGE))
    elif px and is_open:
        buy = o["side"] == "BUY"
        if o["otype"] == "LIMIT" and ((buy and px <= o["price"]) or (not buy and px >= o["price"])):
            _fill(oid, px)          # marketable limit: fills at the current price (price improvement), like an exchange
        else:
            on_price(uid, ins["key"], px)
    return order(uid, oid)


def cancel(uid, oid, note=None):
    with _lock:
        o = order(uid, oid)
        if not o:
            raise HTTPException(404, "Order not found")
        if o["status"] not in OPEN_ST:
            raise HTTPException(400, f"Order is {o['status']}")
        db.run("UPDATE paper_orders SET status='CANCELLED', updated=?, note=COALESCE(?, note) WHERE id=? AND user_id=?",
               (time.time(), note, oid, uid))
        db.audit(uid, "paper_cancel", {"id": oid, "symbol": o["symbol"], "note": note})
    _push(uid, {"event": "cancel", "order": oid, "key": o["key"], "symbol": o["symbol"]})
    return order(uid, oid)


def modify(uid, oid, changes):
    with _lock:
        o = order(uid, oid)
        if not o or o["status"] not in OPEN_ST:
            raise HTTPException(400, "Only working orders can be modified")
        merged = {**o, **{k: changes[k] for k in ("qty", "price", "trigger", "sl", "tp") if k in changes}}
        ins = validate(merged)
        ltp = _ltp(uid, o["key"])
        live = market_open(ins["exch"])
        if o["status"] == "OPEN":
            _check_stop_side(merged, ltp if live else None)
        if not o["parent_id"]:
            _check_brackets(merged, merged["price"] if merged["otype"] in ("LIMIT", "SL") else merged["trigger"] or ltp)
        db.run("UPDATE paper_orders SET qty=?, price=?, trigger=?, sl=?, tp=?, updated=? WHERE id=? AND user_id=?",
               (merged["qty"], merged["price"], merged["trigger"], merged["sl"], merged["tp"], time.time(), oid, uid))
        db.audit(uid, "paper_modify", {"id": oid, "symbol": o["symbol"], **{k: changes[k] for k in ("qty", "price", "trigger", "sl", "tp") if k in changes}})
    if ltp and live:
        on_price(uid, o["key"], ltp)          # a limit dragged through the market fills now, at the market
    _push(uid, {"event": "modify", "order": oid, "key": o["key"], "symbol": o["symbol"]})
    return order(uid, oid)


def _bracket_group(uid, key):
    row = db.one("SELECT parent_id FROM paper_orders WHERE user_id=? AND key=? AND status IN ('OPEN','TRIGGERED') AND parent_id IS NOT NULL "
                 "ORDER BY id DESC LIMIT 1", (uid, key))
    if row:
        return row["parent_id"]
    row = db.one("SELECT order_id FROM paper_fills WHERE user_id=? AND key=? ORDER BY ts DESC, id DESC LIMIT 1", (uid, key))
    return row["order_id"] if row else None


def set_brackets(uid, key, body):
    """Position-level TP/SL (TradingView: drag TP/SL out of the position line). body: {sl?: price|null, tp?: price|null};
    a missing field keeps the current exit, null removes it."""
    with _lock:
        pos = _book(uid, key)[0].get(key)
        if not pos or not pos["qty"]:
            raise HTTPException(404, "No open position")
        ins = I.get(key)
        if not ins:
            raise HTTPException(400, "Unknown instrument")
        long_ = pos["qty"] > 0
        exit_side = "SELL" if long_ else "BUY"
        ltp = _ltp(uid, key) or pos["avg"]
        kids = db.q("SELECT * FROM paper_orders WHERE user_id=? AND key=? AND status IN ('OPEN','TRIGGERED') AND parent_id IS NOT NULL", (uid, key))
        group = _bracket_group(uid, key)
        now = time.time()
        for fld, otype in (("sl", "SL-M"), ("tp", "LIMIT")):
            if fld not in body:
                continue
            mine = [k for k in kids if k["otype"] == otype]
            v = body[fld]
            if v in (None, "", 0):
                for k in mine:
                    cancel(uid, k["id"], f"{fld.upper()} removed")
                continue
            chk = {"key": key, "side": exit_side, "qty": abs(pos["qty"]), "otype": otype, "price": v if otype == "LIMIT" else None,
                   "trigger": v if otype == "SL-M" else None, "product": pos["product"]}
            validate(chk)
            p = chk["trigger"] if otype == "SL-M" else chk["price"]
            if fld == "sl" and ((long_ and p >= ltp) or (not long_ and p <= ltp)):
                raise HTTPException(400, f"Stop loss must be {'below' if long_ else 'above'} the current price ({ltp:g})")
            if fld == "tp" and ((long_ and p <= ltp) or (not long_ and p >= ltp)):
                raise HTTPException(400, f"Take profit must be {'above' if long_ else 'below'} the current price ({ltp:g})")
            if mine:
                k = mine[0]
                db.run("UPDATE paper_orders SET qty=?, price=?, trigger=?, updated=? WHERE id=?", (chk["qty"], chk["price"], chk["trigger"], now, k["id"]))
                for extra in mine[1:]:
                    cancel(uid, extra["id"], "replaced by position bracket")
            else:
                db.run("INSERT INTO paper_orders(user_id,key,symbol,side,qty,otype,price,trigger,product,status,created,updated,parent_id,note)"
                       " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (uid, key, ins["display"], exit_side, chk["qty"], otype, chk["price"], chk["trigger"], pos["product"], "OPEN",
                        now, now, group, "bracket exit"))
        db.audit(uid, "paper_brackets", {"key": key, "symbol": ins["display"], **{k: body.get(k) for k in ("sl", "tp") if k in body}})
    _push(uid, {"event": "modify", "key": key, "symbol": ins["display"]})
    return db.q("SELECT * FROM paper_orders WHERE user_id=? AND key=? AND status IN ('OPEN','TRIGGERED') AND parent_id IS NOT NULL", (uid, key))


def _sync_brackets(uid, key):
    """Bracket exits are reduce-only and follow the position: cancel when flat, shrink when larger than the position."""
    q = _pos_qty(uid, key)
    for k in db.q("SELECT * FROM paper_orders WHERE user_id=? AND key=? AND status IN ('OPEN','TRIGGERED') AND parent_id IS NOT NULL", (uid, key)):
        reduces = (q > 0 and k["side"] == "SELL") or (q < 0 and k["side"] == "BUY")
        if not q or not reduces:
            db.run("UPDATE paper_orders SET status='CANCELLED', updated=?, note='position closed' WHERE id=?", (time.time(), k["id"]))
        elif k["qty"] > abs(q):
            db.run("UPDATE paper_orders SET qty=?, updated=? WHERE id=?", (abs(q), time.time(), k["id"]))


def _fill(oid, px, reason=None):
    with _lock:
        o = db.one("SELECT * FROM paper_orders WHERE id=?", (oid,))
        if not o or o["status"] not in OPEN_ST:
            return
        uid = o["user_id"]
        ins = I.get(o["key"]) or {"type": "EQ", "tick": 0.05, "exch": "NSE", "key": o["key"]}
        tick = ins.get("tick") or 0.05
        px = round(round(px / tick) * tick, 10)
        qty = o["qty"]
        pos_q = _pos_qty(uid, o["key"])
        if o["parent_id"]:                                    # bracket exit: reduce-only
            reduces = (pos_q > 0 and o["side"] == "SELL") or (pos_q < 0 and o["side"] == "BUY")
            if not reduces:
                db.run("UPDATE paper_orders SET status='CANCELLED', updated=?, note='position already closed' WHERE id=?", (time.time(), oid))
                return
            qty = min(qty, abs(pos_q))
        else:
            try:
                _need_funds(uid, ins, {**o, "qty": qty}, px, exclude=oid)
            except HTTPException as e:
                _reject(oid, e.detail)
                return
        fx = fx_rate(uid, ins)
        if fx is None:
            _reject(oid, f"No {quote_ccy(ins)}->INR conversion rate is available")
            return
        mult = mult_for(ins)
        seg = charges.segment_for(ins["type"], o["product"], ins.get("exch"))
        ch = round(charges.leg(o["side"], qty, px, seg, mult=mult)["total"] * fx, 4)
        now = time.time()
        db.run("UPDATE paper_orders SET status='FILLED', fill_price=?, qty=?, updated=?, note=COALESCE(?, note) WHERE id=?", (px, qty, now, reason, oid))
        db.run("INSERT INTO paper_fills(order_id,user_id,key,symbol,side,qty,price,charges,ts,product,fx,mult) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
               (oid, uid, o["key"], o["symbol"], o["side"], qty, px, ch, now, o["product"], fx, mult))
        # bracket exits for an entry with sl/tp
        if (o["sl"] or o["tp"]) and not o["parent_id"]:
            exit_side = "SELL" if o["side"] == "BUY" else "BUY"
            for kind, p in (("SL-M", o["sl"]), ("LIMIT", o["tp"])):
                if p:
                    db.run("INSERT INTO paper_orders(user_id,key,symbol,side,qty,otype,price,trigger,product,status,created,updated,parent_id,note)"
                           " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (uid, o["key"], o["symbol"], exit_side, qty, kind, p if kind == "LIMIT" else None,
                            p if kind == "SL-M" else None, o["product"], "OPEN", now, now, oid, "bracket exit"))
        # OCO: one bracket exit filled -> cancel its sibling(s)
        if o["parent_id"]:
            db.run("UPDATE paper_orders SET status='CANCELLED', updated=?, note='OCO sibling filled' WHERE user_id=? AND parent_id=? AND id<>? "
                   "AND status IN ('OPEN','TRIGGERED')", (now, uid, o["parent_id"], oid))
        _sync_brackets(uid, o["key"])
        db.audit(uid, "paper_fill", {"id": oid, "symbol": o["symbol"], "side": o["side"], "qty": qty, "price": px, "charges": ch, "note": reason})
    _push(uid, {"event": "fill", "order": oid, "key": o["key"], "price": px, "symbol": o["symbol"], "side": o["side"], "qty": qty,
                "otype": o["otype"], "bracket": bool(o["parent_id"]), "note": reason})


def on_price(uid, key, ltp):
    """Check this user's working orders on `key` against a new price."""
    prev = _last.get((uid, key))
    rows = db.q("SELECT * FROM paper_orders WHERE user_id=? AND key=? AND status IN ('OPEN','TRIGGERED') ORDER BY id", (uid, key))
    for o in rows:
        cur = db.one("SELECT status FROM paper_orders WHERE id=?", (o["id"],))
        if not cur or cur["status"] not in OPEN_ST:
            continue                                          # cancelled by an OCO fill earlier in this loop
        o["status"] = cur["status"]
        buy = o["side"] == "BUY"
        if o["otype"] == "LIMIT" or (o["otype"] == "SL" and o["status"] == "TRIGGERED"):
            lim = o["price"]
            if (buy and ltp <= lim) or (not buy and ltp >= lim):
                crossed = prev is not None and ((buy and prev > lim) or (not buy and prev < lim))
                _fill(o["id"], lim if crossed else (min(lim, ltp) if buy else max(lim, ltp)))
        elif o["otype"] in ("SL", "SL-M") and o["status"] == "OPEN":
            if (buy and ltp >= o["trigger"]) or (not buy and ltp <= o["trigger"]):
                if o["otype"] == "SL-M":
                    _fill(o["id"], ltp * (1 + SLIPPAGE if buy else 1 - SLIPPAGE))
                else:
                    db.run("UPDATE paper_orders SET status='TRIGGERED', updated=? WHERE id=?", (time.time(), o["id"]))
                    if (buy and ltp <= o["price"]) or (not buy and ltp >= o["price"]):
                        _fill(o["id"], min(o["price"], ltp) if buy else max(o["price"], ltp))
    _last[(uid, key)] = ltp


def on_ticks(sid, batch):
    """Hub listener: route ticks to users whose orders sit on these keys and who may see this stream."""
    keys = list(batch.keys())
    if not keys:
        return
    marks = ",".join("?" * len(keys))
    rows = db.q(f"SELECT DISTINCT user_id, key FROM paper_orders WHERE status IN ('OPEN','TRIGGERED') AND key IN ({marks})", keys)
    for r in rows:
        if sid != "platform" and sid != f"user{r['user_id']}" and not (sid.startswith("public:") or sid == "mt5"):
            continue
        t = batch.get(r["key"])
        if t and t.get("ltp"):
            on_price(r["user_id"], r["key"], t["ltp"])
    # MIS square-off on the first tick after the cut-off (throttled; no timers)
    now = time.time()
    m = dt.datetime.fromtimestamp(now, IST)
    if m.hour * 60 + m.minute >= min(SQUARE_OFF.values()):
        users = db.q(f"SELECT DISTINCT user_id FROM paper_fills WHERE product='MIS' AND key IN ({marks})", keys)
        for u in users:
            if now - _sq_checked.get(u["user_id"], 0) > 30:
                _sq_checked[u["user_id"]] = now
                try:
                    squareoff(u["user_id"], now)
                except Exception:
                    pass


def squareoff(uid, now=None, quote_fn=None):
    """Auto square-off of intraday (MIS) positions and cancellation of working MIS orders after the cut-off
    (NSE/BSE/NFO/BFO 15:20 IST, CDS 16:45, MCX 23:25), on the first tick or request after that time."""
    now = now or time.time()
    done = []
    for o in db.q("SELECT * FROM paper_orders WHERE user_id=? AND status IN ('OPEN','TRIGGERED') AND product='MIS'", (uid,)):
        ins = I.get(o["key"])
        if ins and ins["exch"] in SQUARE_OFF and now >= _cutoff_ts(ins["exch"], o["created"]):
            db.run("UPDATE paper_orders SET status='CANCELLED', updated=?, note='MIS square-off' WHERE id=?", (now, o["id"]))
    pos, _ = _book(uid)
    for p in pos.values():
        if not p["qty"] or p["product"] != "MIS":
            continue
        ins = I.get(p["key"])
        if not ins or ins["exch"] not in SQUARE_OFF or now < _cutoff_ts(ins["exch"], p["opened"] or now):
            continue
        px = _ltp(uid, p["key"])
        if px is None and quote_fn:
            try:
                px = (quote_fn([p["key"]]).get(p["key"]) or {}).get("ltp")
            except Exception:
                px = None
        if px is None:
            continue
        side = "SELL" if p["qty"] > 0 else "BUY"
        with _lock:
            oid = db.run("INSERT INTO paper_orders(user_id,key,symbol,side,qty,otype,product,status,created,updated,note) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                         (uid, p["key"], p["symbol"], side, abs(p["qty"]), "MARKET", "MIS", "OPEN", now, now, "MIS auto square-off"))
        _fill(oid, px * (1 + SLIPPAGE if side == "BUY" else 1 - SLIPPAGE), "MIS auto square-off")
        done.append(p["key"])
    return done


def close_position(user, key, qty=None, quote_fn=None):
    uid = user["id"]
    squareoff(uid, quote_fn=quote_fn)
    pos = _book(uid, key)[0].get(key)
    if not pos or not pos["qty"]:
        raise HTTPException(404, "No open position")
    q = abs(pos["qty"]) if not qty else min(abs(pos["qty"]), float(qty))
    o = place(user, {"key": key, "side": "SELL" if pos["qty"] > 0 else "BUY", "qty": q, "otype": "MARKET",
                     "product": pos["product"], "note": "close position" if q == abs(pos["qty"]) else "partial close"}, quote_fn)
    return o


def close_all(user, quote_fn=None):
    out = []
    for p in positions(user["id"], only_open=True):
        try:
            out.append(close_position(user, p["key"], None, quote_fn))
        except HTTPException as e:
            out.append({"key": p["key"], "status": "REJECTED", "reject_reason": e.detail})
    for o in db.q("SELECT id FROM paper_orders WHERE user_id=? AND status IN ('OPEN','TRIGGERED')", (user["id"],)):
        cancel(user["id"], o["id"], "close all")
    return out


def chart_state(uid, keys):
    keys = [k for k in keys if k][:16]
    if not keys:
        return {"meta": {}, "positions": [], "orders": [], "fills": []}
    marks = ",".join("?" * len(keys))
    acct = account(uid)
    meta = {}
    for k in keys:
        ins = I.get(k)
        if ins:
            meta[k] = {"mult": mult_for(ins), "fx": fx_rate(uid, ins, acct), "ccy": quote_ccy(ins), "market_open": market_open(ins["exch"])}
    return {"meta": meta, "positions": positions(uid, only_open=True, keys=set(keys)),
            "orders": db.q(f"SELECT * FROM paper_orders WHERE user_id=? AND status IN ('OPEN','TRIGGERED') AND key IN ({marks}) ORDER BY id", [uid, *keys]),
            "fills": db.q(f"SELECT id, order_id, key, side, qty, price, ts, charges FROM paper_fills WHERE user_id=? AND key IN ({marks}) ORDER BY ts DESC LIMIT 1000", [uid, *keys])}


def journal(uid, limit=300):
    import json
    rows = db.q("SELECT ts, action, detail FROM audit WHERE user_id=? AND action LIKE 'paper%' ORDER BY id DESC LIMIT ?", (uid, limit))
    for r in rows:
        try:
            r["detail"] = json.loads(r["detail"]) if r["detail"] else {}
        except Exception:
            r["detail"] = {}
    return rows


def preview(uid, o):
    """Order info for the ticket: value, margin, charges (entry leg + exit legs at TP/SL), projected P&L and R."""
    o = dict(o)
    try:
        ins = validate(o)
    except HTTPException as e:
        return {"ok": False, "reason": e.detail}
    ltp = _ltp(uid, ins["key"])
    ref = o["price"] if o["otype"] in ("LIMIT", "SL") else o["trigger"] if o["otype"] == "SL-M" else ltp
    if o["otype"] == "MARKET" and ltp:
        ref = ltp * (1 + SLIPPAGE if o["side"] == "BUY" else 1 - SLIPPAGE)
    fx = fx_rate(uid, ins)
    mult = mult_for(ins)
    out = {"ok": True, "ref": ref, "ltp": ltp, "qty": o["qty"], "product": o["product"], "mult": mult, "fx": fx, "ccy": quote_ccy(ins),
           "segment": charges.segment_for(ins["type"], o["product"], ins["exch"]), "margin_note": MARGIN_NOTE}
    if fx is None:
        return {**out, "ok": False, "reason": f"No {quote_ccy(ins)}->INR conversion rate is available"}
    if not ref:
        return {**out, "ok": False, "reason": "No price yet for this symbol"}
    k = mult * fx
    pos_q = _pos_qty(uid, ins["key"])
    open_q = _opening_part(pos_q, o["side"], o["qty"])
    seg = out["segment"]
    entry = charges.leg(o["side"], o["qty"], ref, seg, mult=mult)
    conv = lambda d: {x: (round(v * fx, 4) if isinstance(v, (int, float)) else v) for x, v in d.items()}
    f = _funds(uid)
    out.update(value=round(o["qty"] * ref * k, 2), opening_qty=open_q, position_qty=pos_q,
               margin=round(margin_for(ins, o["product"], open_q if o["side"] == "BUY" else -open_q, ref, k), 2),
               entry_charges=conv(entry), available=f["available"], equity=f["equity"], balance=f["balance"])
    exit_side = "SELL" if o["side"] == "BUY" else "BUY"
    d = 1 if o["side"] == "BUY" else -1
    for fld in ("tp", "sl"):
        p = o.get(fld)
        if p:
            ex = charges.leg(exit_side, o["qty"], p, seg, mult=mult)
            gross = (p - ref) * o["qty"] * d * k
            tot = (entry["total"] + ex["total"]) * fx
            out[fld] = {"price": p, "gross": round(gross, 2), "charges": round(tot, 2), "net": round(gross - tot, 2),
                        "exit_charges": conv(ex), "pct": round((p - ref) / ref * 100 * d, 3)}
    if o.get("tp") and o.get("sl") and abs(ref - o["sl"]) > 0:
        out["rr"] = round(abs(o["tp"] - ref) / abs(ref - o["sl"]), 3)
    out["reason"] = None
    if ins["type"] == "EQ" and o["product"] == "CNC" and o["side"] == "SELL" and open_q > 0:
        out.update(ok=False, reason="Short selling is not allowed in delivery (CNC); use Intraday (MIS)")
    elif out["margin"] + entry["total"] * fx > f["available"] + 1e-6 and open_q:
        out.update(ok=False, reason=f"Insufficient funds: needs ₹{out['margin'] + entry['total'] * fx:,.2f}, available ₹{max(f['available'], 0):,.2f}")
    return out
