// MWS Charts application shell.
import { api, get, post, put, del, live, log, logLine, ApiError } from './api.js';
import { ICON, toast, menu, modal, promptText, confirm, download, closePop } from './ui.js';
import { Cell } from './cell.js';
import { makeDialogs } from './dialogs.js';
import { DrawingStore } from '../drawings/manager.js';
import { playAlertSound } from './sound.js';
import { TOOL_GROUPS, TOOLS } from '../drawings/tools.js';
import { INDICATORS, computeIndicator } from '../indicators/registry.js';
import * as lib from '../indicators/lib.js';
import * as util from '../core/util.js';
import { Emitter, esc, debounce, fmtPrice, setTimezone } from '../core/util.js';
import { CHART_TYPES } from '../core/series.js';
import { tfSeconds, toArrays, tfLabel } from './feed.js';
const toHexColor = c => { if (!c) return '#2962ff'; if (c.startsWith('#')) return c.slice(0, 7); const m = c.match(/[\d.]+/g); return m ? '#' + m.slice(0, 3).map(x => (+x).toString(16).padStart(2, '0')).join('') : '#2962ff'; };
const tfShort = tf => { const n = parseInt(tf), u = tf.slice(-1); return u === 'm' ? n + 'm' : u === 'H' ? n + 'h' : u === 's' ? n + 's' : n === 1 ? u : n + u; };
import { PANELS } from './panels/index.js';
import { leg as chargeLeg } from './charges.js';
import { orderTypeAt, roundTick, qtyStep, fmtQty, isGlobal } from './paper-math.js';
import { scriptToIndicatorDef } from '../quant/script/interp.js';
import { Replay } from './replay.js';
import { renderLeftBar, renderFavBarEl, setHidden } from './lefttoolbar.js';
import { toolIcon } from '../drawings/icons.js';
import { scrollArrows } from './scroll-arrows.js';
const FS_EXIT = '<svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.15" stroke-linecap="round" stroke-linejoin="round"><path d="M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5"/></svg>';
const BRAND = { name: 'EVODARK' };
const brandText = () => `<span class="brand-txt"><b>${BRAND.name}</b></span>`;

import { LAYOUT_ROWS, parseLayout, layoutIcon, isLayout } from './layouts.js';
const DEFAULT_WS = { layout: '1', cells: [{ key: 'NSE:99926000', tf: '1D', settings: { type: 'candles' }, indicators: [{ def: 'ema', inputs: { length: 20 } }] }],
  sync: { symbol: false, tf: false, crosshair: true, time: false, drawings: true, range: false }, drawings: [] };

class App extends Emitter {
  constructor() {
    super();
    this.api = { get, post, put, del, api }; this.live = live; this.util = util; this.lib = lib; this.indicators = { INDICATORS, computeIndicator };
    this.cells = []; this.activeCell = null; this.theme = localStorage.getItem('mws.theme') || 'dark';
    this.prefs = {}; this.ws = null; this.wsId = null; this.undo = []; this.redo = []; this.panels = {}; this.defResolvers = [];
    this.drawingStore = new DrawingStore([]);
    this.dialogs = makeDialogs(this);
    this.toast = toast; this.modal = modal;
    document.documentElement.dataset.theme = this.theme;
    this.applyBrand();
  }
  /** Apply the EVODARK favicon. */
  applyBrand() {
    let l = document.querySelector('link[rel="icon"]'); if (!l) { l = document.createElement('link'); l.rel = 'icon'; document.head.append(l); }
    l.type = 'image/svg+xml'; l.href = '/static/img/evodark.svg';
  }
  active() { return this.activeCell; }
  charges(side, qty, price, seg) { return chargeLeg(side, qty, price, seg); }
  symbolPicker() { return this.dialogs.symbolSearch(); }
  openSymbol(k, tf) { const c = this.activeCell; if (!c) return; this._applySymbol(c, k, tf || c.tf); }
  addChartIndicator(def, inputs) { return this.addIndicator(this.activeCell, def, inputs); }
  removeChartIndicator(id) { this.activeCell?.chart.removeIndicator(id); }

  // ---------------------------------------------------------------- boot
  async boot() {
    log.on('unauth', () => { if (this.user) location.reload(); });
    const me = await get('/api/auth/me').catch(() => ({ user: null }));
    if (!me.user) return this.authScreen();
    this.user = me.user; this.me = me;
    await this.loadPrefs();
    if (this.prefs.tz) setTimezone(this.prefs.tz);
    document.getElementById('app').classList.remove('hidden');
    this.buildShell();
    live.connect();
    live.on('status', () => this.renderStatus());
    live.on('alert', m => this.onAlert(m));
    live.on('paper', m => this.onPaperEvent(m));
    // restore saved MWS Script indicators on charts without needing the script panel open
    this.defResolvers.push(id => {
      if (!String(id).startsWith('script:')) return null;
      try { const src = JSON.parse(localStorage.getItem('mws.scripts.onchart') || '{}')[id]; return src ? scriptToIndicatorDef(src, { id }) : null; } catch (_) { return null; }
    });
    const alertLines = debounce(() => this.refreshAlertLines(), 300);
    this.on('drawingselect', (cell, d) => this.drawBar(cell, d));
    this.on('tool', () => this.renderLeft());   // tool returns to the cursor after a drawing: refresh left bar + favorites bar
    this.on('symbol', c => { if (c === this.activeCell) this.renderTopSoon(); });
    this.drawingStore.on('change', () => { const c = this.activeCell, d = c?.drawings.selected(); if (!d) document.getElementById('drawbar')?.remove(); });
    this.on('symbol', alertLines); this.on('alerts', alertLines); this.on('alert', alertLines);
    this.initTrading();
    await this.loadWorkspace();
    setInterval(() => { this.renderStatus(); for (const c of this.cells) if (c.chart.meta.intraday) c.chart.invalidate(); }, 1000);
    const ds = me.data_source || {};
    if (ds.warning) toast(ds.warning + ' (Broker account tab → Connection)', 'warn', 9000);
    else if (ds.active === 'free' && !localStorage.getItem('mws.freeHint')) {
      localStorage.setItem('mws.freeHint', '1');
      toast('Using free, delayed prices (no keys needed). For live prices and F&O, add your Angel One API: Broker account tab → Connection.', 'info', 9000);
    }
    window.addEventListener('beforeunload', () => this.saveNow());
    document.addEventListener('fullscreenchange', () => { document.body.classList.toggle('is-fullscreen', !!document.fullscreenElement); this.renderTop(); });
  }

  authScreen() {
    const el = document.getElementById('auth'); el.classList.remove('hidden');
    const reset = location.hash.startsWith('#reset=') ? location.hash.slice(7) : null;
    let mode = reset ? 'reset' : 'login';
    const draw = () => {
      el.innerHTML = `<form class="auth-card" autocomplete="on"><div class="auth-brand">
        <div class="auth-bname"><b>${BRAND.name}</b></div></div>
        <h1>${{ login: 'Sign in', register: 'Create account', forgot: 'Reset password', reset: 'Choose a new password' }[mode]}</h1>
        <p>${{ login: 'Professional charts for Indian markets.', register: 'Your own account: your charts, watchlists, alerts and paper trades stay private to you.', forgot: 'We will send a reset link.', reset: 'At least 8 characters.' }[mode]}</p>
        ${mode === 'register' ? '<input class="input" name="name" placeholder="Name">' : ''}
        ${mode !== 'reset' ? '<input class="input" name="email" type="email" placeholder="Email" required autocomplete="username">' : ''}
        ${mode !== 'forgot' ? `<input class="input" name="password" type="password" placeholder="Password" required autocomplete="${mode === 'login' ? 'current-password' : 'new-password'}">` : ''}
        <div class="auth-err"></div><button class="btn primary" type="submit">${{ login: 'Sign in', register: 'Create account', forgot: 'Send link', reset: 'Save password' }[mode]}</button>
        <p style="margin-top:14px;font-size:12px">${mode === 'login' ? '<a href="#" data-m="register">Create an account</a> · <a href="#" data-m="forgot">Forgot password</a>' : '<a href="#" data-m="login">Back to sign in</a>'}</p></form>`;
      el.querySelectorAll('[data-m]').forEach(a => a.onclick = e => { e.preventDefault(); mode = a.dataset.m; draw(); });
      el.querySelector('form').onsubmit = async e => {
        e.preventDefault(); const fd = Object.fromEntries(new FormData(e.target)); const err = el.querySelector('.auth-err'); err.textContent = '';
        try {
          if (mode === 'login') await post('/api/auth/login', fd);
          else if (mode === 'register') await post('/api/auth/register', fd);
          else if (mode === 'forgot') { const r = await post('/api/auth/forgot', fd); err.style.color = 'var(--up)'; err.textContent = r.message; return; }
          else { await post('/api/auth/reset', { token: reset, password: fd.password }); history.replaceState(null, '', '/'); mode = 'login'; draw(); el.querySelector('.auth-err').textContent = 'Password changed. Sign in.'; return; }
          location.reload();
        } catch (x) { err.textContent = x.message; }
      };
    };
    draw();
  }

  async loadPrefs() { try { const l = await get('/api/docs/settings'); const p = l.find(x => x.name === 'prefs'); if (p) { this.prefsId = p.id; this.prefs = (await get('/api/docs/settings/' + p.id)).data; } } catch (_) { } }
  savePrefs = debounce(async () => { try { if (this.prefsId) await put('/api/docs/settings/' + this.prefsId, { data: this.prefs }); else this.prefsId = (await post('/api/docs/settings', { name: 'prefs', data: this.prefs })).id; } catch (_) { } }, 800);

  // ---------------------------------------------------------------- shell
  buildShell() {
    this.renderTop(); this.renderLeft(); this.renderStrip(); this.renderRange(); this.renderStatus();
    this.bindResizers(); this.bindKeys();
  }

