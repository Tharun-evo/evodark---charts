// Datafeed for one chart: history from the server (Angel One candles), live bar building from ticks,
// lazy loading of older history; seconds bars: Binance 1-second klines, else recorded live ticks + live ticks.
import { get, live, logLine } from './api.js';
import { Emitter } from '../core/util.js';

export const TF_LIST = ['1s', '5s', '10s', '15s', '30s', '45s', '1m', '2m', '3m', '5m', '10m', '15m', '20m', '30m', '45m', '1H', '2H', '3H', '4H', '6H', '8H', '12H', '1D', '2D', '3D', '1W', '2W', '3W', '1M', '3M', '6M', '12M'];
const UNIT = { s: 1, m: 60, H: 3600, D: 86400, W: 604800, M: 2592000 };
export function tfSeconds(tf) { return parseInt(tf) * UNIT[tf.slice(-1)]; }
export function tfLabel(tf) { const n = parseInt(tf), u = tf.slice(-1); return { s: `${n} second${n > 1 ? 's' : ''}`, m: `${n} minute${n > 1 ? 's' : ''}`, H: `${n} hour${n > 1 ? 's' : ''}`, D: `${n} day${n > 1 ? 's' : ''}`, W: `${n} week${n > 1 ? 's' : ''}`, M: `${n} month${n > 1 ? 's' : ''}` }[u]; }
const IST = 19800;
const SESSION = { NSE: 555, BSE: 555, NFO: 555, BFO: 555, MCX: 540, CDS: 540 }; // minutes after midnight IST

export const GLOBAL = ['BINANCE', 'KRAKEN', 'MT5', 'FX'];
export function bucket(t, tf, exch = 'NSE', tzoff = 0) {
  const n = parseInt(tf), u = tf.slice(-1);
  if (u === 's') return Math.floor(t / n) * n;
  if (GLOBAL.includes(exch)) {                    // 24x7 / forex: UTC (crypto) or broker server time (MT5)
    const off = exch === 'MT5' || exch === 'FX' ? tzoff : 0, L = t + off;   // FX: the source's day start (MT5 server / OANDA 17:00 NY)
    if (u === 'm' || u === 'H' || u === 'D') { const step = n * { m: 60, H: 3600, D: 86400 }[u]; return L - (L % step) - off; }
    const d = new Date(L * 1000);
    if (u === 'W') { const dow = (d.getUTCDay() + 6) % 7; const mon = Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate() - dow) / 1000; return mon - off; }
    let idx = d.getUTCFullYear() * 12 + d.getUTCMonth(); idx -= idx % n; return Date.UTC(Math.floor(idx / 12), idx % 12, 1) / 1000 - off;
  }
  if (u === 'm' || u === 'H') {
    const step = n * (u === 'm' ? 60 : 3600);
    const local = t + IST, day0 = Math.floor(local / 86400) * 86400, anchor = day0 + (SESSION[exch] ?? 555) * 60;
    const a = local < anchor ? anchor - 86400 : anchor;
    return a - IST + Math.floor((local - a) / step) * step;
  }
  const d = new Date((t + IST) * 1000), y = d.getUTCFullYear(), mo = d.getUTCMonth(), day = d.getUTCDate();
  if (u === 'D') return Date.UTC(y, mo, day) / 1000 - IST;
  if (u === 'W') {
    const dow = (d.getUTCDay() + 6) % 7, mon = Date.UTC(y, mo, day - dow) / 1000;
    if (n === 1) return mon - IST;
    const epochMon = Date.UTC(2000, 0, 3) / 1000, wk = Math.floor((mon - epochMon) / 604800);
    return epochMon + (wk - (wk % n)) * 604800 - IST;
  }
  let idx = y * 12 + mo; idx -= idx % n;
  return Date.UTC(Math.floor(idx / 12), idx % 12, 1) / 1000 - IST;
}

export class Feed extends Emitter {
  constructor() { super(); this.key = null; this.tf = null; this.bars = null; this.loading = false; this.noMore = false; this.lastVol = null; }

