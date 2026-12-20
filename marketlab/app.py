"""Market Lab as a FastAPI sub-app, mounted by server.main at /lab (same server, same port, same sign-in).

Pages: /lab/smart.html (Smart Money), /lab/sector.html (Sector Map), /lab/lab.html (Strategy Lab), /lab/ (all three).
API: /lab/api/... with the same paths and JSON as the standalone market-lab app (the pages call them relatively).

Angel One: the live tick feed runs on ONE account at a time, taken from MWS Charts' own credential store:
- the server-wide keys (server.config.ANGEL_SECRETS) for a user allowed to use the platform feed (admins, or everyone
  with MWS_SHARE_PLATFORM_FEED=1), else
- the signed-in user's own Angel One keys (Broker account tab), else
- no keys: public delayed data (Yahoo / NSE), as the standalone app did without keys.
Nobody sees live data from an account they are not entitled to: while user A's account feeds the Lab and A has it
open, another user gets a "busy" answer; once A leaves, the next user's own account takes over."""
import asyncio
import json
import threading
import time

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse

from server import auth, config, db, registry

from . import DATA, PKG
from . import gate as G
from . import views as V
from .lab import angel as AN
from .lab import live as LV
from .lab import research as RS
from .lab import swing_live as SW
from .lab.strategies import STRATEGIES
from .sm import feed as F
from .sm import replay as RP
from .sx import live as L
from .sx import market as M
from .sx import news as N
from .sx import universe as U

WEB = PKG / "web"
PAGES = {"smart.html", "sector.html", "lab.html", "index.html"}
lab = FastAPI(title="Market Lab", docs_url=None, redoc_url=None, openapi_url=None)
_viewers = {}                 # user id -> last request time
_bind_lock = threading.Lock()
_started = {"boot": False, "running": False}


def _log(m):
    print(f"[lab] {m}", flush=True)


# ---------------------------------------------------------------- credentials and access
def _own_creds(uid):
    row = db.one("SELECT enc FROM broker_connections WHERE user_id=? AND broker='angelone'", (uid,))
    if not row:
        return None
    try:
        return json.loads(registry._f.decrypt(row["enc"].encode()))
    except Exception:
        return None


def _best_creds(u):
    """The account this user may feed the Lab with: platform (if entitled), else their own, else none."""
    if registry.can_use_platform(u):
        creds, _ = registry.platform_creds()
        if creds:
            return creds, "platform"
    own = _own_creds(u["id"])
    if own:
        return own, f"user{u['id']}"
    return None, None


def _entitled(u, owner):
    return owner is None or owner == f"user{u['id']}" or (owner == "platform" and registry.can_use_platform(u))


def _admit(u):
    """Bind the feed for this user if needed. Returns None when admitted, else the reason they are not."""
    now = time.time()
    with _bind_lock:
        others = any(uid != u["id"] and now - t < G.IDLE_AFTER for uid, t in _viewers.items())
        owner = AN.CREDS["owner"]
        if _entitled(u, owner):
            if owner is None and not others:          # upgrade public data to this user's own live feed
                creds, who = _best_creds(u)
                if creds:
                    AN.set_creds(creds, who)
        elif others:
            return ("Market Lab is showing live data from another user's Angel One account right now. "
                    "It switches to your own account when they close it.")
        else:
            creds, who = _best_creds(u)
            AN.set_creds(creds, who)
        _viewers[u["id"]] = now
    return None


@lab.middleware("http")
async def _gate(request: Request, call_next):
    u = auth.user_from_token(request.cookies.get(config.COOKIE))
    page = "/api/" not in request.url.path
    if not u:
        if page:
            return Response("<!doctype html><meta charset=utf-8><body style='font:14px system-ui;padding:24px'>"
                            "Sign in to MWS Charts first, then reopen this page.</body>", 401, media_type="text/html")
        return JSONResponse({"error": "Sign in required"}, 401)
    why = _admit(u)
    if why:
        if page:
            return Response(f"<!doctype html><meta charset=utf-8><body style='font:14px system-ui;padding:24px'>{why}</body>",
                            403, media_type="text/html")
        return JSONResponse({"error": why}, 403)
    G.touch()
    _ensure_started()
    resp = await call_next(request)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@lab.exception_handler(Exception)
async def _err(request, e):
    import traceback
    traceback.print_exc()
    return JSONResponse({"error": str(e)}, 500)


# ---------------------------------------------------------------- pages
@lab.get("/")
def page_index():
    return FileResponse(WEB / "index.html")


@lab.get("/{name}.html")
def page(name: str):
    if f"{name}.html" not in PAGES:
        return JSONResponse({"error": "not found"}, 404)
    return FileResponse(WEB / f"{name}.html")


# ---------------------------------------------------------------- Smart Money
@lab.get("/api/sm/live")
def sm_live(paths: str = "1"):
    return F.snapshot(paths=paths == "1")


@lab.get("/api/sm/replay/dates")
def sm_dates():
    return {"dates": RP.dates()}


@lab.get("/api/sm/replay")
def sm_replay(date: str = "", m: int = 375):
    return RP.frame(date, m)


@lab.get("/api/sm/chart")
def sm_chart(sym: str = "NIFTY", tf: str = "5m"):
    return F.chart(sym.upper(), tf)


@lab.get("/api/sm/quote")
def sm_quote(sym: str = "NIFTY"):
    return F.quote(sym.upper())


# ---------------------------------------------------------------- real-time ticks (Angel One)
@lab.get("/api/rt/status")
def rt_status():
    return {**AN.STATUS, "symbols": len(AN.HUB), "account": "platform" if AN.CREDS["owner"] == "platform"
            else "your own" if AN.CREDS["owner"] else None, "lab": G.status()}


