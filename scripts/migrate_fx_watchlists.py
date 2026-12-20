"""One-off: move watchlists from the removed Kraken forex/gold-token symbols to the FX: symbols (providers/fx.py).
KRAKEN:EURUSD -> FX:EURUSD (same for GBPUSD, AUDUSD, EURGBP), KRAKEN:PAXGUSD / XAUTUSD -> FX:XAUUSD, and every folder
named "Forex & Gold" gets gold, silver and the major pairs. Safe to run more than once.
    .venv/bin/python scripts/migrate_fx_watchlists.py"""
import json
import sqlite3
import sys
from pathlib import Path

DB = Path(__file__).resolve().parents[1] / "data" / "mws.db"
MAP = {"KRAKEN:EURUSD": "FX:EURUSD", "KRAKEN:GBPUSD": "FX:GBPUSD", "KRAKEN:AUDUSD": "FX:AUDUSD", "KRAKEN:EURGBP": "FX:EURGBP",
       "KRAKEN:PAXGUSD": "FX:XAUUSD", "KRAKEN:XAUTUSD": "FX:XAUUSD"}
SECTION = ["FX:XAUUSD", "FX:XAGUSD", "FX:EURUSD", "FX:GBPUSD", "FX:USDJPY", "FX:AUDUSD", "FX:USDCAD", "FX:USDCHF", "FX:NZDUSD",
           "FX:EURJPY", "FX:GBPJPY", "FX:EURGBP"]


def fix(items):
    out, seen = [], set()
    for it in items:
        if it.get("type") == "folder":
            it["items"] = fix(it.get("items") or [])
            if it.get("name", "").strip().lower() in ("forex & gold", "forex and gold", "forex"):
                have = {x.get("key") for x in it["items"]}
                it["items"] = [x for x in it["items"] if x.get("key") in SECTION or x.get("type") == "folder"]
                it["items"].sort(key=lambda x: SECTION.index(x["key"]) if x.get("key") in SECTION else 99)
                it["items"] += [{"key": k} for k in SECTION if k not in have]
            out.append(it)
            continue
        k = MAP.get(it.get("key"), it.get("key"))
        if k in seen:
            continue
        seen.add(k)
        out.append({**it, "key": k})
    return out


def main(db=DB):
    c = sqlite3.connect(db)
    n = 0
    for doc_id, data in c.execute("SELECT id, data FROM docs WHERE kind='watchlist'").fetchall():
        d = json.loads(data)
        new = {**d, "items": fix(json.loads(json.dumps(d.get("items") or [])))}
        if new != d:
            c.execute("UPDATE docs SET data=? WHERE id=?", (json.dumps(new), doc_id))
            n += 1
    c.commit()
    print(f"updated {n} watchlist(s)")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else DB)
