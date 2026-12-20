// News & events row maths (web/js/app/events-math.js). Bar times are SYNTHETIC: NSE-session 5-minute and daily
// timestamps built here, not market data.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { barIndex, futureIndex, groupByBar, cluster, todayNews, replayLimit, glyph, istDay, SENT } from '../../web/js/app/events-math.js';

const IST = 19800;
const at = (y, mo, d, h = 0, mi = 0) => Date.UTC(y, mo - 1, d, h, mi) / 1000 - IST;    // IST wall time -> unix seconds
function intraday(days, tf = 300) {                       // [[y,mo,d], ...] -> 09:15..15:25 bars
  const T = [];
  for (const [y, mo, d] of days) for (let t = at(y, mo, d, 9, 15); t < at(y, mo, d, 15, 30); t += tf) T.push(t);
  return T;
}
const daily = days => days.map(([y, mo, d]) => at(y, mo, d));     // daily bars stamped 00:00 IST

test('intraday: news maps to its 5-minute bar; pre-open goes to the first bar, after-close stays on the last', () => {
  const T = intraday([[2026, 11, 24], [2026, 11, 25]]);
  const per = T.length / 2;                                   // 75 bars a day
  assert.equal(per, 75);
  assert.equal(barIndex(T, at(2026, 11, 24, 10, 3), 300), 9);        // 10:00 bar
  assert.equal(barIndex(T, at(2026, 11, 24, 18, 35), 300), per - 1); // evening filing -> 15:25 bar of that day
  assert.equal(barIndex(T, at(2026, 11, 25, 8, 0), 300), per);       // pre-open -> 09:15 next day
  assert.equal(barIndex(T, at(2026, 11, 25, 9, 15), 300), per);
  assert.equal(barIndex(T, at(2026, 11, 20, 9, 15), 300), null);     // before the data
});

test('daily: an event at 09:15 IST lands on its date bar; weekend news on the Friday bar', () => {
  const T = daily([[2026, 11, 19], [2026, 11, 20], [2026, 11, 23], [2026, 11, 24]]);
  assert.equal(barIndex(T, at(2026, 11, 20, 9, 15), 86400), 1);
  assert.equal(barIndex(T, at(2026, 11, 22, 12, 0), 86400), 1);       // Sunday
  assert.equal(barIndex(T, at(2026, 11, 23, 7, 0), 86400), 2);
});

test('future area: trading days for daily bars, session bars for intraday', () => {
  const T = daily([[2026, 11, 25], [2026, 11, 26]]);           // Wed, Thu
  assert.equal(futureIndex(T, at(2026, 11, 27, 9, 15), 86400), 2);   // Fri = next bar
  assert.equal(futureIndex(T, at(2026, 11, 30, 9, 15), 86400), 3);   // Mon (weekend skipped)
  assert.equal(barIndex(T, at(2026, 12, 4, 9, 15), 86400), 1 + 6);   // Fri 4 Dec: 6 trading days ahead
  const I = intraday([[2026, 11, 26]]);                         // last bar 15:25 Thu
  assert.equal(barIndex(I, at(2026, 11, 27, 9, 15), 300), I.length);           // next session's first bar
  assert.equal(barIndex(I, at(2026, 11, 30, 9, 15), 300), I.length + 75);      // Monday: one full session later
  const half = intraday([[2026, 11, 26]]).filter(t => t < at(2026, 11, 26, 12, 0));   // live: last bar 11:55
  assert.equal(barIndex(half, at(2026, 11, 26, 12, 30), 300), half.length - 1 + 7);
  assert.equal(barIndex(half, at(2026, 11, 27, 9, 15), 300), half.length - 1 + (75 - 33) + 1);   // 42 bars left today (12:00-15:25), then Fri 09:15
});

test('replay hides items after the replay bar; groups are per bar, newest first', () => {
  const T = intraday([[2026, 11, 25]]);
  const items = [{ t: at(2026, 11, 25, 9, 16), title: 'a' }, { t: at(2026, 11, 25, 9, 18), title: 'b' }, { t: at(2026, 11, 25, 13, 0), title: 'late' }];
  const lim = replayLimit(T, 300, 10);                          // replay at the 10:05 bar
  assert.equal(lim, at(2026, 11, 25, 10, 10));
  const g = groupByBar(items, T, 300, lim);
  assert.equal(g.length, 1); assert.equal(g[0].i, 0); assert.deepEqual(g[0].items.map(x => x.title), ['b', 'a']);
  assert.equal(groupByBar(items, T, 300).length, 2);
  assert.equal(replayLimit(T, 300, null), Infinity);
});

test('cluster merges icons that would overlap and keeps counts', () => {
  const groups = [{ i: 1, items: [{ t: 1 }] }, { i: 2, items: [{ t: 2 }, { t: 3 }] }, { i: 10, items: [{ t: 4 }] }];
  const cl = cluster(groups, i => i * 8, 18);
  assert.equal(cl.length, 2); assert.equal(cl[0].items.length, 3); assert.equal(cl[0].items[0].t, 3);
});

test('today count uses the IST day (and the replay time when replaying)', () => {
  const news = [{ t: at(2026, 11, 26, 0, 10) }, { t: at(2026, 11, 26, 14, 0) }, { t: at(2026, 11, 25, 23, 50) }];
  assert.equal(todayNews(news, at(2026, 11, 26, 20, 0)).length, 2);
  assert.equal(todayNews(news, at(2026, 11, 26, 10, 0)).length, 1);     // replay at 10:00 sees only the 00:10 item
  assert.equal(istDay(at(2026, 11, 26, 0, 0)), istDay(at(2026, 11, 26, 23, 59)));
});

test('glyph: event letter wins, news coloured by sentiment, upcoming outlined', () => {
  assert.deepEqual(glyph([{ kind: 'dividend', upcoming: true }]), { L: 'D', color: '#00897b', upcoming: true, count: 1 });
  assert.equal(glyph([{ kind: 'news', sentiment: 'negative' }, { kind: 'earnings' }]).L, 'E');
  assert.equal(glyph([{ kind: 'news', sentiment: 'positive' }]).color, SENT.positive);
  assert.equal(glyph([{ kind: 'news', sentiment: 'negative' }]).color, SENT.negative);
  assert.equal(glyph([{ kind: 'news', sentiment: 'positive' }, { kind: 'news', sentiment: 'negative' }]).color, SENT.neutral);
  assert.equal(glyph([{ kind: 'buyback' }]).L, 'BB');
});
