// Backtester tests. All bars here are SYNTHETIC fixtures (hand-written or seeded random walk), never real data.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { runBacktest, strategySignals, tradesToCsv } from '../../web/js/quant/backtest.js';
import { leg, roundTrip, pyRound, segmentFor } from '../../web/js/quant/charges.js';
import { evalRule, alignIndex } from '../../web/js/quant/rules.js';
import { syntheticBars, sliceBars } from './fixtures.mjs';

const T0 = Date.UTC(2026, 0, 5, 3, 45) / 1000; // Mon 2026-01-05 09:15 IST
/** Hand-written bars: rows [open, high, low, close], 15-minute spacing. */
function mk(rows, step = 900, t0 = T0) {
  const n = rows.length, b = { time: new Float64Array(n), open: new Float64Array(n), high: new Float64Array(n), low: new Float64Array(n), close: new Float64Array(n), volume: new Float64Array(n).fill(1000) };
  rows.forEach(([o, h, l, c], i) => { b.time[i] = t0 + i * step; b.open[i] = o; b.high[i] = h; b.low[i] = l; b.close[i] = c; });
  return b;
}
const sig = (n, idx) => { const a = new Uint8Array(n); for (const i of idx) a[i] = 1; return a; };
const flat = (p) => [p, p, p, p];

test('entry fills at the NEXT bar open (+ slippage), never at the signal bar close', () => {
  const b = mk([flat(100), flat(100), [100, 101, 99, 100.5], [103, 104, 102, 103.5], flat(104), flat(105)]);
  const r = runBacktest(b, { entryLong: sig(6, [2]), exitLong: sig(6, [4]) }, { costs: false, sizing: { mode: 'fixed_qty', qty: 10 } });
  assert.equal(r.trades.length, 1);
  const t = r.trades[0];
  assert.equal(t.entry, 103); // open of bar 3, not close of bar 2 (100.5)
  assert.equal(t.entryTime, b.time[3]);
  assert.equal(t.exit, 105);  // exit rule on bar 4 close -> bar 5 open
  assert.equal(t.reason, 'exit rule');
  assert.equal(t.gross, 20);
  const s = runBacktest(b, { entryLong: sig(6, [2]), exitLong: sig(6, [4]) }, { costs: false, slippageBps: 10, sizing: { mode: 'fixed_qty', qty: 10 } });
  assert.ok(Math.abs(s.trades[0].entry - 103 * 1.001) < 1e-9);
  assert.ok(Math.abs(s.trades[0].exit - 105 * 0.999) < 1e-9);
});

test('a signal on the last bar never fills (no future bar)', () => {
  const b = mk([flat(100), flat(101), flat(102)]);
  const r = runBacktest(b, { entryLong: sig(3, [2]) }, { costs: false });
  assert.equal(r.trades.length, 0);
});

test('stop and target inside the same bar: the stop is assumed first', () => {
  const b = mk([flat(100), flat(100), [100, 100.5, 99.5, 100], [100, 103, 97, 101], flat(101)]);
  const cfg = { costs: false, sizing: { mode: 'fixed_qty', qty: 1 }, stop: { type: 'pct', value: 2 }, target: { type: 'pct', value: 2 } };
  const r = runBacktest(b, { entryLong: sig(5, [1]) }, cfg);
  assert.equal(r.trades.length, 1);
  assert.equal(r.trades[0].entry, 100);
  assert.equal(r.trades[0].reason, 'stop');
  assert.equal(r.trades[0].exit, 98);
  // short side mirrored
  const s = runBacktest(b, { entryShort: sig(5, [1]) }, { ...cfg, direction: 'short' });
  assert.equal(s.trades[0].reason, 'stop');
  assert.equal(s.trades[0].exit, 102);
});

