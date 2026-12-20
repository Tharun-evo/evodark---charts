"""MWS Charts server: REST API + /ws tick stream + static web app.  Run: ./run.sh  (http://127.0.0.1:8860)"""
import json
import math
import threading
import time
import traceback

from fastapi import Body, Depends, FastAPI, HTTPException, Request, Response, WebSocket
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import alerts, auth, charges, config, db, hub, options, paper, registry, screener, trading, universe
from . import ticks
from . import timeframes as TF
from .providers.angel import history as H
from .providers.angel import instruments as I
from .providers.base import ProviderError
from marketlab import app as marketlab_app

app = FastAPI(title="EVODARK Charts", docs_url="/api/docs-ui", openapi_url="/api/openapi.json")
BOOT = {"started": time.time(), "instruments": "loading", "errors": []}
DOC_KINDS = {"workspace", "watchlist", "template", "drawing_template", "indicator_template", "script", "strategy",
             "journal", "portfolio", "settings", "replay", "idea"}
INDICES = ["NSE:99926000", "NSE:99926009", "NSE:99926037", "NSE:99926074", "BSE:99919000", "NSE:99926017",
           "NSE:99926012", "NSE:99926013", "NSE:99926011", "NSE:99926008"]


@app.exception_handler(ProviderError)
async def _perr(request, e: ProviderError):
    return JSONResponse({"detail": str(e), "code": e.code}, status_code=e.status)


@app.middleware("http")
async def _headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "same-origin"
    if request.url.path.startswith("/lab/"):
        # Market Lab pages (marketlab/): framed only by this app's Heatmap panel; they keep their inline scripts and
        # the pinned lightweight-charts build from unpkg.
        resp.headers["X-Frame-Options"] = "SAMEORIGIN"
        resp.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                                                   "font-src 'self' https://fonts.gstatic.com; connect-src 'self'; "
                                                   "script-src 'self' 'unsafe-inline' https://unpkg.com/lightweight-charts@4.2.0/; "
                                                   "frame-ancestors 'self'; frame-src 'none'; object-src 'none'; base-uri 'self'")
    else:
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                                                   "font-src 'self' https://fonts.gstatic.com; connect-src 'self' ws: wss:; script-src 'self'; worker-src 'self' blob:; "
                                                   "frame-src 'self'")
    if request.url.path.startswith("/api/logo/") and "Cache-Control" in resp.headers:
        pass                                            # company logos set their own caching
    elif request.url.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    elif request.url.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-cache"      # always revalidate (ETag) so updates apply on reload
    return resp


# ---------------------------------------------------------------- startup
@app.on_event("startup")
def _startup():
    db.init()

    def boot():
        try:
            from .providers import public, mt5, fx
            I.EXTRA[:] = [fx, public, mt5]
            threading.Thread(target=public.load, daemon=True).start()
            n = I.load()
            BOOT["instruments"] = f"{n} loaded"
        except Exception as e:
            BOOT["instruments"] = f"failed: {e}"
            BOOT["errors"].append(str(e))
            return
        if config.STREAM_AUTOSTART and registry.platform():
            try:
                hub.want("platform", INDICES, "QUOTE", True)
            except Exception as e:
                BOOT["errors"].append(f"stream: {e}")
        try:
            alerts.resubscribe_all()
        except Exception as e:
            BOOT["errors"].append(f"alerts: {e}")
    threading.Thread(target=boot, daemon=True).start()
    hub.LISTENERS.append(paper.on_ticks)
    hub.LISTENERS.append(ticks.on_batch)          # tick recorder: writes at most once a second from the stream batches
    alerts.start()
    marketlab_app.start()


@app.on_event("shutdown")
def _shutdown():
    marketlab_app.stop()


def U(request: Request):
    return auth.current(request)


# ---------------------------------------------------------------- auth
@app.post("/api/auth/register")
def register(request: Request, response: Response, body: dict = Body(...)):
    if request.headers.get("x-requested-with") != "mws":
        raise HTTPException(403, "Missing request header")
    auth.register(body.get("email"), body.get("password"), body.get("name"))
    return login(request, response, body)


@app.post("/api/auth/login")
def login(request: Request, response: Response, body: dict = Body(...)):
    if request.headers.get("x-requested-with") != "mws":
        raise HTTPException(403, "Missing request header")
    tok, u = auth.login(body.get("email"), body.get("password"), request.client.host if request.client else "",
                        request.headers.get("user-agent", ""))
    response.set_cookie(config.COOKIE, tok, httponly=True, samesite="strict", secure=config.SECURE_COOKIE,
                        max_age=config.SESSION_DAYS * 86400, path="/")
    return {"user": auth.public_user(u)}


@app.post("/api/auth/logout")
def logout(request: Request, response: Response):
    auth.logout(request.cookies.get(config.COOKIE))
    response.delete_cookie(config.COOKIE, path="/")
    return {"ok": True}


