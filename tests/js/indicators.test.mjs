// Indicator tests. All bar data here is SYNTHETIC test fixture data (seeded
// random walk or hand-written sequences), never real market data.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as lib from '../../web/js/indicators/lib.js';
import { INDICATORS, computeIndicator } from '../../web/js/indicators/registry.js';
import { syntheticBars, barsFromCloses, sliceBars, rng } from './fixtures.mjs';

const close = (a, b, tol = 1e-9, msg = '') => {
  if (Number.isNaN(a) && Number.isNaN(b)) return;
  assert.ok(Math.abs(a - b) <= tol * Math.max(1, Math.abs(b)), `${msg} expected ${b}, got ${a}`);
};
const closeArr = (a, b, tol = 1e-9, msg = '') => {
  assert.equal(a.length, b.length, `${msg} length`);
  for (let i = 0; i < a.length; i++) close(a[i], b[i], tol, `${msg}[${i}]`);
};

// ------------------------------------------------ independent reference implementations (plain arrays)
const refSma = (x, n) => x.map((_, i) => (i < n - 1 ? NaN : x.slice(i - n + 1, i + 1).reduce((s, v) => s + v, 0) / n));
function refEma(x, n, alpha = 2 / (n + 1)) {
  const out = new Array(x.length).fill(NaN);
  let first = x.findIndex((v) => !Number.isNaN(v));
  if (first < 0 || first + n > x.length) return out;
  let e = 0;
  for (let k = 0; k < n; k++) e += x[first + k];
  e /= n;
  out[first + n - 1] = e;
  for (let i = first + n; i < x.length; i++) { e = e + alpha * (x[i] - e); out[i] = e; }
  return out;
}
function refRsi(c, n) {
  const out = new Array(c.length).fill(NaN);
  let g = 0, l = 0;
  for (let i = 1; i <= n; i++) { const d = c[i] - c[i - 1]; if (d > 0) g += d; else l -= d; }
  g /= n; l /= n;
  out[n] = 100 - 100 / (1 + g / l);
  for (let i = n + 1; i < c.length; i++) {
    const d = c[i] - c[i - 1];
    g = (g * (n - 1) + Math.max(d, 0)) / n;
    l = (l * (n - 1) + Math.max(-d, 0)) / n;
    out[i] = l === 0 ? 100 : 100 - 100 / (1 + g / l);
  }
  return out;
}
function refTr(b) {
  return Array.from(b.close, (_, i) => (i === 0 ? b.high[0] - b.low[0]
    : Math.max(b.high[i] - b.low[i], Math.abs(b.high[i] - b.close[i - 1]), Math.abs(b.low[i] - b.close[i - 1]))));
}
function refWilder(x, n, from) { // Wilder: first = mean of x[from..from+n-1], then (prev*(n-1)+x)/n
  const out = new Array(x.length).fill(NaN);
  let s = 0;
  for (let k = 0; k < n; k++) s += x[from + k];
  let v = s / n;
  out[from + n - 1] = v;
  for (let i = from + n; i < x.length; i++) { v = (v * (n - 1) + x[i]) / n; out[i] = v; }
  return out;
}
const refStd = (x, n) => x.map((_, i) => {
  if (i < n - 1) return NaN;
  const w = x.slice(i - n + 1, i + 1), m = w.reduce((s, v) => s + v, 0) / n;
  return Math.sqrt(w.reduce((s, v) => s + (v - m) ** 2, 0) / n);
});

const fx = syntheticBars({ n: 600, seed: 7 });
const fxClose = Array.from(fx.close);

// ------------------------------------------------ lib: hand-computed values
test('sma: hand values on 1..20', () => {
  const x = Float64Array.from({ length: 20 }, (_, i) => i + 1);
  const s = lib.sma(x, 5);
  for (let i = 0; i < 4; i++) assert.ok(Number.isNaN(s[i]));
  assert.equal(s[4], 3); assert.equal(s[19], 18);
  closeArr(lib.sma(fx.close, 20), refSma(fxClose, 20), 1e-9, 'sma vs ref');
});

