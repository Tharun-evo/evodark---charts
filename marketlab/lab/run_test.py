import sys, time
from marketlab.lab import engine as E, bars as B
import pandas as pd
tf = sys.argv[1] if len(sys.argv) > 1 else "5m"
syms = sorted(p.stem for p in (B.ROOT / tf).glob("*.pkl"))
t0 = time.time()
t = E.run_all(syms, tf)
print(len(syms), "symbols", len(t), "trades", round(time.time()-t0), "s", flush=True)
t.to_pickle(B.ROOT.parent / f"trades_{tf}.pkl")