@app.get("/api/auth/me")
def me(request: Request):
    u = auth.user_from_token(request.cookies.get(config.COOKIE))
    if not u:
        return {"user": None, "first_run": db.one("SELECT COUNT(*) n FROM users")["n"] == 0}
    from .providers import mt5
    return {"user": auth.public_user(u), "platform_feed": registry.can_use_platform(u) and registry.platform() is not None,
            "mt5": mt5.connected(), "mt5_dir": str(mt5.DIR.parent),
            "own_broker": bool(db.one("SELECT 1 FROM broker_connections WHERE user_id=?", (u["id"],))),
            "data_source": registry.source_info(u),
            "live_trading_enabled": config.LIVE_TRADING, "no_login": config.NO_LOGIN}


@app.get("/api/auth/verify")
def verify(token: str):
    ok = auth.verify(token)
    return RedirectResponse("/?verified=" + ("1" if ok else "0"))


@app.post("/api/auth/forgot")
def forgot(request: Request, body: dict = Body(...)):
    auth.forgot(body.get("email"))
    return {"ok": True, "message": "If the account exists, a reset link has been sent."}


@app.post("/api/auth/reset")
def reset(body: dict = Body(...)):
    auth.reset(body.get("token"), body.get("password"))
    return {"ok": True}


@app.post("/api/auth/password")
def change_pw(u=Depends(U), body: dict = Body(...)):
    auth.change_password(u["id"], body.get("old"), body.get("new"))
    return {"ok": True}


@app.get("/api/auth/sessions")
def my_sessions(u=Depends(U)):
    return auth.sessions_of(u["id"])


@app.post("/api/auth/profile")
def update_profile(u=Depends(U), body: dict = Body(...)):
    db.run("UPDATE users SET name=? WHERE id=?", (str(body.get("name", ""))[:60], u["id"]))
    return {"ok": True}


# ---------------------------------------------------------------- instruments / data
@app.get("/api/instruments/search")
def search(q: str = "", exch: str = None, type: str = None, limit: int = 30, expiry: str = None, option: str = None,
           strike: float = None, u=Depends(U)):
    return I.search(q, exch, type, min(limit, 100), expiry=expiry, option=option, strike=strike)


@app.get("/api/instruments/get")
def instrument(key: str, u=Depends(U)):
    i = I.get(key)
    if not i:
        raise HTTPException(404, "Unknown instrument (contracts expire; search again)")
    full = I.company_names()["names"].get(i.get("display")) if i.get("type") == "EQ" else None
    return {**i, "company": full} if full else i      # full company name (chart watermark "Symbol and description")


@app.get("/api/instruments/status")
def instruments_status(u=Depends(U)):
    return {**I.STATE, "boot": BOOT["instruments"]}


@app.get("/api/timeframes")
def timeframes(u=Depends(U)):
    out = []
    for tf in TF.ALL:
        base, agg = TF.base_for(tf)
        out.append({"tf": tf, "native": tf in TF.NATIVE, "from": base, "live_only": base is None})
    return out


@app.get("/api/history")
def history(key: str, tf: str = "1D", start: float = None, end: float = None, u=Depends(U)):
    prov = registry.provider_for(u, key)
    try:
        TF.parse(tf)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if tf.endswith("s") and ticks.recordable(key):        # seconds: built from recorded live ticks (server/ticks.py)
        r = ticks.history(key, TF.seconds(tf), start, end)
    else:
        r = prov.history(key, tf, start, end)
    ins = I.get(key)
    r["instrument"] = ins
    r.setdefault("source", "Angel One SmartAPI historical candles")
    return r


@app.get("/api/ticks/info")
def ticks_info(key: str, u=Depends(U)):
    """Recorded live ticks for one instrument: since / last (seconds), retention."""
    return ticks.info(key)


def _api_provider(u):
    """Features that only exist on the live API (option chain, open interest)."""
    p = registry.data_provider(u)
    if not hasattr(p, "sess"):
        from .providers import india_free
        raise HTTPException(403, india_free.NEEDS_API)
    return p


@app.get("/api/data/source")
def data_source_get(u=Depends(U)):
    return registry.source_info(u)


@app.post("/api/data/source")
def data_source_set(u=Depends(U), body: dict = Body(...)):
    registry.set_source_pref(u["id"], str(body.get("source", "auto")))
    return registry.source_info(u)


@app.get("/api/quote")
def quote(keys: str, mode: str = "FULL", u=Depends(U)):
    ks = [k for k in keys.split(",") if k][:250]
    return registry.quotes_for(u, ks, mode if mode in ("LTP", "OHLC", "FULL") else "FULL")


@app.get("/api/oi_history")
def oi_history(key: str, days: int = 30, u=Depends(U)):
    return _api_provider(u).oi_history(key, "1D", min(days, 365))


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    u = auth.user_from_token(ws.cookies.get(config.COOKIE))
    origin = ws.headers.get("origin", "")
    host = ws.headers.get("host", "")
    if not u or (origin and origin.split("//")[-1] != host):
        await ws.close(code=4401)
        return
    await ws.accept()
    await hub.serve(ws, u)