test('ema: hand values (len 3, SMA seed) and reference', () => {
  const e = lib.ema([2, 4, 6, 8, 12], 3); // seed (2+4+6)/3=4; then 4+0.5*(8-4)=6; 6+0.5*(12-6)=9
  assert.ok(Number.isNaN(e[1])); assert.equal(e[2], 4); assert.equal(e[3], 6); assert.equal(e[4], 9);
  closeArr(lib.ema(fx.close, 21), refEma(fxClose, 21), 1e-9, 'ema vs ref');
});

test('ema/rma seed at first full valid window after leading NaNs', () => {
  const e = lib.ema([NaN, NaN, 1, 2, 3, 4], 3);
  assert.ok(Number.isNaN(e[3])); assert.equal(e[4], 2); assert.equal(e[5], 3);
  const r = lib.rma([NaN, 3, 6, 9, 12], 3); // seed 6, then 6 + (12-6)/3 = 8
  assert.equal(r[3], 6); assert.equal(r[4], 8);
  // ema of an sma (leading NaNs from the inner average)
  const inner = lib.sma(fx.close, 10), outer = lib.ema(inner, 5);
  for (let i = 0; i < 13; i++) assert.ok(Number.isNaN(outer[i]), `outer[${i}] NaN`);
  close(outer[13], (inner[9] + inner[10] + inner[11] + inner[12] + inner[13]) / 5);
});

test('NaN in the middle: windows containing NaN are NaN, ema carries state', () => {
  const x = [1, 2, 3, NaN, 5, 6, 7];
  const s = lib.sma(x, 2);
  assert.ok(Number.isNaN(s[3]) && Number.isNaN(s[4]));
  assert.equal(s[5], 5.5);
  const e = lib.ema(x, 2); // seed 1.5 @1; @2: 1.5+2/3*(3-1.5)=2.5; @3 NaN; @4: 2.5+2/3*(5-2.5)
  assert.ok(Number.isNaN(e[3]));
  close(e[4], 2.5 + (2 / 3) * 2.5);
  assert.ok(Number.isNaN(lib.wma([1, NaN, 3, 4], 2)[2]));
  assert.ok(Number.isNaN(lib.stdev([1, NaN, 3], 2)[2]));
});

test('wma, hma, dema, tema, vwma', () => {
  close(lib.wma([1, 2, 3], 3)[2], 14 / 6);
  const x = Array.from({ length: 30 }, (_, i) => 5 + 2 * i); // linear: HMA, DEMA, TEMA reproduce a line exactly
  close(lib.hma(x, 9)[29], x[29], 1e-9, 'hma on line');
  close(lib.dema(x, 5)[29], x[29], 1e-9, 'dema on line');
  close(lib.tema(x, 5)[29], x[29], 1e-9, 'tema on line');
  close(lib.vwma([10, 20, 30], [1, 1, 2], 3)[2], (10 + 20 + 60) / 4);
});

test('stdev (population) hand value', () => {
  close(lib.stdev([2, 4, 4, 4, 5, 5, 7, 9], 8)[7], 2);
  closeArr(lib.stdev(fx.close, 20), refStd(fxClose, 20), 1e-9);
});

test('highest/lowest/change/roc/crossover', () => {
  assert.deepEqual(Array.from(lib.highest([1, 3, 2, 5, 4], 3)).slice(2), [3, 5, 5]);
  assert.deepEqual(Array.from(lib.lowest([1, 3, 2, 5, 4], 3)).slice(2), [1, 2, 2]);
  assert.equal(lib.change([1, 4, 9], 1)[2], 5);
  assert.equal(lib.roc([100, 110, 121], 1)[2], 10);
  assert.deepEqual(lib.crossover([1, 2, 3, 1], 2), [false, false, true, false]);
  assert.deepEqual(lib.crossunder([3, 2, 1, 3], [2, 2, 2, 2]), [false, false, true, false]);
});

test('tr and atr (Wilder) vs reference', () => {
  const t = lib.tr(fx);
  closeArr(t, refTr(fx), 1e-12);
  assert.ok(Number.isNaN(lib.tr(fx, false)[0]));
  closeArr(lib.atr(fx, 14), refWilder(refTr(fx), 14, 0), 1e-9, 'atr');
  const r = computeIndicator('atr', fx, {}).plots.atr;
  closeArr(r, refWilder(refTr(fx), 14, 0), 1e-9, 'atr indicator');
});