  renderTop() {
    const c = this.activeCell, s = c?.chart.settings;
    const favT = [...new Set(this.prefs.favTfs || ['1m', '5m', '15m', '1H', '1D'])].filter(tf => /^\d+[smHDWM]$/.test(tf)).sort((a, b) => tfSeconds(a) - tfSeconds(b));   // ascending by duration, whatever the starring order
    const tb = document.getElementById('topbar');
    const scrollX = tb.querySelector('.tb-scroll')?.scrollLeft || 0, fs = !!document.fullscreenElement;
    const typeIcon = { line: ICON.tLine, area: ICON.tArea, bars: ICON.tBars, hlc: ICON.tBars, baseline: ICON.tArea, heikinashi: ICON.candles }[s?.type] || ICON.candles;
    tb.innerHTML = `<div class="tb-brand" data-a="user" title="${esc(BRAND.name)} · ${esc(this.user.email)}">${brandText()}</div><div class="tb-scroll">
      <button class="tb-btn pill" data-a="symbol" title="Symbol search">${ICON.search}<span>${esc(c?.ins?.display || 'Symbol')}</span></button>
      <button class="tb-btn round" data-a="addsym" title="Compare or add symbol">${ICON.plusCircle}</button><div class="tb-sep"></div>
      ${favT.map(tf => `<button class="tb-btn tf${c?.tf === tf ? ' on' : ''}" data-tf="${tf}" title="${tfLabel(tf)}">${tfShort(tf)}</button>`).join('')}
      ${!c?.tf || favT.includes(c.tf) ? '' : `<button class="tb-btn tf on" data-a="interval" title="${esc(tfLabel(c.tf))}">${esc(tfShort(c.tf))}</button>`}
      <button class="tb-btn" data-a="interval" title="Interval" style="padding:0 2px">${ICON.chevron}</button><div class="tb-sep"></div>
      <button class="tb-btn" data-a="type" title="${esc(CHART_TYPES.find(t => t.id === s?.type)?.name || 'Chart type')}">${typeIcon}</button><div class="tb-sep"></div>
      <button class="tb-btn" data-a="indicators" title="Indicators, metrics, and strategies (/)">${ICON.indicators}<span>Indicators</span></button>
      <button class="tb-btn" data-a="templates" title="Indicator templates">${ICON.templates}</button><div class="tb-sep"></div>
      <button class="tb-btn" data-a="alert" title="Create alert (Alt+A)">${ICON.alert}<span>Alert</span></button>
      <button class="tb-btn${c?.chart.replayCut != null || this.replay ? ' on' : ''}" data-a="replay" title="Bar replay">${ICON.replay}<span>Replay</span></button><div class="tb-sep"></div>
      <button class="tb-btn" data-a="undo" title="Undo (Ctrl+Z)" ${this.undo.length ? '' : 'disabled style="opacity:.35"'}>${ICON.undo}</button><button class="tb-btn" data-a="redo" title="Redo (Ctrl+Shift+Z)" ${this.redo.length ? '' : 'disabled style="opacity:.35"'}>${ICON.redo}</button>
      <div style="flex:1"></div>
      <button class="tb-btn" data-a="layout" title="Select layout">${layoutIcon(this.ws?.layout || 'a', 22)}</button>
      <button class="tb-btn" data-a="save" title="Manage layouts (Ctrl+S)"><span style="max-width:140px;overflow:hidden;text-overflow:ellipsis">${esc(this.wsName || 'Unnamed')}</span>${ICON.chevron}</button><div class="tb-sep"></div>
      <button class="tb-btn" data-a="palette" title="Quick search (Ctrl+K)">${ICON.search}</button>
      <button class="tb-btn" data-a="settings" title="Settings">${ICON.settings}</button>
      <button class="tb-btn${fs ? ' on' : ''}" data-a="full" title="${fs ? 'Exit fullscreen mode (Esc)' : 'Fullscreen mode (Shift+F)'}">${fs ? FS_EXIT : ICON.full}</button>
      <button class="tb-btn" data-a="snap" title="Take a snapshot">${ICON.camera}</button>
      <button class="tb-btn" data-a="theme" title="Dark / light theme">${ICON.theme}</button>
      <button class="tb-btn outline" data-a="trade" title="Paper trading order ticket">Trade</button></div>`;
    tb.onclick = e => {
      const b = e.target.closest('button,[data-a]'); if (!b || b.disabled || !b.dataset) return;
      if (b.dataset.tf) return this.setTf(this.activeCell, b.dataset.tf);
      if (b.dataset.a) this.topAction(b.dataset.a, b);
    };
    const sc = tb.querySelector('.tb-scroll'); sc.scrollLeft = scrollX; scrollArrows(sc);
  }

  topAction(a, anchor) {
    const c = this.activeCell, D = this.dialogs;
    ({
      symbol: async () => { const i = await D.symbolSearch(); if (i) this.openSymbol(i); },
      addsym: () => D.compare(c), interval: () => D.interval(c, anchor), type: () => D.chartType(c, anchor), indicators: () => D.indicators(c),
      templates: () => this.templatesMenu(anchor), alert: () => D.alert(c), replay: () => this.toggleReplay(),
      undo: () => this.doUndo(), redo: () => this.doRedo(), layout: () => this.layoutMenu(anchor), save: () => this.workspaceMenu(anchor),
      palette: () => D.palette(), trade: () => this.openRight('trade'),
      snap: () => this.snapshot(anchor), theme: () => this.setTheme(this.theme === 'dark' ? 'light' : 'dark'), settings: () => D.chartSettings(c),
      full: () => this.toggleFullscreen(),
      user: () => menu(anchor, [{ html: `<span class="brand-menu">${brandText()}</span>` }, { sep: 1 }, { head: this.user.email }, { label: 'Account & broker', icon: 'user', action: () => D.account() }, { label: 'Keyboard shortcuts', icon: 'keyboard', action: () => D.shortcuts() },
        { label: 'Command palette', key: 'Ctrl K', action: () => D.palette() }, { label: 'Guided tour', action: () => this.tour() }, ...(this.me?.no_login ? [] : [{ sep: 1 }, { label: 'Sign out', action: async () => { this.saveNow(); await post('/api/auth/logout'); location.reload(); } }])]),
    })[a]?.();
  }

  renderLeft() { renderLeftBar(this); }   // left drawing toolbar: app/lefttoolbar.js
  /** floating "Favorites" drawing toolbar (TradingView): app/lefttoolbar.js */
  renderFavBar() { renderFavBarEl(this); }
  setTool(t) { for (const c of this.cells) c.drawings.setTool(c === this.activeCell ? t : 'cursor'); this.renderLeft(); }

  renderStrip() {
    const el = document.getElementById('strip');
    const right = PANELS.filter(p => p.area === 'right' && !p.admin);
    el.innerHTML = right.slice(0, 4).map(p => `<button class="lt${this.rightOpen === p.id ? ' on' : ''}" data-p="${p.id}" title="${esc(p.title)}">${p.icon}</button>`).join('')
      + `<button class="lt" data-b="screener" title="Screeners">${ICON.screener}</button><button class="lt" data-b="script" title="Script editor (MWS Script)">${ICON.code}</button>`
      + right.slice(4).map(p => `<button class="lt${this.rightOpen === p.id ? ' on' : ''}" data-p="${p.id}" title="${esc(p.title)}">${p.icon}</button>`).join('')
      + `<div style="flex:1"></div><button class="lt" data-x="help" title="Help and shortcuts">${ICON.help}</button>`;
    el.onclick = e => { const b = e.target.closest('[data-p],[data-b],[data-x]'); if (!b) return; if (b.dataset.b) return this.openBottom(b.dataset.b); if (b.dataset.x === 'help') return menu(b, [{ label: 'Keyboard shortcuts', icon: 'keyboard', action: () => this.dialogs.shortcuts() }, { label: 'Guided tour', action: () => this.tour() }, { label: 'Command palette', key: 'Ctrl K', action: () => this.dialogs.palette() }], { right: false }); this.openRight(this.rightOpen === b.dataset.p ? null : b.dataset.p); };
    const bt = document.getElementById('bottom-tabs');
    const bottom = PANELS.filter(p => p.area === 'bottom' && !p.admin);
    const btX = bt.querySelector('.bt-scroll')?.scrollLeft || 0;
    bt.innerHTML = `<div class="bt-scroll">${bottom.map(p => `<button class="tab${this.bottomOpen === p.id ? ' on' : ''}" data-p="${p.id}">${esc(p.title)}</button>`).join('')}</div><button class="icon-btn" data-x="toggle" title="Collapse / expand">${ICON.chevron}</button>`;
    bt.querySelector('.bt-scroll').scrollLeft = btX; scrollArrows(bt.querySelector('.bt-scroll'));
    bt.onclick = e => { const b = e.target.closest('[data-p]'); if (b) return this.openBottom(this.bottomOpen === b.dataset.p && !document.getElementById('bottom').classList.contains('collapsed') ? null : b.dataset.p); if (e.target.closest('[data-x]')) this.openBottom(document.getElementById('bottom').classList.contains('collapsed') ? (this.bottomOpen || bottom[0].id) : null); };
  }
  async mountPanel(p, host) {
    let rec = this.panels[p.id];
    if (!rec) {
      const el = document.createElement('div'); el.className = 'panel-body'; el.dataset.panel = p.id; host.append(el);
      rec = this.panels[p.id] = { el, hooks: null };
      try { rec.hooks = (await p.load()).default.mount(el, this) || {}; } catch (e) { el.innerHTML = `<div class="empty">Panel failed to load: ${esc(e.message)}</div>`; console.error(e); rec.hooks = {}; }
    } else if (rec.el.parentElement !== host) host.append(rec.el);
    for (const [id, r] of Object.entries(this.panels)) if (r.el.parentElement === host) { const vis = id === p.id; r.el.classList.toggle('hidden', !vis); }
    rec.hooks?.show?.();
    return rec;
  }
  async openRight(id) {
    const r = document.getElementById('right');
    if (this.rightOpen && this.rightOpen !== id) this.panels[this.rightOpen]?.hooks?.hide?.();
    this.rightOpen = id; r.classList.toggle('open', !!id); this.renderStrip();
    if (!id) { for (const c of this.cells) c.chart.resize(); return; }
    const p = PANELS.find(x => x.id === id);
    const head = document.getElementById('right-head');
    head.classList.toggle('hidden', p.id === 'watchlist');
    head.innerHTML = `<span>${esc(p.title)}</span><span style="flex:1"></span><button class="icon-btn" id="rh-x" title="Close">${ICON.close}</button>`;
    document.getElementById('rh-x').onclick = () => this.openRight(null);
    await this.mountPanel(p, document.getElementById('right-body'));
    for (const c of this.cells) c.chart.resize();
  }
  async openBottom(id) {
    const b = document.getElementById('bottom');
    if (this.bottomOpen && this.bottomOpen !== id) this.panels[this.bottomOpen]?.hooks?.hide?.();
    if (!id) { b.classList.add('collapsed'); this.panels[this.bottomOpen]?.hooks?.hide?.(); this.renderStrip(); for (const c of this.cells) c.chart.resize(); return; }
    this.bottomOpen = id; b.classList.remove('collapsed'); this.renderStrip();
    await this.mountPanel(PANELS.find(x => x.id === id), document.getElementById('bottom-body'));
    for (const c of this.cells) c.chart.resize();
  }