# ---------------------------------------------------------------- user documents (workspaces, watchlists, ...)
def _kind(kind):
    if kind not in DOC_KINDS:
        raise HTTPException(404, "Unknown document type")
    return kind


@app.get("/api/docs/{kind}")
def docs_list(kind: str, include: str = "", u=Depends(U)):
    cols = "id,name,visibility,version,updated" + (",data" if include == "data" else "")
    rows = db.q(f"SELECT {cols} FROM docs WHERE user_id=? AND kind=? ORDER BY updated DESC", (u["id"], _kind(kind)))
    for r in rows:
        if "data" in r:
            r["data"] = json.loads(r["data"])
    return rows


@app.get("/api/docs/{kind}/{doc_id}")
def docs_get(kind: str, doc_id: int, u=Depends(U)):
    d = db.one("SELECT * FROM docs WHERE id=? AND user_id=? AND kind=?", (doc_id, u["id"], _kind(kind)))
    if not d:
        raise HTTPException(404, "Not found")
    d["data"] = json.loads(d["data"])
    return d


@app.post("/api/docs/{kind}")
def docs_create(kind: str, u=Depends(U), body: dict = Body(...)):
    data = json.dumps(body.get("data", {}))
    if len(data) > 5_000_000:
        raise HTTPException(413, "Document too large")
    vis = body.get("visibility", "private") if kind in ("script", "idea") else "private"
    i = db.run("INSERT INTO docs(user_id,kind,name,data,visibility,updated) VALUES (?,?,?,?,?,?)",
               (u["id"], _kind(kind), str(body.get("name", "Untitled"))[:120], data, vis if vis in ("private", "public", "protected") else "private", time.time()))
    return {"id": i}


@app.put("/api/docs/{kind}/{doc_id}")
def docs_update(kind: str, doc_id: int, u=Depends(U), body: dict = Body(...)):
    d = db.one("SELECT * FROM docs WHERE id=? AND user_id=? AND kind=?", (doc_id, u["id"], _kind(kind)))
    if not d:
        raise HTTPException(404, "Not found")
    data = json.dumps(body["data"]) if "data" in body else d["data"]
    if len(data) > 5_000_000:
        raise HTTPException(413, "Document too large")
    if kind in ("script", "strategy") and "data" in body:
        db.run("INSERT INTO doc_versions(doc_id,user_id,version,data,saved) VALUES (?,?,?,?,?)", (doc_id, u["id"], d["version"], d["data"], time.time()))
    vis = body.get("visibility", d["visibility"])
    db.run("UPDATE docs SET name=?, data=?, visibility=?, version=version+1, updated=? WHERE id=? AND user_id=?",
           (str(body.get("name", d["name"]))[:120], data, vis if vis in ("private", "public", "protected") else "private", time.time(), doc_id, u["id"]))
    return {"ok": True}


@app.delete("/api/docs/{kind}/{doc_id}")
def docs_delete(kind: str, doc_id: int, u=Depends(U)):
    db.run("DELETE FROM docs WHERE id=? AND user_id=? AND kind=?", (doc_id, u["id"], _kind(kind)))
    return {"ok": True}


@app.get("/api/docs/{kind}/{doc_id}/versions")
def docs_versions(kind: str, doc_id: int, u=Depends(U)):
    return db.q("SELECT id, version, saved, data FROM doc_versions WHERE doc_id=? AND user_id=? ORDER BY version DESC LIMIT 50", (doc_id, u["id"]))


@app.get("/api/library/scripts")
def library(u=Depends(U)):
    rows = db.q("SELECT d.id, d.name, d.visibility, d.updated, d.data, us.name author FROM docs d JOIN users us ON us.id=d.user_id "
                "WHERE d.kind='script' AND d.visibility IN ('public','protected') ORDER BY d.updated DESC LIMIT 200")
    for r in rows:
        data = json.loads(r.pop("data"))
        r["description"] = data.get("description", "")
        if r["visibility"] == "public":
            r["source"] = data.get("source", "")
    return rows


@app.get("/api/library/scripts/{doc_id}/use")
def library_use(doc_id: int, u=Depends(U)):
    d = db.one("SELECT data, name, visibility FROM docs WHERE id=? AND kind='script' AND visibility IN ('public','protected')", (doc_id,))
    if not d:
        raise HTTPException(404, "Not found")
    return {"name": d["name"], "source": json.loads(d["data"]).get("source", ""), "protected": d["visibility"] == "protected"}


# ---------------------------------------------------------------- alerts
@app.get("/api/alerts")
def alerts_list(u=Depends(U)):
    rows = db.q("SELECT * FROM alerts WHERE user_id=? ORDER BY created DESC", (u["id"],))
    for r in rows:
        r["params"] = json.loads(r["params"])
        r["channels"] = json.loads(r["channels"])
        r.pop("state", None)
    return rows


