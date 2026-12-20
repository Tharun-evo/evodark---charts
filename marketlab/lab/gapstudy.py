import pandas as pd, numpy as np
from marketlab.lab import bars as B, gaps as G
from marketlab.lab.engine import cost_frac

def build(tf="60m"):
    nif = G.day_table("NIFTY", tf)[0]
    rows = []
    for p in sorted((B.ROOT / tf).glob("*.pkl")):
        s = p.stem
        if s in B.INDICES:
            continue
        x = G.day_table(s, tf)
        if x is None:
            continue
        t, d = x
        byd = {k: v for k, v in d.groupby("date")}
        cst = cost_frac(s) * 100
        for dt, row in t.iterrows():
            if not np.isfinite(row.gap) or not np.isfinite(row.atr) or abs(row.gap) > 15 or row.n < 6 or abs(row.gap) < 1.0:
                continue
            dd = byd[dt]
            ng = nif.at[dt, "gap"] if dt in nif.index else np.nan
            side = -np.sign(row.gap)
            rec = {"sym": s, "date": dt, "gap": row.gap, "ngap": ng, "atr": row.atr, "trend": row.trend, "val": row.vol20 * row.pc / 1e7}
            for ek in (0, 1):
                for sm in (0.75, 1.5):
                    r = G.trade_day(dd, side, ek, sm * row.atr, None)
                    rec[f"e{ek}_s{sm}"] = r[0] - cst if r else np.nan
            rows.append(rec)
    R = pd.DataFrame(rows)
    R["yr"] = pd.to_datetime(R.date).dt.year
    R["wt"] = np.sign(R.trend) == -np.sign(R.gap)
    R["rel"] = R.gap - R.ngap
    return R

if __name__ == "__main__":
    R = build()
    R.to_pickle(B.ROOT.parent / "gapstudy_60m.pkl")
    print(len(R), R.sym.nunique())