  renderRange() {
    const el = document.getElementById('rangebar');
    const R = [['1D', '1d', '1m'], ['5D', '5d', '5m'], ['1M', '1mo', '30m'], ['3M', '3mo', '1H'], ['6M', '6mo', '2H'], ['YTD', 'ytd', '1D'], ['1Y', '1y', '1D'], ['5Y', '5y', '1W'], ['All', 'all', '1M']];
    el.innerHTML = R.map(([l, r, tf]) => `<button class="tb-btn" data-r="${r}" data-tf="${tf}" title="${l} range on ${tf}">${l}</button>`).join('') + `<div class="tb-sep"></div><button class="tb-btn" data-x="goto" title="Go to date">Go to…</button>
      <div style="flex:1"></div><span id="rb-status" style="font-size:12px;display:flex;gap:10px;align-items:center;color:var(--muted)"></span><div class="tb-sep"></div><span id="rb-clock" style="font-size:13px;padding:0 6px"></span><div class="tb-sep"></div>
      <button class="tb-btn" data-x="pct" title="Percent scale">%</button><button class="tb-btn" data-x="log" title="Log scale">log</button><button class="tb-btn" data-x="auto" title="Auto scale">auto</button>`;
    el.onclick = async e => {
      const b = e.target.closest('button'); if (!b) return; const c = this.activeCell; if (!c) return;
      if (b.dataset.r) {
        const now = Date.now() / 1000, span = { '1d': 86400, '5d': 5 * 86400 * 1.4, '1mo': 31 * 86400, '3mo': 92 * 86400, '6mo': 183 * 86400, '1y': 365 * 86400, '5y': 5 * 365 * 86400 }[b.dataset.r];
        if (c.tf !== b.dataset.tf) await this.setTf(c, b.dataset.tf);
        const T = c.chart.disp.time; if (!T.length) return;
        let t0 = b.dataset.r === 'ytd' ? Date.parse(new Date().getFullYear() + '-01-01T00:00:00+05:30') / 1000 : b.dataset.r === 'all' ? T[0] : b.dataset.r === '1d' ? T[T.length - 1] - (T[T.length - 1] + 19800) % 86400 : T[T.length - 1] - span;
        while (T[0] > t0 && !c.feed.noMore) { if (!(await c.feed.loadMore())) break; }
        c.chart.setVisibleRange(t0, c.chart.disp.time[c.chart.n - 1]);
        if (this.ws.sync.range) for (const o of this.cells) if (o !== c) o.chart.setVisibleRange(t0, o.chart.disp.time[o.chart.n - 1]);
      }
      if (b.dataset.x === 'goto') this.dialogs.goToDate(c);
      if (b.dataset.x === 'pct') { c.chart.settings.scaleMode = c.chart.settings.scaleMode === 'percent' ? 'normal' : 'percent'; c.chart.invalidate(); }
      if (b.dataset.x === 'log') { c.chart.settings.scaleMode = c.chart.settings.scaleMode === 'log' ? 'normal' : 'log'; c.chart.invalidate(); }
      if (b.dataset.x === 'auto') c.chart.resetScales();
      this.dirty(c);
    };
  }

  marketStatus() {
    const now = new Date(Date.now() + 19800e3), d = now.getUTCDay(), m = now.getUTCHours() * 60 + now.getUTCMinutes();
    if (d === 0 || d === 6) return ['closed (weekend)', 'bad'];
    if (m >= 540 && m < 555) return ['pre-open', 'mid'];
    if (m >= 555 && m < 930) return ['open', 'ok'];
    return ['closed', 'bad'];
  }
  drawBar(cell, d) {
    let bar = document.getElementById('drawbar');
    if (!d || d.hidden) { bar?.remove(); return; }
    if (!bar) { bar = document.createElement('div'); bar.id = 'drawbar'; document.getElementById('main').append(bar); }
    if (bar._cell !== cell) { const r = cell.el.getBoundingClientRect(), m = document.getElementById('main').getBoundingClientRect(); bar.style.left = (r.left - m.left + r.width / 2 - 180) + 'px'; bar.style.top = (r.top - m.top + 44) + 'px'; }
    bar._cell = cell;
    const T = TOOLS[d.tool], st = d.style, dm = cell.drawings;
    const W = [1, 2, 3, 4];
    bar.innerHTML = `<span class="db-grip" title="Drag">⋮⋮</span><span class="db-btn db-tool" title="${esc(T?.name || '')}">${toolIcon(d.tool)}</span>
      <label class="db-btn" title="Line color"><span class="db-sw" style="background:${esc(st.color)}"></span><input type="color" data-k="color" value="${toHexColor(st.color)}"></label>
      ${dm.geom(d).some(p => p.fill === true) ? `<label class="db-btn" title="Fill color"><span class="db-sw fill" style="background:${esc(st.fill || st.color)}"></span><input type="color" data-k="fill" value="${toHexColor(st.fill || st.color)}"></label>` : ''}
      <button class="db-btn" data-a="width" title="Line width"><span class="db-line" style="height:${st.width}px"></span><small>${st.width}px</small></button>
      <button class="db-btn" data-a="dash" title="Line style"><span class="db-dash ${st.dash}"></span></button>
      ${T?.text ? `<button class="db-btn" data-a="text" title="Edit text">T</button>` : ''}
      <span class="db-sep"></span>
      <button class="db-btn" data-a="settings" title="Settings">${ICON.settings}</button>
      <button class="db-btn" data-a="alert" title="Add alert on ${esc(T?.name || '')}" ${T?.priceAlert || T?.lineAlert ? '' : 'style="display:none"'}>${ICON.alert}</button>
      <button class="db-btn" data-a="lock" title="${d.locked ? 'Unlock' : 'Lock'}">${d.locked ? ICON.lock : ICON.unlock}</button>
      <button class="db-btn" data-a="delete" title="Remove">${ICON.trash}</button>
      <button class="db-btn" data-a="more" title="More">⋯</button>`;
    bar.oninput = e => { const k = e.target.dataset.k; if (k) { dm.setStyle(d, { [k]: e.target.value }); bar.querySelector(k === 'color' ? '.db-sw:not(.fill)' : '.db-sw.fill').style.background = e.target.value; } };
    bar.onclick = e => {
      const a = e.target.closest('[data-a]')?.dataset.a; if (!a) return;
      if (a === 'width') return menu(e.target.closest('button'), W.map(w => ({ html: `<span class="db-line" style="height:${w}px;width:60px;display:inline-block;background:currentColor"></span> ${w}px`, on: st.width === w, action: () => { dm.setStyle(d, { width: w }); this.drawBar(cell, d); } })));
      if (a === 'dash') return menu(e.target.closest('button'), ['solid', 'dashed', 'dotted'].map(x => ({ html: `<span class="db-dash ${x}" style="width:60px"></span> ${x}`, on: st.dash === x, action: () => { dm.setStyle(d, { dash: x }); this.drawBar(cell, d); } })));
      if (a === 'text') return this.dialogs.drawingText(cell, d);
      if (a === 'settings') return this.dialogs.drawingSettings(cell, d);
      if (a === 'alert') return this.drawingAlert(cell, d);
      if (a === 'lock') { dm.toggleLock(d); return this.drawBar(cell, d); }
      if (a === 'delete') { this.history(cell); dm.sel = d.id; dm.deleteSelected(true); bar.remove(); return; }
      if (a === 'more') return menu(e.target.closest('button'), [{ label: 'Clone', action: () => { this.history(cell); dm.duplicate(d); } }, { label: d.hidden ? 'Show' : 'Hide', action: () => { dm.toggleHide(d); this.drawBar(cell, null); } },
        { label: 'Bring to front', action: () => dm.bringToFront(d) }, { label: 'Send to back', action: () => dm.sendToBack(d) }, { label: 'Save style as default', action: () => { dm.styleDefaults[d.tool] = { ...d.style }; this.prefs.drawDefaults = dm.styleDefaults; this.savePrefs(); toast('Default style saved', 'ok'); } }]);
    };
    const grip = bar.querySelector('.db-grip');
    grip.onpointerdown = e => { const sx = e.clientX - bar.offsetLeft, sy = e.clientY - bar.offsetTop; const mv = ev => { bar.style.left = (ev.clientX - sx) + 'px'; bar.style.top = (ev.clientY - sy) + 'px'; }; const up = () => { removeEventListener('pointermove', mv); removeEventListener('pointerup', up); }; addEventListener('pointermove', mv); addEventListener('pointerup', up); };
  }
  /** alert on a drawing: horizontal line / ray -> price alert; trend line / ray / extended line -> "crossing the line" */
  drawingAlert(cell, d) {
    const T = TOOLS[d.tool];
    if (T?.priceAlert) return this.dialogs.alert(cell, { kind: 'price', op: 'cross', value: +d.pts[0].p.toFixed(2) });
    const line = cell.drawings.lineAlertParams(d);
    if (!line) return toast('This line is vertical: an alert needs a line that moves through time', 'warn');
    const now = Date.now() / 1000, ch = cell.chart;
    const tf = i => ch.timeToIndex(i), x = Math.min(Math.max(tf(now), line.extend_left ? -Infinity : tf(line.t1)), line.extend_right ? Infinity : tf(line.t2));
    const value = line.p1 + (line.p2 - line.p1) * (x - tf(line.t1)) / ((tf(line.t2) - tf(line.t1)) || 1);
    return this.dialogs.alert(cell, { kind: 'line', op: 'cross', line, label: T.name, value: +value.toFixed(2) });
  }
  async refreshAlertLines() {
    try {
      const rows = (await get('/api/alerts')).filter(a => a.status === 'active' && a.kind === 'price');
      const opTxt = { cross: 'Crossing', cross_up: 'Crossing Up', cross_down: 'Crossing Down', above: 'Greater Than', below: 'Less Than' };
      for (const c of this.cells) { c.chart.alertLines = rows.filter(a => a.key === c.ins?.key).map(a => ({ price: +a.params.value, id: a.id, key: a.key, row: a, text: `${opTxt[a.params.op] || 'Crossing'} ${fmtPrice(+a.params.value, c.chart.priceDec)}` })); c.chart.invalidate(); }
    } catch (_) { }
  }
  /** alert line on the chart: dragged to a new price, X clicked, or label clicked (TradingView behaviour) */
  async onAlertLine(cell, act, a, price, price0) {
    try {
      if (act === 'delete') { await del('/api/alerts/' + a.id); toast('Alert removed', 'ok', 1500); }
      else if (act === 'move') { await put('/api/alerts/' + a.id, { params: { ...a.row.params, value: price }, status: 'active' }); toast(`Alert moved to ${fmtPrice(price, cell.chart.priceDec)}`, 'ok', 1500); }
      else if (act === 'edit') { const r = a.row; return this.dialogs.alert(cell, { kind: r.kind, op: r.params.op, value: r.params.value, sound: r.params.sound, edit: r }); }
    } catch (e) { if (act === 'move') { a.price = price0; cell.chart.invalidate(); } toast(e.message, 'error'); }
    this.emit('alerts');
  }
  cellMarket(c) {
    const ex = c.ins?.exch; if (!ex) return null;
    if (ex === 'BINANCE' || ex === 'KRAKEN') return 'open';
    if (ex === 'MT5' || ex === 'FX') { const d = new Date(), wd = d.getUTCDay(), h = d.getUTCHours(); return wd === 6 || (wd === 0 && h < 21) || (wd === 5 && h >= 21) ? 'closed' : 'open'; }
    const now = new Date(Date.now() + 19800e3), d = now.getUTCDay(), m = now.getUTCHours() * 60 + now.getUTCMinutes();
    if (d === 0 || d === 6) return 'closed';
    const [a, b] = ex === 'MCX' ? [540, 1430] : ex === 'CDS' ? [540, 1020] : [555, 930];
    return m >= a && m < b ? 'open' : 'closed';
  }
  renderStatus() {
    const el = document.getElementById('status'); if (!el) return;
    const st = live.state, f = live.feed, [ms, mc] = this.marketStatus();
    const lt = live.lastTick ? Math.round(Date.now() / 1000 - live.lastTick) : null;
    const free = this.me?.data_source?.active === 'free';
    const stale = !free && lt != null && lt > 60 && mc === 'ok';
    const ist = new Date(Date.now() + 19800e3).toISOString().slice(11, 19);
    el.innerHTML = `<span><span class="dot ${st === 'connected' ? 'ok' : st === 'connecting' ? 'mid' : 'bad'}"></span>Server ${esc(st)}</span>
      <span><span class="dot ${f === 'live' ? (stale ? 'mid' : 'ok') : 'bad'}"></span>${free ? 'Free data (delayed)' : 'Angel One feed'}: ${esc(f || 'n/a')}${lt != null ? ` · last tick ${lt}s ago` : ''}${stale ? ' · STALE' : ''}</span>
      <span><span class="dot ${mc}"></span>NSE ${esc(ms)}</span><span>IST ${ist}</span>
      <span style="flex:1"></span><span>${esc(this.activeCell?.feed.info?.source || '')}${this.activeCell?.feed.info?.aggregated ? ' · built from ' + esc(this.activeCell.feed.info.native) + ' bars' : ''}</span>
      <span>${esc(this.user?.name || '')}</span>`;
    const clk = document.getElementById('rb-clock'); if (clk) clk.textContent = `${ist} UTC+5:30`;
    const rs = document.getElementById('rb-status');
    if (rs) rs.innerHTML = `<span title="Server connection"><span class="dot ${st === 'connected' ? 'ok' : st === 'connecting' ? 'mid' : 'bad'}"></span>${st === 'connected' ? 'Connected' : esc(st)}</span>
      ${free ? `<span title="Free, delayed prices from Yahoo Finance. Live prices: Broker account → Connection → Angel One API"><span class="dot ${f === 'live' ? 'ok' : 'bad'}"></span>Free data · delayed</span>`
        : `<span title="Angel One live feed${lt != null ? ' · last tick ' + lt + ' s ago' : ''}"><span class="dot ${f === 'live' ? (stale ? 'mid' : 'ok') : 'bad'}"></span>Angel One ${f === 'live' ? (stale ? 'stale' : 'live') : esc(f || 'off')}</span>`}
      <span><span class="dot ${mc}"></span>NSE ${esc(ms)}</span>`;
    for (const c of this.cells) { const m = this.cellMarket(c); if (c.chart.meta.mstatus !== m) { c.chart.meta.mstatus = m; c.chart._legend(); } }
  }