test('linreg and correlation', () => {
  const y = Array.from({ length: 10 }, (_, i) => 3 + 0.5 * i);
  close(lib.linreg(y, 5, 0)[9], y[9]);
  close(lib.linreg(y, 5, 2)[9], y[7]);
  const a = Array.from({ length: 30 }, (_, i) => Math.sin(i));
  close(lib.correlation(a, a.map((v) => 2 * v + 1), 10)[29], 1);
  close(lib.correlation(a, a.map((v) => -v), 10)[29], -1);
});

test('IST keys: day boundary at 18:30 UTC, Monday week start', () => {
  const midnightIST = Date.UTC(2026, 0, 20, 18, 30) / 1000; // 2026-01-21 00:00 IST
  assert.equal(lib.istDayKey(midnightIST - 1) + 1, lib.istDayKey(midnightIST));
  const mon = Date.UTC(2026, 0, 25, 18, 30) / 1000; // Mon 2026-01-26 00:00 IST
  assert.equal(lib.istWeekKey(mon - 1) + 1, lib.istWeekKey(mon));
  const feb = Date.UTC(2026, 0, 31, 18, 30) / 1000; // 2026-02-01 00:00 IST
  assert.equal(lib.istMonthKey(feb - 1) + 1, lib.istMonthKey(feb));
});

// ------------------------------------------------ indicators vs references
test('RSI: published Wilder example values and reference', () => {
  // Widely used textbook RSI(14) example series (synthetic-like teaching data).
  const c = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28, 46.00, 46.03, 46.41, 46.22, 45.64];
  const r = computeIndicator('rsi', barsFromCloses(c), { length: 14 }).plots.rsi;
  for (let i = 0; i < 14; i++) assert.ok(Number.isNaN(r[i]));
  // 14 changes: gains sum 3.34, losses sum 1.40 -> RSI = 100 - 100/(1 + 3.34/1.40) = 70.464.
  // (The often-quoted 70.53 comes from rounding the averages to 0.24 / 0.10 before dividing.)
  close(r[14], 100 - 100 / (1 + 3.34 / 1.4), 1e-9);
  closeArr(r, refRsi(c, 14), 1e-9, 'rsi vs ref');
  closeArr(computeIndicator('rsi', fx).plots.rsi, refRsi(fxClose, 14), 1e-9, 'rsi fixture');
  // monotonic up -> 100
  assert.equal(computeIndicator('rsi', barsFromCloses(Array.from({ length: 20 }, (_, i) => i + 1))).plots.rsi[19], 100);
});

test('Bollinger, Keltner, Donchian vs reference', () => {
  const p = computeIndicator('bb', fx, { length: 20, mult: 2 }).plots;
  const m = refSma(fxClose, 20), s = refStd(fxClose, 20);
  closeArr(p.upper, m.map((v, i) => v + 2 * s[i]), 1e-9);
  closeArr(p.lower, m.map((v, i) => v - 2 * s[i]), 1e-9);
  const k = computeIndicator('kc', fx).plots;
  const e = refEma(fxClose, 20), a = refWilder(refTr(fx), 10, 0);
  closeArr(k.upper, e.map((v, i) => v + 2 * a[i]), 1e-9);
  const d = computeIndicator('dc', fx, { length: 5 }).plots;
  close(d.upper[10], Math.max(...fx.high.slice(6, 11)));
  close(d.lower[10], Math.min(...fx.low.slice(6, 11)));
});

test('MACD vs reference + histogram colours', () => {
  const r = computeIndicator('macd', fx);
  const f = refEma(fxClose, 12), s = refEma(fxClose, 26), m = f.map((v, i) => v - s[i]);
  const sig = refEma(m, 9);
  closeArr(r.plots.macd, m, 1e-9);
  closeArr(r.plots.signal, sig, 1e-9);
  closeArr(r.plots.hist, m.map((v, i) => v - sig[i]), 1e-9);
  assert.equal(r.colors.hist.length, fx.close.length);
  assert.equal(r.colors.hist[0], null);
});