  async load(instrument, tf) {
    this.detach();
    this.ins = instrument; this.key = instrument.key; this.tf = tf; this.noMore = false; this.lastVol = null; this.barStartVol = null;
    this.tfSec = tfSeconds(tf);
    // seconds: Binance has real 1-second klines; Angel One / MT5 / others have no seconds history, so the server builds
    // it from the live ticks it has recorded (server/ticks.py) and the live candles are built here from ticks
    const recorded = tf.endsWith('s') && instrument.exch !== 'BINANCE';
    this.tzoff = 0;
    this.loading = true; this.emit('loading', true);
    try {
      let r;
      try { r = await get(`/api/history?key=${encodeURIComponent(this.key)}&tf=${tf}`); }
      catch (e) { if (!recorded || e.status === 429) throw e; r = { bars: [], source: 'Seconds bars built from live ticks (no recorded history)', recorded_since: null }; }
      if (this.key !== instrument.key || this.tf !== tf) return; // superseded
      this.bars = toArrays(r.bars);
      this.tzoff = r.tz_offset || 0;
      this.info = { source: r.source, src: r.src, native: r.native, aggregated: r.aggregated && !recorded, from: r.from, recordedSince: r.recorded_since ?? null, note: recorded ? r.source : null };
      logLine('info', `${instrument.display} ${tf}: ${r.bars.length} bars (${r.aggregated ? 'built from ' + r.native : 'native'})`);
    } finally { this.loading = false; this.emit('loading', false); }
    if (this.key !== instrument.key || this.tf !== tf) return;      // superseded while history was loading
    const myKey = this.key;
    this._onTick = t => { if (this.key === myKey) this.onTick(t); };
    (this._subs ||= []).push({ key: myKey, off: live.on('tick:' + myKey, this._onTick) });
    live.sub([myKey]);
    const t0 = live.ticks.get(this.key); if (t0) this.onTick(t0, true);
    this.emit('data', this.bars, true);
    return this.bars;
  }

  async loadMore() {
    if (this.loading || this.noMore || !this.bars?.time.length) return 0;
    if (this.info?.note && (this.info.recordedSince == null || this.bars.time[0] <= this.info.recordedSince + 1)) { this.noMore = true; return 0; }   // recorded seconds: nothing before recording began
    if (Date.now() < (this._retryAt || 0)) return 0;          // last attempt failed: wait before asking again
    this.loading = true;
    const key = this.key, tf = this.tf;
    try {
      // one broker request per scroll: the largest range Angel One returns per call for this interval
      const s = this.tfSec, days = s < 60 ? (this.info?.note ? 15 : 1) : s <= 60 ? 30 : s <= 180 ? 60 : s <= 600 ? 100 : s <= 1800 ? 200 : s < 86400 ? 400 : 2000;
      const first = this.bars.time[0];
      for (let widen = 1; widen <= 9; widen *= 3) {             // a long holiday/suspension gap: look further back before giving up
        const span = days * 86400 * widen;
        const r = await get(`/api/history?key=${encodeURIComponent(key)}&tf=${tf}&start=${first - span}&end=${first - 1}`);
        if (this.key !== key || this.tf !== tf) return 0;       // symbol changed meanwhile
        const older = r.bars.filter(b => b[0] < first);
        if (!older.length) continue;
        const o = toArrays(older);
        for (const k of Object.keys(this.bars)) this.bars[k] = o[k].concat(this.bars[k]);
        this.fails = 0;
        this.emit('data', this.bars, false, older.length);
        return older.length;
      }
      this.noMore = true; return 0;                             // nothing in ~3x the range: start of the data
    } catch (e) {
      this.fails = (this.fails || 0) + 1;                       // rate limit / network: retry later, never give up for good
      this._retryAt = Date.now() + Math.min(30000, 3000 * this.fails);
      return 0;
    } finally { this.loading = false; }
  }

  /** After a bar closes, replace it with the exchange-official candle from Angel One history (ticks are snapshots,
   *  so a tick-built bar can miss a trade at the high/low/close). Same idea as a charting platform's bar correction. */
  scheduleReconcile(barTime) {
    const key = this.key, tf = this.tf;
    clearTimeout(this._recT);
    // Angel One finalises a minute candle a little after the minute ends, so wait 15 s and re-check the
    // last 3 closed bars in one request (covers any late revision of the previous ones).
    this._recT = setTimeout(async () => {
      if (this.key !== key || this.tf !== tf || !this.bars) return;
      const B = this.bars, iEnd = B.time.lastIndexOf(barTime); if (iEnd < 0) return;
      const iStart = Math.max(0, iEnd - 2);
      try {
        const r = await get(`/api/history?key=${encodeURIComponent(key)}&tf=${tf}&start=${B.time[iStart]}&end=${barTime + this.tfSec - 1}`);
        let changed = false;
        for (const off of r.bars) {
          const i = B.time.lastIndexOf(off[0]); if (i < iStart || i > iEnd) continue;
          if (B.open[i] !== off[1] || B.high[i] !== off[2] || B.low[i] !== off[3] || B.close[i] !== off[4] || (off[5] && B.volume[i] !== off[5])) changed = true;
          B.open[i] = off[1]; B.high[i] = off[2]; B.low[i] = off[3]; B.close[i] = off[4]; if (off[5]) B.volume[i] = off[5];
        }
        this.reconciled = (this.reconciled || 0) + 1;
        if (changed) this.emit('reconciled', iEnd);
      } catch (_) { /* rate limited or offline: keep the tick-built bars */ }
    }, 15000 + Math.random() * 4000);
  }

