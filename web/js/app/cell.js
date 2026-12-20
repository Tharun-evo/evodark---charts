// One chart cell: Chart + Feed + DrawingManager, loading state, lazy history, live bars.
import { Chart } from '../core/chart.js';
import { Feed, tfSeconds } from './feed.js';
import { DrawingManager } from '../drawings/manager.js';
import { INDICATORS, computeIndicator } from '../indicators/registry.js';
import { Emitter, esc } from '../core/util.js';
import { get } from './api.js';
import { TradingOverlay } from './trading-overlay.js';
import { EventsOverlay } from './events-overlay.js';

export class Cell extends Emitter {
  constructor(app, el, idx, state = {}) {
    super();
    this.app = app; this.el = el; this.idx = idx; this.id = state.id || ('cell' + idx);
    el.innerHTML = '<div class="chart-host"></div><div class="cell-loading hidden">Loading…</div>';
    this.host = el.querySelector('.chart-host'); this.loadingEl = el.querySelector('.cell-loading');
    this.chart = new Chart(this.host, { id: this.id, settings: Object.assign({ theme: app.theme }, state.settings || {}) });
    this.chart.computeFn = (def, bars, inputs, ctx) => def.calc ? (INDICATORS[def.id] === def ? computeIndicator(def.id, bars, inputs, ctx) : def.calc(bars, inputs, ctx)) : null;
    this.feed = new Feed();
    this.drawings = new DrawingManager(this.chart, app.drawingStore);
    this.drawings.cellId = this.id;
    this.trading = new TradingOverlay(this.chart, this, app.tradingActions?.() || {});   // paper positions / orders / executions
    this.events = new EventsOverlay(this.chart, this);   // news & corporate events row + headlines badge
    this.ins = null; this.tf = state.tf || '1D';
    this._pendingIndicators = state.indicators || [];
    this._pendingCompares = state.compares || [];
    this.feed.on('loading', v => this.loadingEl.classList.toggle('hidden', !v));
    this.feed.on('reconciled', () => { this.chart._needRebuild = true; this.chart.invalidate(); });
    this.feed.on('bar', b => { this.chart.upsertBar(b); this.emit('bar', b); app.emit('bar', this, b); });
    this.feed.on('tick', t => {
      this.chart.live = t.bid && t.ask ? { bid: t.bid, ask: t.ask, ltp: t.ltp } : t.depth ? { bid: t.depth.buy?.[0]?.price, ask: t.depth.sell?.[0]?.price, ltp: t.ltp } : this.chart.live;
      this.chart.invalidate();
      if (t.close) this.chart.meta.prevClose = t.close;
      app.emit('tick', this, t);
    });
    this.feed.on('data', (bars, fresh, added) => {
      if (fresh) { this.chart.setData(bars, { tf: this.tf, tfSec: tfSeconds(this.tf), instrument: this.ins, reset: true }); this.showNote(this.feed.info?.note); }
      else { this.chart.view.end += added || 0; this.chart.setData(bars, {}); }
      this.emit('bars'); app.emit('bars', this);
    });
    this.chart.on('viewport', vr => { if (vr.from < 40 && this.chart.replayCut == null) this.feed.loadMore(); });
    this.chart.on('focus', () => app.setActive(this));
    this.chart.on('legend', (act, id) => app.onLegend(this, act, id));
    this.chart.on('contextmenu', (h, e) => app.chartMenu(this, h, e));
    this.chart.on('click', (h, e) => app.onChartClick(this, h, e));
    this.chart.on('dblclick', () => app.dialogs.chartSettings(this));
    this.chart.on('change', () => app.dirty(this));
    this.chart.on('crosshair', c => app.syncCrosshair(this, c));
    this.chart.on('plus', (price, e) => app.plusMenu(this, price, e));
    this.chart.on('alertline', (act, a, price, p0) => app.onAlertLine(this, act, a, price, p0));
    this.chart.on('viewport', vr => app.syncTime(this, vr));
    this.drawings.on('commit', () => { app.onDrawCommit(this); app.dirty(this, true); });
    this.drawings.on('edit', d => app.dialogs.drawingSettings(this, d));
    this.drawings.on('edittext', d => app.dialogs.drawingText(this, d));
    this.drawings.on('select', d => app.emit('drawingselect', this, d));
    this.drawings.on('tool', t => app.emit('tool', t));
  }

