// News & corporate events on the chart: a row of small lettered icons just above the time axis (E results,
// D dividend, S split, B bonus, R rights, BB buyback, A AGM, M board meeting, N news coloured by the rule-based
// sentiment), a "N news today" badge at the bottom-left of the pane and a headlines popover
// (Company / Events / Sector & market). Data: GET /api/events (server/events.py). Original implementation.
// Hooks: chart.events = this; chart.render() calls render(c), chart._move() calls hover(h), chart._down() pointerDown(h).
// Replay: nothing after the replay bar is drawn or listed (no look-ahead).
import { get } from './api.js';
import { esc } from '../core/util.js';
import { FONT } from '../core/chart.js';
import { groupByBar, cluster, todayNews, replayLimit, glyph, KIND, SENT } from './events-math.js';

const TIME_H = 28, R = 8, ROW_OFF = 12;
const NEWS_SVG = '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"><path d="M2.5 3.5h9v9h-8a1 1 0 0 1-1-1z"/><path d="M11.5 6h2v5.5a1 1 0 0 1-2 0"/><path d="M4.5 5.5h5M4.5 8h5M4.5 10.5h3"/></svg>';
const LINK_SVG = '<svg viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"><path d="M9 3h4v4M13 3L7.5 8.5M11 9.5V13H3V5h3.5"/></svg>';
const SENT_LABEL = { positive: 'Positive', negative: 'Negative', neutral: 'Neutral' };
const fmtIST = new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short', year: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
const fmtDayIST = new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short', year: 'numeric' });
const when = (it) => it.kind && KIND[it.kind] && it.kind !== 'news' ? fmtDayIST.format(it.t * 1000) : fmtIST.format(it.t * 1000) + ' IST';
const safeUrl = u => /^https?:\/\//i.test(u || '') ? u : null;

export class EventsOverlay {
  constructor(chart, cell) {
    this.chart = chart; this.cell = cell; chart.events = this;
    this.data = null; this.key = null; this._req = 0; this._want = null; this._hits = []; this._hoverC = null; this._t = 0;
    this.badge = document.createElement('button'); this.badge.className = 'ev-badge hidden'; this.badge.type = 'button';
    this.badge.title = 'Headlines for this stock';
    this.badge.addEventListener('pointerdown', e => e.stopPropagation());
    this.badge.addEventListener('click', e => { e.stopPropagation(); this.openList(this.badge); });
    this.tip = document.createElement('div'); this.tip.className = 'ev-tip hidden';
    chart.el.append(this.badge, this.tip);
    chart.top.addEventListener('pointerleave', () => this._hideTip());
  }

  get enabled() { return this.chart.settings.newsEvents !== false; }

  /** Called by the cell when a symbol opens. Fetch only while the setting is on (on demand, server-cached). */
  load(ins) {
    this._want = ins; this.close();
    if (!ins || (ins.key === this.key && Date.now() - this._t < 300000)) { this.chart.invalidate(); return; }   // same stock, fresh enough
    this.data = null; this.key = null; this._hits = [];
    if (!this.enabled) { this._sync(); return; }
    const req = ++this._req, key = ins.key;
    this.key = key; this._t = Date.now();
    get('/api/events?key=' + encodeURIComponent(key)).then(d => {
      if (req !== this._req) return;
      this.data = d; this.chart.invalidate();
    }).catch(() => { if (req === this._req) { this.key = null; this.data = null; this.chart.invalidate(); } });
  }

  _items(limit) {
    const d = this.data; if (!d) return { news: [], events: [] };
    return { news: (d.news || []).filter(x => x.t <= limit).map(x => ({ ...x, kind: 'news' })), events: (d.events || []).filter(x => x.t <= limit) };
  }
  _limit() { const ch = this.chart, T = ch.disp?.time || ch.bars.time; return replayLimit(T, ch.meta.tfSec || 86400, ch.replayCut); }