  detach() {
    // remove every tick listener this feed ever registered (not only the last one), so a previous symbol's ticks
    // can never be written into the new symbol's candles
    for (const s of this._subs || []) { s.off?.(); live.unsub([s.key]); }
    this._subs = []; this._onTick = null; clearTimeout(this._recT);
  }

  onTick(t, initial = false) {
    if (t.key && t.key !== this.key) return;                  // never apply another instrument's tick
    if (t.src && this.info?.src && t.src !== this.info.src) return;   // forex: never mix sources (MT5 / OANDA / Yahoo) in one chart
    this.lastTick = t; this.emit('tick', t);
    if (!this.bars || t.ltp == null || !t.t) return;
    // Only build bars from ticks that are fresh (exchange time close to receive time) and inside the trading
    // session. A snapshot tick replayed after hours or on a holiday must never create or alter a candle.
    if (t.rx && Math.abs(t.rx - t.t) > 180) return;
    if (!inSession(t.t, this.ins.exch)) return;
    const B = this.bars, n = B.time.length, tf = this.tf, u = tf.slice(-1);
    const bt = bucket(t.t, tf, this.ins.exch, this.tzoff);
    const vol = t.cvol ?? t.vol;          // global markets send a running traded-quantity counter
    let dv = 0;
    if (vol != null && this.lastVol != null && vol >= this.lastVol) dv = vol - this.lastVol;
    if (vol != null) this.lastVol = vol;
    if (initial) dv = 0;
    if (u === 'D' && parseInt(tf) === 1 && t.open && this.ins.exch !== 'KRAKEN') {   // Kraken day stats are rolling 24 h
      const bar = { time: bt, open: t.open, high: Math.max(t.high, t.ltp), low: Math.min(t.low, t.ltp), close: t.ltp, volume: t.vol ?? (n ? B.volume[n - 1] : 0) };
      if (n && B.time[n - 1] === bt) { B.open[n - 1] = bar.open; B.high[n - 1] = bar.high; B.low[n - 1] = bar.low; B.close[n - 1] = bar.close; B.volume[n - 1] = bar.volume; }
      else if (!n || bt > B.time[n - 1]) push(B, bar);
      this.emit('bar', last(B)); return;
    }
    if (n && bt === B.time[n - 1]) {
      B.high[n - 1] = Math.max(B.high[n - 1], t.ltp); B.low[n - 1] = Math.min(B.low[n - 1], t.ltp); B.close[n - 1] = t.ltp; B.volume[n - 1] += dv;
    } else if (!n || bt > B.time[n - 1]) {
      if (initial && n && !tf.endsWith('s')) { this.emit('bar', last(B)); return; } // don't start a new bar from a stale snapshot
      if (n && !tf.endsWith('s') && this.reconcileOn !== false && this.tfSec <= 1800) this.scheduleReconcile(B.time[n - 1]);
      push(B, { time: bt, open: t.ltp, high: t.ltp, low: t.ltp, close: t.ltp, volume: dv });
    } else return; // tick older than last bar
    this.emit('bar', last(B));
  }
}
export function inSession(t, exch) {
  if (GLOBAL.includes(exch)) return true;
  const d = new Date((t + IST) * 1000), wd = d.getUTCDay(), m = d.getUTCHours() * 60 + d.getUTCMinutes();
  if (wd === 0 || wd === 6) return false;
  if (exch === 'MCX') return m >= 540 && m <= 1435;
  if (exch === 'CDS') return m >= 540 && m <= 1020;
  return m >= 555 && m <= 932;      // NSE/BSE cash & F&O 09:15-15:32 (closing tick margin)
}
function push(B, b) { for (const k of ['time', 'open', 'high', 'low', 'close', 'volume']) B[k].push(b[k]); }
function last(B) { const i = B.time.length - 1; return { time: B.time[i], open: B.open[i], high: B.high[i], low: B.low[i], close: B.close[i], volume: B.volume[i] }; }
export function toArrays(rows) {
  const o = { time: [], open: [], high: [], low: [], close: [], volume: [] };
  for (const r of rows) { o.time.push(r[0]); o.open.push(r[1]); o.high.push(r[2]); o.low.push(r[3]); o.close.push(r[4]); o.volume.push(r[5]); }
  return o;
}
