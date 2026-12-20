
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT, pw_hash TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'user', verified INTEGER NOT NULL DEFAULT 0, plan TEXT DEFAULT 'free',
  verify_token TEXT, reset_token TEXT, reset_expires REAL, created REAL NOT NULL, disabled INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, created REAL, expires REAL, ua TEXT, ip TEXT);
CREATE INDEX IF NOT EXISTS ix_sessions_user ON sessions(user_id);
CREATE TABLE IF NOT EXISTS docs (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL,
  data TEXT NOT NULL, visibility TEXT NOT NULL DEFAULT 'private', version INTEGER NOT NULL DEFAULT 1, updated REAL NOT NULL);
CREATE INDEX IF NOT EXISTS ix_docs_user_kind ON docs(user_id, kind);
CREATE TABLE IF NOT EXISTS doc_versions (
  id INTEGER PRIMARY KEY, doc_id INTEGER NOT NULL, user_id INTEGER NOT NULL, version INTEGER, data TEXT, saved REAL);
CREATE TABLE IF NOT EXISTS alerts (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, key TEXT NOT NULL, symbol TEXT, kind TEXT NOT NULL,
  params TEXT NOT NULL, repeat TEXT NOT NULL DEFAULT 'once', expires REAL, status TEXT NOT NULL DEFAULT 'active',
  channels TEXT NOT NULL DEFAULT '["app"]', webhook TEXT, message TEXT, created REAL, last_trigger REAL,
  cooldown INTEGER NOT NULL DEFAULT 60, state TEXT);
CREATE INDEX IF NOT EXISTS ix_alerts_user ON alerts(user_id);
CREATE TABLE IF NOT EXISTS alert_events (
  id INTEGER PRIMARY KEY, alert_id INTEGER, user_id INTEGER NOT NULL, ts REAL, message TEXT, price REAL,
  delivered TEXT, seen INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_alert_events_user ON alert_events(user_id, ts);
CREATE TABLE IF NOT EXISTS paper_accounts (
  user_id INTEGER PRIMARY KEY, cash REAL NOT NULL, initial REAL NOT NULL, created REAL);
CREATE TABLE IF NOT EXISTS paper_orders (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, key TEXT NOT NULL, symbol TEXT, side TEXT NOT NULL,
  qty INTEGER NOT NULL, otype TEXT NOT NULL, price REAL, trigger REAL, product TEXT DEFAULT 'MIS',
  status TEXT NOT NULL, created REAL, updated REAL, fill_price REAL, client_id TEXT, sl REAL, tp REAL,
  parent_id INTEGER, note TEXT, reject_reason TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS ux_paper_client ON paper_orders(user_id, client_id);
CREATE INDEX IF NOT EXISTS ix_paper_orders_user ON paper_orders(user_id, status);
CREATE TABLE IF NOT EXISTS paper_fills (
  id INTEGER PRIMARY KEY, order_id INTEGER, user_id INTEGER NOT NULL, key TEXT, symbol TEXT, side TEXT,
  qty INTEGER, price REAL, charges REAL, ts REAL, product TEXT);
CREATE INDEX IF NOT EXISTS ix_paper_fills_user ON paper_fills(user_id, ts);
CREATE TABLE IF NOT EXISTS broker_connections (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, broker TEXT NOT NULL, enc TEXT NOT NULL,
  status TEXT, created REAL, UNIQUE(user_id, broker));
CREATE TABLE IF NOT EXISTS live_orders (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, broker TEXT, client_id TEXT, request TEXT,
  response TEXT, broker_order_id TEXT, status TEXT, created REAL);
CREATE UNIQUE INDEX IF NOT EXISTS ux_live_client ON live_orders(user_id, client_id);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY, user_id INTEGER, ts REAL, action TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS candles (
  key TEXT NOT NULL, tf TEXT NOT NULL, t INTEGER NOT NULL, o REAL, h REAL, l REAL, c REAL, v REAL,
  PRIMARY KEY (key, tf, t)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS candle_cover (
  key TEXT NOT NULL, tf TEXT NOT NULL, a INTEGER NOT NULL, b INTEGER NOT NULL, fetched REAL);
CREATE INDEX IF NOT EXISTS ix_cover ON candle_cover(key, tf);
CREATE TABLE IF NOT EXISTS iv_history (
  name TEXT NOT NULL, day TEXT NOT NULL, atm_iv REAL, PRIMARY KEY(name, day));
CREATE TABLE IF NOT EXISTS oi_open (
  key TEXT NOT NULL, day TEXT NOT NULL, oi REAL, PRIMARY KEY(key, day));
CREATE TABLE IF NOT EXISTS user_prefs (
  user_id INTEGER NOT NULL, k TEXT NOT NULL, v TEXT, PRIMARY KEY(user_id, k));