@lab.get("/api/rt/stream")
async def rt_stream(request: Request):
    """Changed ticks every 250 ms (server-sent events) while the page is open; a heartbeat every ~10 s."""
    async def gen():
        G.stream_open()
        seq, quiet = -1, 0
        try:
            while not G.STOP.is_set() and not await request.is_disconnected():
                G.touch()
                snap = AN.snapshot(seq)
                if snap:
                    seq = max(v.get("seq", 0) for v in snap.values())
                    msg = {k: [v.get("ltp"), v.get("open"), v.get("high"), v.get("low"), v.get("prev"), v.get("vol"), v.get("t")]
                           for k, v in snap.items()}
                    yield "data: " + json.dumps(msg) + "\n\n"
                    quiet = 0
                else:
                    quiet += 1
                    if quiet % 40 == 0:
                        yield ": ping\n\n"
                await asyncio.sleep(0.25)
        finally:
            G.stream_closed()
    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------- research note and Strategy Lab
@lab.get("/api/research")
def research(sym: str = "", fresh: str = ""):
    sym = sym.upper()
    if not sym or sym in AN.INDEX_TOKENS:
        return {"error": "indices have no company report"}
    return RS.report(sym, fresh=fresh == "1")


@lab.get("/api/lab/trades")
def lab_trades(sym: str = "NIFTY", tf: str = "5m", strat: str = "", trend: str = "", exit: str = ""):
    sym = sym.upper()
    if sym not in LV.B.INDICES:                    # stocks: swing system only
        return SW.trades_for(sym, strat or None, exit or None)
    if tf == "1d":
        return {"trades": [], "note": "Index: the intraday system runs on the 5m chart."}
    return LV.chart_trades(sym, tf, strat or None, trend or None, exit or None)


@lab.get("/api/lab/swing")
def lab_swing():
    return SW.summary()


@lab.get("/api/lab/summary")
def lab_summary():
    p = DATA / "lab_summary.json"
    return {**json.loads(p.read_text()), "list": list(STRATEGIES)} if p.exists() else {"error": "run python -m marketlab.lab.report"}


@lab.get("/api/lab/journal")
def lab_journal():
    return LV.journal()


# ---------------------------------------------------------------- Sector Map
@lab.get("/api/status")
def status():
    return {"ready": bool(L.S["indices"]) and bool(U.U["cls"]), "progress": U.U["progress"], "time": L.S["time"],
            "classified": len(U.U["cls"]), "history": len(U.U["hist"])}


@lab.get("/api/horizon")
def horizon(range: str = "today"):
    return V.horizon(range)


@lab.get("/api/sector")
def sector(name: str = "Energy", range: str = "today"):
    return V.sector_view(name, range)


@lab.get("/api/stock")
def stock(sym: str = "RELIANCE"):
    return V.stock_view(sym)


@lab.get("/api/search")
def search(q: str = ""):
    return V.search(q)


@lab.get("/api/chart")
def chart(sym: str = "RELIANCE", tf: str = "5m"):
    return V.chart(sym.upper(), tf)


@lab.get("/api/tick")
def tick(syms: str = ""):
    return V.tick([s for s in syms.split(",") if s][:150])


# ---------------------------------------------------------------- background work
def _live_symbols():
    syms = {p.stem for p in (M.DATA / "bars" / "1d").glob("*.pkl")} | set(U.U.get("list") or {}) | set(F.STATE.get("meta") or {})
    return sorted(s for s in syms if s not in AN.INDEX_TOKENS and s != "INDIAVIX" and not s.startswith("NIFTY"))[:990]


def _universe():
    while G.wait_active():
        try:
            U.build_classification(_log)
            U.build_history(_log)
        except Exception as e:
            _log(f"universe: {e}")
        G.sleep(3600)


def _news():
    while G.wait_active():
        try:
            N.warm([s["name"] for s in U.SECTORS])
            V._C["mk"] = (time.time(), N.market())
        except Exception as e:
            _log(f"news: {e}")
        G.sleep(600)


def _boot():
    """Runs once, on the first Lab request after the server starts (nothing is fetched before anyone opens it)."""
    if not G.wait_active():
        return
    try:
        U.U["list"] = U.nifty500()
    except Exception as e:
        _log(f"nifty 500 list: {e}")
        U.U["list"] = U.U.get("list") or {}
    if U.CLS.exists():
        U.U["cls"] = json.loads(U.CLS.read_text())
    for name, fn, kw in (("lab-sector", L.run, {"log": _log}), ("lab-smart", F.run, {"log": _log}),
                         ("lab-paper", LV.run, {"log": _log}), ("lab-swing", SW.run, {"log": _log}),
                         ("lab-angel", AN.run, {"symbols_fn": _live_symbols, "log": _log}),
                         ("lab-universe", _universe, {}), ("lab-news", _news, {})):
        threading.Thread(target=fn, kwargs=kw, daemon=True, name=name).start()
    _started["running"] = True


def _ensure_started():
    if not _started["boot"]:
        _started["boot"] = True
        threading.Thread(target=_boot, daemon=True, name="lab-boot").start()


def start():
    """Called by server.main on startup. Nothing runs until someone opens a Lab page (see gate.py)."""
    G.STOP.clear()


def stop():
    """Called by server.main on shutdown: every Lab loop and the Angel One WebSocket end."""
    G.stop()
    try:
        if AN.CURRENT["ws"]:
            AN.CURRENT["ws"].close()
    except Exception:
        pass