  bindResizers() {
    const bottom = document.getElementById('bottom'), right = document.getElementById('right');
    const drag = (el, onMove) => el.addEventListener('pointerdown', e => {
      e.preventDefault(); const mv = ev => { onMove(ev); for (const c of this.cells) c.chart.resize(); };
      const up = () => { removeEventListener('pointermove', mv); removeEventListener('pointerup', up); this.prefs.bottomH = getComputedStyle(document.documentElement).getPropertyValue('--bottomh'); this.prefs.rightW = getComputedStyle(document.documentElement).getPropertyValue('--rightw'); this.savePrefs(); };
      addEventListener('pointermove', mv); addEventListener('pointerup', up);
    });
    drag(bottom.querySelector('.bt-resize'), e => { const h = Math.max(120, Math.min(innerHeight - 200, innerHeight - 22 - e.clientY - 34)); document.documentElement.style.setProperty('--bottomh', h + 'px'); });
    drag(right.querySelector('.rs-resize'), e => { const w = Math.max(240, Math.min(720, innerWidth - 44 - e.clientX)); document.documentElement.style.setProperty('--rightw', w + 'px'); });
    if (this.prefs.bottomH) document.documentElement.style.setProperty('--bottomh', this.prefs.bottomH);
    if (this.prefs.rightW) document.documentElement.style.setProperty('--rightw', this.prefs.rightW);
  }

  // ---------------------------------------------------------------- workspace
  async loadWorkspace(id) {
    let ws = null;
    try {
      const list = await get('/api/docs/workspace');
      const pick = id ? list.find(x => x.id === id) : list.find(x => x.id === this.prefs.lastWs) || list[0];
      if (pick) { const d = await get('/api/docs/workspace/' + pick.id); ws = d.data; this.wsId = d.id; this.wsName = d.name; }
    } catch (_) { }
    if (!ws) { ws = JSON.parse(JSON.stringify(DEFAULT_WS)); this.wsId = null; this.wsName = 'My workspace'; }
    ws.sync = Object.assign({}, DEFAULT_WS.sync, ws.sync || {});
    this.ws = ws;
    this.drawingStore.replaceAll(ws.drawings || []);
    this.buildGrid();
    this.prefs.lastWs = this.wsId; this.savePrefs();
    this.openRight(innerWidth < 760 ? null : (this.prefs.right === undefined ? 'watchlist' : this.prefs.right));
  }
  buildGrid() {
    for (const c of this.cells) c.destroy();
    const grid = document.getElementById('grid'); grid.innerHTML = '';
    const L = parseLayout(isLayout(this.ws.layout) ? this.ws.layout : 'a');
    grid.style.gridTemplate = `repeat(${L.rows}, minmax(0, 1fr)) / repeat(${L.cols}, minmax(0, 1fr))`; grid.style.gridTemplateAreas = '';
    this.cells = [];
    for (let i = 0; i < L.n; i++) {
      const el = document.createElement('div'); el.className = 'cell'; const q = L.rects[i]; el.style.gridArea = `${q.r + 1} / ${q.c + 1} / span ${q.h} / span ${q.w}`;
      grid.append(el);
      const st = this.ws.cells[i] || this.ws.cells[0] || DEFAULT_WS.cells[0];
      const cell = new Cell(this, el, i, { ...JSON.parse(JSON.stringify(st)), id: 'cell' + i });
      if (this.prefs.drawDefaults) cell.drawings.styleDefaults = this.prefs.drawDefaults;
      if (this.prefs.hideTrading) Object.assign(cell.chart.settings, { tradePositions: false, tradeOrders: false, tradeExecutions: false });
      this.cells.push(cell);
      cell.setSymbol(st.key || 'NSE:99926000', st.tf || '1D').catch(e => toast(e.message, 'error'));
      if (st.settings?.type) cell.chart.setType(st.settings.type, st.settings.typeParams);
      if (st.panes) setTimeout(() => st.panes.forEach((p, k) => { if (cell.chart.panes[k]) cell.chart.panes[k].h = p.h; }), 0);
    }
    this.setActive(this.cells[0]);
  }
  setActive(c) {
    if (this.activeCell === c) return;
    this.activeCell = c;
    for (const x of this.cells) x.el.classList.toggle('active', x === c && this.cells.length > 1);
    this._lastSnap = this.snapshotOf(c);
    for (const x of this.cells) x.feed.reconcileOn = x === c;   // bar correction only on the active chart (saves Angel One quota)
    this.renderTop(); this.renderLeft(); this.emit('active', c);
  }
  collectWorkspace() {
    return { ...this.ws, cells: this.cells.map(c => c.getState()), drawings: this.drawingStore.list };
  }
  dirty(cell, drawings = false) { this._dirty = true; this.autosave(); if (!drawings) this.renderTop(); }
  autosave = debounce(() => this.saveNow(), 1500);
  async saveNow() {
    if (!this._dirty || !this.ws) return; this._dirty = false;
    const data = this.collectWorkspace();
    try {
      if (this.wsId) await put('/api/docs/workspace/' + this.wsId, { data, name: this.wsName });
      else { this.wsId = (await post('/api/docs/workspace', { name: this.wsName, data })).id; this.prefs.lastWs = this.wsId; this.savePrefs(); }
    } catch (e) { logLine('error', 'workspace save failed: ' + e.message); }
  }
  async workspaceMenu(anchor) {
    const list = await get('/api/docs/workspace').catch(() => []);
    menu(anchor, [{ head: 'Workspaces' }, ...list.map(w => ({ label: w.name, on: w.id === this.wsId, action: async () => { await this.saveNow(); await this.loadWorkspace(w.id); this.renderTop(); } })),
      { sep: 1 }, { label: 'Save now', key: 'Ctrl S', action: async () => { this._dirty = true; await this.saveNow(); toast('Workspace saved', 'ok'); } },
      { label: 'New workspace…', action: async () => { const n = await promptText('New workspace', 'Name', 'Workspace ' + (list.length + 1)); if (!n) return; await this.saveNow(); const r = await post('/api/docs/workspace', { name: n, data: DEFAULT_WS }); await this.loadWorkspace(r.id); this.renderTop(); } },
      { label: 'Duplicate…', action: async () => { const n = await promptText('Duplicate workspace', 'Name', this.wsName + ' copy'); if (!n) return; const r = await post('/api/docs/workspace', { name: n, data: this.collectWorkspace() }); await this.loadWorkspace(r.id); this.renderTop(); } },
      { label: 'Rename…', action: async () => { const n = await promptText('Rename workspace', 'Name', this.wsName); if (!n) return; this.wsName = n; this._dirty = true; await this.saveNow(); this.renderTop(); } },
      { label: 'Export JSON', action: () => download(`${this.wsName}.json`, JSON.stringify(this.collectWorkspace(), null, 1), 'application/json') },
      { label: 'Import JSON…', action: () => this.importWorkspace() },
      { label: 'Delete this workspace', disabled: !this.wsId, action: async () => { if (await confirm('Delete workspace', `Delete "${this.wsName}"?`, true)) { await del('/api/docs/workspace/' + this.wsId); this.wsId = null; this._dirty = false; await this.loadWorkspace(); this.renderTop(); } } }]);
  }
  importWorkspace() {
    const i = document.createElement('input'); i.type = 'file'; i.accept = '.json,application/json';
    i.onchange = async () => { try { const data = JSON.parse(await i.files[0].text()); if (!data.cells) throw new Error('not a workspace file'); const r = await post('/api/docs/workspace', { name: i.files[0].name.replace(/\.json$/, ''), data }); await this.loadWorkspace(r.id); this.renderTop(); } catch (e) { toast('Import failed: ' + e.message, 'error'); } };
    i.click();
  }
  layoutMenu(anchor) {
    // TradingView-style picker: one row per chart count with its arrangements, then the sync toggles
    closePop();
    const s = this.ws.sync, cur = parseLayout(isLayout(this.ws.layout) ? this.ws.layout : 'a').key;
    const el = menu(anchor, []); el.classList.add('lay-pop');
    const rows = LAYOUT_ROWS.map(([n, v]) => `<div class="lay-row"><span class="lay-n">${n}</span>${v.map(k => `<button class="lay-t${k === cur ? ' on' : ''}" data-k="${k}" title="${n} chart${n > 1 ? 's' : ''}">${layoutIcon(k)}</button>`).join('')}</div>`).join('');
    const info = { symbol: 'Change the symbol in one chart and every chart follows', tf: 'Change the interval in one chart and every chart follows', crosshair: 'Show the crosshair at the same time on every chart', time: 'Scrolling one chart scrolls every chart to the same date', range: 'Selecting a date range in one chart applies it to every chart', drawings: 'Drawings on a symbol appear on every chart of that symbol' };
    const tog = [['symbol', 'Symbol'], ['tf', 'Interval'], ['crosshair', 'Crosshair'], ['time', 'Time'], ['range', 'Date range'], ['drawings', 'Drawings']]
      .map(([k, l]) => `<label class="lay-sync"><span>${l}</span><i class="lay-info" title="${info[k]}">i</i><input type="checkbox" class="sw" data-s="${k}"${s[k] ? ' checked' : ''}></label>`).join('');
    el.innerHTML = `<div class="lay-grid">${rows}</div><div class="lay-h">SYNC IN LAYOUT</div><div class="lay-syncs">${tog}</div>`;
    el.onclick = e => { const t = e.target.closest('.lay-t'); if (!t) return; closePop(); if (t.dataset.k !== cur) this.setLayout(t.dataset.k); };
    el.onchange = e => { const k = e.target.dataset.s; if (!k) return; s[k] = e.target.checked; this.dirty(); if (k === 'drawings') this.applyDrawingSync(); };
    const r = anchor.getBoundingClientRect?.(); if (r) { el.style.left = Math.max(4, Math.min(r.left, innerWidth - el.offsetWidth - 4)) + 'px'; el.style.top = Math.max(4, Math.min(r.bottom + 4, innerHeight - el.offsetHeight - 4)) + 'px'; }
  }
  setLayout(k) {
    this.ws.cells = this.cells.map(c => c.getState());
    const n = parseLayout(k).n, fill = ['NSE:99926000', 'NSE:99926009', 'NSE:2885', 'NSE:1333', 'NSE:4963', 'NSE:1594', 'NSE:11536', 'NSE:3045', 'NSE:99926037', 'BSE:99919000', 'NSE:99926017', 'NSE:1660', 'NSE:3456', 'NSE:10604', 'NSE:5258', 'NSE:16675'];
    while (this.ws.cells.length < n) { const used = new Set(this.ws.cells.map(c => c.key)); const key = fill.find(x => !used.has(x)) || fill[0]; this.ws.cells.push({ key, tf: this.ws.cells[0]?.tf || '1D', settings: { type: 'candles' }, indicators: [] }); }
    this.ws.layout = k; this.ws.drawings = this.drawingStore.list; this.buildGrid(); this.dirty(); this.renderTop();
  }
  applyDrawingSync() { for (const c of this.cells) c.chart.invalidate(); }

