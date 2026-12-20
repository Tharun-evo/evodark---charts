// Chart-assistant analysis tests. All bars are SYNTHETIC hand-built or seeded fixtures, never real data.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { pivots, divergences, trend, supportResistance, breakouts, marketStructure, patternMatch, riskReward, chartPatterns, trendlines, routeQuestion, parseIndicatorReadme, findIndicators } from '../../web/js/quant/analysis.js';
import { roundTrip } from '../../web/js/quant/charges.js';
import { barsFromCloses, syntheticBars, sliceBars } from './fixtures.mjs';
import { readFileSync } from 'node:fs';

const ramp = (a, b, k) => Array.from({ length: k }, (_, i) => a + ((b - a) * (i + 1)) / k);

test('pivot is only reported once `right` bars have closed after it (confirmation delay)', () => {
  const closes = [...ramp(1, 10, 10), ...ramp(10, 5, 10)]; // peak close 10 at index 9
  closes.unshift(0.5);                                       // peak now at index 10
  const b = barsFromCloses(closes);
  const right = 3;
  const full = pivots(b, 3, right).filter((p) => p.kind === 'high');
  assert.equal(full.length, 1);
  assert.equal(full[0].i, 10);
  assert.equal(full[0].confirmedAt, 10 + right);
  assert.equal(pivots(sliceBars(b, 10 + right), 3, right).filter((p) => p.kind === 'high').length, 0, 'not known before bar i+right exists');
  assert.equal(pivots(sliceBars(b, 10 + right + 1), 3, right).filter((p) => p.kind === 'high').length, 1);
});

test('bullish regular RSI divergence on a constructed fixture (lower price low, higher RSI low)', () => {
  const closes = [
    ...Array.from({ length: 25 }, (_, i) => 100 + (i % 2 ? 0.3 : -0.3)),
    ...ramp(100, 80, 5),    // fast drop -> deeply oversold RSI, low #1 at 80
    ...ramp(80, 92, 8),     // bounce
    ...ramp(92, 79, 16),    // slow grind to a slightly lower low #2 at 79
    ...ramp(79, 90, 10),    // bounce confirms the low
  ];
  const b = barsFromCloses(closes);
  const lows = pivots(b, 5, 5).filter((p) => p.kind === 'low');
  const i1 = 29, i2 = 29 + 8 + 16;
  assert.ok(lows.some((p) => p.i === i1), 'first low pivot');
  assert.ok(lows.some((p) => p.i === i2), 'second low pivot');
  const d = divergences(b, { rsiLength: 14, left: 5, right: 5 });
  const bull = d.find((x) => x.type === 'bullish regular');
  assert.ok(bull, `found ${JSON.stringify(d.map((x) => x.type))}`);
  assert.equal(bull.i1, i1); assert.equal(bull.i2, i2);
  assert.ok(bull.price2 < bull.price1 && bull.rsi2 > bull.rsi1);
  assert.equal(bull.confirmedAt, i2 + 5);
  // not reported before the second low is confirmed
  assert.ok(!divergences(sliceBars(b, i2 + 5), { left: 5, right: 5 }).some((x) => x.i2 === i2));
});

test('bearish regular divergence mirrored', () => {
  const closes = [
    ...Array.from({ length: 25 }, (_, i) => 100 + (i % 2 ? 0.3 : -0.3)),
    ...ramp(100, 120, 5), ...ramp(120, 108, 8), ...ramp(108, 121, 16), ...ramp(121, 110, 10),
  ];
  const d = divergences(barsFromCloses(closes), { left: 5, right: 5 });
  assert.ok(d.some((x) => x.type === 'bearish regular' && x.price2 > x.price1 && x.rsi2 < x.rsi1));
});

test('trend, levels, structure, breakouts and patterns run on synthetic data and are causal-safe', () => {
  const b = syntheticBars({ n: 800, seed: 9, minutes: 15 });
  const t = trend(b);
  assert.ok(t.available && ['uptrend', 'downtrend', 'sideways / mixed'].includes(t.bias));
  const sr = supportResistance(b);
  assert.ok(sr.available && sr.levels.length > 0 && sr.poc);
  for (const l of sr.levels) assert.ok(l.touches >= 1);
  const ms = marketStructure(b);
  for (const e of ms.events) assert.ok(e.i > e.swingI + 4, 'break only after the swing was confirmed');
  const bo = breakouts(b, { scan: 200 });
  for (const x of bo) assert.ok(x.dir === 'up' ? x.close > x.level : x.close < x.level);
  assert.ok(chartPatterns(b).available);
  const tl = trendlines(b);
  for (const l of tl.lines) assert.ok(l.touches >= 3);
});

test('pattern matching excludes overlapping windows and reports a distribution', () => {
  const b = syntheticBars({ n: 1500, seed: 4 });
  const r = patternMatch(b, { window: 30, horizon: 10, top: 5, pool: 30 });
  assert.ok(r.available);
  assert.equal(r.top.length, 5);
  for (const m of r.top) assert.ok(m.endIndex + 10 <= 1500 - 30 - 1, 'outcome window ends before the current window');
  const ends = r.top.map((m) => m.endIndex);
  for (let x = 0; x < ends.length; x++) for (let y = x + 1; y < ends.length; y++) assert.ok(Math.abs(ends[x] - ends[y]) >= 30);
  assert.ok(r.distribution.count >= 5 && r.distribution.min <= r.distribution.median && r.distribution.median <= r.distribution.max);
  assert.match(r.note, /not predictive/);
});

test('risk/reward calculator uses charges.js', () => {
  const r = riskReward({ entry: 100, stop: 95, target: 115, qty: 100, segment: 'EQ_DELIVERY' });
  assert.equal(r.side, 'long');
  assert.equal(r.rMultiple, 3);
  assert.equal(r.netIfTarget, roundTrip(100, 100, 115, 'EQ_DELIVERY').net);
  assert.equal(r.netIfStop, roundTrip(100, 100, 95, 'EQ_DELIVERY').net);
  assert.equal(riskReward({ entry: 100, stop: 105, target: 110 }).ok, false);
  assert.equal(riskReward({ entry: 100, stop: 104, target: 90 }).side, 'short');
});

test('question routing and README indicator lookup', () => {
  assert.deepEqual(routeQuestion('Is there an RSI divergence?'), ['divergence']);
  assert.ok(routeQuestion('where is support and resistance').includes('sr'));
  assert.deepEqual(routeQuestion('draw trendlines'), ['trendlines']);
  assert.deepEqual(routeQuestion('hello'), ['trend', 'sr']);
  const rows = parseIndicatorReadme(readFileSync(new URL('../../web/js/indicators/README.md', import.meta.url), 'utf8'));
  assert.ok(rows.length >= 35);
  assert.ok(findIndicators(rows, 'what is the supertrend').some((r) => r.id === 'supertrend'));
});