test('gaps through the stop fill at the open; target alone fills at the level', () => {
  const b = mk([flat(100), flat(100), [100, 100.5, 99.8, 100], [96, 97, 95, 96.5], flat(96)]);
  const r = runBacktest(b, { entryLong: sig(5, [1]) }, { costs: false, stop: { type: 'pct', value: 2 } });
  assert.equal(r.trades[0].exit, 96);
  const b2 = mk([flat(100), flat(100), [100, 100.5, 99.8, 100], [100.5, 104, 100.2, 103], flat(103)]);
  const r2 = runBacktest(b2, { entryLong: sig(5, [1]) }, { costs: false, stop: { type: 'pct', value: 2 }, target: { type: 'pct', value: 3 } });
  assert.equal(r2.trades[0].reason, 'target');
  assert.equal(r2.trades[0].exit, 103);
});

test('R-multiple target uses the stop distance; trailing stop ratchets on closes', () => {
  const b = mk([flat(100), flat(100), [100, 100.4, 99.6, 100], [100, 104.1, 99.5, 104], flat(104)]);
  const r = runBacktest(b, { entryLong: sig(5, [1]) }, { costs: false, stop: { type: 'pct', value: 1 }, target: { type: 'r', value: 4 } });
  assert.equal(r.trades[0].reason, 'target');
  assert.ok(Math.abs(r.trades[0].exit - 104) < 1e-9);
  // trail 2%: close 110 -> trail 107.8; next bar low 107 -> exit at 107.8
  const t = mk([flat(100), flat(100), [100, 105, 100, 105], [105, 110, 105, 110], [110, 110, 107, 108], flat(108)]);
  const rt = runBacktest(t, { entryLong: sig(6, [1]) }, { costs: false, trail: { type: 'pct', value: 2 } });
  assert.equal(rt.trades[0].reason, 'trailing stop');
  assert.ok(Math.abs(rt.trades[0].exit - 107.8) < 1e-9);
});

test('time exit after N bars and end-of-data close', () => {
  const b = mk([flat(100), flat(101), flat(102), flat(103), flat(104), flat(105), flat(106)]);
  const r = runBacktest(b, { entryLong: sig(7, [0]) }, { costs: false, timeExit: 2 });
  assert.equal(r.trades[0].entry, 101);
  assert.equal(r.trades[0].exitTime, b.time[3]);
  assert.equal(r.trades[0].reason, 'time exit');
  const e = runBacktest(b, { entryLong: sig(7, [4]) }, { costs: false });
  assert.equal(e.trades[0].reason, 'end of data');
  assert.equal(e.trades[0].exit, 106);
});

test('no look-ahead: trades closed inside a prefix are identical when run on the prefix only', () => {
  const full = syntheticBars({ n: 900, seed: 11, minutes: 15 });
  const strat = {
    entryLong: { all: [{ left: { ind: 'rsi', params: { length: 14 } }, op: 'crosses_above', right: 50 }, { left: { ind: 'ema', params: { length: 9 } }, op: '>', right: { ind: 'ema', params: { length: 21 } } }] },
    exitLong: { left: { ind: 'rsi', params: { length: 14 } }, op: 'crosses_below', right: 45 },
    entryShort: { left: { ind: 'rsi', params: { length: 14 } }, op: 'crosses_below', right: 40 },
    exitShort: { left: { ind: 'rsi', params: { length: 14 } }, op: 'crosses_above', right: 55 },
  };
  const cfg = { direction: 'both', capital: 500000, sizing: { mode: 'pct_equity', pct: 50 }, stop: { type: 'atr', value: 2 }, target: { type: 'r', value: 2 }, trail: { type: 'atr', value: 3 }, slippageBps: 5, segment: 'EQ_INTRADAY', intraday: true, squareOff: '15:15' };
  const R = runBacktest(full, strategySignals(strat, full), cfg);
  assert.ok(R.trades.length > 5, 'fixture should trade');
  for (const k of [300, 451, 777]) {
    const pre = sliceBars(full, k);
    const P = runBacktest(pre, strategySignals(strat, pre), cfg);
    const done = P.trades.filter((t) => t.reason !== 'end of data');
    const ref = R.trades.filter((t) => t.exitIndex < k - 1 || (t.exitIndex === k - 1 && t.reason !== 'end of data')).slice(0, done.length);
    assert.ok(done.length > 0);
    assert.deepEqual(done, ref);
    for (let i = 0; i < k - 1; i++) {
      if (P.inPosition[i] === R.inPosition[i] && Math.abs(P.equity[i] - R.equity[i]) > 1e-6) assert.fail(`equity differs at ${i}`);
    }
  }
});

