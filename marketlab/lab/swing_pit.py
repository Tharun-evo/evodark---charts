"""The VCP swing system re-tested without survivorship bias.

The original test (swing.py / swing_pf.py) used today's Nifty 500 list on Yahoo bars, so every stock in it was a
survivor. This re-runs the SAME signal, stop, exit and portfolio rules on ~/Flow/swing-research's bhavcopy panel:
every NSE stock 2000-2026 including delisted ones, split/bonus-adjusted, with a point-in-time "Nifty 500" (top 500
by 126-day traded value using only data up to that day). A signal counts only if the stock was in that day's
top 500. A stock that delists while held exits at its last traded close.

    python -m marketlab.lab.swing_pit            -> data/swing_pit.json (+ data/swing_pit_trades.pkl)
"""
import json
import os
import multiprocessing as mp
from pathlib import Path

import numpy as np
import pandas as pd

from . import swing as S
from . import swing_pf as P

from marketlab import DATA as OUT  # noqa: E402
PANEL = Path(os.environ.get("MWS_SWING_PANEL", Path.home() / "Flow/swing-research/data/db"))
TOP = 500
_G = {}


def nifty_table():
    n = pd.read_pickle(PANEL / "macro.pkl")["NIFTY"].dropna()
    n.index = [pd.Timestamp(x).date() for x in n.index]
    n = n[~pd.Index(n.index).duplicated(keep="last")]
    return pd.DataFrame({"c": n.values, "sma200": n.rolling(200).mean().values, "roc63": n.pct_change(63).values * 100},
                        index=n.index)


def load_panel():
    p = PANEL / "panel"
    a = {k: np.load(p / f"{k}.npy", mmap_mode="r") for k in ("o", "h", "l", "c", "q", "rank")}
    dates = np.load(p / "dates.npy").astype("datetime64[D]").astype(object)
    return a, dates, np.load(p / "syms.npy")


def _init():
    _G["a"], _G["dates"], _G["syms"] = load_panel()
    _G["n"] = nifty_table()


def run_symbol(j):
    a, dates = _G["a"], _G["dates"]
    c = np.asarray(a["c"][:, j], float)
    ok = np.isfinite(c) & (c > 0)
    if ok.sum() < 400:
        return []
    idx = np.nonzero(ok)[0]
    d = pd.DataFrame({k: np.asarray(a[k][idx, j], float) for k in ("o", "h", "l", "c")}, index=pd.DatetimeIndex(dates[idx]))
    d.columns = ["open", "high", "low", "close"]
    d["open"] = d.open.where(d.open > 0, d.close)
    d["volume"] = np.nan_to_num(np.asarray(a["q"][idx, j], float))
    rank = np.asarray(a["rank"][idx, j])
    f = S.features(d, _G["n"])
    bad = np.abs(np.nan_to_num(f["chg"])) > 35
    sig, stop = S.s_vcp(f)
    sig = np.asarray(sig, bool) & (rank <= TOP)
    sig[:260] = False
    sym, rows, busy = str(_G["syms"][j]), [], -1
    for i in np.nonzero(sig)[0]:
        ie = i + 1
        if ie >= f["n"] or ie <= busy or not np.isfinite(stop[i]):
            continue
        e = f["o"][ie]
        r = e - stop[i]
        if r <= 0 or r / e > 0.25 or bad[max(0, i - 5):ie + 1].any():
            continue
        jx, px = S.follow(f, ie, stop[i], "rr3_40")
        if bad[ie:jx + 1].any():
            continue
        busy = jx
        g = (px - e) / e
        dead = jx == f["n"] - 1 and f["date"][jx] < dates[-1]
        rows.append((sym, "VCP tightening break", "rr3_40", f["date"][ie], f["date"][jx], jx - ie + 1, g * 100, (g - S.COST) * 100,
                     (g - S.COST) * e / r, r / e * 100, bool(f["mkt_up"][i]),
                     float(f["rs63"][i]) if np.isfinite(f["rs63"][i]) else -999.0, int(rank[i]), bool(dead)))
    return rows


COLS = ["sym", "strat", "exit", "d_in", "d_out", "days", "gross", "net", "R", "risk", "mkt_up", "rs63", "rank", "delisted"]