  // ---------------------------------------------------------------- canvas row (chart.render hook)
  render(c) {
    const ch = this.chart;
    if (this.enabled && this._want && this.key !== this._want.key && !this.data) this.load(this._want);   // toggled back on
    this._hits = [];
    if (!this.enabled || !this.data || !ch.n || ch.disp?.synthetic) { this._sync(); return; }
    const T = ch.disp.time, tf = ch.meta.tfSec || 86400, lim = this._limit();
    const { news, events } = this._items(lim);
    const groups = groupByBar(news.concat(events), T, tf, lim);
    const x0 = ch.plotX0, x1 = ch.plotX0 + ch.plotW, y = ch.H - TIME_H - ROW_OFF, th = ch.theme;
    const vis = groups.filter(g => { const x = ch.xOf(g.i); return x >= x0 + R && x <= x1 - R; });
    const cl = cluster(vis, i => ch.xOf(i), 2 * R + 2);
    c.save();
    c.beginPath(); c.rect(x0, y - R - 6, ch.plotW, 2 * R + 12); c.clip();
    c.textAlign = 'center'; c.textBaseline = 'middle';
    for (const g of cl) {
      const gl = glyph(g.items), hov = this._hoverC && this._hoverC.i === g.i;
      c.beginPath(); c.arc(g.x, y, hov ? R + 1 : R, 0, Math.PI * 2);
      if (gl.upcoming) { c.fillStyle = th.bg; c.fill(); c.setLineDash([2, 2]); c.strokeStyle = gl.color; c.lineWidth = 1.5; c.stroke(); c.setLineDash([]); c.fillStyle = gl.color; }
      else { c.fillStyle = gl.color; c.fill(); c.strokeStyle = th.bg; c.lineWidth = 1.5; c.stroke(); c.fillStyle = '#fff'; }
      c.font = `700 ${gl.L.length > 1 ? 8 : 10}px ${FONT}`; c.fillText(gl.L, g.x, y + 0.5);
      if (gl.count > 1) {
        const txt = gl.count > 99 ? '99+' : String(gl.count); c.font = `600 8px ${FONT}`;
        const w = Math.max(10, c.measureText(txt).width + 5), bx = g.x + R - 2, by = y - R;
        c.fillStyle = th.textStrong; c.beginPath(); c.roundRect ? c.roundRect(bx - w / 2, by - 5, w, 10, 5) : c.rect(bx - w / 2, by - 5, w, 10); c.fill();
        c.fillStyle = th.bg; c.fillText(txt, bx, by + 0.5);
      }
      this._hits.push(g);
    }
    c.restore();
    this._sync(news, lim);
  }

  /** Badge text and position: "<icon> 5 news today" at the bottom-left of the chart pane. */
  _sync(news, lim) {
    const ch = this.chart, b = this.badge;
    if (!this.enabled || !this.data || !(this.data.news || []).length) { b.classList.add('hidden'); return; }
    const now = lim === Infinity ? Date.now() / 1000 : lim;
    const k = todayNews(news || [], now).length;
    const html = `${NEWS_SVG}<span>${k} news today</span>`;
    if (b._html !== html) { b.innerHTML = html; b._html = html; }
    b.style.left = (ch.plotX0 + 8) + 'px'; b.style.bottom = (TIME_H + ROW_OFF + R + 8) + 'px';
    b.classList.remove('hidden');
  }

  _at(h) {
    if (!this._hits.length || h.area !== 'plot') return null;
    const tool = this.chart.drawings?.tool;
    if (tool && !['cursor', 'cross', 'dot'].includes(tool)) return null;   // a drawing tool is active: clicks place points
    const y = this.chart.H - TIME_H - ROW_OFF;
    if (Math.abs(h.y - y) > R + 3) return null;
    let best = null, bd = R + 3;
    for (const g of this._hits) { const d = Math.abs(g.x - h.x); if (d <= bd) { bd = d; best = g; } }
    return best;
  }

  /** chart._move hook: true when the pointer is over an icon (cursor becomes a pointer). */
  hover(h) {
    const g = this.enabled ? this._at(h) : null;
    if (g !== this._hoverC) { this._hoverC = g; this.chart.invalidate(); }
    if (!g) { this._hideTip(); return false; }
    this._showTip(g); return true;
  }

  /** chart._down hook: a click on an icon opens the source link (one item) or the list for that bar. */
  pointerDown(h, e) {
    const g = this.enabled ? this._at(h) : null;
    if (!g) return false;
    this._hideTip();
    const one = g.items.length === 1 && safeUrl(g.items[0].url);
    if (one) window.open(one, '_blank', 'noopener');
    else this.openList(null, g, e);
    return true;
  }

