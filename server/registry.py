"""Which data provider / broker a user gets.

A. Personal broker connection: a user stores their OWN Angel One SmartAPI keys (encrypted with the server key);
   REST calls for that user go through their own session. Nobody else can use or see it.
B. Platform feed: the operator's Angel One account (existing market-lab configuration). Personal-use account:
   only admins may use it unless MWS_SHARE_PLATFORM_FEED=1 is set after a redistribution licence is in place.
"""
import json
import threading
import time

from cryptography.fernet import Fernet
from fastapi import HTTPException

from . import config, db
from .providers.angel import client as C
from .providers.angel.provider import AngelProvider

_f = Fernet(config.APP_KEY)
_lock = threading.Lock()
PLATFORM = {"provider": None, "error": None}
_user_providers = {}
REQUIRED = ("api_key", "client_code", "mpin", "totp_secret")


def platform_creds():
    try:
        s = json.loads(config.ANGEL_SECRETS.read_text()).get("angel", {})
    except FileNotFoundError:
        return None, f"secrets file not found ({config.ANGEL_SECRETS.name})"
    except Exception as e:
        return None, f"secrets file unreadable: {type(e).__name__}"
    missing = [k for k in REQUIRED if not str(s.get(k, "")).strip()]
    if missing:
        return None, "missing fields: " + ", ".join(missing)
    return s, None


def platform():
    with _lock:
        if PLATFORM["provider"] is None:
            creds, err = platform_creds()
            if err:
                PLATFORM["error"] = err
                return None
            PLATFORM["provider"] = AngelProvider(C.AngelSession(creds, "platform"))
        return PLATFORM["provider"]


def save_user_broker(uid, broker, creds):
    if broker != "angelone":
        raise HTTPException(400, "Only Angel One is connected in this release (adapter interface ready for others)")
    missing = [k for k in REQUIRED if not str(creds.get(k, "")).strip()]
    if missing:
        raise HTTPException(400, "Missing: " + ", ".join(missing))
    sess = C.AngelSession({k: creds[k] for k in REQUIRED}, f"user{uid}")
    try:
        sess.login()                                       # validate before storing
    except Exception as e:
        raise HTTPException(400, f"Angel One login failed: {e}")
    enc = _f.encrypt(json.dumps({k: creds[k] for k in REQUIRED}).encode()).decode()
    db.run("INSERT INTO broker_connections(user_id,broker,enc,status,created) VALUES (?,?,?,?,?) "
           "ON CONFLICT(user_id,broker) DO UPDATE SET enc=excluded.enc, status=excluded.status, created=excluded.created",
           (uid, broker, enc, "connected", time.time()))
    with _lock:
        _user_providers[uid] = AngelProvider(sess)
    db.audit(uid, "broker_connected", {"broker": broker})


def remove_user_broker(uid, broker):
    db.run("DELETE FROM broker_connections WHERE user_id=? AND broker=?", (uid, broker))
    with _lock:
        p = _user_providers.pop(uid, None)
    if p:
        p.sess.logout()
    db.audit(uid, "broker_disconnected", {"broker": broker})


def user_broker(uid):
    """The user's OWN broker adapter (never the platform's), or None."""
    with _lock:
        if uid in _user_providers:
            return _user_providers[uid]
    row = db.one("SELECT enc FROM broker_connections WHERE user_id=? AND broker='angelone'", (uid,))
    if not row:
        return None
    creds = json.loads(_f.decrypt(row["enc"].encode()))
    p = AngelProvider(C.AngelSession(creds, f"user{uid}"))
    with _lock:
        _user_providers[uid] = p
    return p


def can_use_platform(user):
    return user["role"] == "admin" or config.SHARE_PLATFORM_FEED


# ---------------------------------------------------------------- price source: free (delayed) or Angel One API (live)
SOURCES = ("auto", "free", "api")


def get_source_pref(uid):
    row = db.one("SELECT v FROM user_prefs WHERE user_id=? AND k='data_source'", (uid,))
    v = row["v"] if row else "auto"
    return v if v in SOURCES else "auto"


def set_source_pref(uid, v):
    if v not in SOURCES:
        raise HTTPException(400, "data source must be auto, free or api")
    db.run("INSERT INTO user_prefs(user_id,k,v) VALUES (?,'data_source',?) ON CONFLICT(user_id,k) DO UPDATE SET v=excluded.v", (uid, v))
    db.audit(uid, "data_source", {"source": v})


def api_available(user):
    """True when this user can get Angel One API data: their own keys, or the platform feed they own."""
    if user_broker(user["id"]):
        return True
    return can_use_platform(user) and platform() is not None


def active_source(user):
    """'free' or 'api' for Indian prices. auto = the API when it is set up, otherwise free data."""
    pref = get_source_pref(user["id"])
    if pref == "free":
        return "free"
    if pref == "api":
        return "api"
    return "api" if api_available(user) else "free"


def source_info(user):
    pref, has_api = get_source_pref(user["id"]), api_available(user)
    act = active_source(user)
    return {"pref": pref, "active": act, "api_available": has_api,
            "label": "Angel One API · live" if act == "api" else "Free data · delayed",
            "warning": None if act == "free" or has_api else "Angel One API is selected but not connected: add your keys below, or choose Free data"}


def data_provider(user):
    """Market data for this user: free data when chosen (or when no API is set up), else their own connection,
    else the platform feed if permitted."""
    if active_source(user) == "free":
        from .providers import india_free
        return india_free.PROVIDER
    own = user_broker(user["id"])
    if own:
        return own
    if can_use_platform(user):
        p = platform()
        if p:
            return p
        raise HTTPException(403, "Angel One API is selected but not connected: add your keys in Broker account -> Connection, "
                                 "or choose Free data there")
    raise HTTPException(403, "Angel One API is selected but not connected: add your own keys in Broker account -> Connection, "
                             "or choose Free data there")


def broker_for_trading(user):
    """Account data (orders, positions, holdings): ONLY the user's own connection, or the platform account
    for the admin who owns it. Never another person's account."""
    own = user_broker(user["id"])
    if own:
        return own
    if user["role"] == "admin":
        return platform()
    return None


def provider_for(user, key):
    """Public markets need no account; Indian instruments use the user's entitled Angel One provider."""
    from .providers import public, mt5, fx
    if key and key.startswith("FX:"):
        return fx.provider(user["id"])
    if key and key.startswith(("BINANCE:", "KRAKEN:")):
        return public.PROVIDER
    if key and key.startswith("MT5:"):
        return mt5.PROVIDER
    return data_provider(user)


def quotes_for(user, keys, mode="FULL"):
    groups = {}
    for k in keys:
        groups.setdefault(provider_for(user, k), []).append(k)
    out = {}
    for prov, ks in groups.items():
        out.update(prov.quotes(ks, mode))
    return out