test('Stochastic, Williams %R, CCI, ROC, Momentum vs reference', () => {
  const st = computeIndicator('stoch', fx, { kLength: 14, kSmooth: 3, dSmooth: 3 }).plots;
  const raw = fxClose.map((c, i) => {
    if (i < 13) return NaN;
    const hh = Math.max(...fx.high.slice(i - 13, i + 1)), ll = Math.min(...fx.low.slice(i - 13, i + 1));
    return (100 * (c - ll)) / (hh - ll);
  });
  const kRef = raw.map((_, i) => (i < 15 ? NaN : (raw[i] + raw[i - 1] + raw[i - 2]) / 3));
  closeArr(st.k, kRef, 1e-9, 'stoch k');
  const wr = computeIndicator('willr', fx).plots.wr;
  close(wr[20], raw[20] - 100); // %R = %K(raw) - 100
  const tp = Array.from(fx.close, (c, i) => (fx.high[i] + fx.low[i] + c) / 3);
  const cci = computeIndicator('cci', fx).plots.cci;
  const i0 = 100, w = tp.slice(i0 - 19, i0 + 1), mm = w.reduce((s, v) => s + v, 0) / 20;
  const md = w.reduce((s, v) => s + Math.abs(v - mm), 0) / 20;
  close(cci[i0], (tp[i0] - mm) / (0.015 * md));
  close(computeIndicator('roc', fx, { length: 9 }).plots.roc[50], (100 * (fxClose[50] - fxClose[41])) / fxClose[41]);
  close(computeIndicator('mom', fx, { length: 10 }).plots.mom[50], fxClose[50] - fxClose[40]);
});

test('ADX/DMI vs classic Wilder sum method', () => {
  const r = computeIndicator('adx', fx).plots;
  const n = fx.close.length, N = 14;
  const trr = refTr(fx), pdm = [0], mdm = [0];
  for (let i = 1; i < n; i++) {
    const u = fx.high[i] - fx.high[i - 1], d = fx.low[i - 1] - fx.low[i];
    pdm.push(u > d && u > 0 ? u : 0); mdm.push(d > u && d > 0 ? d : 0);
  }
  // Wilder running sums starting at bar 1
  let st = 0, sp = 0, sm = 0;
  for (let i = 1; i <= N; i++) { st += trr[i]; sp += pdm[i]; sm += mdm[i]; }
  const dx = [];
  const pdi = new Array(n).fill(NaN), mdi = new Array(n).fill(NaN);
  for (let i = N; i < n; i++) {
    if (i > N) { st = st - st / N + trr[i]; sp = sp - sp / N + pdm[i]; sm = sm - sm / N + mdm[i]; }
    pdi[i] = (100 * sp) / st; mdi[i] = (100 * sm) / st;
    dx.push((100 * Math.abs(pdi[i] - mdi[i])) / (pdi[i] + mdi[i]));
  }
  closeArr(r.plusDI, pdi, 1e-9, '+DI');
  closeArr(r.minusDI, mdi, 1e-9, '-DI');
  let adx = dx.slice(0, N).reduce((s, v) => s + v, 0) / N;
  close(r.adx[2 * N - 1], adx, 1e-9, 'first ADX');
  for (let k = N; k < dx.length; k++) adx = (adx * (N - 1) + dx[k]) / N;
  close(r.adx[n - 1], adx, 1e-9, 'last ADX');
});

test('Aroon hand value', () => {
  const b = barsFromCloses([1, 5, 2, 3, 4, 3]);
  const r = computeIndicator('aroon', b, { length: 4 }).plots;
  // highs 1,5,5,3,4,4 lows 1,1,2,2,3,3. Window bars 1..5 (len+1): highest 5 at bars 1,2 -> most recent (bar 2) is
  // 3 bars ago -> 100*(4-3)/4 = 25; lowest low 1 at bar 1 -> 4 bars ago -> 0
  close(r.up[5], 25); close(r.down[5], 0);
});

