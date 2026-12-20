// Chart assistant: answers chart questions with OBJECTIVE calculations on the active chart's real bars
// (web/js/quant/analysis.js). No language model is called. Each answer separates "Calculated" facts from an
// "Interpretation (probabilistic, not advice)". A keyword router maps free text to the analyzers.
import { h, put, sel, numIn, fmt, QI } from '../../quant/ui.js';
import { trend, supportResistance, divergences, breakouts, marketStructure, patternMatch, riskReward, chartPatterns, trendlines, routeQuestion, parseIndicatorReadme, findIndicators, ANALYZERS } from '../../quant/analysis.js';
import { toF64Bars } from '../../quant/rules.js';
import { rowsToBars } from '../../quant/mtf.js';

let README_ROWS = null;
async function readmeRows() {
  if (README_ROWS) return README_ROWS;
  const r = await fetch(new URL('../../indicators/README.md', import.meta.url));
  if (!r.ok) throw new Error(`README not available (HTTP ${r.status})`);
  README_ROWS = parseIndicatorReadme(await r.text());
  return README_ROWS;
}

export default {
  id: 'ai',
  title: 'Chart assistant',
  area: 'right',
  icon: QI.ai,
  mount(el, app) {
    el.classList.add('ai-root');
    const head = h('div', { class: 'ai-head muted' });
    const q = h('input', { class: 'input ai-q', placeholder: 'Ask about this chart, e.g. "support levels", "any RSI divergence?"', onkeydown: (e) => { if (e.key === 'Enter') ask(); } });
    const out = h('div', { class: 'ai-out' });
    const chips = h('div', { class: 'ai-chips' }, Object.entries(ANALYZERS).map(([k, a]) => h('button', { class: 'chip ai-chip', text: a.label, onclick: () => runKeys([k], a.label) })));
    el.append(
      head,
      h('div', { class: 'row ai-ask' }, q, h('button', { class: 'btn primary sm', text: 'Ask', onclick: () => ask() })),
      chips,
      h('div', { class: 'ai-note muted', text: 'No AI language model is called. Answers are fixed-rule calculations on the bars loaded on the active chart. Nothing here is investment advice and nothing is guaranteed.' }),
      out,
    );

    const cell = () => app.active();
    const barsOf = (c) => (c?.feed?.bars?.time?.length ? toF64Bars(c.feed.bars) : null);
    const goto = (t) => app.active()?.chart?.goToTime?.(t);

    function renderHead() {
      const c = cell();
      const n = c?.feed?.bars?.time?.length || 0;
      head.textContent = c ? `${c.ins?.display || c.ins?.symbol || ''} · ${c.tf} · ${n} bars` : 'No active chart';
    }

    function section(title, calculated, interpretation, extra) {
      return h('div', { class: 'card ai-card' },
        h('div', { class: 'ai-title', text: title }),
        h('div', { class: 'ai-sub', text: 'Calculated' }),
        h('ul', { class: 'ai-list' }, calculated.map((x) => h('li', {}, x))),
        interpretation ? [h('div', { class: 'ai-sub', text: 'Interpretation (probabilistic, not advice)' }), h('div', { class: 'ai-interp', text: interpretation })] : null,
        extra || null);
    }
    const na = (title, why) => h('div', { class: 'card ai-card' }, h('div', { class: 'ai-title', text: title }), h('div', { class: 'muted', text: `Not available: ${why}` }));
    const timeLink = (t, label) => h('a', { class: 'ai-link', href: '#', text: label || fmt.dt(t), onclick: (e) => { e.preventDefault(); goto(t); } });

    function ask() {
      const text = q.value.trim();
      if (!text) return;
      runKeys(routeQuestion(text), text);
    }

    async function runKeys(keys, label) {
      renderHead();
      const c = cell(), b = barsOf(c);
      put(out, h('div', { class: 'ai-asked muted', text: `Q: ${label} -> ${keys.map((k) => ANALYZERS[k]?.label || k).join(', ')}` }));
      if (!b) { out.append(na('Chart data', 'no bars are loaded on the active chart.')); return; }
      for (const k of keys) {
        try { out.append(await analyzers[k](c, b, label)); } catch (e) { out.append(na(ANALYZERS[k]?.label || k, e.message || String(e))); }
      }
    }

    // ---------------------------------------------------------------- analyzers -> DOM
    const analyzers = {
      trend(c, b) {
        const t = trend(b);
        if (!t.available) return na('Trend', t.reason);
        return section('Trend', [
          `Close ${fmt.px(t.close)}; EMA 20 ${fmt.px(t.ema20)}, EMA 50 ${fmt.px(t.ema50)}, EMA 200 ${Number.isFinite(t.ema200) ? fmt.px(t.ema200) : 'n/a (fewer than 200 bars)'}`,
          `EMA alignment: ${t.alignment}`,
          `ADX(14) ${fmt.num(t.adx, 1)} (${t.strength}); +DI ${fmt.num(t.plusDI, 1)}, -DI ${fmt.num(t.minusDI, 1)}`,
          `Confirmed swings (5/5): ${t.swingHighs}, ${t.swingLows}`,
        ], `Rule-based bias: ${t.bias} (score ${t.score} from EMA alignment, swing sequence and DI). Trends can reverse at any bar; this describes the past ${t.bars} bars only.`);
      },
      sr(c, b) {
        const r = supportResistance(b);
        if (!r.available) return na('Support and resistance', r.reason);
        const lv = r.levels.map((l) => h('span', {}, `${l.type} ${fmt.px(l.level)} · ${l.touches} touch${l.touches > 1 ? 'es' : ''} · ${fmt.pct(l.distancePct)} from close · last `, timeLink(l.lastTime)));
        const calc = [...lv, r.poc ? `Volume profile POC ${fmt.px(r.poc.price)} (value area ${fmt.px(r.poc.val)} - ${fmt.px(r.poc.vah)}) over the last ${r.poc.bars} bars` : r.pocNote, `Clustering tolerance ${fmt.px(r.tolerance)} (0.5 x ATR 14) over the last ${r.lookbackBars} bars`];
        const near = r.levels.slice().sort((x, y) => Math.abs(x.distancePct) - Math.abs(y.distancePct))[0];
        return section('Support and resistance candidates', calc.length ? calc : ['No confirmed pivots found'], near ? `Nearest candidate: ${near.type} at ${fmt.px(near.level)}. Levels with more touches have been respected more often in this data; they can break without warning.` : null);
      },
      divergence(c, b) {
        const d = divergences(b).slice(0, 5);
        if (!d.length) return section('RSI divergence', ['No divergence between the last confirmed swing pairs (RSI 14, pivots 5/5, gap 3-60 bars).'], null);
        return section('RSI divergence', d.map((x) => h('span', {}, `${x.type}: price ${fmt.px(x.price1)} -> ${fmt.px(x.price2)}, RSI ${fmt.num(x.rsi1, 1)} -> ${fmt.num(x.rsi2, 1)} · bars `, timeLink(x.t1), ' and ', timeLink(x.t2), ` · confirmed ${x.barsAgo} bar(s) ago`)),
          'Divergence means momentum did not confirm the latest price swing. It is known only after the second swing is confirmed (5 bars later) and often fails in strong trends.');
      },
      breakout(c, b) {
        const x = breakouts(b, { length: 20, volLength: 20, scan: 10 });
        if (!x.length) return section('Breakout candidates', ['No close beyond the prior 20-bar high/low in the last 10 bars.'], null);
        return section('Breakout candidates', x.map((v) => h('span', {}, `${v.dir === 'up' ? 'Close above' : 'Close below'} the prior 20-bar ${v.dir === 'up' ? 'high' : 'low'} ${fmt.px(v.level)} at `, timeLink(v.time), ` (close ${fmt.px(v.close)}) · volume ${v.volumeConfirmed == null ? 'n/a (no volume data)' : v.volumeConfirmed ? 'above' : 'not above'} its 20-bar average`)),
          'A range break with above-average volume is a common breakout definition; many breakouts fail and return into the range.');
      },
      structure(c, b) {
        const m = marketStructure(b);
        const ev = m.events.slice(-6).reverse();
        return section('Market structure', [
          `Current structure bias: ${m.bias}`,
          m.lastSwingHigh ? `Last confirmed swing high ${fmt.px(m.lastSwingHigh.price)}${m.lastSwingHigh.broken ? ' (broken)' : ''}` : 'No confirmed swing high',
          m.lastSwingLow ? `Last confirmed swing low ${fmt.px(m.lastSwingLow.price)}${m.lastSwingLow.broken ? ' (broken)' : ''}` : 'No confirmed swing low',
          ...ev.map((e) => h('span', {}, `${e.kind} ${e.dir} through ${fmt.px(e.level)} at `, timeLink(e.time))),
        ], 'BOS = close through the last confirmed swing in the direction of the current structure; CHoCH = first close through it against the structure. Swings need 5 bars on each side, so events lag.');
      },
      async mtf(c) {
        const tfs = [...new Set(['1D', '1H', c.tf])].filter((t) => !/s$/.test(t));
        const rows = [];
        for (const tf of tfs) {
          try {
            const bars = tf === c.tf ? toF64Bars(c.feed.bars) : rowsToBars((await app.api.get(`/api/history?key=${encodeURIComponent(c.ins.key)}&tf=${tf}`)).bars || []);
            const t = trend(bars);
            rows.push(t.available ? `${tf}: ${t.bias} · EMA ${t.alignment} · ADX ${fmt.num(t.adx, 1)} · ${t.swingHighs}/${t.swingLows}` : `${tf}: ${t.reason}`);
          } catch (e) { rows.push(`${tf}: not available (${e.message || e})`); }
        }
        return section('Multi-timeframe comparison', rows, 'When the timeframes agree, the trend is more consistent across horizons; disagreement often means a pullback or a range on the lower timeframe.');
      },
      async explain(c, b, text) {
        const rows = await readmeRows();
        const hits = findIndicators(rows, text || '');
        if (!hits.length) return section('Indicator explanations', [`Ask about a specific indicator by name (e.g. "explain supertrend"). Available: ${rows.map((r) => r.id).join(', ')}`], null);
        return section('Indicator explanations', hits.slice(0, 4).map((r) => h('span', {}, h('b', { text: `${r.name} (${r.id}): ` }), r.formula, h('span', { class: 'muted', text: ` · Repaint/confirmation: ${r.repaint}` }))), null);
      },
      analogues(c, b) {
        const r = patternMatch(b, { window: 30, horizon: 10, top: 5, pool: 30 });
        if (!r.available) return na('Historical pattern matching', r.reason);
        const d = r.distribution;
        return section('Historical pattern matching', [
          `Compared the z-normalised last ${r.window} closes with ${r.candidates} earlier windows (correlation); outcomes = return over the next ${r.horizon} bars, all ending before the current window.`,
          ...r.top.map((m) => h('span', {}, `corr ${fmt.num(m.corr, 3)} · window ending `, timeLink(m.endTime), ` · next ${r.horizon} bars: `, h('span', { class: m.forwardReturnPct >= 0 ? 'up' : 'down', text: fmt.pct(m.forwardReturnPct) }))),
          `Best ${d.count} matches: median ${fmt.pct(d.median)}, mean ${fmt.pct(d.mean)}, middle half ${fmt.pct(d.q25)} to ${fmt.pct(d.q75)}, range ${fmt.pct(d.min)} to ${fmt.pct(d.max)}, ${fmt.num(d.pctPositive, 0)}% positive`,
        ], r.note);
      },
      rr(c, b) {
        const px = b.close[b.close.length - 1];
        const entry = numIn(px.toFixed(2)), stop = numIn((px * 0.98).toFixed(2)), target = numIn((px * 1.04).toFixed(2)), qty = numIn(c.ins?.lot && c.ins.type !== 'EQ' ? c.ins.lot : 1);
        const seg = sel([['EQ_INTRADAY', 'Equity intraday'], ['EQ_DELIVERY', 'Equity delivery'], ['FUT', 'Futures'], ['OPT', 'Options']], c.ins?.type === 'FUT' ? 'FUT' : c.ins?.type === 'OPT' ? 'OPT' : 'EQ_INTRADAY');
        const res = h('div', { class: 'ai-rr-out' });
        const calc = () => {
          const r = riskReward({ entry: entry.value, stop: stop.value, target: target.value, qty: qty.value, segment: seg.value });
          if (!r.ok) return put(res, h('div', { class: 'down', text: r.error }));
          put(res, h('ul', { class: 'ai-list' },
            h('li', { text: `${r.side}: risk ${fmt.px(r.riskPerUnit)} (${fmt.num(r.riskPct, 2)}%) per unit, reward ${fmt.px(r.rewardPerUnit)} (${fmt.num(r.rewardPct, 2)}%), reward:risk ${fmt.num(r.rMultiple, 2)}` }),
            h('li', { text: `Break-even win rate before costs: ${fmt.num(r.breakevenWinRatePct, 1)}%` }),
            r.qty ? h('li', { text: `Qty ${r.qty}: if target ${fmt.inr(r.netIfTarget, 2)} net (charges ${fmt.inr(r.chargesIfTarget, 2)}); if stop ${fmt.inr(r.netIfStop, 2)} net (charges ${fmt.inr(r.chargesIfStop, 2)}); net reward:risk ${r.netRMultiple == null ? '-' : fmt.num(r.netRMultiple, 2)}` }) : null));
        };
        for (const i of [entry, stop, target, qty, seg]) i.addEventListener('input', calc);
        const lab = (t, i) => h('label', { class: 'ai-field' }, h('span', { class: 'muted', text: t }), i);
        const box = h('div', { class: 'ai-rr' }, lab('Entry', entry), lab('Stop', stop), lab('Target', target), lab('Qty', qty), lab('Segment', seg));
        calc();
        return section('Risk / reward calculator', [`Prefilled with the last close ${fmt.px(px)}; edit the fields.`], null, h('div', {}, box, res));
      },
      patterns(c, b) {
        const r = chartPatterns(b);
        if (!r.available) return na('Chart patterns', r.reason);
        if (!r.patterns.length) return section('Chart patterns', ['No double top/bottom or triangle in the last 250 bars by these rules (confirmed pivots 5/5, tolerance 0.6 x ATR, depth >= 1.5 x ATR).'], null);
        return section('Chart patterns', r.patterns.slice(0, 5).map((p) => p.type.startsWith('double')
          ? h('span', {}, `${p.type}: ${fmt.px(p.p1.price)} and ${fmt.px(p.p2.price)} (`, timeLink(b.time[p.p1.i]), ', ', timeLink(b.time[p.p2.i]), `), neckline ${fmt.px(p.neckline)}, ${p.status}`)
          : h('span', {}, `${p.type}: upper line now ${fmt.px(p.upperNow)}, lower ${fmt.px(p.lowerNow)}, ${p.status}`)),
        'Pattern rules are mechanical approximations of what a chartist might draw; their follow-through is far from certain.');
      },
      trendlines(c, b) {
        const r = trendlines(b);
        if (!r.available) return na('Trendlines', r.reason);
        if (!r.lines.length) return section('Trendlines', ['No line touches 3 or more confirmed pivots (3/3) without a close beyond it.'], null);
        const draw = h('button', { class: 'btn sm', text: 'Draw candidates on chart', onclick: () => drawLines(r.lines) });
        return section('Trendlines', r.lines.map((l) => `${l.kind}: ${l.touches} touches, now at ${fmt.px(l.nowPrice)} (${fmt.pct(l.distancePct)} from close), slope ${fmt.num(l.slope, 4)} per bar`),
          'Lines through more pivots have held more often in this data; a close through a line is often treated as a signal but can be a false break.', draw);
      },
    };

    function drawLines(lines) {
      const c = cell();
      const store = c?.chart?.drawings?.store || c?.drawings?.store;
      if (!store) return app.toast('Drawings are not available on this chart', 'warn');
      for (const l of lines) {
        store.add({ id: 'ai' + Math.random().toString(36).slice(2, 9), tool: 'trend', symbol: c.ins.key, pts: l.pts.map((p) => ({ t: p.t, p: p.p })), style: { color: l.kind === 'support' ? '#1fbf8f' : '#f0485b', width: 1, dash: 'solid', extendR: true }, locked: false, hidden: false });
      }
      c.drawings?.emit?.('commit');
      c.chart?.invalidate?.();
      app.toast(`${lines.length} trendline(s) drawn`, 'ok');
    }

    const offs = [app.on?.('symbol', () => renderHead()), app.on?.('active', () => renderHead())].filter(Boolean);
    renderHead();
    return {
      show() { renderHead(); if (!out.childElementCount && barsOf(cell())) runKeys(['trend', 'sr'], 'Overview'); },
      hide() {},
      destroy() { offs.forEach((f) => f()); },
    };
  },
};