  // ---------------------------------------------------------------- symbol / tf / sync
  async _applySymbol(cell, k, tf) {
    const targets = this.ws.sync.symbol ? this.cells : [cell];
    const ins = typeof k === 'string' ? await get('/api/instruments/get?key=' + encodeURIComponent(k)).catch(e => { toast(e.message, 'error'); return null; }) : k;
    if (!ins) return;
    await Promise.all(targets.map(c => c.setSymbol(ins, c === cell ? tf : c.tf)));
    this.renderTop(); this.dirty(cell);
  }
  async setTf(cell, tf) {
    const targets = this.ws.sync.tf ? this.cells : [cell];
    await Promise.all(targets.map(c => c.setTf(tf)));
    this.renderTop(); this.dirty(cell);
  }
  syncCrosshair(src, c) {
    if (!this.ws?.sync.crosshair || this.cells.length < 2) return;
    for (const o of this.cells) if (o !== src) o.chart.setCrosshairFromSync(c?.t ?? null, c && o.ins?.key === src.ins?.key ? c.price : null);
  }
  syncTime(src, vr) {
    if (!this.ws?.sync.time || this._syncing) return;
    this._syncing = true;
    for (const o of this.cells) if (o !== src && o.chart.n) o.chart.setVisibleRange(vr.t0, vr.t1);
    this._syncing = false;
  }

  // ---------------------------------------------------------------- indicators
  addIndicator(cell, def, inputs = {}, opts = {}) {
    if (!cell) return;
    this.history(cell);
    const d = this.prefs.indDefaults?.[def.id];
    const id = cell.chart.addIndicator(def, { ...(d?.inputs || {}), ...inputs }, d?.style || {}, opts);
    if (this.ws.sync.indicators) for (const o of this.cells) if (o !== cell) o.chart.addIndicator(def, inputs);
    this.dirty(cell); return id;
  }
  restoreIndicator(cell, x) {
    let def = INDICATORS[x.def];
    if (!def) for (const r of this.defResolvers) { def = r(x.def); if (def) break; }
    if (!def) { logLine('warn', `indicator ${x.def} not available (script not loaded)`); return; }
    const nid = cell.chart.addIndicator(def, x.inputs || {}, x.style || {}, { visible: x.visible, newPane: x.newPane, pane: x.pane && x.pane !== 'main' ? x.pane : undefined });
    if (x.vis) cell.chart.indicators.get(nid).vis = x.vis;
  }
  onLegend(cell, act, id) {
    const ch = cell.chart;
    if (act === 'symbol') return this.topAction('symbol');
    if (act === 'rmcompare') { ch.removeCompare(id); this.live.unsub([id]); return this.dirty(cell); }
    if (act === 'settings') return this.dialogs.indicatorSettings(cell, id);
    if (act === 'toggle') { this.history(cell); const i = ch.indicators.get(id); ch.updateIndicator(id, null, null, !i.visible); return; }
    if (act === 'remove') { this.history(cell); ch.removeIndicator(id); }
    if ((act === 'buy' || act === 'sell') && this.replay?.owns(cell)) return this.replay.market(act.toUpperCase());   // replay account, not paper
    if (act === 'buy' || act === 'sell') return this.quickTrade(cell, act.toUpperCase());     // TradingView one-click (paper)
    if (act === 'more') {
      const inst = ch.indicators.get(id); if (!inst) return;
      const anchor = cell.chart.legend.querySelector(`[data-act="more"][data-id="${id}"]`) || cell.el;
      menu(anchor, [{ label: 'Settings…', icon: 'settings', action: () => this.dialogs.indicatorSettings(cell, id) }, { label: inst.visible ? 'Hide' : 'Show', icon: inst.visible ? 'eyeoff' : 'eye', action: () => ch.updateIndicator(id, null, null, !inst.visible) },
        { label: 'Duplicate', action: () => this.addIndicator(cell, inst.def, { ...inst.inputs }) },
        { label: inst.pane === 'main' ? 'Move to new pane below' : 'Move to main pane', action: () => { this.history(cell); const x = { def: inst.def, inputs: { ...inst.inputs }, style: inst.style }; ch.removeIndicator(id); ch.addIndicator(x.def, x.inputs, x.style, { newPane: inst.pane === 'main' }); if (inst.pane !== 'main') { const ni = [...ch.indicators.values()].pop(); if (ni.pane !== 'main') { ch.removeIndicator(ni.id); const d2 = { ...x.def, overlay: true }; ch.addIndicator(d2, x.inputs, x.style); } } } },
        { label: 'Add alert on ' + (inst.def.short || inst.def.name) + '…', icon: 'alert', action: () => this.dialogs.alert(cell, { kind: 'indicator' }) },
        { sep: 1 }, { label: 'Remove', icon: 'trash', action: () => { this.history(cell); ch.removeIndicator(id); } }]);
    }
  }
  async addCompare(cell, key, color, reload = false) {
    try {
      const r = await get(`/api/history?key=${encodeURIComponent(key)}&tf=${cell.tf}`);
      cell.chart.addCompare(key, r.instrument?.display || key, toArrays(r.bars), color);
      this.dirty(cell);
    } catch (e) { toast('Compare failed: ' + e.message, 'error'); }
  }

  // ---------------------------------------------------------------- undo / redo (per active chart: indicators + drawings + type)
  snapshotOf(cell) { return JSON.stringify({ cell: cell.id, drawings: this.drawingStore.list, ind: cell.chart.getState().indicators, type: cell.chart.settings.type, tp: cell.chart.settings.typeParams, colors: cell.chart.settings.colors }); }
  history(cell) {
    if (!cell) return; this.undo.push(this.snapshotOf(cell)); if (this.undo.length > 100) this.undo.shift(); this.redo = [];
    this._histAt = Date.now(); setTimeout(() => { this._lastSnap = this.snapshotOf(cell); }, 0); this.renderTopSoon();
  }
  onDrawCommit(cell) {
    // drawing edits commit after the change; push the state captured before it (unless history() just did)
    if (Date.now() - (this._histAt || 0) > 100 && this._lastSnap) { this.undo.push(this._lastSnap); if (this.undo.length > 100) this.undo.shift(); this.redo = []; }
    this._lastSnap = this.snapshotOf(cell); this.renderTopSoon();
  }
  renderTopSoon = debounce(() => this.renderTop(), 50);
  restore(snap) {
    this._histAt = Date.now();
    const s = JSON.parse(snap); const cell = this.cells.find(c => c.id === s.cell) || this.activeCell;
    this.drawingStore.replaceAll(s.drawings);
    for (const id of [...cell.chart.indicators.keys()]) cell.chart.removeIndicator(id);
    for (const x of s.ind) this.restoreIndicator(cell, x);
    cell.chart.settings.colors = s.colors || {};
    cell.chart.setType(s.type, s.tp);
    this.dirty(cell); this._lastSnap = this.snapshotOf(cell);
  }
  doUndo() { const s = this.undo.pop(); if (!s) return; this.redo.push(this.snapshotOf(this.activeCell)); this.restore(s); this.renderTop(); }
  doRedo() { const s = this.redo.pop(); if (!s) return; this.undo.push(this.snapshotOf(this.activeCell)); this.restore(s); this.renderTop(); }

