"""Option chain from the Angel One instrument master + FULL market quotes + the Option Greeks API.
Honest labels: change in OI is measured from the first OI this server saw today (Angel's quote API gives no
previous-day OI); IV rank / percentile need a year of daily ATM IV and are 'accumulating' until then."""
import datetime as dt
import time

from fastapi import HTTPException

from . import db
from .providers.angel import instruments as I

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
FO_EXCH = {"SENSEX": "BFO", "BANKEX": "BFO", "SENSEX50": "BFO"}


def expiries(name):
    ex = FO_EXCH.get(name.upper(), "NFO")
    ds = sorted({i["expiry"] for i in I.derivatives(name, ex) if i["type"] == "OPT" and i["expiry"]})
    futs = sorted((i for i in I.derivatives(name, ex) if i["type"] == "FUT"), key=lambda i: i["expiry"])
    return {"options": ds, "futures": [{"key": f["key"], "symbol": f["symbol"], "expiry": f["expiry"], "lot": f["lot"]} for f in futs]}


def chain(prov, name, expiry, around=None):
    name = name.upper()
    ex = FO_EXCH.get(name, "NFO")
    opts = [i for i in I.derivatives(name, ex) if i["type"] == "OPT" and i["expiry"] == expiry]
    if not opts:
        raise HTTPException(404, f"No live options for {name} expiring {expiry}")
    spot_ins = I.underlying_spot(name)
    fut = sorted((i for i in I.derivatives(name, ex) if i["type"] == "FUT"), key=lambda i: i["expiry"])
    keys = ([spot_ins["key"]] if spot_ins else []) + ([fut[0]["key"]] if fut else []) + [o["key"] for o in opts]
    q = prov.quotes(keys[:600], "FULL")
    spot = (q.get(spot_ins["key"]) or {}).get("ltp") if spot_ins else None
    fut_px = (q.get(fut[0]["key"]) or {}).get("ltp") if fut else None
    greeks = prov.option_greeks(name, expiry) if ex == "NFO" else {"rows": [], "error": "Greeks API covers NSE only"}
    gmap = {(g["strike"], g["option"]): g for g in greeks.get("rows", [])}
    day = dt.datetime.now(IST).date().isoformat()
    rows = {}
    for o in opts:
        r = q.get(o["key"]) or {}
        oi = r.get("oi")
        if oi is not None and oi > 0:
            db.run("INSERT OR IGNORE INTO oi_open(key, day, oi) VALUES (?,?,?)", (o["key"], day, oi))
        base = db.one("SELECT oi FROM oi_open WHERE key=? AND day=?", (o["key"], day))
        g = gmap.get((o["strike"], o["option"]), {})
        depth = r.get("depth") or {}
        side = {"key": o["key"], "symbol": o["symbol"], "ltp": r.get("ltp"), "chg": r.get("chg"), "chgp": r.get("chgp"),
                "bid": (depth.get("buy") or [{}])[0].get("price"), "ask": (depth.get("sell") or [{}])[0].get("price"),
                "bidq": (depth.get("buy") or [{}])[0].get("qty"), "askq": (depth.get("sell") or [{}])[0].get("qty"),
                "vol": r.get("vol"), "oi": oi, "oi_chg": (oi - base["oi"]) if (base and oi is not None) else None,
                "iv": g.get("iv"), "delta": g.get("delta"), "gamma": g.get("gamma"), "theta": g.get("theta"), "vega": g.get("vega"),
                "lot": o["lot"], "error": r.get("error")}
        rows.setdefault(o["strike"], {})[o["option"]] = side
    strikes = sorted(rows)
    ref = spot or fut_px
    atm = min(strikes, key=lambda s: abs(s - ref)) if ref else strikes[len(strikes) // 2]
    ce_oi = sum((rows[s].get("CE") or {}).get("oi") or 0 for s in strikes)
    pe_oi = sum((rows[s].get("PE") or {}).get("oi") or 0 for s in strikes)
    pain = None
    if ce_oi + pe_oi > 0:
        best = None
        for k in strikes:
            tot = sum(((rows[s].get("CE") or {}).get("oi") or 0) * max(0, k - s) + ((rows[s].get("PE") or {}).get("oi") or 0) * max(0, s - k)
                      for s in strikes)
            if best is None or tot < best[0]:
                best = (tot, k)
        pain = best[1]
    atm_iv = None
    a = rows.get(atm, {})
    ivs = [x.get("iv") for x in (a.get("CE"), a.get("PE")) if x and x.get("iv")]
    if ivs:
        atm_iv = sum(ivs) / len(ivs)
        db.run("INSERT OR REPLACE INTO iv_history(name, day, atm_iv) VALUES (?,?,?)", (name, day, atm_iv))
    hist = [r["atm_iv"] for r in db.q("SELECT atm_iv FROM iv_history WHERE name=? AND day>=? ORDER BY day",
                                       (name, (dt.datetime.now(IST).date() - dt.timedelta(days=365)).isoformat())) if r["atm_iv"]]
    ivr = ivp = None
    if atm_iv and len(hist) >= 20:
        lo, hi = min(hist), max(hist)
        ivr = (atm_iv - lo) / (hi - lo) * 100 if hi > lo else None
        ivp = sum(1 for x in hist if x < atm_iv) / len(hist) * 100
    if around:
        i = strikes.index(atm)
        strikes = strikes[max(0, i - around): i + around + 1]
    exp_d = dt.date.fromisoformat(expiry)
    return {"name": name, "expiry": expiry, "spot": spot, "future": fut_px, "atm": atm, "dte": (exp_d - dt.datetime.now(IST).date()).days,
            "pcr": round(pe_oi / ce_oi, 3) if ce_oi else None, "ce_oi": ce_oi, "pe_oi": pe_oi, "max_pain": pain,
            "atm_iv": atm_iv, "iv_rank": ivr, "iv_percentile": ivp, "iv_days": len(hist),
            "greeks_note": greeks.get("error"), "lot": opts[0]["lot"],
            "rows": [{"strike": s, "CE": rows[s].get("CE"), "PE": rows[s].get("PE")} for s in strikes],
            "fetched": time.time(), "oi_chg_note": "Change in OI is measured from the first OI this server recorded today."}