test('Supertrend: exactly one side active, bands follow rules', () => {
  const r = computeIndicator('supertrend', fx);
  const a = lib.atr(fx, 10);
  for (let i = 0; i < fx.close.length; i++) {
    const u = !Number.isNaN(r.plots.up[i]), d = !Number.isNaN(r.plots.down[i]);
    assert.equal(u && d, false);
    assert.equal(u || d, !Number.isNaN(a[i]));
    if (u) assert.ok(r.plots.up[i] < fx.high[i] + 1e-9 || r.markers.some((m) => m.i === i));
  }
  assert.ok(r.markers.length > 0);
});

test('Parabolic SAR: never inside the bar range', () => {
  const s = computeIndicator('psar', fx).plots.sar;
  assert.ok(Number.isNaN(s[0]));
  for (let i = 1; i < s.length; i++) assert.ok(s[i] <= fx.low[i] + 1e-9 || s[i] >= fx.high[i] - 1e-9, `bar ${i}`);
  // hand check bar 1 (uptrend start): sar0 = low0, ep = high1, sar1 = low0 + .02*(high1-low0), capped at low0
  const mk = (hs, ls) => ({ time: Float64Array.from(hs, (_, i) => i * 60), open: Float64Array.from(ls), high: Float64Array.from(hs), low: Float64Array.from(ls), close: Float64Array.from(hs), volume: Float64Array.from(hs, () => 1) });
  const t = computeIndicator('psar', mk([10, 11, 12, 13, 14], [9, 10, 11, 12, 13])).plots.sar;
  // bar1: up, ep=11, sar=9+.02*(11-9)=9.04, capped by low0=9 -> 9
  close(t[1], 9);
  // bar2: 9+.02*(11-9)=9.04, new high -> ep=12, af=.04; capped by min(low1=10, low0=9) -> 9
  close(t[2], 9);
  // bar3: 9+.04*(12-9)=9.12, ep=13, af=.06; cap min(low2=11, low1=10) -> 9.12
  close(t[3], 9.12);
  // bar4: 9.12+.06*(13-9.12)=9.3528
  close(t[4], 9.3528);
});

test('Ichimoku values and offsets', () => {
  const r = computeIndicator('ichimoku', fx);
  const i = 200, mid = (n) => (Math.max(...fx.high.slice(i - n + 1, i + 1)) + Math.min(...fx.low.slice(i - n + 1, i + 1))) / 2;
  close(r.plots.conversion[i], mid(9)); close(r.plots.base[i], mid(26)); close(r.plots.spanB[i], mid(52));
  close(r.plots.spanA[i], (mid(9) + mid(26)) / 2);
  assert.deepEqual(r.offsets, { conversion: 0, base: 0, lagging: -26, spanA: 26, spanB: 26 });
  const def = INDICATORS.ichimoku;
  assert.equal(def.plots.find((p) => p.key === 'spanA').offset, 26);
  assert.equal(def.plots.find((p) => p.key === 'lagging').offset, -26);
});

test('OBV, MFI, CMF vs reference', () => {
  const b = barsFromCloses([10, 11, 11, 9, 12], { volume: [5, 7, 3, 4, 6] });
  assert.deepEqual(Array.from(computeIndicator('obv', b).plots.obv), [0, 7, 7, 3, 9]);
  const mfi = computeIndicator('mfi', fx).plots.mfi;
  const tp = Array.from(fx.close, (c, i) => (fx.high[i] + fx.low[i] + c) / 3);
  const i0 = 300;
  let pos = 0, neg = 0;
  for (let j = i0 - 13; j <= i0; j++) {
    const mf = tp[j] * fx.volume[j];
    if (tp[j] > tp[j - 1]) pos += mf; else if (tp[j] < tp[j - 1]) neg += mf;
  }
  close(mfi[i0], 100 - 100 / (1 + pos / neg));
  assert.ok(Number.isNaN(mfi[13])); assert.ok(!Number.isNaN(mfi[14]));
  const cmf = computeIndicator('cmf', fx).plots.cmf;
  let a = 0, v = 0;
  for (let j = i0 - 19; j <= i0; j++) {
    const { high: h, low: l, close: c, volume: vol } = fx;
    a += (((c[j] - l[j]) - (h[j] - c[j])) / (h[j] - l[j])) * vol[j]; v += vol[j];
  }
  close(cmf[i0], a / v);
});