def run_all(procs=7):
    a, _, syms = load_panel()
    with mp.Pool(procs, initializer=_init) as pool:
        rows = [r for rs in pool.imap_unordered(run_symbol, range(len(syms)), chunksize=16) for r in rs]
    return pd.DataFrame(rows, columns=COLS)


def panels(syms_needed):
    a, dates, syms = load_panel()
    cols = [i for i, s in enumerate(syms) if s in syms_needed]
    ix = [d for d in dates]
    O = pd.DataFrame(np.asarray(a["o"][:, cols], float), index=ix, columns=syms[cols])
    C = pd.DataFrame(np.asarray(a["c"][:, cols], float), index=ix, columns=syms[cols])
    O = O.where(O > 0, C)
    return O, C


def ew_top500(start):
    """Equal-weight point-in-time top 500, rebalanced daily (the fair benchmark, also survivorship-free)."""
    a, dates, _ = load_panel()
    c = np.asarray(a["c"], float)
    with np.errstate(all="ignore"):
        r = c[1:] / c[:-1] - 1
    mem = np.asarray(a["rank"][:-1]) <= TOP
    r = np.where(mem & np.isfinite(r) & (np.abs(r) < 0.35), r, np.nan)
    s = pd.Series(np.nanmean(r, 1), index=dates[1:]).fillna(0)
    s = s[[pd.Timestamp(x) >= pd.Timestamp(start) for x in s.index]]
    return (1 + s).cumprod() * 1e6


def main():
    t = run_all()
    t.to_pickle(OUT / "swing_pit_trades.pkl")
    n = nifty_table()
    O, C = panels(set(t.sym))
    res = {"universe": "Point-in-time top 500 by traded value, NSE bhavcopy 2000-2026, delisted stocks included",
           "trades": int(len(t)), "trades_mkt_up": int(t.mkt_up.sum()), "delisted_exits": int(t.delisted.sum()), "windows": {}}
    for name, start in (("Nov 2022-Nov 2026 (same as the original test)", "2022-11-01"), ("Jul 2008-2026", "2008-07-01"),
                        ("Jul 2008-2014", "2008-07-01"), ("2015-2022", "2015-01-01")):
        end = {"Jul 2008-2014": "2014-12-31", "2015-2022": "2022-10-31"}.get(name)
        tt = t[t.mkt_up]
        if end:
            tt = tt[pd.to_datetime(tt.d_in) <= pd.Timestamp(end)]
        e, log = P.simulate(tt, O, C, k=10, start=start)
        if end:
            e = e[[pd.Timestamp(x) <= pd.Timestamp(end) for x in e.index]]
        ew = ew_top500(start)
        nf = n.c[[pd.Timestamp(x) >= pd.Timestamp(start) and (not end or pd.Timestamp(x) <= pd.Timestamp(end)) for x in n.index]]
        if end:
            ew = ew[[pd.Timestamp(x) <= pd.Timestamp(end) for x in ew.index]]
        # the RS ranking's contribution: same trades, random order instead of RS63 (20 seeds)
        rnd = []
        for seed in range(20):
            x = tt.copy()
            x["rs63"] = np.random.default_rng(seed).random(len(x))
            rnd.append(P.metrics(P.simulate(x, O, C, k=10, start=start)[0].loc[e.index[0]:e.index[-1]])["CAGR%"])
        w = tt[pd.to_datetime(tt.d_in) >= pd.Timestamp(start)]
        res["windows"][name] = {"system": P.metrics(e), "equal_weight_top500": P.metrics(ew), "nifty": P.metrics(nf / nf.iloc[0] * 1e6),
                                "random_order_median_cagr": float(np.median(rnd)), "trades_taken": int(len(log)),
                                "avg_R": round(float(w.R.mean()), 3), "win%": round(float((w.net > 0).mean() * 100), 1),
                                "equity": [[str(d), round(float(v))] for d, v in e.iloc[::5].items()]}
        print(name, json.dumps({k: v for k, v in res["windows"][name].items() if k != "equity"}), flush=True)
    (OUT / "swing_pit.json").write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