@app.post("/api/alerts")
def alerts_create(u=Depends(U), body: dict = Body(...)):
    kind = body.get("kind")
    if kind not in ("price", "percent", "volume", "indicator", "strategy", "watchlist", "portfolio", "line"):
        raise HTTPException(400, "Unsupported alert type")
    key = body.get("key") or ("WATCHLIST" if kind == "watchlist" else "PORTFOLIO" if kind == "portfolio" else None)
    if not key:
        raise HTTPException(400, "Instrument required")
    p = body.get("params") or {}
    if kind in ("price", "percent", "volume", "watchlist", "portfolio"):
        try:
            float(p.get("value"))
        except (TypeError, ValueError):
            raise HTTPException(400, "Numeric value required")
    if kind == "line":
        try:
            t1, t2, p1, p2 = (float(p[k]) for k in ("t1", "t2", "p1", "p2"))
        except (KeyError, TypeError, ValueError):
            raise HTTPException(400, "Line alert needs t1, p1, t2, p2")
        if abs(t2 - t1) < 1 or not all(map(math.isfinite, (t1, t2, p1, p2))):
            raise HTTPException(400, "Line alert needs two points at different times")
        if p.get("op", "cross") not in ("cross", "cross_up", "cross_down"):
            raise HTTPException(400, "Line alert condition must be cross, cross_up or cross_down")
        p = {**p, "t1": t1, "t2": t2, "p1": p1, "p2": p2, "extend_left": bool(p.get("extend_left")), "extend_right": bool(p.get("extend_right")),
             "op": p.get("op", "cross")}
    if kind in ("indicator", "strategy"):
        if not (p.get("rule") or p.get("entry")):
            raise HTTPException(400, "Condition required")
        try:
            TF.parse(p.get("tf", "5m"))
            if TF.base_for(p.get("tf", "5m"))[0] is None:
                raise ValueError("seconds")
        except ValueError:
            raise HTTPException(400, "Unsupported timeframe for indicator alerts")
    channels = [c for c in body.get("channels", ["app"]) if c in ("app", "browser", "email", "telegram", "webhook")] or ["app"]
    ins = I.get(key) if ":" in key else None
    state = {"telegram_chat": body.get("telegram_chat")} if body.get("telegram_chat") else {}
    # never reuse an id that appears in the event log (SQLite reuses the max rowid after deletes)
    nid = (db.one("SELECT MAX(x) m FROM (SELECT MAX(id) x FROM alerts UNION ALL SELECT MAX(alert_id) x FROM alert_events)")["m"] or 0) + 1
    i = db.run("INSERT INTO alerts(id,user_id,key,symbol,kind,params,repeat,expires,channels,webhook,message,created,cooldown,state) "
               "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (nid, u["id"], key, ins["display"] if ins else body.get("symbol", key), kind, json.dumps(p),
                "every" if body.get("repeat") == "every" else "once", body.get("expires"), json.dumps(channels),
                body.get("webhook"), str(body.get("message", ""))[:200], time.time(), int(body.get("cooldown", 60)), json.dumps(state)))
    sid = hub.stream_id_for(u)
    keys = [key] if ":" in key else [k for k in p.get("keys", []) if ":" in k]
    if sid and keys:
        hub.want(sid, keys, "QUOTE", True)
    db.audit(u["id"], "alert_create", {"id": i, "kind": kind, "key": key})
    return {"id": i}


@app.put("/api/alerts/{aid}")
def alerts_update(aid: int, u=Depends(U), body: dict = Body(...)):
    a = db.one("SELECT * FROM alerts WHERE id=? AND user_id=?", (aid, u["id"]))
    if not a:
        raise HTTPException(404, "Not found")
    status = body.get("status", a["status"])
    if status not in ("active", "paused", "triggered", "expired"):
        raise HTTPException(400, "Bad status")
    params = json.dumps(body["params"]) if "params" in body else a["params"]
    # the edit dialog also changes trigger (once / every time), cooldown, expiry and notification channels
    repeat = ("every" if body["repeat"] == "every" else "once") if "repeat" in body else a["repeat"]
    expires = body["expires"] if "expires" in body else a["expires"]
    cooldown = int(body["cooldown"]) if body.get("cooldown") is not None else a["cooldown"]
    channels = json.dumps([c for c in body["channels"] if c in ("app", "browser", "email", "telegram", "webhook")] or ["app"]) if "channels" in body else a["channels"]
    webhook = body["webhook"] if "webhook" in body else a["webhook"]
    rearm = status == "active" and a["status"] != "active"   # re-armed: no leftover cooldown from the last trigger
    db.run("UPDATE alerts SET status=?, params=?, message=?, repeat=?, expires=?, cooldown=?, channels=?, webhook=?, "
           "last_trigger=CASE WHEN ? THEN NULL ELSE last_trigger END, state=CASE WHEN ?='active' THEN '{}' ELSE state END WHERE id=? AND user_id=?",
           (status, params, body.get("message", a["message"]), repeat, expires, cooldown, channels, webhook, 1 if rearm else 0, status, aid, u["id"]))
    return {"ok": True}


@app.delete("/api/alerts/{aid}")
def alerts_delete(aid: int, u=Depends(U)):
    db.run("DELETE FROM alerts WHERE id=? AND user_id=?", (aid, u["id"]))
    return {"ok": True}


