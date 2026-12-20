// JS mirror of server/charges.py (FY2025-26 statutory rates + typical discount-broker tariff).
const R = {
  brokerage_flat: 20, brokerage_pct: { EQ_INTRADAY: 0.0003, EQ_DELIVERY: 0, FUT: 0.0003, OPT: null, CUR_FUT: 0.0003, CUR_OPT: null, COM_FUT: 0.0003, COM_OPT: null },
  stt: { EQ_INTRADAY: [0, 0.00025], EQ_DELIVERY: [0.001, 0.001], FUT: [0, 0.0002], OPT: [0, 0.001], CUR_FUT: [0, 0], CUR_OPT: [0, 0], COM_FUT: [0, 0.0001], COM_OPT: [0, 0.0005] },
  exch: { EQ_INTRADAY: 0.0000297, EQ_DELIVERY: 0.0000297, FUT: 0.0000173, OPT: 0.0003503, CUR_FUT: 0.0000035, CUR_OPT: 0.000311, COM_FUT: 0.000021, COM_OPT: 0.000418 }, sebi: 0.000001,
  stamp: { EQ_INTRADAY: 0.00003, EQ_DELIVERY: 0.00015, FUT: 0.00002, OPT: 0.00003, CUR_FUT: 0.000001, CUR_OPT: 0.000001, COM_FUT: 0.00002, COM_OPT: 0.00003 }, gst: 0.18, dp: 15.93,
};
const r2 = x => Math.round(x * 100) / 100;
export function segmentFor(type, product, exch) {
  if (exch === 'BINANCE' || exch === 'KRAKEN') return 'CRYPTO_FEE';
  if (exch === 'MT5' || exch === 'FX' || type === 'INDEX') return 'NO_FEE';
  if (exch === 'CDS') return type === 'OPT' ? 'CUR_OPT' : 'CUR_FUT';
  if (exch === 'MCX') return type === 'OPT' ? 'COM_OPT' : 'COM_FUT';
  return type === 'OPT' ? 'OPT' : type === 'FUT' ? 'FUT' : product === 'CNC' ? 'EQ_DELIVERY' : 'EQ_INTRADAY';
}
export function leg(side, qty, price, seg, mult = 1) {
  const t = Math.abs(qty) * price * (mult || 1);
  if (seg === 'CRYPTO_FEE' || seg === 'NO_FEE') { const f = seg === 'CRYPTO_FEE' ? t * 0.001 : 0; return { turnover: r2(t), brokerage: Math.round(f * 1e4) / 1e4, stt: 0, exchange: 0, sebi: 0, stamp: 0, gst: 0, dp: 0, total: Math.round(f * 1e4) / 1e4 }; }
  const pct = R.brokerage_pct[seg];
  const brk = pct == null ? R.brokerage_flat : pct === 0 ? 0 : Math.min(R.brokerage_flat, t * pct);
  const stt = t * R.stt[seg][side === 'BUY' ? 0 : 1], ex = t * R.exch[seg], sebi = t * R.sebi, stamp = side === 'BUY' ? t * R.stamp[seg] : 0;
  const gst = (brk + ex + sebi) * R.gst, dp = seg === 'EQ_DELIVERY' && side === 'SELL' ? R.dp : 0;
  return { turnover: r2(t), brokerage: r2(brk), stt: r2(stt), exchange: r2(ex), sebi: Math.round(sebi * 1e4) / 1e4, stamp: r2(stamp), gst: r2(gst), dp, total: r2(brk + stt + ex + sebi + stamp + gst + dp) };
}
