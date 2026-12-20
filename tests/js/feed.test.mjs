// Regression: a previous symbol's ticks must never be written into the current symbol's candles.
import test from 'node:test';
import assert from 'node:assert/strict';
import { Feed, bucket } from '../../web/js/app/feed.js';
import { live } from '../../web/js/app/api.js';

function setup(key, exch = 'NSE') {
  const f = new Feed();
  f.ins = { key, exch }; f.key = key; f.tf = '1m'; f.tfSec = 60;
  const t0 = bucket(Date.now() / 1000, '1m', exch);
  f.bars = { time: [t0], open: [25900], high: [25910], low: [25890], close: [25900], volume: [0] };
  return f;
}

test('tick of another instrument is ignored', () => {
  const f = setup('NSE:99926000');
  f.onTick({ key: 'NSE:236', ltp: 2625.5, t: Date.now() / 1000, vol: 5000000 });
  assert.equal(f.bars.low[0], 25890);
  assert.equal(f.bars.volume[0], 0);
});

test('detach removes every listener the feed registered', () => {
  const f = setup('NSE:236');
  const offA = live.on('tick:NSE:236', () => {});
  f._subs = [{ key: 'NSE:236', off: offA }];
  f.detach();
  assert.equal(live._h['tick:NSE:236']?.size || 0, 0);
});
