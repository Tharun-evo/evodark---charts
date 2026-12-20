// Options math tests. All numbers are hand-made test inputs (textbook values), not market data.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  normCdf, bsPrice, black76, bsGreeks, impliedVol, ivToDecimal, payoffAtExpiry, payoffToday, netPremium, analyze,
  presetLegs, maxPain, yearsToExpiry, intrinsic,
} from '../../web/js/quant/options-math.js';

const near = (a, b, tol = 1e-4, msg = '') => assert.ok(Math.abs(a - b) <= tol, `${msg} expected ${b}, got ${a}`);

test('normal CDF reference values', () => {
  near(normCdf(0), 0.5, 1e-7);
  near(normCdf(1.96), 0.9750021, 2e-7);
  near(normCdf(-1), 0.1586553, 2e-7);
});

test('Black-Scholes textbook price (Hull: S=42 K=40 r=10% sigma=20% T=0.5)', () => {
  near(bsPrice('CE', 42, 40, 0.5, 0.1, 0.2), 4.7594, 1e-3);
  near(bsPrice('PE', 42, 40, 0.5, 0.1, 0.2), 0.8086, 1e-3);
});

test('put-call parity holds for BS and Black-76', () => {
  const S = 100, K = 95, T = 0.3, r = 0.065, s = 0.25;
  near(bsPrice('CE', S, K, T, r, s) - bsPrice('PE', S, K, T, r, s), S - K * Math.exp(-r * T), 1e-9);
  const F = 101;
  near(black76('CE', F, K, T, r, s) - black76('PE', F, K, T, r, s), Math.exp(-r * T) * (F - K), 1e-9);
});

test('expiry and zero-vol limits equal intrinsic', () => {
  assert.equal(bsPrice('CE', 110, 100, 0, 0.05, 0.2), 10);
  assert.equal(black76('PE', 90, 100, 0, 0, 0.2), 10);
  assert.equal(intrinsic('CE', 90, 100), 0);
});

test('greeks: signs and finite-difference delta', () => {
  const g = bsGreeks('CE', 100, 100, 0.25, 0.05, 0.2);
  const h = 0.01;
  const fd = (bsPrice('CE', 100 + h, 100, 0.25, 0.05, 0.2) - bsPrice('CE', 100 - h, 100, 0.25, 0.05, 0.2)) / (2 * h);
  near(g.delta, fd, 1e-5);
  assert.ok(g.gamma > 0 && g.vega > 0 && g.theta < 0);
  const p = bsGreeks('PE', 100, 100, 0.25, 0.05, 0.2);
  near(g.delta - p.delta, 1, 1e-9);
});

test('implied vol round-trips', () => {
  const px = bsPrice('PE', 100, 105, 0.2, 0.05, 0.31);
  near(impliedVol('PE', px, 100, 105, 0.2, 0.05), 0.31, 1e-5);
  assert.equal(impliedVol('CE', 0, 100, 100, 0.2), null);
  assert.equal(ivToDecimal(14.5), 0.145);
  assert.equal(ivToDecimal(0.2), 0.2);
  assert.equal(ivToDecimal(null), null);
});

test('long call: unlimited profit, loss = premium, one breakeven', () => {
  const legs = [{ side: 'BUY', type: 'CE', strike: 100, lots: 1, premium: 5 }];
  const a = analyze(legs, 50);
  assert.equal(a.unlimitedProfit, true);
  assert.equal(a.maxProfit, null);
  near(a.maxLoss, -250);
  assert.deepEqual(a.breakevens.map(x => +x.toFixed(6)), [105]);
  near(a.netPremium, -250);
  near(payoffAtExpiry(legs, 120, 50), 750);
});

test('short call: unlimited loss', () => {
  const a = analyze([{ side: 'SELL', type: 'CE', strike: 100, lots: 2, premium: 4 }], 25);
  assert.equal(a.unlimitedLoss, true);
  assert.equal(a.maxLoss, null);
  near(a.maxProfit, 200);
  near(a.breakevens[0], 104);
});

test('long put: bounded profit at S=0', () => {
  const a = analyze([{ side: 'BUY', type: 'PE', strike: 100, lots: 1, premium: 3 }], 1);
  near(a.maxProfit, 97);
  near(a.maxLoss, -3);
  near(a.breakevens[0], 97);
  near(a.riskReward, 97 / 3);
});

test('bull call spread: capped both ways', () => {
  const legs = [{ side: 'BUY', type: 'CE', strike: 100, lots: 1, premium: 6 }, { side: 'SELL', type: 'CE', strike: 110, lots: 1, premium: 2 }];
  const a = analyze(legs, 1);
  near(a.maxProfit, 6); near(a.maxLoss, -4); near(a.breakevens[0], 104);
  assert.equal(a.breakevens.length, 1);
  near(a.riskReward, 1.5);
});

test('long straddle: two breakevens', () => {
  const legs = [{ side: 'BUY', type: 'CE', strike: 100, lots: 1, premium: 5 }, { side: 'BUY', type: 'PE', strike: 100, lots: 1, premium: 4 }];
  const a = analyze(legs, 1);
  assert.deepEqual(a.breakevens.map(x => +x.toFixed(6)), [91, 109]);
  assert.equal(a.unlimitedProfit, true);
  near(a.maxLoss, -9);
});

test('iron condor: credit, capped risk', () => {
  const legs = [
    { side: 'BUY', type: 'PE', strike: 80, lots: 1, premium: 1 }, { side: 'SELL', type: 'PE', strike: 90, lots: 1, premium: 3 },
    { side: 'SELL', type: 'CE', strike: 110, lots: 1, premium: 3 }, { side: 'BUY', type: 'CE', strike: 120, lots: 1, premium: 1 },
  ];
  const a = analyze(legs, 1);
  near(a.netPremium, 4); near(a.maxProfit, 4); near(a.maxLoss, -6);
  assert.deepEqual(a.breakevens.map(x => +x.toFixed(6)), [86, 114]);
});

test('payoffToday: converges to expiry payoff as T -> 0, null without IV', () => {
  const legs = [{ side: 'BUY', type: 'CE', strike: 100, lots: 1, premium: 5, iv: 20 }];
  near(payoffToday(legs, 120, 1, { T: 1e-9 }), payoffAtExpiry(legs, 120, 1), 1e-6);
  assert.ok(payoffToday(legs, 100, 1, { T: 0.1 }) > payoffAtExpiry(legs, 100, 1));
  assert.equal(payoffToday([{ ...legs[0], iv: null }], 100, 1, { T: 0.1 }), null);
});

test('presets and helpers', () => {
  const ks = [90, 95, 100, 105, 110];
  assert.deepEqual(presetLegs('bull_call_spread', ks, 100).map(l => [l.side, l.type, l.strike]), [['BUY', 'CE', 100], ['SELL', 'CE', 105]]);
  assert.equal(presetLegs('iron_condor', ks, 100).length, 4);
  assert.deepEqual(presetLegs('butterfly', ks, 100).map(l => l.lots), [1, 2, 1]);
  near(netPremium([{ side: 'SELL', type: 'PE', strike: 100, lots: 1, premium: 2 }], 10), 20);
  assert.equal(maxPain([{ strike: 90, ceOI: 0, peOI: 100 }, { strike: 100, ceOI: 50, peOI: 50 }, { strike: 110, ceOI: 100, peOI: 0 }]), 100);
  const now = Date.UTC(2026, 0, 1, 10, 0, 0);
  near(yearsToExpiry('2026-01-02', now), 1 / 365, 1e-9);
  assert.equal(yearsToExpiry('2025-12-01', now), 0);
});