@app.get("/api/alerts/events")
def alert_events(u=Depends(U), limit: int = 100):
    return db.q("SELECT * FROM alert_events WHERE user_id=? ORDER BY ts DESC LIMIT ?", (u["id"], min(limit, 500)))


@app.get("/api/alerts/channels")
def alert_channels(u=Depends(U)):
    return {"app": True, "browser": True, "webhook": True, "email": bool(config.SMTP_URL), "telegram": bool(config.TELEGRAM_BOT_TOKEN),
            "notes": {"email": "set MWS_SMTP_URL / MWS_MAIL_FROM", "telegram": "set MWS_TELEGRAM_BOT_TOKEN"}}


# ---------------------------------------------------------------- paper trading
def _quote_fn(u):
    # resolved only when a market order actually needs a fresh price
    return lambda keys: registry.quotes_for(u, keys, "LTP")


@app.get("/api/paper/summary")
def paper_summary(u=Depends(U)):
    return paper.summary(u["id"], _quote_fn(u))


@app.get("/api/paper/orders")
def paper_orders(u=Depends(U)):
    return db.q("SELECT * FROM paper_orders WHERE user_id=? ORDER BY created DESC, id DESC LIMIT 1000", (u["id"],))


@app.post("/api/paper/orders")
def paper_place(u=Depends(U), body: dict = Body(...)):
    return paper.place(u, dict(body), _quote_fn(u))


@app.post("/api/paper/preview")
def paper_preview(u=Depends(U), body: dict = Body(...)):
    return paper.preview(u["id"], dict(body))


@app.put("/api/paper/orders/{oid}")
def paper_modify(oid: int, u=Depends(U), body: dict = Body(...)):
    return paper.modify(u["id"], oid, body)


@app.delete("/api/paper/orders/{oid}")
def paper_cancel(oid: int, u=Depends(U)):
    return paper.cancel(u["id"], oid)


@app.post("/api/paper/close")
def paper_close(u=Depends(U), body: dict = Body(...)):
    return paper.close_position(u, body.get("key"), body.get("qty"), _quote_fn(u))


@app.post("/api/paper/close-all")
def paper_close_all(u=Depends(U)):
    return paper.close_all(u, _quote_fn(u))


@app.post("/api/paper/brackets")
def paper_brackets(u=Depends(U), body: dict = Body(...)):
    return paper.set_brackets(u["id"], body.get("key"), body)


@app.get("/api/paper/chart")
def paper_chart(keys: str = "", u=Depends(U)):
    paper.squareoff(u["id"], quote_fn=_quote_fn(u))
    return paper.chart_state(u["id"], keys.split(","))


@app.get("/api/paper/fills")
def paper_fills(u=Depends(U), key: str = ""):
    if key:
        return db.q("SELECT * FROM paper_fills WHERE user_id=? AND key=? ORDER BY ts DESC LIMIT 1000", (u["id"], key))
    return db.q("SELECT * FROM paper_fills WHERE user_id=? ORDER BY ts DESC LIMIT 1000", (u["id"],))


@app.get("/api/paper/trades")
def paper_trades(u=Depends(U)):
    return paper.trades(u["id"])


@app.get("/api/paper/journal")
def paper_journal(u=Depends(U)):
    return paper.journal(u["id"])


@app.put("/api/paper/account")
def paper_account(u=Depends(U), body: dict = Body(...)):
    return paper.set_settings(u["id"], body)


@app.post("/api/paper/reset")
def paper_reset(u=Depends(U), body: dict = Body(...)):
    cap = float(body.get("capital", 1_000_000))
    if not (10_000 <= cap <= 1e9):
        raise HTTPException(400, "Capital must be between 10,000 and 100 crore")
    paper.reset(u["id"], cap)
    if body.get("fx_usd"):
        paper.set_settings(u["id"], {"fx_usd": body["fx_usd"]})
    return {"ok": True}


@app.post("/api/charges")
def charges_calc(u=Depends(U), body: dict = Body(...)):
    seg = body.get("segment", "EQ_INTRADAY")
    if seg not in charges.SEGMENTS:
        raise HTTPException(400, "segment must be one of " + ", ".join(charges.SEGMENTS))
    return charges.round_trip(int(body.get("qty", 1)), float(body.get("buy", 0)), float(body.get("sell", 0)), seg)


# ---------------------------------------------------------------- broker (own account) + live gate
@app.get("/api/broker/status")
def broker_status(u=Depends(U)):
    own = db.one("SELECT broker, status, created FROM broker_connections WHERE user_id=?", (u["id"],))
    return {"own": own, "platform_access": registry.can_use_platform(u) and registry.platform() is not None, "live_trading_enabled": config.LIVE_TRADING,
            "supported": ["angelone"], "planned": ["zerodha", "dhan", "upstox"]}


@app.post("/api/broker/connect")
def broker_connect(u=Depends(U), body: dict = Body(...)):
    registry.save_user_broker(u["id"], body.get("broker", "angelone"), body.get("creds") or {})
    return {"ok": True}