test('VWAP resets at IST midnight and matches cumulative formula', () => {
  const r = computeIndicator('vwap', fx).plots;
  let key = null, pv = 0, vv = 0, pv2 = 0;
  for (let i = 0; i < fx.close.length; i++) {
    const k = lib.istDayKey(fx.time[i]);
    if (k !== key) { key = k; pv = 0; vv = 0; pv2 = 0; }
    const tp = (fx.high[i] + fx.low[i] + fx.close[i]) / 3;
    pv += tp * fx.volume[i]; vv += fx.volume[i]; pv2 += tp * tp * fx.volume[i];
    const vw = pv / vv;
    close(r.vwap[i], vw, 1e-12, `vwap ${i}`);
    close(r.upper1[i], vw + Math.sqrt(Math.max(0, pv2 / vv - vw * vw)), 1e-7, `band ${i}`);
  }
  // explicit boundary: two bars either side of 00:00 IST
  const t = Date.UTC(2026, 0, 20, 18, 30) / 1000;
  const b = { time: Float64Array.from([t - 60, t]), open: Float64Array.from([10, 20]), high: Float64Array.from([10, 20]), low: Float64Array.from([10, 20]), close: Float64Array.from([10, 20]), volume: Float64Array.from([1, 1]) };
  const v2 = computeIndicator('vwap', b).plots.vwap;
  assert.equal(v2[1], 20);
  const wk = computeIndicator('vwap', fx, { anchor: 'Week' }).plots.vwap;
  assert.ok(wk.every((x) => !Number.isNaN(x)));
});

test('Pivot points from previous IST day', () => {
  // two IST days, 3 bars each
  const d0 = Date.UTC(2026, 0, 19, 3, 45) / 1000; // 09:15 IST
  const times = [d0, d0 + 300, d0 + 600, d0 + 86400, d0 + 86400 + 300, d0 + 86400 + 600];
  const b = {
    time: Float64Array.from(times), open: Float64Array.from([100, 102, 104, 106, 106, 106]),
    high: Float64Array.from([105, 110, 108, 107, 107, 107]), low: Float64Array.from([95, 101, 99, 105, 105, 105]),
    close: Float64Array.from([102, 104, 103, 106, 106, 106]), volume: Float64Array.from([1, 1, 1, 1, 1, 1]),
  };
  const H = 110, L = 95, Cc = 103, P = (H + L + Cc) / 3;
  const s = computeIndicator('pivots_std', b).plots;
  assert.ok(Number.isNaN(s.P[2]));
  close(s.P[3], P); close(s.R1[4], 2 * P - L); close(s.S1[5], 2 * P - H);
  close(s.R2[3], P + (H - L)); close(s.S2[3], P - (H - L)); close(s.R3[3], H + 2 * (P - L)); close(s.S3[3], L - 2 * (H - P));
  const f = computeIndicator('pivots_fib', b).plots;
  close(f.R1[3], P + 0.382 * 15); close(f.S3[3], P - 15);
  const c = computeIndicator('pivots_cam', b).plots;
  close(c.R4[3], Cc + (15 * 1.1) / 2); close(c.S1[3], Cc - (15 * 1.1) / 12);
  const w = computeIndicator('pivots_woodie', b).plots;
  close(w.P[3], (H + L + 2 * Cc) / 4);
  const m = computeIndicator('pivots_std', fx, { timeframe: 'Month' }).plots.P;
  assert.ok(m.some((x) => !Number.isNaN(x)), 'fixture spans a month boundary');
  const wk = computeIndicator('pivots_std', fx, { timeframe: 'Week' }).plots.P;
  assert.ok(Number.isNaN(wk[0]) && !Number.isNaN(wk[wk.length - 1]));
});