test('charges per leg match charges.js; net = gross - charges', () => {
  const b = mk([flat(1000), flat(1000), [1000, 1001, 999, 1000], [1010, 1015, 1005, 1012], [1020, 1022, 1018, 1021], flat(1021)]);
  for (const seg of ['EQ_INTRADAY', 'EQ_DELIVERY', 'FUT', 'OPT']) {
    const r = runBacktest(b, { entryLong: sig(6, [1]), exitLong: sig(6, [3]) }, { segment: seg, sizing: { mode: 'fixed_qty', qty: 50 } });
    const t = r.trades[0];
    assert.equal(t.entry, 1000); assert.equal(t.exit, 1020);
    const exp = leg('BUY', 50, 1000, seg).total + leg('SELL', 50, 1020, seg).total;
    assert.ok(Math.abs(t.charges - exp) < 1e-9, `${seg} charges ${t.charges} vs ${exp}`);
    assert.ok(Math.abs(t.net - (t.gross - exp)) < 1e-6);
    assert.ok(Math.abs(t.charges - roundTrip(50, 1000, 1020, seg).charges) < 0.011);
    assert.ok(Math.abs(r.metrics.netPnl - t.net) < 0.011);
  }
  // short: SELL leg first then BUY
  const s = runBacktest(b, { entryShort: sig(6, [1]), exitShort: sig(6, [3]) }, { direction: 'short', segment: 'FUT', sizing: { mode: 'fixed_qty', qty: 50 } });
  assert.ok(Math.abs(s.trades[0].charges - (leg('SELL', 50, 1000, 'FUT').total + leg('BUY', 50, 1020, 'FUT').total)) < 1e-9);
  assert.equal(s.trades[0].gross, -1000);
});

test('charges.js mirrors server rounding (half-even on exact ties) and segment selection', () => {
  assert.equal(pyRound(0.125, 2), 0.12);
  assert.equal(pyRound(0.375, 2), 0.38);
  assert.equal(pyRound(2.675, 2), 2.67); // binary value is below .675
  assert.equal(segmentFor('EQ', 'CNC'), 'EQ_DELIVERY');
  assert.equal(segmentFor('EQ', 'MIS'), 'EQ_INTRADAY');
  assert.equal(segmentFor('FUT', 'MIS'), 'FUT');
  const l = leg('SELL', 10, 500, 'EQ_DELIVERY');
  assert.equal(l.dp, 15.93);
  assert.equal(l.brokerage, 0);
  assert.equal(l.stt, 5);
  const o = leg('BUY', 75, 100, 'OPT');
  assert.equal(o.brokerage, 20);
  assert.equal(o.stt, 0);
});

