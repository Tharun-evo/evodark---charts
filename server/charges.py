"""Indian transaction costs (NSE/BSE). Rates are the published statutory rates as of FY2025-26 and a typical
discount-broker tariff; every number is overridable per call so users can match their own broker's contract note.
Segments: EQ_INTRADAY, EQ_DELIVERY, FUT, OPT (NSE/BSE F&O), CUR_FUT, CUR_OPT (NSE currency), COM_FUT, COM_OPT (MCX
non-agri commodities; CTT instead of STT), plus CRYPTO_FEE (0.1% exchange taker fee) and NO_FEE (MT5: cost in the spread,
and index paper positions, which are notional)."""

DEFAULTS = {
    "brokerage_flat": 20.0, "brokerage_pct": {"EQ_INTRADAY": 0.0003, "EQ_DELIVERY": 0.0, "FUT": 0.0003, "OPT": None,
                                              "CUR_FUT": 0.0003, "CUR_OPT": None, "COM_FUT": 0.0003, "COM_OPT": None},
    # STT (equity/F&O) or CTT (MCX) as (buy, sell) fractions of turnover; currency derivatives have none
    "stt": {"EQ_INTRADAY": (0, 0.00025), "EQ_DELIVERY": (0.001, 0.001), "FUT": (0, 0.0002), "OPT": (0, 0.001),
            "CUR_FUT": (0, 0), "CUR_OPT": (0, 0), "COM_FUT": (0, 0.0001), "COM_OPT": (0, 0.0005)},
    "exch": {"EQ_INTRADAY": 0.0000297, "EQ_DELIVERY": 0.0000297, "FUT": 0.0000173, "OPT": 0.0003503,
             "CUR_FUT": 0.0000035, "CUR_OPT": 0.000311, "COM_FUT": 0.000021, "COM_OPT": 0.000418},
    "sebi": 0.000001, "stamp": {"EQ_INTRADAY": 0.00003, "EQ_DELIVERY": 0.00015, "FUT": 0.00002, "OPT": 0.00003,
                                "CUR_FUT": 0.000001, "CUR_OPT": 0.000001, "COM_FUT": 0.00002, "COM_OPT": 0.00003},
    "gst": 0.18, "dp_charge_sell": 15.93,
}


def segment_for(ins_type, product, exch=None):
    if exch in ("BINANCE", "KRAKEN"):
        return "CRYPTO_FEE"
    if exch in ("MT5", "FX") or ins_type == "INDEX":
        return "NO_FEE"
    if exch == "CDS":
        return "CUR_OPT" if ins_type == "OPT" else "CUR_FUT"
    if exch == "MCX":
        return "COM_OPT" if ins_type == "OPT" else "COM_FUT"
    if ins_type == "OPT":
        return "OPT"
    if ins_type == "FUT":
        return "FUT"
    return "EQ_DELIVERY" if product == "CNC" else "EQ_INTRADAY"


SEGMENTS = ("EQ_INTRADAY", "EQ_DELIVERY", "FUT", "OPT", "CUR_FUT", "CUR_OPT", "COM_FUT", "COM_OPT", "CRYPTO_FEE", "NO_FEE")


def leg(side, qty, price, seg, rates=None, mult=1.0):
    """Charges for one leg (BUY or SELL). Returns a breakdown dict with 'total'. `mult` is the contract multiplier
    (turnover = qty x price x mult); totals are in the instrument's quote currency."""
    turnover = abs(qty) * price * (mult or 1.0)
    if seg in ("CRYPTO_FEE", "NO_FEE"):
        fee = turnover * (0.001 if seg == "CRYPTO_FEE" else 0)   # exchange taker fee 0.1%; MT5 cost is in the spread
        return {"turnover": round(turnover, 2), "brokerage": round(fee, 4), "stt": 0, "exchange": 0, "sebi": 0, "stamp": 0, "gst": 0, "dp": 0, "total": round(fee, 4)}
    r = dict(DEFAULTS)
    if rates:
        r.update(rates)
    pct = r["brokerage_pct"].get(seg)
    if pct is None:
        brk = r["brokerage_flat"]
    elif pct == 0:
        brk = 0.0
    else:
        brk = min(r["brokerage_flat"], turnover * pct)
    stt_b, stt_s = r["stt"][seg]
    stt = turnover * (stt_b if side == "BUY" else stt_s)
    exch = turnover * r["exch"][seg]
    sebi = turnover * r["sebi"]
    stamp = turnover * r["stamp"][seg] if side == "BUY" else 0.0
    gst = (brk + exch + sebi) * r["gst"]
    dp = r["dp_charge_sell"] if (seg == "EQ_DELIVERY" and side == "SELL") else 0.0
    total = brk + stt + exch + sebi + stamp + gst + dp
    return {"turnover": round(turnover, 2), "brokerage": round(brk, 2), "stt": round(stt, 2), "exchange": round(exch, 2),
            "sebi": round(sebi, 4), "stamp": round(stamp, 2), "gst": round(gst, 2), "dp": dp, "total": round(total, 2)}


def round_trip(qty, buy, sell, seg, rates=None):
    a, b = leg("BUY", qty, buy, seg, rates), leg("SELL", qty, sell, seg, rates)
    gross = (sell - buy) * qty
    tot = round(a["total"] + b["total"], 2)
    return {"buy": a, "sell": b, "charges": tot, "gross": round(gross, 2), "net": round(gross - tot, 2),
            "breakeven_points": round(tot / qty, 4) if qty else None}