  // ---------------------------------------------------------------- context menus
  chartMenu(cell, h, e) {
    const ch = cell.chart, dm = cell.drawings;
    if (h.area === 'price') {
      const s = ch.settings;
      return menu(e, [{ label: 'Auto scale', key: 'dbl-click', action: () => ch.resetScales() }, { label: 'Regular', on: s.scaleMode === 'normal', action: () => { s.scaleMode = 'normal'; ch.invalidate(); } },
        { label: 'Logarithmic', on: s.scaleMode === 'log', key: 'Alt L', action: () => { s.scaleMode = 'log'; ch.invalidate(); } }, { label: 'Percent', on: s.scaleMode === 'percent', action: () => { s.scaleMode = 'percent'; ch.invalidate(); } },
        { label: 'Indexed to 100', on: s.scaleMode === 'indexed', action: () => { s.scaleMode = 'indexed'; ch.invalidate(); } }, { sep: 1 },
        { label: 'Invert scale', on: s.inverted, key: 'Alt I', action: () => { s.inverted = !s.inverted; ch.invalidate(); } }, { label: 'Lock scale', on: s.lockScale, action: () => { s.lockScale = !s.lockScale; } },
        { label: 'Left axis', on: s.leftAxis, action: () => { s.leftAxis = !s.leftAxis; ch.invalidate(); } }, { label: 'Countdown to bar close', on: s.countdown, action: () => { s.countdown = !s.countdown; ch.invalidate(); } }]);
    }
    if (h.area === 'time') return menu(e, [{ label: 'Reset time scale', action: () => ch.fit() }, { label: 'Fit all data', action: () => ch.fitAll() }, { label: 'Scroll to latest', action: () => ch.scrollToEnd() }, { label: 'Go to date…', action: () => this.dialogs.goToDate(cell) }]);
    const d = dm.hitTest(h.x, h.y);
    if (d) {
      dm.sel = d.id; ch.invalidate();
      return menu(e, [{ head: TOOLS[d.tool].name }, { label: 'Settings…', action: () => this.dialogs.drawingSettings(cell, d) }, ...(TOOLS[d.tool].text ? [{ label: 'Edit text…', action: () => this.dialogs.drawingText(cell, d) }] : []),
        { label: d.locked ? 'Unlock' : 'Lock', action: () => dm.toggleLock(d) }, { label: d.hidden ? 'Show' : 'Hide', action: () => dm.toggleHide(d) }, { label: 'Duplicate', action: () => { this.history(cell); dm.duplicate(d); } },
        { label: 'Bring to front', action: () => dm.bringToFront(d) }, { label: 'Send to back', action: () => dm.sendToBack(d) },
        ...(TOOLS[d.tool].priceAlert || TOOLS[d.tool].lineAlert ? [{ label: `Add alert on ${TOOLS[d.tool].name}…`, icon: 'alert', action: () => this.drawingAlert(cell, d) }] : []),
        { label: 'Copy', key: '⌘ C', action: () => { dm.sel = d.id; dm.copy(); } },
        { label: 'Delete', key: 'Del', action: () => { this.history(cell); dm.sel = d.id; dm.deleteSelected(); } }]);
    }
    const price = h.pane?.id === 'main' ? +h.price.toFixed(2) : null, sym = cell.ins?.display || '', P = fmtPrice(price);
    const nInd = ch.indicators.size, nDr = dm.items.length;
    menu(e, [{ label: 'Reset chart view', icon: 'replay', key: '⌥ R', action: () => ch.fit() },
      ...(price ? [{ label: `Copy price ${P}`, icon: 'templates', action: () => navigator.clipboard?.writeText(String(price)) }] : []),
      { sep: 1 },
      ...(price ? [{ label: `Add alert on ${sym} at ${P}`, icon: 'alert', key: '⌥ A', action: () => this.dialogs.alert(cell, { kind: 'price', op: 'cross', value: price }) },
        ...this.tradeMenuItems(cell, h.price),
        { label: `Draw horizontal line at ${P}`, icon: 'Lines', key: '⌥ H', action: () => { this.history(cell); dm.store.add({ id: util.uid('d'), tool: 'hline', symbol: cell.ins.key, pts: [{ t: h.t, p: price }], style: { color: '#2962ff', width: 1, dash: 'solid' }, locked: false, hidden: false }); dm.emit('commit'); } }, { sep: 1 }] : []),
      { label: 'Object tree', icon: 'objects', action: () => this.openRight('objects') },
      { label: 'Chart template', icon: 'palette', action: () => this.templatesMenu(e) },
      { sep: 1 },
      { label: `Remove ${nInd} indicator${nInd === 1 ? '' : 's'}`, icon: 'trash', disabled: !nInd, action: () => { this.history(cell); for (const id of [...ch.indicators.keys()]) ch.removeIndicator(id); } },
      { label: `Remove ${nDr} drawing${nDr === 1 ? '' : 's'}`, icon: 'trash', disabled: !nDr, action: () => { this.history(cell); dm.removeAll(); } },
      { label: (ch.hiddenDrawings ? 'Show' : 'Hide') + ' drawings', icon: ch.hiddenDrawings ? 'eye' : 'eyeoff', action: () => { setHidden(this, 'drawings', !ch.hiddenDrawings); } },
      { label: (ch.hiddenIndicators ? 'Show' : 'Hide') + ' indicators', icon: ch.hiddenIndicators ? 'eye' : 'eyeoff', action: () => { setHidden(this, 'indicators', !ch.hiddenIndicators); } },
      { label: (this.tradingHidden(cell) ? 'Show' : 'Hide') + ' trading on chart', icon: this.tradingHidden(cell) ? 'eye' : 'eyeoff', action: () => this.setTradingHidden(!this.tradingHidden(cell)) },
      { sep: 1 }, { label: 'Snapshot', icon: 'camera', action: () => this.snapshotAction('download') }, { label: 'Export chart data…', icon: 'save', action: () => this.exportCSV(cell) },
      { sep: 1 }, { label: 'Settings…', icon: 'settings', action: () => this.dialogs.chartSettings(cell) }]);
  }

