"""Settings. Everything secret stays on this computer. Each person connects their OWN Angel One account in the
app (Broker account tab); the keys are stored encrypted in data/ and sent only to Angel One."""
import os
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv():
    """Read ROOT/.env (KEY=value lines) so settings work however the server is started. Real env vars win."""
    p = ROOT / ".env"
    if not p.exists() or os.environ.get("MWS_SKIP_DOTENV") == "1":
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()
DATA = Path(os.environ.get("MWS_DATA", ROOT / "data"))
WEB = ROOT / "web"
DATA.mkdir(parents=True, exist_ok=True)

# Optional server-wide Angel One SmartAPI keys (api_key, client_code, mpin, totp_secret under "angel").
# Order: MWS_ANGEL_SECRETS (env var or .env) -> data/secrets.json. On a fresh install neither exists, and each
# person connects their own Angel One account in the app (Broker account tab in the bottom bar).
def _secrets_path():
    if os.environ.get("MWS_ANGEL_SECRETS"):
        return Path(os.environ["MWS_ANGEL_SECRETS"]).expanduser()
    return DATA / "secrets.json"


ANGEL_SECRETS = _secrets_path()

HOST = os.environ.get("MWS_HOST", "127.0.0.1")
PORT = int(os.environ.get("MWS_PORT", "8860"))

# No sign-in page by default: on your own computer the app opens straight into the local owner account.
# Sign-in comes back when MWS_LOGIN=1, or automatically when the server listens on a network address.
NO_LOGIN = os.environ.get("MWS_LOGIN", "0") != "1" and HOST in ("127.0.0.1", "localhost", "::1")
DB_PATH = DATA / "mws.db"

# Live order routing is OFF unless the operator sets MWS_LIVE_TRADING=1 AND the user confirms each order.
LIVE_TRADING = os.environ.get("MWS_LIVE_TRADING", "0") == "1"

# The platform's own Angel One feed belongs to one person's account. By default only admins (the account
# owner) may use it. Sharing it with other users needs a licensed redistribution agreement (see docs/LICENSING.md).
SHARE_PLATFORM_FEED = os.environ.get("MWS_SHARE_PLATFORM_FEED", "0") == "1"

# Start the WebSocket stream automatically when the server starts (only when keys exist).
STREAM_AUTOSTART = os.environ.get("MWS_STREAM", "1") == "1"

SESSION_DAYS = 14
COOKIE = "mws_session"
SECURE_COOKIE = os.environ.get("MWS_SECURE_COOKIE", "0") == "1"   # set to 1 behind HTTPS

# Optional delivery channels for alerts (blank = disabled, reported as such in the UI).
SMTP_URL = os.environ.get("MWS_SMTP_URL", "")          # smtp+ssl://user:pass@host:465
MAIL_FROM = os.environ.get("MWS_MAIL_FROM", "")
TELEGRAM_BOT_TOKEN = os.environ.get("MWS_TELEGRAM_BOT_TOKEN", "")


def _app_key():
    """Server-side key for encrypting stored broker credentials (Fernet). Created once, mode 600."""
    p = DATA / "app_secret.key"
    if not p.exists():
        from cryptography.fernet import Fernet
        p.write_bytes(Fernet.generate_key())
        os.chmod(p, 0o600)
    return p.read_bytes()


APP_KEY = _app_key()
INSTANCE_ID = secrets.token_hex(4)
