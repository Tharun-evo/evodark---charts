// Pure helpers for the news & events row (no DOM): map an event time to a bar index (also into the future
// area), group items per bar, cluster by pixel distance, count today's news, and the replay cut-off.
// Used by events-overlay.js and tested in tests/js/events.test.mjs.

const IST = 19800, OPEN = 9 * 3600 + 15 * 60, SESSION = 375 * 60;   // NSE cash session 09:15-15:30 IST
export const istDay = t => Math.floor((t + IST) / 86400);
const isWeekday = d => { const w = (d + 4) % 7; return w !== 0 && w !== 6; };   // day 0 = Thu 1 Jan 1970
function weekdaysBetween(d0, d1) { let n = 0; for (let d = d0 + 1; d <= d1; d++) if (isWeekday(d)) n++; return n; }   // (d0, d1]

/** Bar index for time t on bar times T (sorted). null when t is before the data. Items between bars on a new
 *  day go to that day's first bar (pre-open news, ex-dates); after-close items stay on that day's last bar. */
export function barIndex(T, t, tfSec) {
  const n = T.length;
  if (!n || t < T[0]) return null;
  const last = T[n - 1];
  if (t >= last + tfSec) return futureIndex(T, t, tfSec);
  let lo = 0, hi = n - 1;                                     // last i with T[i] <= t
  while (lo < hi) { const m = (lo + hi + 1) >> 1; if (T[m] <= t) lo = m; else hi = m - 1; }
  let i = lo;
  if (tfSec <= 86400 && i + 1 < n && istDay(T[i]) !== istDay(t) && istDay(T[i + 1]) === istDay(t)) i++;
  return i;
}

/** Index in the future area: trading days (Mon-Fri) for daily bars, session bars for intraday, plain tf steps above. */
export function futureIndex(T, t, tfSec) {
  const n = T.length, last = T[n - 1];
  if (tfSec > 86400) return n - 1 + Math.max(1, Math.round((t - last) / tfSec));
  const d0 = istDay(last), d1 = istDay(t);
  if (tfSec === 86400) return n - 1 + Math.max(1, weekdaysBetween(d0, d1));
  const perDay = Math.ceil(SESSION / tfSec);
  const tod = s => ((s + IST) % 86400) - OPEN;
  if (d1 === d0) return n - 1 + Math.max(1, Math.floor((tod(t) - tod(last)) / tfSec));
  const leftToday = Math.max(0, perDay - 1 - Math.floor(Math.max(0, tod(last)) / tfSec));
  const days = weekdaysBetween(d0, d1);
  const inDay = Math.min(perDay - 1, Math.max(0, Math.floor(tod(t) / tfSec)));
  return n - 1 + leftToday + Math.max(0, days - 1) * perDay + 1 + inDay;
}

/** Latest time a viewer may see in replay (end of the cut bar); Infinity when not replaying. */
export function replayLimit(T, tfSec, replayCut) {
  if (replayCut == null || !T.length) return Infinity;
  return T[Math.min(replayCut, T.length - 1)] + tfSec;
}

/** [{i, items}] sorted by index; items newest first. Each item needs .t; items after `limit` are dropped. */
export function groupByBar(items, T, tfSec, limit = Infinity) {
  const by = new Map();
  for (const it of items) {
    if (!(it.t <= limit)) continue;
    const i = barIndex(T, it.t, tfSec);
    if (i == null) continue;
    if (!by.has(i)) by.set(i, []);
    by.get(i).push(it);
  }
  return [...by.entries()].sort((a, b) => a[0] - b[0]).map(([i, its]) => ({ i, items: its.sort((a, b) => b.t - a.t) }));
}

/** Merge neighbouring groups whose icons would overlap (x in pixels, gap minimum). */
export function cluster(groups, xOf, gap = 18) {
  const out = [];
  for (const g of groups) {
    const x = xOf(g.i), prev = out[out.length - 1];
    if (prev && x - prev.x < gap) { prev.items = prev.items.concat(g.items).sort((a, b) => b.t - a.t); prev.i1 = g.i; }
    else out.push({ x, i: g.i, i1: g.i, items: g.items.slice() });
  }
  return out;
}

/** News items on the IST day of `now` up to `now` (replay-safe when now = replay limit). */
export function todayNews(news, now) {
  const d = istDay(now);
  return news.filter(n => n.t <= now && istDay(n.t) === d);
}

export const KIND = {
  earnings: { L: 'E', label: 'Results', color: '#2962ff' }, dividend: { L: 'D', label: 'Dividend', color: '#00897b' },
  split: { L: 'S', label: 'Split', color: '#f57c00' }, bonus: { L: 'B', label: 'Bonus', color: '#8e44ad' },
  rights: { L: 'R', label: 'Rights issue', color: '#6d4c41' }, buyback: { L: 'BB', label: 'Buyback', color: '#3f51b5' },
  agm: { L: 'A', label: 'AGM', color: '#546e7a' }, board: { L: 'M', label: 'Board meeting', color: '#546e7a' },
  demerger: { L: 'X', label: 'Demerger', color: '#546e7a' }, action: { L: 'X', label: 'Corporate action', color: '#546e7a' },
  news: { L: 'N', label: 'News', color: '#787b86' },
};
export const SENT = { positive: '#089981', negative: '#f23645', neutral: '#787b86' };
const ORDER = ['earnings', 'bonus', 'split', 'dividend', 'buyback', 'rights', 'demerger', 'agm', 'board', 'action'];

/** Glyph for a cluster: the most important event kind, else N coloured by the news sentiment mix. */
export function glyph(items) {
  const ev = items.filter(x => x.kind && x.kind !== 'news' && x.kind !== 'filing' && KIND[x.kind]);
  if (ev.length) {
    const k = ORDER.find(k => ev.some(e => e.kind === k)) || ev[0].kind;
    return { L: KIND[k].L, color: KIND[k].color, upcoming: ev.every(e => e.upcoming), count: items.length };
  }
  const pos = items.some(x => x.sentiment === 'positive'), neg = items.some(x => x.sentiment === 'negative');
  return { L: 'N', color: pos && !neg ? SENT.positive : neg && !pos ? SENT.negative : SENT.neutral, upcoming: false, count: items.length };
}