@app.delete("/api/broker/connect")
def broker_disconnect(u=Depends(U)):
    registry.remove_user_broker(u["id"], "angelone")
    return {"ok": True}


# ---------------------------------------------------------------- forex & metals data sources (providers/fx.py)
@app.get("/api/data/fx")
def fx_sources(u=Depends(U)):
    from .providers import fx
    return fx.sources(u["id"])


@app.post("/api/data/oanda")
def oanda_save(u=Depends(U), body: dict = Body(...)):
    from .providers import oanda
    from .providers.base import ProviderError
    try:
        return {"ok": True, **oanda.save_token(u["id"], str(body.get("token") or ""))}
    except ProviderError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/data/oanda")
def oanda_remove(u=Depends(U)):
    from .providers import oanda
    oanda.remove_token(u["id"])
    return {"ok": True}


@app.get("/api/broker/{what}")
def broker_read(what: str, u=Depends(U)):
    br = registry.broker_for_trading(u)
    if not br:
        raise HTTPException(403, "No broker account connected")
    fn = {"orders": br.order_book, "trades": br.trade_book, "positions": br.positions, "holdings": br.holdings,
          "funds": br.funds, "profile": br.profile, "gtt": br.gtt_list}.get(what)
    if not fn:
        raise HTTPException(404, "Unknown")
    return fn()


@app.post("/api/live/preview")
def live_preview(u=Depends(U), body: dict = Body(...)):
    return trading.preview(u, dict(body))


@app.post("/api/live/place")
def live_place(u=Depends(U), body: dict = Body(...)):
    return trading.place(u, body.get("confirm_token"), body.get("phrase"))


@app.get("/api/live/orders")
def live_orders(u=Depends(U)):
    return db.q("SELECT * FROM live_orders WHERE user_id=? ORDER BY created DESC LIMIT 200", (u["id"],))


# ---------------------------------------------------------------- options / screener / market
@app.get("/api/options/expiries")
def opt_expiries(name: str, u=Depends(U)):
    return options.expiries(name)


@app.get("/api/options/chain")
def opt_chain(name: str, expiry: str, around: int = 0, u=Depends(U)):
    return options.chain(_api_provider(u), name, expiry, around or None)


@app.get("/api/options/underlyings")
def opt_underlyings(u=Depends(U)):
    I.ensure()
    idx = sorted({i["name"] for i in I.LIST if i["exch"] in ("NFO", "BFO") and i["itype"] == "OPTIDX"})
    stk = sorted({i["name"] for i in I.LIST if i["exch"] == "NFO" and i["itype"] == "OPTSTK"})
    return {"indices": idx, "stocks": stk}


@app.post("/api/screener/run")
def screener_run(u=Depends(U), body: dict = Body(...)):
    for f in body.get("quote_filters") or []:
        if f.get("field") not in screener.QUOTE_FIELDS or f.get("op") not in (">", "<", ">=", "<=", "="):
            raise HTTPException(400, f"Bad filter {f}")
        try:
            float(f.get("value"))
        except (TypeError, ValueError):
            raise HTTPException(400, f"Filter value must be a number: {f.get('field')}")
    return screener.run(registry.data_provider(u), body.get("universe", "NIFTY50"), body.get("quote_filters"),
                        body.get("rule"), body.get("logic", "all"))


@app.get("/api/screener/warm")
def screener_warm_status(u=Depends(U)):
    return screener.WARM


@app.post("/api/screener/warm")
def screener_warm(u=Depends(U), body: dict = Body(...)):
    return screener.warm(registry.data_provider(u), body.get("universe", "NIFTY50"))


@app.get("/api/screener/stocks")
def screener_stocks(since: int = 0, tech: int = 1, refresh: int = 0, u=Depends(U)):
    """Every NSE stock with live quote, fundamentals and technicals (only changed fields when since > 0)."""
    from . import screener_data as SD
    try:
        prov = registry.data_provider(u)
    except HTTPException:
        prov = None                                   # no Angel One access: fundamentals still load, prices do not
    SD.kick(prov, want_tech=bool(tech), force_quotes=bool(refresh))
    out = SD.snapshot(since)
    out["live"] = prov is not None
    return out


@app.get("/api/universe/{name}")
def universe_get(name: str, u=Depends(U)):
    try:
        return universe.members(name)
    except KeyError:
        raise HTTPException(404, "Unknown universe")


# ---------------------------------------------------------------- ready-made watchlists + company research
@app.get("/api/watchlists/presets")
def watchlist_presets(u=Depends(U)):
    return universe.catalog()


@app.get("/api/watchlists/presets/{name}")
def watchlist_preset(name: str, u=Depends(U)):
    try:
        return universe.preset(name)
    except KeyError:
        raise HTTPException(404, "Unknown list")
    except universe.ListError as e:
        raise HTTPException(503, str(e))


