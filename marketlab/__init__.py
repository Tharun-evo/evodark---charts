"""Market Lab inside MWS Charts: Smart Money, Sector Map and the Strategy Lab, served at /lab by the same server.

Copied from the standalone ~/Flow/market-lab app (left untouched there) and adapted:
- imports are package-relative (marketlab.sm / marketlab.sx / marketlab.lab);
- data lives in $MWS_DATA/marketlab (default mws-charts/data/marketlab), never in the source tree;
- Angel One access uses MWS Charts' own credentials (the signed-in user's stored keys, or the server-wide
  secrets from server.config) instead of a secrets file of its own;
- every background loop waits while nobody has the Lab open (see gate.py) and stops with the server.

Research CLIs still work from the repo root, e.g. `python -m marketlab.lab.bars` (download history)."""
import os
import shutil
from pathlib import Path

PKG = Path(__file__).resolve().parent
DATA = Path(os.environ.get("MWS_DATA", PKG.parent / "data")) / "marketlab"
DATA.mkdir(parents=True, exist_ok=True)

# First run: start from the shipped research results and sector classification (public data, no secrets).
for _f in (PKG / "seed").glob("*.json"):
    if not (DATA / _f.name).exists():
        try:
            shutil.copyfile(_f, DATA / _f.name)
        except OSError:
            pass