test('sizing: fixed qty, % of equity, fixed rupee risk, lot rounding', () => {
  const b = mk([flat(250), flat(250), [250, 251, 249, 250], flat(252), flat(252)]);
  const go = (cfg) => runBacktest(b, { entryLong: sig(5, [1]) }, { costs: false, ...cfg }).trades[0];
  assert.equal(go({ sizing: { mode: 'fixed_qty', qty: 7 } }).qty, 7);
  assert.equal(go({ capital: 100000, sizing: { mode: 'pct_equity', pct: 50 } }).qty, 200); // 50000/250
  assert.equal(go({ capital: 100000, sizing: { mode: 'pct_equity', pct: 33 } }).qty, 132); // floor(33000/250)
  assert.equal(go({ sizing: { mode: 'risk', risk: 1000 }, stop: { type: 'pct', value: 2 } }).qty, 200); // 1000 / 5
  assert.equal(go({ sizing: { mode: 'risk', risk: 1000 }, stop: { type: 'pct', value: 2 }, lot: 75 }).qty, 150);
  assert.equal(go({ sizing: { mode: 'fixed_qty', qty: 80 }, lot: 25 }).qty, 75);
  const none = runBacktest(b, { entryLong: sig(5, [1]) }, { sizing: { mode: 'risk', risk: 1000 } });
  assert.equal(none.trades.length, 0);
  assert.equal(none.skipped, 1);
  assert.ok(none.warnings.length > 0);
});

test('intraday square-off at 15:15 IST and no entries after it', () => {
  const b = syntheticBars({ n: 60, seed: 3, minutes: 15, start: '2026-01-19' }); // 25 bars a day
  const e = new Uint8Array(60); e[2] = 1; e[23] = 1; // bar 23 = 15:00 -> fill would be 15:15, blocked
  const r = runBacktest(b, { entryLong: e }, { costs: false, intraday: true, squareOff: '15:15' });
  assert.equal(r.trades.length, 1);
  const t = r.trades[0];
  assert.equal(t.reason, 'square-off');
  const d = new Date((t.exitTime + 19800) * 1000);
  assert.equal(`${d.getUTCHours()}:${d.getUTCMinutes()}`, '15:15');
  assert.equal(t.exit, b.open[t.exitIndex]);
});

test('metrics and monthly table are consistent with the trades', () => {
  const b = syntheticBars({ n: 1200, seed: 5, minutes: 60 });
  const s = strategySignals({ entryLong: { left: { ind: 'ema', params: { length: 5 } }, op: 'crosses_above', right: { ind: 'ema', params: { length: 20 } } }, exitLong: { left: { ind: 'ema', params: { length: 5 } }, op: 'crosses_below', right: { ind: 'ema', params: { length: 20 } } } }, b);
  const r = runBacktest(b, s, { capital: 100000, sizing: { mode: 'fixed_qty', qty: 10 } });
  const sumNet = r.trades.reduce((x, t) => x + t.net, 0);
  assert.ok(Math.abs(r.metrics.netPnl - sumNet) < 0.01 * r.trades.length + 0.01);
  const sumMonthly = r.monthly.reduce((x, m) => x + m.pnl, 0);
  assert.ok(Math.abs(sumMonthly - r.metrics.netPnl) < 0.05);
  assert.ok(r.metrics.maxDrawdown <= 0);
  assert.equal(r.monthly.reduce((x, m) => x + m.trades, 0), r.trades.length);
  assert.ok(tradesToCsv(r.trades).split('\n').length === r.trades.length + 2);
});

test('multi-timeframe alignment exposes a higher-tf bar only after it has closed', () => {
  // base 15m from 09:15; 1H bars 09:15,10:15,... A 1H bar opening 09:15 closes 10:15 = close of the 10:00 15m bar
  const base = Array.from({ length: 8 }, (_, i) => T0 + i * 900);
  const htf = [T0, T0 + 3600];
  const idx = alignIndex(base, 900, htf, 3600);
  assert.deepEqual(Array.from(idx), [-1, -1, -1, 0, 0, 0, 0, 1]);
  const hb = mk([[1, 1, 1, 1], [2, 2, 2, 2]], 3600);
  const bb = mk(Array.from({ length: 8 }, () => flat(1.5)));
  const r = evalRule({ left: { ind: 'close' }, op: '>', right: 1.5, tf: '1H' }, bb, { htf: { '1H': { bars: hb, idx } } });
  assert.deepEqual(Array.from(r), [0, 0, 0, 0, 0, 0, 0, 1]);
});
