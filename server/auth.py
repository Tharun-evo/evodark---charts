"""Users, sessions, roles. Passwords: scrypt (stdlib). Session cookie is HttpOnly + SameSite=Strict and only its
SHA-256 is stored. Mutating requests must carry X-Requested-With (blocks cross-site form posts)."""
import hashlib
import hmac
import json
import re
import secrets
import time
import collections

from fastapi import HTTPException, Request

from . import config, db

_fails = collections.defaultdict(list)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def hash_pw(pw):
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return "scrypt$" + salt.hex() + "$" + h.hex()


def check_pw(pw, stored):
    try:
        _, salt, h = stored.split("$")
        got = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32)
        return hmac.compare_digest(got.hex(), h)
    except Exception:
        return False


def _th(tok):
    return hashlib.sha256(tok.encode()).hexdigest()


def public_user(u):
    return {k: u[k] for k in ("id", "email", "name", "role", "verified", "plan", "created")}


def outbox(to, subject, body):
    """Email delivery. Without SMTP configured, messages are written to data/outbox (local development)."""
    d = config.DATA / "outbox"
    d.mkdir(exist_ok=True)
    if config.SMTP_URL:
        try:
            from . import notify
            notify.send_email(to, subject, body)
            return "sent"
        except Exception as e:
            body += f"\n\n[SMTP failed: {e}]"
    p = d / f"{int(time.time() * 1000)}.txt"
    p.write_text(f"To: {to}\nSubject: {subject}\n\n{body}\n")
    p.chmod(0o600)
    return "outbox"


def register(email, password, name=""):
    email = (email or "").strip().lower()
    if not EMAIL_RE.match(email):
        raise HTTPException(400, "Enter a valid email address")
    if len(password or "") < 8:
        raise HTTPException(400, "Password must be at least 8 characters")
    if db.one("SELECT id FROM users WHERE email=?", (email,)):
        raise HTTPException(409, "An account with this email already exists")
    first = db.one("SELECT COUNT(*) n FROM users")["n"] == 0
    vt = secrets.token_urlsafe(24)
    uid = db.run("INSERT INTO users(email,name,pw_hash,role,verified,verify_token,created) VALUES (?,?,?,?,?,?,?)",
                 (email, (name or email.split("@")[0])[:60], hash_pw(password), "admin" if first else "user",
                  0, vt, time.time()))
    db.run("INSERT INTO paper_accounts(user_id,cash,initial,created) VALUES (?,?,?,?)", (uid, 1_000_000, 1_000_000, time.time()))
    outbox(email, "Verify your MWS Charts account",
           f"Open this link to verify: http://{config.HOST}:{config.PORT}/api/auth/verify?token={vt}")
    db.audit(uid, "register", {"email": email, "role": "admin" if first else "user"})
    return uid


def login(email, password, ip="", ua=""):
    email = (email or "").strip().lower()
    now = time.time()
    _fails[ip] = [t for t in _fails[ip] if now - t < 600]
    if len(_fails[ip]) >= 10:
        raise HTTPException(429, "Too many failed attempts. Try again in a few minutes.")
    u = db.one("SELECT * FROM users WHERE email=?", (email,))
    if not u or not check_pw(password or "", u["pw_hash"]) or u["disabled"]:
        _fails[ip].append(now)
        db.audit(u["id"] if u else None, "login_failed", {"email": email, "ip": ip})
        raise HTTPException(401, "Wrong email or password")
    tok = secrets.token_urlsafe(32)
    db.run("INSERT INTO sessions(token_hash,user_id,created,expires,ua,ip) VALUES (?,?,?,?,?,?)",
           (_th(tok), u["id"], now, now + config.SESSION_DAYS * 86400, ua[:200], ip))
    db.audit(u["id"], "login", {"ip": ip})
    return tok, u


def logout(tok):
    if tok:
        db.run("DELETE FROM sessions WHERE token_hash=?", (_th(tok),))


def local_user():
    """No-login mode: the first admin account on this computer (created on first start)."""
    u = db.one("SELECT * FROM users WHERE role='admin' AND disabled=0 ORDER BY id LIMIT 1")
    if u:
        return u
    uid = db.run("INSERT INTO users(email,name,pw_hash,role,verified,verify_token,created) VALUES (?,?,?,?,?,?,?)",
                 ("you@local", "You", hash_pw(secrets.token_urlsafe(24)), "admin", 1, None, time.time()))
    db.run("INSERT INTO paper_accounts(user_id,cash,initial,created) VALUES (?,?,?,?)", (uid, 1_000_000, 1_000_000, time.time()))
    db.audit(uid, "local_user_created", {})
    return db.one("SELECT * FROM users WHERE id=?", (uid,))


def user_from_token(tok):
    if config.NO_LOGIN:
        return local_user()
    if not tok:
        return None
    s = db.one("SELECT * FROM sessions WHERE token_hash=?", (_th(tok),))
    if not s or s["expires"] < time.time():
        return None
    u = db.one("SELECT * FROM users WHERE id=?", (s["user_id"],))
    if not u or u["disabled"]:
        return None
    return u


def current(request: Request):
    u = user_from_token(request.cookies.get(config.COOKIE))
    if not u:
        raise HTTPException(401, "Sign in required")
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("x-requested-with") != "mws":
        raise HTTPException(403, "Missing request header")
    return u


def admin(request: Request):
    u = current(request)
    if u["role"] != "admin":
        raise HTTPException(403, "Admin only")
    return u


def verify(token):
    u = db.one("SELECT id FROM users WHERE verify_token=?", (token,))
    if not u:
        return False
    db.run("UPDATE users SET verified=1, verify_token=NULL WHERE id=?", (u["id"],))
    return True


def forgot(email):
    u = db.one("SELECT id,email FROM users WHERE email=?", ((email or "").strip().lower(),))
    if u:
        rt = secrets.token_urlsafe(24)
        db.run("UPDATE users SET reset_token=?, reset_expires=? WHERE id=?", (_th(rt), time.time() + 3600, u["id"]))
        outbox(u["email"], "Reset your MWS Charts password",
               f"Reset link (valid 1 hour): http://{config.HOST}:{config.PORT}/#reset={rt}")
        db.audit(u["id"], "password_reset_requested")
    return True                                   # same answer either way (no account enumeration)


def reset(token, password):
    if len(password or "") < 8:
        raise HTTPException(400, "Password must be at least 8 characters")
    u = db.one("SELECT id, reset_expires FROM users WHERE reset_token=?", (_th(token or ""),))
    if not u or (u["reset_expires"] or 0) < time.time():
        raise HTTPException(400, "Reset link is invalid or expired")
    db.run("UPDATE users SET pw_hash=?, reset_token=NULL, reset_expires=NULL WHERE id=?", (hash_pw(password), u["id"]))
    db.run("DELETE FROM sessions WHERE user_id=?", (u["id"],))
    db.audit(u["id"], "password_reset")
    return True


def change_password(uid, old, new):
    u = db.one("SELECT pw_hash FROM users WHERE id=?", (uid,))
    if not check_pw(old or "", u["pw_hash"]):
        raise HTTPException(400, "Current password is wrong")
    if len(new or "") < 8:
        raise HTTPException(400, "Password must be at least 8 characters")
    db.run("UPDATE users SET pw_hash=? WHERE id=?", (hash_pw(new), uid))
    db.audit(uid, "password_changed")


def sessions_of(uid):
    return db.q("SELECT substr(token_hash,1,10) id, created, expires, ua, ip FROM sessions WHERE user_id=? ORDER BY created DESC", (uid,))


def js(x):
    return json.dumps(x, separators=(",", ":"))