test('Fractals: only confirmed (2 later bars), correct condition', () => {
  const r = computeIndicator('fractals', fx);
  const n = fx.close.length;
  for (const m of r.markers) {
    assert.ok(m.i + 2 <= n - 1 && m.confirmedAt === m.i + 2);
    const arr = m.kind === 'high' ? fx.high : fx.low;
    for (const k of [-2, -1, 1, 2]) assert.ok(m.kind === 'high' ? arr[m.i] > arr[m.i + k] : arr[m.i] < arr[m.i + k]);
  }
  // a fractal on the second-to-last bar must not appear
  const hs = [1, 2, 5, 2, 1, 2, 9, 3];
  const b = { time: Float64Array.from(hs, (_, i) => i * 60), open: Float64Array.from(hs), high: Float64Array.from(hs), low: Float64Array.from(hs, (h) => h - 0.5), close: Float64Array.from(hs), volume: Float64Array.from(hs, () => 1) };
  const ms = computeIndicator('fractals', b).markers.filter((m) => m.kind === 'high');
  assert.deepEqual(ms.map((m) => m.i), [2]);
});

test('Swings: markers + causal step lines', () => {
  const r = computeIndicator('swings', fx, { left: 3, right: 3 });
  for (const m of r.markers) assert.equal(m.confirmedAt, m.i + 3);
  const h = r.markers.filter((m) => m.kind === 'high')[0];
  const prevH = r.markers.filter((m) => m.kind === 'high' && m.confirmedAt < h.confirmedAt);
  assert.equal(prevH.length, 0);
  assert.ok(Number.isNaN(r.plots.lastHigh[h.confirmedAt - 1]));
  assert.equal(r.plots.lastHigh[h.confirmedAt], h.price);
});

test('ZigZag: alternating pivots, deviation respected, confirmed after pivot', () => {
  const r = computeIndicator('zigzag', fx, { deviation: 1, depth: 5 });
  const piv = r.markers.filter((m) => !m.provisional);
  assert.ok(piv.length > 3);
  for (let k = 1; k < piv.length; k++) {
    assert.notEqual(piv[k].kind, piv[k - 1].kind);
    assert.ok(piv[k].i > piv[k - 1].i);
    assert.ok(Math.abs(piv[k].price - piv[k - 1].price) / piv[k - 1].price >= 0.01 - 1e-12);
    assert.ok(piv[k].confirmedAt >= piv[k].i);
  }
  assert.ok(INDICATORS.zigzag.repaint.length > 10);
  // confirmed pivots on a prefix are a prefix of the full set
  const k = 400, pr = computeIndicator('zigzag', sliceBars(fx, k), { deviation: 1, depth: 5 }).markers.filter((m) => !m.provisional);
  assert.deepEqual(pr, piv.filter((m) => m.confirmedAt < k));
});

test('Linear regression curve equals lib.linreg; channel only on last N bars', () => {
  const r = computeIndicator('linreg', fx, { length: 50 }).plots;
  closeArr(r.curve, lib.linreg(fx.close, 50, 0), 0);
  const n = fx.close.length;
  assert.ok(Number.isNaN(r.chMid[n - 51]) && !Number.isNaN(r.chMid[n - 50]));
  close(r.chMid[n - 1], r.curve[n - 1], 1e-9);
});

test('Correlation needs compare symbol', () => {
  const r = computeIndicator('correl', fx);
  assert.equal(r.error, 'needs compare symbol');
  assert.ok(r.plots.corr.every(Number.isNaN));
  const comp = Float64Array.from(fx.close, (c) => 3 * c + 7);
  const ok = computeIndicator('correl', fx, {}, { compare: comp }).plots.corr;
  close(ok[100], 1);
});

test('Volume profile conserves volume, POC inside value area', () => {
  const r = computeIndicator('vp', fx, { range: 'All' });
  const tot = r.profile.rows.reduce((s, x) => s + x.up + x.down, 0);
  close(tot, fx.volume.reduce((s, v) => s + v, 0), 1e-9);
  assert.equal(r.profile.rows.length, 24);
  assert.ok(r.profile.val <= r.profile.poc && r.profile.poc <= r.profile.vah);
  const va = r.profile.rows.filter((x) => x.lo >= r.profile.val - 1e-9 && x.hi <= r.profile.vah + 1e-9).reduce((s, x) => s + x.up + x.down, 0);
  assert.ok(va / tot >= 0.7 - 1e-9);
  const vis = computeIndicator('vp', fx, {}, { visibleRange: { from: 100, to: 199 } });
  assert.equal(vis.profile.from, 100); assert.equal(vis.profile.to, 199);
});

