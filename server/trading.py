"""Live order gate. Real orders need ALL of:
  1. the operator enabled live trading (MWS_LIVE_TRADING=1; off by default),
  2. the user's own broker connection (or the admin who owns the platform account),
  3. a preview step that returns a one-time confirmation token valid for 60 s,
  4. the user re-sending that token with the exact confirmation phrase shown in the ticket.
Duplicate protection by client id; every step audited; the broker's response is stored verbatim and an accepted
request is reported as 'accepted by broker', never as 'executed'."""
import json
import secrets
import time

from fastapi import HTTPException

from . import config, db, paper, registry

_pending = {}


def preview(user, o):
    if not config.LIVE_TRADING:
        raise HTTPException(403, "Live trading is disabled on this server (paper trading only). "
                                 "The operator must set MWS_LIVE_TRADING=1 to enable it.")
    br = registry.broker_for_trading(user)
    if not br:
        raise HTTPException(403, "Connect your own broker account first")
    ins = paper.validate(o)
    cid = str(o.get("client_id") or secrets.token_hex(8))
    if db.one("SELECT id FROM live_orders WHERE user_id=? AND client_id=?", (user["id"], cid)):
        raise HTTPException(409, "Duplicate order: this client id was already sent")
    phrase = f"{o['side']} {o['qty']} {ins['display']}"
    tok = secrets.token_urlsafe(16)
    _pending[tok] = {"user": user["id"], "order": {**o, "client_id": cid}, "phrase": phrase, "exp": time.time() + 60}
    payload = br.build_order({**o, "client_id": cid})
    db.audit(user["id"], "live_preview", {"phrase": phrase, "payload": payload})
    return {"confirm_token": tok, "phrase": phrase, "payload": payload, "expires_in": 60,
            "warning": "This sends a REAL order to your broker account."}


def place(user, token, phrase):
    p = _pending.pop(token, None)
    if not p or p["user"] != user["id"] or p["exp"] < time.time():
        raise HTTPException(400, "Confirmation expired or invalid. Preview the order again.")
    if (phrase or "").strip() != p["phrase"]:
        raise HTTPException(400, f"Type the exact confirmation phrase: {p['phrase']}")
    br = registry.broker_for_trading(user)
    o = p["order"]
    lid = db.run("INSERT INTO live_orders(user_id,broker,client_id,request,status,created) VALUES (?,?,?,?,?,?)",
                 (user["id"], br.name, o["client_id"], json.dumps(br.build_order(o)), "sending", time.time()))
    try:
        resp = br.place_order(o)
        oid = (resp or {}).get("orderid") or (resp or {}).get("uniqueorderid")
        db.run("UPDATE live_orders SET response=?, broker_order_id=?, status=? WHERE id=?",
               (json.dumps(resp), oid, "accepted by broker (not yet executed)", lid))
        db.audit(user["id"], "live_order_sent", {"id": lid, "broker_order_id": oid})
        return {"status": "accepted by broker (check the order book for execution)", "broker_response": resp, "id": lid}
    except Exception as e:
        db.run("UPDATE live_orders SET response=?, status=? WHERE id=?", (json.dumps({"error": str(e)}), "rejected", lid))
        db.audit(user["id"], "live_order_failed", {"id": lid, "error": str(e)})
        raise HTTPException(502, f"Broker rejected or failed: {e}")