  plusMenu(cell, price, e) {
    if (price == null) return;
    const P = fmtPrice(+price.toFixed(2)), sym = cell.ins?.display || '', px = +price.toFixed(2);
    menu(e, [{ label: `Add alert on ${sym} at ${P}`, icon: 'alert', action: () => this.dialogs.alert(cell, { kind: 'price', op: 'cross', value: px }) },
      ...this.tradeMenuItems(cell, price),
      { label: `Draw horizontal line at ${P}`, icon: 'Lines', action: () => { this.history(cell); cell.drawings.store.add({ id: util.uid('d'), tool: 'hline', symbol: cell.ins.key, pts: [{ t: cell.chart.indexToTime(cell.chart.n - 1), p: px }], style: { color: '#2962ff', width: 1, dash: 'solid' }, locked: false, hidden: false }); cell.drawings.emit('commit'); } }]);
  }
  // ---------------------------------------------------------------- paper trading: one-click, price menus, chart objects
  initTrading() {
    this._paperSeen = new Set();
    this.on('paper', () => this.refreshTrading());
    this.on('symbol', () => this.refreshTrading());
    this.on('trade', pre => this.openRight('trade').then(() => this.emit('tradeprefill', pre || {})));
    document.addEventListener('visibilitychange', () => { if (!document.hidden) this.refreshTrading(); });
    this.refreshTrading();
  }
  tradingActions() {
    return {
      closePosition: c => this.paperCall(() => post('/api/paper/close', { key: c.ins.key }), r => r?.status === 'OPEN' ? 'Close order sent' : null),
      cancelOrder: (c, o) => this.paperCall(() => del('/api/paper/orders/' + o.id), 'Order cancelled'),
      modifyOrder: (c, o, ch) => this.paperCall(() => put('/api/paper/orders/' + o.id, ch), null),
      setBrackets: (c, ch) => this.paperCall(() => post('/api/paper/brackets', { key: c.ins.key, ...ch }), null),
      openAccount: () => this.openBottom('paper'),
    };
  }
  async paperCall(fn, ok) {
    try { const r = await fn(); if (r?.id && (r.status === 'FILLED' || r.status === 'REJECTED')) this._paperSeen.add(r.id); if (r?.status === 'REJECTED') toast('Order rejected: ' + r.reject_reason, 'error', 7000); else if (r?.status === 'FILLED') this.fillNotice(r); const m = typeof ok === 'function' ? ok(r) : ok; if (m) toast(m, 'ok'); return r; }
    catch (e) { toast(e.message, 'error'); } finally { this.emit('paper', { event: 'local' }); }
  }
  refreshTrading = debounce(async () => {
    if (document.hidden) return;                               // no work while the tab is hidden
    const keys = [...new Set(this.cells.map(c => c.ins?.key).filter(Boolean))]; if (!keys.length) return;
    try {
      const r = await get('/api/paper/chart?keys=' + encodeURIComponent(keys.join(',')));
      for (const c of this.cells) {
        const k = c.ins?.key; if (!k || !c.trading) continue;
        c.trading.setData({ key: k, meta: r.meta[k] || null, pos: r.positions.find(p => p.key === k) || null, orders: r.orders.filter(o => o.key === k), fills: r.fills.filter(f => f.key === k) });
      }
    } catch (_) { }
  }, 150);
  onPaperEvent(m) {
    if (m.event === 'fill' || m.event === 'reject') setTimeout(() => {           // own HTTP replies already notified
      if (this._paperSeen.has(m.order)) return;
      if (m.event === 'fill') this.fillNotice({ side: m.side, qty: m.qty, symbol: m.symbol, fill_price: m.price, note: m.note, bracket: m.bracket, otype: m.otype });
      else toast(`Paper order rejected (${m.symbol}): ${m.reason}`, 'error', 7000);
    }, 500);
    this.emit('paper', m);
  }
  fillNotice(o) {
    const what = o.note === 'MIS auto square-off' ? ' (MIS auto square-off)' : o.bracket ? (o.otype === 'LIMIT' ? ' (take profit)' : ' (stop loss)') : '';
    toast(`Order filled: ${o.side === 'BUY' ? 'Buy' : 'Sell'} ${fmtQty(o.qty)} ${o.symbol} @ ${fmtPrice(o.fill_price, o.fill_price < 10 ? 4 : 2)}${what}`, 'ok', 5000);
    try {                                                                          // short two-tone chime, like TradingView
      const A = this._audio || (this._audio = new (window.AudioContext || window.webkitAudioContext)()); if (A.state === 'suspended') A.resume();
      [[880, 0], [1320, 0.09]].forEach(([f, t]) => { const o2 = A.createOscillator(), g = A.createGain(); o2.frequency.value = f; o2.type = 'sine'; g.gain.setValueAtTime(0.0001, A.currentTime + t); g.gain.exponentialRampToValueAtTime(0.12, A.currentTime + t + 0.01); g.gain.exponentialRampToValueAtTime(0.0001, A.currentTime + t + 0.16); o2.connect(g).connect(A.destination); o2.start(A.currentTime + t); o2.stop(A.currentTime + t + 0.18); });
    } catch (_) { }
  }
  tradeQty(ins) { try { const v = +localStorage.getItem('mws.trade.qty.' + ins.key); return v > 0 ? v : null; } catch (_) { return null; } }
  tradeProduct(ins) {
    let p = null; try { p = localStorage.getItem('mws.trade.prod.' + ins.key); } catch (_) { }
    return p || (isGlobal(ins) || ins.type === 'FUT' || ins.type === 'OPT' ? 'NRML' : 'MIS');
  }
  marketPrice(cell, side) { const ch = cell.chart, l = ch.live || {}, r = ch.raw, last = r.close[r.close.length - 1]; return side === 'BUY' ? (l.ask || l.ltp || last) : (l.bid || l.ltp || last); }
  quickTrade(cell, side) {
    const ins = cell.ins; if (!ins) return;
    const qty = this.tradeQty(ins);
    if (!qty) { toast('Set the quantity once in the order panel; after that the chart BUY / SELL buttons trade in one click (paper).', 'info', 6000); return this.emit('trade', { side, otype: 'MARKET' }); }
    return this.paperOrder(cell, { side, otype: 'MARKET', qty });
  }
  paperOrder(cell, o) {
    const ins = cell.ins; if (!ins) return;
    return this.paperCall(() => post('/api/paper/orders', { key: ins.key, product: this.tradeProduct(ins), client_id: util.uid('ord'), ...o }),
      r => r && r.status === 'OPEN' ? `${r.side === 'BUY' ? 'Buy' : 'Sell'} ${fmtQty(r.qty)} ${r.symbol} ${r.otype === 'LIMIT' ? 'limit' : 'stop'} @ ${fmtPrice(r.price ?? r.trigger, util.decimalsFor(ins.tick || 0.05))} placed (paper)` : null);
  }
  tradeMenuItems(cell, price) {
    if (this.replay?.owns(cell)) return this.replay.menuItems(price);                     // replay account, not paper
    const ins = cell.ins; if (price == null || !ins || !isFinite(price)) return [];
    const tick = ins.tick || 0.05, px = roundTick(price, tick), qty = this.tradeQty(ins) || qtyStep(ins), P = fmtPrice(px, util.decimalsFor(tick));
    const mk = side => {
      const t = orderTypeAt(side, px, this.marketPrice(cell, side));
      return { label: `${side === 'BUY' ? 'Buy' : 'Sell'} ${fmtQty(qty)} ${ins.display} @ ${P} ${t.toLowerCase()}`, icon: 'trade',
        action: () => this.paperOrder(cell, { side, qty, otype: t === 'STOP' ? 'SL-M' : 'LIMIT', price: t === 'LIMIT' ? px : null, trigger: t === 'STOP' ? px : null }) };
    };
    return [mk('SELL'), mk('BUY'), { label: 'Create new order…', icon: 'trade', action: () => this.emit('trade', { side: 'BUY', price: px, otype: orderTypeAt('BUY', px, this.marketPrice(cell, 'BUY')) }) }];
  }
  onChartClick(cell, h) {
    if (this.replay?.picking && cell === this.replay.cell) this.replay.pick(h);
  }

  // ---------------------------------------------------------------- replay (web/js/app/replay.js)
  toggleReplay() {
    if (this.replay) return this.replay.exit();
    const c = this.activeCell; if (!c?.chart.raw.time.length || !c.ins) return;
    this.replay = new Replay(this, c);
    toast('Bar replay: click a bar on the chart to start from there', 'info');
    this.renderTop();
  }
  stopReplay() { this.replay?.destroy(); }