test('Up/Down Volume is labelled as a candle approximation', () => {
  const def = INDICATORS.updownvol;
  assert.ok(def.name.includes('(candle approximation)'));
  assert.ok(/NOT true bid\/ask order-flow delta/.test(def.notes));
  const b = barsFromCloses([10, 11, 10, 10], { volume: [5, 7, 3, 4] });
  const r = computeIndicator('updownvol', b, { reset: 'Never' }).plots;
  assert.deepEqual(Array.from(r.delta), [0, 7, -3, 0]);
  assert.deepEqual(Array.from(r.cum), [0, 7, 4, 4]);
});

test('Volume columns coloured by candle direction', () => {
  const r = computeIndicator('vol', fx);
  const upC = r.colors.volume[Array.from(fx.close).findIndex((c, j) => c >= fx.open[j])];
  const dnC = r.colors.volume[Array.from(fx.close).findIndex((c, j) => c < fx.open[j])];
  assert.notEqual(upC, dnC);
  for (let i = 0; i < fx.close.length; i++) assert.equal(r.colors.volume[i], fx.close[i] >= fx.open[i] ? upC : dnC);
});

test('every def is well formed and computes without throwing', () => {
  const groups = new Set(['Moving averages', 'Momentum', 'Trend', 'Volatility', 'Volume', 'Other']);
  for (const [id, def] of Object.entries(INDICATORS)) {
    assert.equal(def.id, id);
    assert.ok(groups.has(def.group), id);
    assert.equal(typeof def.overlay, 'boolean');
    for (const inp of def.inputs) assert.ok(['int', 'float', 'source', 'bool', 'select', 'color'].includes(inp.type), id);
    const r = computeIndicator(id, fx, {}, { compare: fx.open });
    for (const pl of def.plots) {
      assert.ok(r.plots[pl.key] instanceof Float64Array, `${id}.${pl.key}`);
      assert.equal(r.plots[pl.key].length, fx.close.length);
    }
    for (const f of def.fills || []) assert.ok(r.plots[f.from] && r.plots[f.to], `${id} fill`);
  }
});

// ------------------------------------------------ no look-ahead
const sameNum = (a, b) => (Number.isNaN(a) && Number.isNaN(b)) || a === b;

test('no look-ahead: prefix computation equals full computation (all non-repaint outputs)', () => {
  const full = syntheticBars({ n: 520, seed: 99 });
  const r = rng(5);
  const compare = Float64Array.from(full.close, (c) => c * (1 + (r() - 0.5) * 0.01));
  for (const [id, def] of Object.entries(INDICATORS)) {
    if (id === 'vp') continue; // whole-range profile, documented repaint
    const skip = new Set(def.repaintKeys || []);
    const F = computeIndicator(id, full, {}, { compare });
    for (const k of [1, 2, 30, 77, 260, 519]) {
      const P = computeIndicator(id, sliceBars(full, k), {}, { compare: compare.subarray(0, k) });
      for (const key of Object.keys(F.plots)) {
        if (skip.has(key)) continue;
        for (let i = 0; i < k; i++) {
          assert.ok(sameNum(P.plots[key][i], F.plots[key][i]), `${id}.${key}[${i}] prefix ${k}: ${P.plots[key][i]} vs ${F.plots[key][i]}`);
        }
      }
      for (const key of Object.keys(F.colors || {})) {
        for (let i = 0; i < k; i++) assert.equal(P.colors[key][i], F.colors[key][i], `${id} color ${key}[${i}]`);
      }
      if (F.markers) {
        const fm = F.markers.filter((m) => !m.provisional && (m.confirmedAt ?? m.i) < k);
        const pm = P.markers.filter((m) => !m.provisional);
        assert.deepEqual(pm, fm, `${id} markers prefix ${k}`);
      }
    }
  }
});
