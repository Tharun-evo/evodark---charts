// Alerts manager: server-side alerts (run without the browser), status, pause/resume, delete, history log.
import { ICON, menu, confirm, promptText, toast } from '../ui.js';
import { esc, fmtDateTime } from '../../core/util.js';

function describe(a) {
  const p = a.params || {};
  if (a.kind === 'price') return `Price ${p.op.replace('_', ' ')} ${p.value}`;
  if (a.kind === 'percent') return `Change ${p.op} ${p.value}%`;
  if (a.kind === 'volume') return `Volume above ${Number(p.value).toLocaleString('en-IN')}`;
  if (a.kind === 'watchlist') return `Any of ${p.keys?.length || 0} watchlist symbols ${p.op} ${p.value}%`;
  if (a.kind === 'portfolio') return `Paper ${p.metric} ${p.op} ${p.value}`;
  if (a.kind === 'line') {
    const opTxt = { cross: 'Crossing', cross_up: 'Crossing Up', cross_down: 'Crossing Down' }[p.op] || 'Crossing';
    const ext = p.extend_left && p.extend_right ? ', extended both ways' : p.extend_right ? ', extended right' : p.extend_left ? ', extended left' : '';
    return `${opTxt} trend line ${p.p1} (${fmtDateTime(p.t1)}) → ${p.p2} (${fmtDateTime(p.t2)})${ext}`;
  }
  const r = p.rule || p.entry;
  const op = n => typeof n === 'number' ? n : `${n.ind}${n.params?.length ? '(' + n.params.length + ')' : ''}`;
  const d = r?.left ? `${op(r.left)} ${r.op.replace('_', ' ')} ${op(r.right)}` : r?.any ? `${op(r.any[0].left)} crosses ${op(r.any[0].right)}` : 'custom condition';
  return `${a.kind === 'strategy' ? 'Strategy' : 'Indicator'} ${p.tf}: ${d}`;
}

export default {
  id: 'alerts', title: 'Alerts', area: 'right', icon: ICON.alert,
  mount(el, app) {
    let tab = 'list';
    el.innerHTML = `<div class="row" style="padding:8px 10px"><div class="tabs grow"><button class="tab on" data-t="list">Alerts</button><button class="tab" data-t="log">Log</button></div><button class="btn sm primary" id="al-new">${ICON.plus} New</button></div><div style="padding:0 10px 6px"><input class="input" id="al-q" placeholder="Search alerts" style="width:100%;height:30px"></div><div id="al-body"></div>`;
    const body = el.querySelector('#al-body');
    async function draw() {
      try {
        if (tab === 'list') {
          const q = (el.querySelector('#al-q')?.value || '').toLowerCase();
          const rows = (await app.api.get('/api/alerts')).filter(a => !q || (a.symbol + ' ' + describe(a) + ' ' + (a.message || '')).toLowerCase().includes(q));
          body.innerHTML = rows.length ? rows.map(a => `<div class="ot-row" data-id="${a.id}" style="align-items:flex-start;border-bottom:1px solid var(--border)"><div class="grow"><div><b>${esc(a.symbol || a.key)}</b> <span class="chip ${a.status === 'active' ? 'up' : a.status === 'triggered' ? 'warn' : ''}">${esc(a.status)}</span></div>
            <div class="muted" style="font-size:12px">${esc(describe(a))} · ${a.repeat === 'once' ? 'once' : 'every time'}${a.expires ? ' · until ' + fmtDateTime(a.expires) : ''}</div>
            <div class="muted" style="font-size:11px">${esc(a.channels.join(', '))}${a.last_trigger ? ' · last ' + fmtDateTime(a.last_trigger) : ''}${a.message ? ' · ' + esc(a.message) : ''}</div></div>
            <button class="icon-btn" data-act="more" title="Actions">⋯</button></div>`).join('') : '<div class="empty">No alerts. Create one from the toolbar, the chart menu, a horizontal line or a watchlist symbol.<br>Alerts are evaluated on the server, so they fire even when this page is closed.</div>';
        } else {
          const ev = await app.api.get('/api/alerts/events');
          body.innerHTML = ev.length ? `<table class="tbl"><tbody>${ev.map(e => `<tr><td style="white-space:normal">${esc(e.message)}<div class="muted" style="font-size:11px">${fmtDateTime(e.ts)} · ${esc(Object.entries(JSON.parse(e.delivered || '{}')).map(([k, v]) => k + ': ' + v).join(', '))}</div></td></tr>`).join('')}</tbody></table>` : '<div class="empty">No alerts have fired yet.</div>';
        }
      } catch (e) { body.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
    }
    el.onclick = async e => {
      const t = e.target.closest('.tab'); if (t) { tab = t.dataset.t; el.querySelectorAll('.tab').forEach(x => x.classList.toggle('on', x === t)); return draw(); }
      if (e.target.closest('#al-new')) return app.dialogs.alert(app.active());
      const r = e.target.closest('[data-id]'); if (!r) return;
      const id = +r.dataset.id, rows = await app.api.get('/api/alerts'), a = rows.find(x => x.id === id);
      if (e.target.closest('[data-act]')) menu(e.target, [
        { label: a.status === 'active' ? 'Pause' : 'Re-arm / resume', action: async () => { await app.api.put('/api/alerts/' + id, { status: a.status === 'active' ? 'paused' : 'active' }); draw(); } },
        { label: 'Clone', action: async () => { const { id: _i, user_id, created, last_trigger, status, ...rest } = a; await app.api.post('/api/alerts', { ...rest, key: a.key, params: a.params, channels: a.channels }); draw(); } },
        { label: 'Edit message…', action: async () => { const m = await promptText('Alert message', 'Message', a.message || ''); if (m != null) { await app.api.put('/api/alerts/' + id, { message: m }); draw(); } } },
        ...(a.key.includes(':') ? [{ label: 'Open chart', action: () => app.openSymbol(a.key) }] : []),
        { label: 'Delete', action: async () => { if (await confirm('Delete alert', 'Delete this alert?', true)) { await app.api.del('/api/alerts/' + id); draw(); } } }]);
    };
    el.querySelector('#al-q').oninput = () => draw();
    const off1 = app.on('alerts', () => draw()), off2 = app.on('alert', () => draw());
    return { show: draw, destroy() { off1(); off2(); } };
  },
};
