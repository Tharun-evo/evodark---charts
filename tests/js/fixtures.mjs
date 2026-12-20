// TEST FIXTURES ONLY - synthetic, seeded random-walk bars. NOT real market data.

/** mulberry32 seeded PRNG -> [0,1). */
export function rng(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const IST = 19800;

/**
 * Synthetic intraday bars: weekdays only, 09:15-15:30 IST sessions,
 * `minutes`-minute bars, starting on the IST date given (YYYY-MM-DD).
 */
export function syntheticBars({ n = 600, seed = 42, start = '2026-01-19', minutes = 15, price = 1000, vol = 0.004 } = {}) {
  const r = rng(seed);
  const time = new Float64Array(n), open = new Float64Array(n), high = new Float64Array(n),
    low = new Float64Array(n), close = new Float64Array(n), volume = new Float64Array(n);
  const perDay = Math.floor((6 * 60 + 15) / minutes);
  let day = Date.parse(start + 'T00:00:00Z') / 1000; // IST midnight expressed as if UTC
  let slot = 0;
  let last = price;
  for (let i = 0; i < n; i++) {
    for (;;) {
      const dow = new Date(day * 1000).getUTCDay();
      if (dow !== 0 && dow !== 6 && slot < perDay) break;
      if (slot >= perDay || dow === 0 || dow === 6) { day += 86400; slot = 0; }
    }
    time[i] = day - IST + 9 * 3600 + 15 * 60 + slot * minutes * 60;
    slot++;
    const o = last * (1 + (r() - 0.5) * vol * 0.3);
    const c = o * (1 + (r() - 0.5) * vol * 2);
    const h = Math.max(o, c) * (1 + r() * vol);
    const l = Math.min(o, c) * (1 - r() * vol);
    open[i] = round2(o); close[i] = round2(c); high[i] = round2(Math.max(h, o, c)); low[i] = round2(Math.min(l, o, c));
    high[i] = Math.max(high[i], open[i], close[i]); low[i] = Math.min(low[i], open[i], close[i]);
    volume[i] = Math.round(1000 + r() * 9000);
    last = close[i];
  }
  return { time, open, high, low, close, volume };
}

const round2 = (x) => Math.round(x * 100) / 100;

/** Bars from plain close prices (open = previous close, high/low = max/min). Test helper. */
export function barsFromCloses(closes, { t0 = 1767225600, step = 60, volume = 100 } = {}) {
  const n = closes.length;
  const b = { time: new Float64Array(n), open: new Float64Array(n), high: new Float64Array(n), low: new Float64Array(n), close: new Float64Array(n), volume: new Float64Array(n) };
  for (let i = 0; i < n; i++) {
    const o = i ? closes[i - 1] : closes[0];
    b.time[i] = t0 + i * step; b.open[i] = o; b.close[i] = closes[i];
    b.high[i] = Math.max(o, closes[i]); b.low[i] = Math.min(o, closes[i]);
    b.volume[i] = typeof volume === 'number' ? volume : volume[i];
  }
  return b;
}

export function sliceBars(bars, k) {
  const out = {};
  for (const key of ['time', 'open', 'high', 'low', 'close', 'volume']) out[key] = bars[key].subarray(0, k);
  return out;
}
