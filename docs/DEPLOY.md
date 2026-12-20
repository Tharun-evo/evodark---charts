# Install, develop, deploy

## Requirements
Python 3.12, Node 20+ (only for the JS tests), macOS or Linux, internet access to `apiconnect.angelone.in`,
`smartapisocket.angelone.in`, `margincalculator.angelone.in` and `nsearchives.nseindia.com`.

## Local install
```
cd mws-charts
python3 -m venv .venv
.venv/bin/pip install fastapi "uvicorn[standard]" websocket-client cryptography numpy pytest httpx
./run.sh            # http://127.0.0.1:8860
```
Point `MWS_ANGEL_SECRETS` at your SmartAPI secrets JSON (see `.env.example`). By default it reads
`~/Flow/market-lab/data/secrets.json`. Register: the first account becomes the admin.

## Development
- No build step. Edit `web/**` and reload the browser. Edit `server/**` and restart `./run.sh`.
- Tests: `.venv/bin/python -m pytest tests/py -q` and `node --test tests/js/`.
- Logs: the bottom **Logs** panel (browser) and the uvicorn output (server). The Admin panel shows Angel One health.

## Production deployment (single host)
1. Run behind a TLS reverse proxy (Caddy or nginx) that forwards `/` and upgrades `/ws`. Set `MWS_SECURE_COOKIE=1`.
2. Run under a process manager (systemd / launchd) with `MWS_HOST=127.0.0.1`, so only the proxy is exposed.
3. Keep `data/` on persistent storage. Back up `data/mws.db` (use `sqlite3 mws.db ".backup backup.db"` for a
   consistent copy) and `data/app_secret.key` together. Without the key, stored broker credentials cannot be
   decrypted.
4. Leave `MWS_LIVE_TRADING=0` and `MWS_SHARE_PLATFORM_FEED=0` unless the conditions in docs/LICENSING.md are met.
5. Configure `MWS_SMTP_URL` for verification, reset and alert e-mails. Without it, e-mails are written to
   `data/outbox/` (mode 600).
6. Restore: stop the service, put back `mws.db` and `app_secret.key`, start it again. Candle cache rows rebuild
   themselves.

nginx example:
```
location / { proxy_pass http://127.0.0.1:8860; proxy_set_header Host $host; }
location /ws { proxy_pass http://127.0.0.1:8860; proxy_http_version 1.1; proxy_set_header Upgrade $http_upgrade; proxy_set_header Connection "upgrade"; proxy_set_header Host $host; }
```

## Not production-ready yet
See docs/ACCEPTANCE.md → "Remaining work before commercial deployment".