@app.get("/api/research")
def research_get(key: str, u=Depends(U)):
    from . import research
    try:
        prov = registry.data_provider(u)
    except HTTPException:
        prov = None                                   # no Angel One access: report without technicals
    try:
        return research.report(key, prov)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/events")
def events_get(key: str, u=Depends(U)):
    """News + corporate events for the chart (server/events.py). Empty lists for indices / non-NSE symbols."""
    from . import events
    try:
        return events.build(key)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/market/heatmap")
def heatmap(universe_name: str = "NIFTY50", u=Depends(U)):
    try:
        mem = universe.members(universe_name)
    except KeyError:
        raise HTTPException(404, "Unknown universe")
    qs = screener.quotes(registry.data_provider(u), [m["key"] for m in mem])
    rows = []
    for m in mem:
        q = qs.get(m["key"]) or {}
        if q.get("ltp") is None:
            continue
        rows.append({"symbol": m["symbol"], "key": m["key"], "industry": m.get("industry") or "Other", "ltp": q["ltp"],
                     "chgp": q.get("chgp"), "vol": q.get("vol"), "turnover": (q.get("vol") or 0) * (q.get("atp") or q["ltp"]) / 1e7})
    adv = sum(1 for r in rows if (r["chgp"] or 0) > 0)
    dec = sum(1 for r in rows if (r["chgp"] or 0) < 0)
    return {"universe": universe_name, "rows": rows, "advances": adv, "declines": dec,
            "unchanged": len(rows) - adv - dec, "ad_ratio": round(adv / dec, 2) if dec else None, "asof": time.time()}


@app.get("/api/market/indices")
def indices(u=Depends(U)):
    return registry.data_provider(u).quotes(INDICES, "FULL")


# ---------------------------------------------------------------- admin / diagnostics
@app.get("/api/admin/angel")
def admin_angel(u=Depends(auth.admin)):
    p = registry.platform()
    s = hub.STREAMS.get("platform")
    creds, err = registry.platform_creds()
    return {"secrets": {"path_set": True, "ok": creds is not None, "error": err},
            "session": p.sess.status() if p else None, "stream": s.health() if s else None,
            "history": H.STATS, "ticks": ticks.health(), "instruments": I.STATE, "hub": {**hub.STATS, "clients": len(hub.CLIENTS)},
            "alerts": alerts.STATE, "boot": BOOT, "live_trading": config.LIVE_TRADING,
            "subscribed": sorted(hub.WANT["platform"].keys())[:300]}


@app.post("/api/admin/angel/test")
def admin_test(u=Depends(auth.admin)):
    res = []

    def step(name, fn):
        t = time.time()
        try:
            detail = fn()
            res.append({"check": name, "ok": True, "ms": int((time.time() - t) * 1000), "detail": detail})
        except Exception as e:
            res.append({"check": name, "ok": False, "ms": int((time.time() - t) * 1000), "detail": str(e)[:200]})

    step("Secrets present", lambda: (registry.platform_creds()[1] is None) or (_ for _ in ()).throw(RuntimeError(registry.platform_creds()[1])))
    step("Instrument master", lambda: f"{I.STATE['count']} instruments, file age {int(time.time() - (I.STATE['file_time'] or 0))} s")
    p = registry.platform()
    if not p:
        res.append({"check": "Angel One platform account", "ok": False, "ms": 0, "detail": "No server-wide keys. Users connect their own account in the Broker account tab (bottom bar)."})
        return res
    step("Login / session", lambda: (p.sess.jwt or p.sess.login()) and p.sess.state)
    step("Profile API", lambda: p.profile()["broker"])
    step("Quote API (NIFTY FULL)", lambda: f"LTP {p.quotes(['NSE:99926000'])['NSE:99926000'].get('ltp')}")
    step("Historical API (NIFTY 1D)", lambda: f"{len(p.history('NSE:99926000', '1D', time.time() - 10 * 86400, None)['bars'])} bars")
    def greeks_check():
        g = p.option_greeks('NIFTY', options.expiries('NIFTY')['options'][0])
        if not g['rows']:
            raise RuntimeError(f"no rows: {g.get('error') or 'empty'} (Angel returns no greeks outside market hours)")
        return f"{len(g['rows'])} rows"
    step("Option Greeks API", greeks_check)

    def ws_check():
        s = hub.get_stream("platform")
        st = s.health()
        if st["state"] != "live":
            raise RuntimeError(f"state {st['state']}")
        age = time.time() - (st["last_tick_at"] or 0)
        return f"live, {st['subscriptions']} subs, last tick {age:.0f}s ago" + (" (STALE - market may be closed)" if age > 60 else "")
    step("WebSocket 2.0 stream", ws_check)
    step("Credential exposure check", lambda: _no_secret_leak())
    return res


def _no_secret_leak():
    creds, _ = registry.platform_creds()
    blob = json.dumps(admin_angel(None), default=str)
    p = registry.platform()
    blob += json.dumps(p.sess.status(), default=str)
    if p.sess.jwt and p.sess.jwt in blob:
        raise RuntimeError("session token appears in diagnostics output")
    for k, v in (creds or {}).items():
        if v and str(v) in blob:
            raise RuntimeError(f"{k} appears in diagnostics output")
    return "no secret values in diagnostics output"