  // ---------------------------------------------------------------- misc
  setTheme(t) {
    this.theme = t; localStorage.setItem('mws.theme', t); document.documentElement.dataset.theme = t;
    for (const c of this.cells) { c.chart.settings.theme = t; c.chart.invalidate(); }
  }
  /** TradingView-style snapshot menu: download / copy / open in a new tab; the image is every chart of the layout with legends + watermark */
  snapshot(anchor) {
    anchor = anchor || document.querySelector('#topbar [data-a="snap"]');
    if (!anchor) return this.snapshotAction('download');
    const mac = /Mac|iPhone|iPad/.test(navigator.platform);
    menu(anchor, [{ head: 'Chart snapshot' }, { label: 'Download image', icon: 'save', key: mac ? '⌥ S' : 'Alt+S', action: () => this.snapshotAction('download') },
      { label: 'Copy image', icon: 'templates', key: mac ? '⇧ ⌘ S' : 'Ctrl+Shift+S', action: () => this.snapshotAction('copy') },
      { label: 'Open in new tab', icon: 'full', action: () => this.snapshotAction('open') }]);
  }
  snapshotCanvas() {
    const cells = this.cells.filter(c => c.chart.W && c.el.isConnected);
    if (cells.length === 1) return cells[0].chart.snapshotCanvas();
    const grid = document.getElementById('grid'), g = grid.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
    const out = document.createElement('canvas'); out.width = Math.round(g.width * dpr); out.height = Math.round(g.height * dpr);
    const x = out.getContext('2d'); x.fillStyle = getComputedStyle(grid).backgroundColor || '#2a2e39'; x.fillRect(0, 0, out.width, out.height);
    for (const c of cells) { const r = c.el.getBoundingClientRect(); x.drawImage(c.chart.snapshotCanvas(), Math.round((r.left - g.left) * dpr), Math.round((r.top - g.top) * dpr), Math.round(r.width * dpr), Math.round(r.height * dpr)); }
    return out;
  }
  snapshotName() {
    const c = this.activeCell, d = new Date(Date.now() + 19800e3).toISOString().slice(0, 19).replace('T', '_').replace(/:/g, '-');
    return `${String(c?.ins?.display || 'chart').replace(/[^\w.-]+/g, '_')}_${c?.tf || ''}_${d}.png`;
  }
  snapshotAction(kind) {
    if (!this.cells.length) return;
    let cv; try { cv = this.snapshotCanvas(); } catch (e) { return toast('Snapshot failed: ' + e.message, 'error'); }
    const blob = () => new Promise((res, rej) => cv.toBlob(b => b ? res(b) : rej(new Error('image encoding failed')), 'image/png'));
    if (kind === 'copy') {
      if (!navigator.clipboard?.write || !window.ClipboardItem) return toast('This browser cannot copy images. Use Download image.', 'warn');
      return navigator.clipboard.write([new ClipboardItem({ 'image/png': blob() })]).then(() => toast('Chart image copied to the clipboard', 'ok', 2000)).catch(e => toast('Copy failed: ' + e.message, 'error'));
    }
    const w = kind === 'open' ? window.open('', '_blank') : null;      // opened synchronously so the popup blocker allows it
    blob().then(b => {
      const url = URL.createObjectURL(b);
      if (kind === 'open') { if (w) w.location.href = url; else toast('The browser blocked the new tab. Allow pop-ups for this site, or use Download image.', 'warn'); setTimeout(() => URL.revokeObjectURL(url), 60000); return; }
      const a = document.createElement('a'); a.href = url; a.download = this.snapshotName(); document.body.append(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000); toast('Snapshot saved: ' + this.snapshotName(), 'ok', 2500);
    }).catch(e => { w?.close(); toast('Snapshot failed: ' + e.message, 'error'); });
  }
  toggleFullscreen() {
    if (document.fullscreenElement) return document.exitFullscreen().catch(() => { });
    const el = document.documentElement;
    if (!el.requestFullscreen) return toast('Fullscreen is not available in this browser', 'warn');
    el.requestFullscreen({ navigationUI: 'hide' }).catch(e => toast('Fullscreen was blocked: ' + e.message, 'warn'));
  }
  /** paper-trading objects on the chart (positions, orders, executions) mirror Chart settings > Trading */
  tradingHidden(cell = this.activeCell) { const s = cell?.chart.settings || {}; return s.tradePositions === false && s.tradeOrders === false && s.tradeExecutions === false; }
  setTradingHidden(hide) {
    this.prefs.hideTrading = !!hide; this.savePrefs();
    for (const c of this.cells) { Object.assign(c.chart.settings, { tradePositions: !hide, tradeOrders: !hide, tradeExecutions: !hide }); c.chart.invalidate(); }
    this.dirty(); this.emit('tradingvisibility', !hide);
    toast(hide ? 'Trading hidden on the chart (positions, orders, executions)' : 'Trading shown on the chart', 'ok', 2000);
  }
  exportCSV(cell) {
    const b = cell.chart.raw; let s = 'time_ist,open,high,low,close,volume\n';
    for (let i = 0; i < b.time.length; i++) s += `${new Date((b.time[i] + 19800) * 1000).toISOString().replace('Z', '+05:30')},${b.open[i]},${b.high[i]},${b.low[i]},${b.close[i]},${b.volume[i]}\n`;
    download(`${cell.ins.display}-${cell.tf}.csv`, s, 'text/csv');
  }
  async templatesMenu(anchor) {
    const c = this.activeCell;
    const list = await get('/api/docs/indicator_template').catch(() => []);
    menu(anchor, [{ head: 'Indicator templates' }, ...list.map(t => ({ label: t.name, action: async () => { const d = await get('/api/docs/indicator_template/' + t.id); this.history(c); for (const x of d.data.indicators) this.restoreIndicator(c, x); this.dirty(c); } })),
      { label: 'Save current indicators as template…', action: async () => { const n = await promptText('Indicator template', 'Name', 'My indicators'); if (!n) return; await post('/api/docs/indicator_template', { name: n, data: { indicators: c.chart.getState().indicators } }); toast('Template saved', 'ok'); } },
      { sep: 1 }, { head: 'Chart templates' }, { label: 'Apply chart template…', action: () => this.dialogs.templates(c) }, { label: 'Save chart style as template…', action: () => this.dialogs.chartSettings(c) }]);
  }
  onAlert(m) {
    // TradingView-style popup + repeating sound until acknowledged (or the alert's sound duration runs out)
    if (m.id != null) { const seen = this._seenAlerts || (this._seenAlerts = new Set()); if (seen.has(m.id)) return; seen.add(m.id); }   // one event = one popup + one ring (no doubles after a reconnect)
    const stop = playAlertSound(m.sound || JSON.parse(localStorage.getItem('mws.alertSound') || '{}'));
    let box = document.getElementById('alert-pops');
    if (!box) { box = document.createElement('div'); box.id = 'alert-pops'; document.body.append(box); }
    const card = document.createElement('div'); card.className = 'alert-pop';
    card.innerHTML = `<div class="ap-head">${ICON.alert}<b>Alert on ${esc(m.symbol || '')}</b><button class="icon-btn ap-x" title="Close">✕</button></div>
      <div class="ap-msg">${esc(m.message)}</div>
      <div class="ap-meta">${m.price != null ? 'Price ' + esc(fmtPrice(m.price)) + ' · ' : ''}${esc(util.fmtDateTime(m.ts || Date.now() / 1000))}</div>
      <div class="ap-btns"><button class="btn sm" data-ap="stop">Stop sound</button><button class="btn sm primary" data-ap="ok">OK</button></div>`;
    const close = () => { stop(); card.remove(); };
    card.onclick = e => { const b = e.target.closest('[data-ap], .ap-x'); if (!b) return; if (b.dataset.ap === 'stop') { stop(); b.disabled = true; return; } close(); };
    box.prepend(card);
    if (m.browser && 'Notification' in window && Notification.permission === 'granted') { try { new Notification(`Alert on ${m.symbol || BRAND.name}`, { body: m.message }); } catch (_) { /* unsupported */ } }
    this.emit('alert', m);
  }
  commands() {
    const c = this.activeCell, D = this.dialogs, cmds = [];
    for (const tf of ['1m', '3m', '5m', '15m', '30m', '1H', '4H', '1D', '1W', '1M']) cmds.push({ group: 'Interval', label: 'Interval ' + tfLabel(tf), run: () => this.setTf(c, tf) });
    for (const t of CHART_TYPES.filter(t => !t.disabled)) cmds.push({ group: 'Chart type', label: t.name, run: () => { this.history(c); c.chart.setType(t.id); this.renderTop(); } });
    for (const d of Object.values(INDICATORS)) cmds.push({ group: 'Add indicator', label: d.name, run: () => this.addIndicator(c, d) });
    for (const [id, t] of Object.entries(TOOLS)) cmds.push({ group: 'Drawing tool', label: t.name, key: t.key, run: () => this.setTool(id) });
    for (const p of PANELS) cmds.push({ group: 'Panel', label: 'Open ' + p.title, run: () => p.area === 'right' ? this.openRight(p.id) : this.openBottom(p.id) });
    cmds.push({ group: 'Chart', label: 'Symbol search', run: () => this.topAction('symbol') }, { group: 'Chart', label: 'Chart settings', run: () => D.chartSettings(c) },
      { group: 'Chart', label: 'Toggle log scale', key: 'Alt L', run: () => { c.chart.settings.scaleMode = c.chart.settings.scaleMode === 'log' ? 'normal' : 'log'; c.chart.invalidate(); } },
      { group: 'Chart', label: 'Toggle dark / light theme', run: () => this.setTheme(this.theme === 'dark' ? 'light' : 'dark') }, { group: 'Chart', label: 'Bar replay', run: () => this.toggleReplay() },
      { group: 'Chart', label: 'Create alert', key: 'Alt A', run: () => D.alert(c) }, { group: 'Chart', label: 'Go to date', run: () => D.goToDate(c) }, { group: 'Chart', label: 'Download chart image', key: 'Alt S', run: () => this.snapshotAction('download') },
      { group: 'Chart', label: 'Copy chart image', run: () => this.snapshotAction('copy') }, { group: 'Chart', label: 'Fullscreen mode', key: 'Shift F', run: () => this.toggleFullscreen() }, { group: 'Chart', label: 'Hide / show trading on chart', run: () => this.setTradingHidden(!this.tradingHidden()) },
      { group: 'Chart', label: 'Compare symbol', run: () => D.compare(c) }, { group: 'Workspace', label: 'Save workspace', key: 'Ctrl S', run: () => { this._dirty = true; this.saveNow(); } },
      { group: 'Help', label: 'Keyboard shortcuts', run: () => D.shortcuts() }, { group: 'Help', label: 'Guided tour', run: () => this.tour() }, { group: 'Account', label: 'Account & broker', run: () => D.account() });
    return cmds;
  }
  async tour() {
    const steps = [['Symbol & interval', 'Top bar: search any NSE/BSE/NFO/MCX instrument, switch interval (favourites are starred), chart type and indicators.'],
      ['Drawing tools', 'Left bar: cursor, lines, channels, Fibonacci, Gann, pitchforks, shapes, patterns, measure/position and annotations. Right-click a group for all tools. Double-click a drawing to edit it.'],
      ['Panels', 'Right strip: watchlist, symbol details, alerts, market depth, order ticket, object tree, assistant. Bottom tabs: screener, strategy builder and tester, paper trading, options, heatmap, script editor, journal, portfolio.'],
      ['Data', 'Two price sources (Broker account → Connection): Free data = delayed NSE/BSE prices from Yahoo Finance, no keys; Angel One API = your own SmartAPI keys, live candles and WebSocket ticks for every segment. The status bar shows which one is in use; STALE means no live ticks for 60 s during market hours.'],
      ['Safety', 'Orders are paper by default. Live orders require the operator to enable them plus a typed confirmation for every order.']];
    for (let i = 0; i < steps.length; i++) { const v = await modal({ title: `${i + 1}/${steps.length} · ${steps[i][0]}`, body: `<p>${esc(steps[i][1])}</p>`, buttons: [{ label: 'Close', value: null }, { label: i < steps.length - 1 ? 'Next' : 'Done', primary: true, value: 1 }] }); if (!v) break; }
  }

  // ---------------------------------------------------------------- keyboard
  bindKeys() {
    document.addEventListener('keydown', e => {
      if (e.target.closest?.('input,textarea,select,[contenteditable]') || document.querySelector('.modal-back')) return;
      const c = this.activeCell; if (!c) return;
      const mod = e.ctrlKey || e.metaKey, k = e.key;
      if (mod && k.toLowerCase() === 'z') { e.preventDefault(); return e.shiftKey ? this.doRedo() : this.doUndo(); }
      if (mod && k.toLowerCase() === 'y') { e.preventDefault(); return this.doRedo(); }
      if (mod && e.shiftKey && k.toLowerCase() === 's') { e.preventDefault(); return this.snapshotAction('copy'); }
      if (mod && k.toLowerCase() === 's') { e.preventDefault(); this._dirty = true; this.saveNow().then(() => toast('Workspace saved', 'ok')); return; }
      if (mod && k.toLowerCase() === 'k') { e.preventDefault(); return this.dialogs.palette(); }
      if (e.altKey) {
        const code = e.code;
        if (code === 'KeyT') return this.setTool('trend'); if (code === 'KeyH') return this.setTool('hline'); if (code === 'KeyV') return this.setTool('vline'); if (code === 'KeyF') return this.setTool('fibret');
        if (code === 'KeyR' && e.shiftKey) return this.setTool('rect'); if (code === 'KeyR') return c.chart.fit(); if (code === 'KeyA') return this.dialogs.alert(c);
        if (code === 'KeyS') { e.preventDefault(); return this.snapshotAction('download'); }
        if (code === 'KeyI') { c.chart.settings.inverted = !c.chart.settings.inverted; return c.chart.invalidate(); }
        if (code === 'KeyL') { c.chart.settings.scaleMode = c.chart.settings.scaleMode === 'log' ? 'normal' : 'log'; return c.chart.invalidate(); }
        return;
      }
      if (mod && k.toLowerCase() === 'c' && !e.shiftKey && !String(getSelection?.() || '')) { if (c.drawings.copy()) { e.preventDefault(); toast('Drawing copied', 'ok', 1200); } return; }
      if (mod && k.toLowerCase() === 'v' && !e.shiftKey) { if (c.drawings.paste()) e.preventDefault(); return; }
      if (k === 'Enter' && c.drawings.creating) { e.preventDefault(); c.drawings.finishPoly(); return; }
      if (k === 'Escape') { const busy = c.drawings.cancel(); if (!busy && c.drawings.tool === 'cursor') c.drawings.deselect(); this.setTool('cursor'); closePop(); return; }
      if (k === 'Delete' || k === 'Backspace') { if (c.drawings.selected()) { this.history(c); c.drawings.deleteSelected(); } return; }
      if (this.replay && (k === ' ' || (e.shiftKey && k === 'ArrowDown'))) { e.preventDefault(); return this.replay.togglePlay(); }
      if (this.replay && e.shiftKey && k === 'ArrowRight') { e.preventDefault(); return this.replay.stepForward(); }
      if (k === 'ArrowLeft' || k === 'ArrowRight') { c.chart.view.end += (k === 'ArrowLeft' ? -1 : 1) * (e.shiftKey ? 10 : 1); c.chart._userView?.(); c.chart.invalidate(); return; }
      if (k === 'ArrowUp' || k === 'ArrowDown') { c.chart.view.spacing = util.clamp(c.chart.view.spacing * (k === 'ArrowUp' ? 1.15 : 0.87), 0.5, 80); c.chart.invalidate(); e.preventDefault(); return; }
      if (k === '/') { e.preventDefault(); return this.dialogs.indicators(c); }
      if (k.toLowerCase() === 'f' && e.shiftKey && !mod) { e.preventDefault(); return this.toggleFullscreen(); }   // Shift+F (TradingView); plain F opens symbol search
      if (/^[0-9]$/.test(k) && !mod) { e.preventDefault(); return this.dialogs.customTf(c, k); }
      if (/^[a-zA-Z]$/.test(k) && !mod) { e.preventDefault(); this.dialogs.symbolSearch(k).then(i => i && this.openSymbol(i)); }
    });
  }
}

const app = new App();
window.mws = app;   // debugging handle (no secrets live in the browser)
app.boot().catch(e => { console.error(e); document.body.insertAdjacentHTML('beforeend', `<div class="empty">Failed to start: ${esc(e.message)}</div>`); });