  async setSymbol(insOrKey, tf = this.tf) {
    const req = this._req = (this._req || 0) + 1;            // only the latest request may change this chart
    let ins = insOrKey;
    if (typeof insOrKey === 'string') ins = await get('/api/instruments/get?key=' + encodeURIComponent(insOrKey));
    if (req !== this._req) return;                            // a newer symbol/interval was requested meanwhile
    this.ins = ins; this.tf = tf;
    this.el.querySelector('.cell-error')?.remove();
    this.chart.meta.instrument = ins; this.chart.meta.source = null;
    this.events.load(ins);                                   // on demand; server caches news 5 min, events 6 h
    if (this.chart.replayCut != null) this.chart.setReplay(null);
    try {
      for (let attempt = 0; ; attempt++) {
        try { await this.feed.load(ins, tf); break; }
        catch (e) {
          // Angel One rate limit is shared with other apps on the same account: wait and retry quietly
          if (e.status !== 429 || attempt >= 5 || req !== this._req) throw e;
          this.loadingEl.textContent = `Angel One is busy (rate limit), retrying in ${2 * (attempt + 1)} s…`; this.loadingEl.classList.remove('hidden');
          await new Promise(r => setTimeout(r, 2000 * (attempt + 1)));
        }
      }
      this.loadingEl.textContent = 'Loading…';
      if (req !== this._req) return;
      this.chart.meta.source = ins.exch === 'FX' ? this.feed.info?.source || null : null;   // forex: name the data source in the legend
      if (this._pendingIndicators) { const p = this._pendingIndicators; this._pendingIndicators = null; for (const x of p) this.app.restoreIndicator(this, x); }
      if (this._pendingCompares?.length) { const p = this._pendingCompares; this._pendingCompares = null; for (const c of p) this.app.addCompare(this, c.key, c.color); }
      for (const c of this.chart.compares.slice()) this.app.addCompare(this, c.key, c.color, true);
    } catch (e) {
      if (req !== this._req) return;                          // an older request failed after a newer one started
      this.loadingEl.classList.add('hidden');
      const box = document.createElement('div'); box.className = 'cell-error';
      box.innerHTML = `<b>Could not load ${esc(ins.display)} ${esc(tf)}</b><p class="muted">${esc(e.message)}</p><button class="btn sm">Retry</button>`;
      box.querySelector('button').onclick = () => this.setSymbol(ins, tf);
      this.el.append(box);
      this.chart.setData({ time: [], open: [], high: [], low: [], close: [], volume: [] }, { tf, tfSec: tfSeconds(tf), instrument: ins, reset: true });
    }
    this.emit('symbol'); this.app.emit('symbol', this);
  }
  setTf(tf) { return this.setSymbol(this.ins, tf); }
  /** Small honest data-source note on the chart (seconds charts: "Seconds history recorded from live ticks since ..."). */
  showNote(text) {
    let el = this.el.querySelector('.cell-note');
    if (!text) { el?.remove(); return; }
    if (!el) { el = document.createElement('div'); el.className = 'cell-note'; this.el.append(el); }
    el.textContent = text; el.title = 'Angel One has no historical seconds data: this server records every live tick it receives and builds seconds candles from them';
  }

  getState() {
    const s = this.chart.getState();
    return { id: this.id, key: this.ins?.key, tf: this.tf, settings: s.settings, indicators: s.indicators, compares: s.compares, panes: s.panes };
  }
  destroy() { this.feed.detach(); this.drawings.destroy(); this.events.destroy(); this.chart.destroy(); }
}