@app.post("/api/admin/stream/{action}")
def admin_stream(action: str, u=Depends(auth.admin)):
    s = hub.get_stream("platform")
    if action == "restart":
        s.stop()
        time.sleep(1)
        hub.STREAMS.pop("platform", None)
        s2 = hub.get_stream("platform")
        keys = list(hub.WANT["platform"].keys())
        modes = dict(hub.MODE["platform"])
        for m in ("QUOTE", "SNAP"):
            ks = [k for k in keys if modes.get(k, "QUOTE") == m]
            if ks:
                s2.subscribe(ks, m)
        return {"ok": True}
    if action == "relogin":
        registry.platform().sess.login()
        return {"ok": True}
    if action == "refresh_instruments":
        return {"count": I.load(force=True)}
    raise HTTPException(404, "Unknown action")


@app.get("/api/admin/users")
def admin_users(u=Depends(auth.admin)):
    return db.q("SELECT id,email,name,role,verified,plan,created,disabled FROM users ORDER BY id")


@app.post("/api/admin/users/{uid}")
def admin_user_update(uid: int, u=Depends(auth.admin), body: dict = Body(...)):
    if uid == u["id"] and body.get("role") not in (None, "admin"):
        raise HTTPException(400, "You cannot remove your own admin role")
    if "role" in body and body["role"] in ("admin", "user"):
        db.run("UPDATE users SET role=? WHERE id=?", (body["role"], uid))
    if "disabled" in body:
        db.run("UPDATE users SET disabled=? WHERE id=?", (1 if body["disabled"] else 0, uid))
        if body["disabled"]:
            db.run("DELETE FROM sessions WHERE user_id=?", (uid,))
    db.audit(u["id"], "admin_user_update", {"uid": uid, **body})
    return {"ok": True}


@app.get("/api/admin/audit")
def admin_audit(u=Depends(auth.admin), limit: int = 200):
    return db.q("SELECT * FROM audit ORDER BY ts DESC LIMIT ?", (min(limit, 1000),))


@app.get("/api/status")
def status():
    s = hub.STREAMS.get("platform")
    return {"ok": True, "uptime": int(time.time() - BOOT["started"]), "instruments": BOOT["instruments"],
            "feed": s.status["state"] if s else "off", "version": "1.1.0"}


# ---------------------------------------------------------------- company logos (watchlist, symbol lists)
@app.get("/api/logo/{key:path}")
async def logo(key: str, u=Depends(U)):
    """Company logo (cached on disk in data/logos), an original badge for indices / crypto / forex, or a letter circle."""
    import asyncio
    from . import logos
    ins = I.get(key) or {"key": key, "display": key.split(":")[-1], "exch": key.split(":")[0], "type": ""}
    long_cache = {"Cache-Control": "private, max-age=604800"}
    b = logos.badge_for(ins)
    if b:
        return Response(b, media_type="image/svg+xml", headers=long_cache)
    sym = logos.company_symbol(ins)
    if sym:
        data, known = logos.cached(sym)
        if not known:
            try:
                data = await asyncio.wait_for(asyncio.wrap_future(logos.fetch_async(sym)), timeout=4)
            except Exception:
                data = None                      # still fetching: letter now, real logo on a later render
            known = data is not None
        if data:
            return Response(data, media_type=logos._mime(data), headers=long_cache)
        return Response(logos.letter_badge(ins.get("display")), media_type="image/svg+xml",
                        headers=long_cache if known else {"Cache-Control": "private, max-age=30"})
    return Response(logos.letter_badge(ins.get("display")), media_type="image/svg+xml", headers=long_cache)


# ---------------------------------------------------------------- static
app.mount("/static", StaticFiles(directory=config.WEB), name="static")
app.mount("/lab", marketlab_app.lab, name="lab")         # Market Lab: Smart Money, Sector Map, Strategy Lab (marketlab/)


_ver = {"t": 0, "v": ""}


def web_version():
    """Changes whenever any file under web/ changes; used as a cache-busting path prefix."""
    if time.time() - _ver["t"] > 2:
        m = max((p.stat().st_mtime for p in config.WEB.rglob("*") if p.is_file()), default=0)
        _ver.update(t=time.time(), v=format(int(m * 1000) % (36 ** 8), "x"))
    return _ver["v"]


@app.get("/s/{ver}/{path:path}")
def versioned_static(ver: str, path: str):
    f = (config.WEB / path).resolve()
    if not str(f).startswith(str(config.WEB.resolve())) or not f.is_file():
        raise HTTPException(404, "Not found")
    return FileResponse(f, headers={"Cache-Control": "public, max-age=31536000, immutable"})


@app.get("/")
def index():
    html = (config.WEB / "index.html").read_text().replace("/static/", f"/s/{web_version()}/")
    return Response(html, media_type="text/html", headers={"Cache-Control": "no-cache"})