  _row(it, opts = {}) {
    const k = it.kind && KIND[it.kind] && it.kind !== 'news' ? KIND[it.kind] : null;
    const col = k ? k.color : SENT[it.sentiment] || SENT.neutral;
    const url = safeUrl(it.url);
    const chips = [it.upcoming ? '<span class="ev-chip upc">Upcoming</span>' : '', it.tag ? `<span class="ev-chip">${esc(it.tag)}</span>` : '',
      it.sentiment ? `<span class="ev-chip s-${esc(it.sentiment)}">${SENT_LABEL[it.sentiment] || ''}</span>` : ''].join('');
    const line = opts.effect && it.effect ? `<div class="ev-mean"><b>How it can affect ${esc(opts.sym)}:</b> ${esc(it.effect)}</div>`
      : it.meaning ? `<div class="ev-mean"><b>What this can mean:</b> ${esc(it.meaning)}</div>` : it.detail ? `<div class="ev-mean">${esc(it.detail)}</div>` : '';
    return `<div class="ev-item"><span class="ev-dot" style="background:${col}">${esc(k ? k.L : 'N')}</span><div class="ev-body">
      <div class="ev-meta"><span>${esc(when(it))}</span><span class="muted">${esc(it.source || '')}</span>${chips}</div>
      <div class="ev-title">${url && !opts.noLink ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(it.title)} ${LINK_SVG}</a>` : esc(it.title)}</div>${line}</div></div>`;
  }

  _showTip(g) {
    const t = this.tip, ch = this.chart, items = g.items.slice(0, 5);
    const sig = g.i + ':' + g.items.length;
    if (t._sig !== sig) {
      t.innerHTML = items.map(it => this._row(it, { noLink: true, effect: false })).join('')
        + (g.items.length > 5 ? `<div class="ev-more">+${g.items.length - 5} more: click to open the list</div>` : `<div class="ev-more">${g.items.length === 1 && safeUrl(g.items[0].url) ? 'Click to open the source' : 'Click to open the list'}</div>`);
      t._sig = sig;
    }
    t.classList.remove('hidden');
    const w = t.offsetWidth, hgt = t.offsetHeight;
    t.style.left = Math.max(4, Math.min(ch.W - w - 4, g.x - w / 2)) + 'px';
    t.style.top = Math.max(4, ch.H - TIME_H - ROW_OFF - R - 8 - hgt) + 'px';
  }
  _hideTip() { this.tip.classList.add('hidden'); this.tip._sig = null; if (this._hoverC) { this._hoverC = null; this.chart.invalidate(); } }

  // ---------------------------------------------------------------- headlines popover
  close() { this.pop?.remove(); this.pop = null; document.removeEventListener('pointerdown', this._outside, true); document.removeEventListener('keydown', this._esc, true); }

  openList(anchor, group, ev) {
    this.close();
    const d = this.data; if (!d) return;
    const lim = this._limit(), { news, events } = this._items(lim), sym = d.symbol || this.cell?.ins?.display || '';
    const sec = d.sector, secItems = (sec?.items || []).filter(x => x.t <= lim);
    const pop = this.pop = document.createElement('div'); pop.className = 'pop ev-pop';
    let tab = group ? 'bar' : 'company';
    const upcoming = events.filter(e => e.upcoming).sort((a, b) => a.t - b.t), past = events.filter(e => !e.upcoming).sort((a, b) => b.t - a.t);
    const tabs = [...(group ? [['bar', `This bar (${group.items.length})`]] : []), ['company', `${sym} news (${news.length})`], ['events', `Events (${events.length})`], ['sector', 'Sector & market']];
    const empty = t => `<div class="ev-empty muted">${esc(t)}</div>`;
    const body = () => {
      if (tab === 'bar') return group.items.map(it => this._row(it)).join('');
      if (tab === 'company') return news.length ? news.sort((a, b) => b.t - a.t).map(it => this._row(it)).join('') : empty(d.unsupported || 'No headlines found for this stock in the sources.');
      if (tab === 'events') return (upcoming.length ? '<div class="mh">Upcoming</div>' + upcoming.map(it => this._row(it)).join('') : '')
        + (past.length ? '<div class="mh">Past</div>' + past.map(it => this._row(it)).join('') : '') || empty('No corporate events from NSE for this symbol.');
      if (!sec) return empty(d.unsupported || 'No sector news.');
      return `<div class="ev-sec muted">${esc(sec.label)}${sec.industry ? ' · NSE industry: ' + esc(sec.industry) : ''} · last 7 days</div>`
        + (secItems.length ? secItems.map(it => this._row(it, { effect: true, sym })).join('') : empty('No sector or market headlines found.'));
    };
    const errs = (d.errors || []).map(e => `${e.source}: ${e.message}`).join(' · ');
    const draw = () => {
      pop.innerHTML = `<div class="ev-tabs">${tabs.map(([k, l]) => `<button class="ev-tab${k === tab ? ' on' : ''}" data-t="${k}">${esc(l)}</button>`).join('')}</div>
        <div class="ev-list">${body()}</div>
        <div class="ev-foot muted">${esc(d.note || '')} Sources: ${esc((d.sources || []).join(', ') || 'none')}.${errs ? ' <span class="ev-err">Unavailable: ' + esc(errs) + '</span>' : ''}${lim !== Infinity ? ' Replay: items after the replay bar are hidden.' : ''}</div>`;
    };
    draw();
    pop.addEventListener('click', e => { const b = e.target.closest('.ev-tab'); if (b) { tab = b.dataset.t; draw(); } });
    pop.addEventListener('pointerdown', e => e.stopPropagation());
    pop.addEventListener('wheel', e => e.stopPropagation(), { passive: true });
    document.body.append(pop);
    const r = anchor ? anchor.getBoundingClientRect() : { left: ev?.clientX ?? 100, top: ev?.clientY ?? 100, bottom: ev?.clientY ?? 100 };
    const w = pop.offsetWidth, hgt = pop.offsetHeight;
    pop.style.left = Math.max(6, Math.min(innerWidth - w - 6, r.left - (anchor ? 0 : w / 2))) + 'px';
    pop.style.top = Math.max(6, Math.min(innerHeight - hgt - 6, r.top - hgt - 6)) + 'px';
    this._outside = e => { if (!pop.contains(e.target) && e.target !== this.badge && !this.badge.contains(e.target)) this.close(); };
    this._esc = e => { if (e.key === 'Escape') this.close(); };
    setTimeout(() => { document.addEventListener('pointerdown', this._outside, true); document.addEventListener('keydown', this._esc, true); });
  }

  destroy() { this.close(); this.badge.remove(); this.tip.remove(); this.chart.events = null; }
}
