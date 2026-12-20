'use strict';
/* Admin panel: overview, TV health, network scan, network tools, log. Uses the helpers and state in
   app.js, which opens and closes the panel (adminEnter, adminLeave) and passes on scan events. */

const A = {
  tab: store.get('tvc.atab', 'overview'),
  overview: null,
  scan: null,
  history: [],
  scanning: false,
  progress: null,
  tvs: null,
  log: [],
  logFile: '',
  logLevel: store.get('tvc.loglevel', 'INFO'),
  logSearch: '',
  netFilter: '',
  network: '',
  tool: store.get('tvc.tool', 'ping'),
  toolBusy: false,
  results: [],
  logTimer: null,
};

const fmtTime = (ts) => (ts ? new Date(ts * 1000).toLocaleString() : 'never');
const ago = (ts) => {
  if (!ts) return 'never';
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} days ago`;
};
const dur = (s) => (s < 3600 ? `${Math.floor(s / 60)} min` : `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`);
const bytes = (n) => (n > 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.round(n / 1e3)} KB`);
const SEV = { high: 'High', medium: 'Medium', info: 'Info' };

/* ================================================================ open / close / tabs */
const adminOpen = () => S.view === 'admin';
function adminEnter() { adminSwitch(A.tab); }
function adminLeave() { stopLogTimer(); }
function adminSwitch(tab) {
  A.tab = tab;
  store.set('tvc.atab', tab);
  $$('#adminTabs [data-atab]').forEach((b) => b.setAttribute('aria-selected', String(b.dataset.atab === tab)));
  $$('#adminView [data-apanel]').forEach((p) => { p.hidden = p.dataset.apanel !== tab; });
  stopLogTimer();
  if (tab === 'overview') loadOverview();
  if (tab === 'network') loadScan();
  if (tab === 'tvs') loadTvs();
  if (tab === 'tools') renderTools();
  if (tab === 'log') { loadLog(); if ($('#logAuto').checked) A.logTimer = setInterval(loadLog, 4000); }
}
function stopLogTimer() { clearInterval(A.logTimer); A.logTimer = null; }

function adminEvent(ev) {
  if (ev.type !== 'netscan') return;
  if (ev.state === 'running') {
    A.scanning = true;
    A.progress = ev;
  } else {
    A.scanning = false;
    A.progress = null;
    if (ev.state === 'error') toast(ev.error, 'err');
    if (ev.state === 'done') {
      toast('Network scan finished', 'ok');
      if (adminOpen()) { loadScan(); if (A.tab === 'overview') loadOverview(); }
    }
  }
  if (adminOpen() && A.tab === 'network') renderNetwork();
  if (adminOpen() && A.tab === 'overview') renderOverview();
}

async function startNetScan() {
  try {
    await api('/api/admin/netscan', { method: 'POST', body: { network: A.network || null } });
    A.scanning = true;
    A.progress = { phase: 'Starting', done: 0, total: 0 };
    renderNetwork();
    renderOverview();
  } catch (e) { toast(e.message, 'err'); }
}

/* ================================================================ overview */
async function loadOverview() {
  try {
    A.overview = await api('/api/admin/overview');
    A.scanning = A.scanning || A.overview.scanning;
  } catch (e) { toast(e.message, 'err'); }
  renderOverview();
}

function card(title, iconName, body) {
  return `<div class="a-card"><h3 class="a-card-title">${icon(iconName)}${esc(title)}</h3>${body}</div>`;
}
const factList = (rows) => `<dl class="facts">${factRows(rows)}</dl>`;

function renderOverview() {
  const box = $('#aOverview');
  const o = A.overview;
  if (!o) { box.innerHTML = loadingHtml(); return; }
  const n = o.network, a = o.app, t = o.tvs, s = o.last_scan;
  const ifaces = n.interfaces.map((i) => `<div class="mono">${esc(i.ip)}/${esc(i.prefix)}</div><div class="muted small">${esc(i.name)}</div>`).join('') || 'not connected';
  const scanBody = A.scanning
    ? `<div class="row gap"><div class="spinner"></div>Scanning… ${esc(progressText())}</div>`
    : s
      ? factList([
        ['Network', `<span class="mono">${esc(s.network)}</span>`],
        ['When', esc(`${fmtTime(s.started)} (${ago(s.started)})`)],
        ['Devices', `${s.devices} <span class="muted">(${s.new} new, ${s.gone} gone)</span>`],
        ['Findings', sevBadges(s.high, s.medium)],
      ])
      : '<p class="muted">No scan yet. A scan lists every device on your network, what it is, and anything risky it has open.</p>';
  box.innerHTML = `<div class="a-grid">
    ${card('This device and network', 'radar', factList([
      ['Computer', esc(n.hostname)],
      ['Addresses', ifaces],
      ['Router', n.gateway ? `<span class="mono">${esc(n.gateway)}</span> ${n.gateway_ms != null ? `<span class="muted">answers in ${esc(n.gateway_ms)} ms</span>` : '<span class="warn-text">not answering</span>'}` : 'unknown'],
    ]))}
    ${card('TVs', 'tv', factList([
      ['Online', `${t.online} of ${t.total}`],
      ['Paired links', String(t.paired_connections)],
      ['Commands', `${t.commands_ok} ok · <span class="${t.commands_failed ? 'warn-text' : ''}">${t.commands_failed} failed</span>`],
    ]) + '<button class="link" data-goto="tvs">See TV health →</button>')}
    ${card('Network scan', 'shield', scanBody + `<div class="row gap a-actions"><button class="btn primary" data-act="scan" ${A.scanning ? 'disabled' : ''}>${icon('radar')}Scan network</button><button class="btn" data-goto="network">View devices</button></div>`)}
    ${card('App', 'info', factList([
      ['Version', esc(`${a.name} ${a.version}`)],
      ['Running', esc(`${dur(a.uptime_s)} (since ${fmtTime(a.started)})`)],
      ['Python', esc(`${a.python} on ${a.os}`)],
      ['Phone access', a.lan_url ? `<span class="mono">${esc(a.lan_url)}</span>` : 'off'],
      ['Data folder', `<span class="mono small">${esc(a.data_dir)}</span>`],
      ['Log', `${bytes(a.log_bytes)} <button class="link" data-goto="log">open</button>`],
    ]))}
  </div>`;
}

function sevBadges(high, medium) {
  if (!high && !medium) return '<span class="sev ok">No problems</span>';
  return `${high ? `<span class="sev high">${high} high</span>` : ''} ${medium ? `<span class="sev medium">${medium} medium</span>` : ''}`;
}
function progressText() {
  const p = A.progress;
  if (!p) return '';
  return p.total ? `${p.phase} (${p.done}/${p.total})` : p.phase;
}

/* ================================================================ network */
async function loadScan(id) {
  try {
    if (id) {
      A.scan = await api(`/api/admin/netscan/${encodeURIComponent(id)}`);
    } else {
      const r = await api('/api/admin/netscan');
      A.scan = r.scan;
      A.history = r.history;
      A.scanning = r.scanning;
      A.progress = r.progress || A.progress;
    }
    if (!A.overview) A.overview = await api('/api/admin/overview');
  } catch (e) { toast(e.message, 'err'); }
  renderNetwork();
}

function renderNetwork() {
  const nets = A.overview ? A.overview.network.interfaces : [];
  const sel = $('#netSelect');
  const opts = nets.map((i) => `<option value="${esc(i.network)}">${esc(i.network)} · ${esc(i.name)}</option>`).join('');
  if (sel.dataset.opts !== opts) { sel.innerHTML = opts || '<option value="">Main network</option>'; sel.dataset.opts = opts; }
  if (A.network) sel.value = A.network;
  const hist = $('#netHistory');
  const hopts = A.history.map((h) => `<option value="${esc(h.id)}">${esc(fmtTime(h.started))} · ${h.devices} devices</option>`).join('');
  if (hist.dataset.opts !== hopts) { hist.innerHTML = hopts || '<option value="">No scans yet</option>'; hist.dataset.opts = hopts; }
  if (A.scan) hist.value = A.scan.id;

  $('#netScanBtn').disabled = A.scanning;
  $('#netScanBtn').classList.toggle('busy', A.scanning);
  const prog = $('#netProgress');
  prog.hidden = !A.scanning;
  if (A.scanning) {
    const p = A.progress || {};
    const pct = p.total ? Math.round((100 * p.done) / p.total) : 8;
    prog.innerHTML = `<div class="row gap"><div class="spinner"></div><span>${esc(progressText() || 'Scanning…')}</span></div><div class="bar"><span style="width:${pct}%"></span></div>`;
  }

  const out = $('#netResults');
  const s = A.scan;
  if (!s) {
    out.innerHTML = '<div class="placeholder">No scan yet. Click <b>Scan network</b> to list every device on your network. It takes about 15 seconds and only uses normal connection checks.</div>';
    return;
  }
  const q = A.netFilter.trim().toLowerCase();
  const hosts = s.hosts.filter((h) => !q || [h.ip, h.mac, h.name, h.hostname, h.label, h.manufacturer, h.model, ...(h.services || []), ...h.ports.map(String)]
    .some((v) => String(v || '').toLowerCase().includes(q)));
  const kinds = Object.entries(s.summary.kinds).sort((x, y) => y[1] - x[1]);
  const findings = s.findings.filter((f) => f.severity !== 'info');
  const infos = s.findings.filter((f) => f.severity === 'info');
  out.innerHTML = `
    <div class="a-summary">
      <div class="stat"><b>${s.summary.devices}</b><span>devices</span></div>
      <div class="stat"><b>${s.summary.new}</b><span>new</span></div>
      <div class="stat"><b>${s.summary.gone}</b><span>gone</span></div>
      <div class="stat"><b class="${s.summary.high ? 'danger-text' : ''}">${s.summary.high}</b><span>high risk</span></div>
      <div class="stat"><b class="${s.summary.medium ? 'warn-text' : ''}">${s.summary.medium}</b><span>medium</span></div>
      <div class="muted small grow">${esc(s.network)} · ${esc(fmtTime(s.started))} · ${esc(s.duration_s)} s<br>${kinds.map(([k, v]) => `${v} ${esc(KIND_LABEL[k] || k)}`).join(' · ')}</div>
    </div>
    <h3 class="section-title">Security check</h3>
    ${findings.length ? `<div class="findings">${findings.map(findingHtml).join('')}</div>` : '<div class="tip">Nothing risky found: no Telnet, open Android debugging, FTP, VNC or ARP spoofing.</div>'}
    ${infos.length ? `<details class="more"><summary>${infos.length} informational note${infos.length > 1 ? 's' : ''}</summary><div class="findings">${infos.map(findingHtml).join('')}</div></details>` : ''}
    <h3 class="section-title">Devices</h3>
    <div class="table-wrap"><table class="a-table">
      <thead><tr><th>Address</th><th>Device</th><th>Hardware address</th><th>Open ports</th><th>Ping</th><th></th></tr></thead>
      <tbody>${hosts.map(hostRow).join('') || '<tr><td colspan="6" class="muted">No devices match the filter.</td></tr>'}</tbody>
    </table></div>
    ${s.gone.length ? `<h3 class="section-title">Not seen this time</h3><div class="muted small">${s.gone.map((g) => `${esc(g.ip)} ${esc(g.name || g.label || '')}`).join('<br>')}</div>` : ''}`;
}

const KIND_LABEL = {
  this_pc: 'this device', router: 'router', tv: 'TV (added)', tv_candidate: 'possible TV', cast: 'Cast', printer: 'printer',
  speaker: 'speaker', apple: 'Apple', media_server: 'media server', camera: 'camera', computer: 'computer',
  nas: 'storage/hub', phone: 'phone/tablet/watch', console: 'game console', access_point: 'access point', unknown: 'unknown',
};

function findingHtml(f) {
  return `<div class="finding ${esc(f.severity)}"><span class="sev ${esc(f.severity)}">${esc(SEV[f.severity] || f.severity)}</span>
    <div><b>${esc(f.title)}</b> <span class="muted">· <span class="mono">${esc(f.host)}</span> ${esc(f.device || '')}</span><div class="small">${esc(f.detail)}</div></div></div>`;
}

function hostRow(h) {
  const names = [h.name, h.hostname && h.hostname !== h.name ? h.hostname : null].filter(Boolean);
  const extra = [h.manufacturer, h.model].filter(Boolean).join(' ');
  const ports = h.ports.map((p) => {
    const risky = [23, 5555, 21, 5900].includes(p);
    return `<span class="port ${risky ? 'risky' : ''}" title="${esc(h.port_names[String(p)] || '')}">${p}</span>`;
  }).join('');
  const worst = h.notes.find((n) => n.severity === 'high') || h.notes.find((n) => n.severity === 'medium');
  return `<tr class="${h.new ? 'is-new' : ''}">
    <td class="mono">${esc(h.ip)}${h.new ? ' <span class="sev new">new</span>' : ''}</td>
    <td><div><b>${esc(h.label)}</b>${worst ? ` <span class="sev ${esc(worst.severity)}" title="${esc(worst.title)}">!</span>` : ''}</div>
      ${names.length ? `<div class="small">${esc(names.join(' · '))}</div>` : ''}
      ${extra ? `<div class="muted small">${esc(extra)}</div>` : ''}
      ${h.services && h.services.length ? `<div class="muted small">${esc(h.services.join(', '))}</div>` : ''}</td>
    <td class="mono small">${esc(h.mac || '—')}${h.private_mac ? '<div class="muted">private</div>' : ''}</td>
    <td><div class="ports">${ports || '<span class="muted small">none</span>'}</div></td>
    <td class="small">${h.latency_ms != null ? `${esc(h.latency_ms)} ms` : '—'}</td>
    <td class="row-actions">
      ${h.can_add_tv ? `<button class="btn small-btn primary" data-addtv="${esc(h.ip)}">Add TV</button>` : ''}
      ${h.known_tv_id ? `<button class="btn small-btn" data-opentv="${esc(h.known_tv_id)}">Open</button>` : ''}
      <button class="btn small-btn" data-tools="${esc(h.ip)}" title="Network tools for this device">Tools</button>
    </td></tr>`;
}

/* ================================================================ TV health */
async function loadTvs() {
  try { A.tvs = (await api('/api/admin/tvs')).tvs; } catch (e) { toast(e.message, 'err'); }
  renderTvs();
}

function statLine(st) {
  const parts = [`${st.ok} ok`, `<span class="${st.failed ? 'warn-text' : ''}">${st.failed} failed</span>`];
  if (st.success_pct != null) parts.push(`${st.success_pct}% success`);
  if (st.avg_ms != null) parts.push(`avg ${st.avg_ms} ms`);
  return parts.join(' · ');
}

function renderTvs() {
  const box = $('#aTvs');
  if (!A.tvs) { box.innerHTML = loadingHtml(); return; }
  if (!A.tvs.length) { box.innerHTML = '<div class="placeholder">No TVs added yet.</div>'; return; }
  box.innerHTML = A.tvs.map((t) => {
    const state = t.reachable ? 'on' : t.reachable === false ? 'off' : 'unknown';
    const c = t.commands;
    return `<div class="a-card">
      <div class="row gap"><span class="dot ${state === 'on' ? 'on' : ''}"></span><h3 class="grow">${esc(t.name)}</h3>
        <button class="btn small-btn" data-opentv="${esc(t.id)}">Open remote</button>
        <button class="btn small-btn" data-tools="${esc(t.host)}">Tools</button></div>
      ${factList([
        ['Model', esc([t.brand, t.model].filter(Boolean).join(' ') || '—')],
        ['Address', `<span class="mono">${esc(t.host)}</span> · MAC <span class="mono">${esc(t.mac || 'unknown')}</span>`],
        ['Status', esc(`${state === 'on' ? 'Online' : state === 'off' ? 'Offline' : 'Unknown'}, power ${t.power}`)
          + (t.online_since ? ` <span class="muted">· online for ${esc(dur(Date.now() / 1000 - t.online_since))}</span>` : '')],
        ['Last seen', esc(ago(t.last_seen))],
        ['Dropped off', `${t.went_offline}× this session`],
        ['Commands', statLine(c)],
        ['Last error', c.last_error ? `<span class="warn-text">${esc(c.last_error.message)}</span> <span class="muted small">(${esc(c.last_error.what || '')}, ${esc(ago(c.last_error.time))})</span>` : 'none'],
      ])}
      <div class="table-wrap"><table class="a-table">
        <thead><tr><th>Connection</th><th>Status</th><th>Port</th><th>Commands</th><th>Last error</th></tr></thead>
        <tbody>${t.connections.map((k) => `<tr>
          <td><b>${esc(k.label)}</b></td>
          <td><span class="chip ${k.status === 'ready' ? 'ok' : k.status === 'error' ? 'err' : ''}">${esc(k.paired ? k.status : 'not paired')}</span>${k.error ? `<div class="muted small">${esc(k.error)}</div>` : ''}</td>
          <td class="mono small">${esc(k.port || '—')}</td>
          <td class="small">${statLine(k.stats)}</td>
          <td class="small">${k.stats.last_error ? `${esc(k.stats.last_error.message)}<div class="muted">${esc(ago(k.stats.last_error.time))}</div>` : '—'}</td>
        </tr>`).join('')}</tbody></table></div>
    </div>`;
  }).join('');
}

/* ================================================================ tools */
const TOOLS = {
  ping: { label: 'Ping', fields: ['host'], help: 'Checks that a device answers and how fast (4 pings).' },
  traceroute: { label: 'Traceroute', fields: ['host'], help: 'Shows each hop (router) between this device and an address.' },
  dns: { label: 'DNS lookup', fields: ['host'], help: 'Looks up a name\'s addresses, or the name for an address.' },
  ports: { label: 'Port scan', fields: ['host', 'ports'], help: 'Checks which services a device on your network has open. Local devices only.' },
  banner: { label: 'Service banner', fields: ['host', 'port'], help: 'Shows what a service says about itself (e.g. web server name and version). Local devices only.' },
  tls: { label: 'TLS certificate', fields: ['host', 'port'], help: 'Inspects a device\'s HTTPS certificate: issuer, expiry, protocol version. Local devices only.' },
  wol: { label: 'Wake-on-LAN', fields: ['mac', 'host'], help: 'Sends a "wake up" packet to a device that supports Wake-on-LAN.' },
  arp: { label: 'ARP table check', fields: [], help: 'Lists the devices this one has talked to recently and checks for ARP spoofing.' },
};

function renderTools() {
  const t = TOOLS[A.tool] || TOOLS.ping;
  $$('#toolPick [data-tool]').forEach((b) => b.setAttribute('aria-selected', String(b.dataset.tool === A.tool)));
  $('#toolHelp').textContent = t.help;
  $$('#toolForm [data-field]').forEach((el) => { el.hidden = !t.fields.includes(el.dataset.field); });
  $('#toolHostLabel').textContent = A.tool === 'wol' ? 'Device address (optional, helps on some networks)' : 'Device address or name';
  if (A.tool === 'tls' && !$('#toolPort').value) $('#toolPort').value = '443';
  $('#toolRun').disabled = A.toolBusy;
  $('#toolRun').classList.toggle('busy', A.toolBusy);
  $('#toolResults').innerHTML = A.results.map(resultHtml).join('') || '<div class="placeholder">Results show up here.</div>';
}

async function runTool() {
  const body = { host: $('#toolHost').value.trim(), port: $('#toolPort').value.trim(), ports: $('#toolPorts').value.trim(), mac: $('#toolMac').value.trim() };
  const t = TOOLS[A.tool];
  if (t.fields.includes('host') && A.tool !== 'wol' && !body.host) { toast('Enter a device address first', 'err'); return; }
  A.toolBusy = true;
  renderTools();
  const started = Date.now();
  try {
    const res = await api(`/api/admin/tools/${A.tool}`, { method: 'POST', body });
    A.results.unshift({ ...res, _when: started, _ms: Date.now() - started });
  } catch (e) {
    A.results.unshift({ tool: A.tool, target: body.host || body.mac, _error: e.message, _when: started });
  }
  A.results = A.results.slice(0, 20);
  A.toolBusy = false;
  renderTools();
}

function resultHtml(r) {
  const title = `${TOOLS[r.tool]?.label || r.tool}${r.target ? ` · ${r.target}` : ''}`;
  let body = '';
  if (r._error) body = `<div class="danger-text">${esc(r._error)}</div>`;
  else if (r.tool === 'ping') {
    body = r.replies
      ? `<b>${r.replies}/${r.sent} replies</b> · ${r.loss_pct}% loss · min ${r.min_ms} / avg ${r.avg_ms} / max ${r.max_ms} ms`
      : `<b class="warn-text">No replies</b> <span class="muted">(the device may be off, or block pings)</span>`;
  } else if (r.tool === 'traceroute') {
    body = r.hops.length ? `<ol class="hops">${r.hops.map((h) => `<li><span class="mono">${esc(h.ip || '*')}</span> <span class="muted">${h.ms != null ? `${esc(h.ms)} ms` : 'no answer'}</span></li>`).join('')}</ol>` : '<span class="muted">No hops reported.</span>';
  } else if (r.tool === 'dns') {
    body = factList([
      ['Addresses', esc(r.addresses.join(', ') || 'none')],
      ['Name', esc(r.reverse || '—')],
      ...(r.lookup_ms != null ? [['Lookup time', `${esc(r.lookup_ms)} ms`]] : []),
    ]);
  } else if (r.tool === 'ports') {
    body = `<div class="muted small">${r.scanned} ports on <span class="mono">${esc(r.ip)}</span> in ${esc(r.duration_s)} s</div>`
      + (r.open.length ? `<div class="table-wrap"><table class="a-table"><thead><tr><th>Port</th><th>Service</th><th>Connect time</th></tr></thead><tbody>${r.open.map((p) => `<tr><td class="mono">${p.port}</td><td>${esc(p.service || 'unknown')}</td><td class="small">${esc(p.ms)} ms</td></tr>`).join('')}</tbody></table></div>` : '<div>No open ports found.</div>');
  } else if (r.tool === 'banner') {
    body = `<div class="muted small">${esc(r.ip)}:${r.port}${r.tls ? ' (TLS)' : ''} · ${esc(r.probe)}${r.server ? ` · Server: <b>${esc(r.server)}</b>` : ''}</div><pre class="out">${esc(r.banner)}</pre>`;
  } else if (r.tool === 'tls') {
    const c = r.certificate;
    body = factList([
      ['Protocol', esc(`${r.protocol} · ${r.cipher}`)],
      ['Issued to', esc(c.subject)],
      ['Issued by', esc(c.issuer + (c.self_signed ? ' (self-signed)' : ''))],
      ['Valid until', `${esc(new Date(c.valid_until).toLocaleDateString())} <span class="${c.days_left < 30 ? 'warn-text' : 'muted'}">(${c.expired ? 'expired' : `${c.days_left} days left`})</span>`],
      ['Other names', esc(c.alt_names.join(', ') || '—')],
      ['Key', esc(`${c.key_bits || '?'} bits, ${c.signature || '?'}`)],
      ['SHA-256', `<span class="mono small break">${esc(c.sha256)}</span>`],
    ]) + (r.notes.length ? r.notes.map((n) => `<div class="tip">${esc(n)}</div>`).join('') : '');
  } else if (r.tool === 'wol') {
    body = `Wake-up packet sent to <span class="mono">${esc(r.mac)}</span>${r.host ? ` (via ${esc(r.host)})` : ''}.`;
  } else if (r.tool === 'arp') {
    body = (r.findings.length ? `<div class="findings">${r.findings.map((f) => findingHtml(f)).join('')}</div>` : '<div class="tip">No signs of ARP spoofing.</div>')
      + `<div class="table-wrap"><table class="a-table"><thead><tr><th>Address</th><th>Hardware address</th><th>Type</th></tr></thead><tbody>${r.entries.map((e) => `<tr><td class="mono">${esc(e.ip)}${e.ip === r.gateway ? ' <span class="muted">router</span>' : ''}</td><td class="mono">${esc(e.mac)}${e.private_mac ? ' <span class="muted">private</span>' : ''}</td><td class="small">${esc(e.type)}</td></tr>`).join('')}</tbody></table></div>`;
  }
  const raw = r.output ? `<details class="more"><summary>Full output</summary><pre class="out">${esc(r.output)}</pre></details>` : '';
  return `<div class="a-card result"><div class="row gap"><b class="grow">${esc(title)}</b><span class="muted small">${esc(new Date(r._when).toLocaleTimeString())}</span></div>${body}${raw}</div>`;
}

function useTools(host) {
  $('#toolHost').value = host;
  if (!['ping', 'ports', 'banner', 'tls', 'traceroute', 'dns'].includes(A.tool)) A.tool = 'ports';
  adminSwitch('tools');
}

/* ================================================================ log */
async function loadLog() {
  try {
    const r = await api('/api/admin/log?lines=800');
    A.log = r.lines;
    A.logFile = r.file;
  } catch (e) { toast(e.message, 'err'); stopLogTimer(); }
  renderLog();
}

const LEVELS = { DEBUG: 0, INFO: 1, WARNING: 2, ERROR: 3, CRITICAL: 4 };
function renderLog() {
  const min = LEVELS[A.logLevel] ?? 0;
  const q = A.logSearch.trim().toLowerCase();
  const rows = A.log.filter((l) => (LEVELS[l.level] ?? 1) >= min && (!q || `${l.message} ${l.source}`.toLowerCase().includes(q)));
  $('#logFile').textContent = A.logFile;
  const box = $('#logLines');
  const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
  box.innerHTML = rows.map((l) => `<div class="log-line lv-${esc(l.level.toLowerCase())}"><span class="lt">${esc(l.time.slice(5))}</span><span class="ll">${esc(l.level)}</span><span class="lm">${esc(l.message)}</span></div>`).join('')
    || '<div class="placeholder">Nothing logged at this level.</div>';
  if (atBottom) box.scrollTop = box.scrollHeight;
}

/* ================================================================ reports */
async function saveReport() {
  try {
    const r = await api('/api/admin/report', { method: 'POST' });
    const local = ['127.0.0.1', 'localhost', '[::1]'].includes(location.hostname) && document.documentElement.dataset.platform !== 'android';
    openModal('Report saved').body(`<p>Saved a readable report and a JSON copy:</p><p class="mono small break">${esc(r.text)}</p>
      <p class="small">It lists your TVs and their health, every device from the latest network scan, the security check, and recent errors. It never includes pairing keys.</p>`)
      .actions([
        ...(local ? [{ label: 'Open folder', onClick: async (ctx) => { ctx.close(); try { await api('/api/admin/open-folder', { method: 'POST', body: { which: 'reports' } }); } catch (e) { toast(e.message, 'err'); } } }] : []),
        { label: 'Done', primary: true },
      ]);
  } catch (e) { toast(e.message, 'err'); }
}

/* ================================================================ wiring */
function wireAdmin() {
  $('#adminClose').addEventListener('click', () => go('tv'));
  $('#adminTabs').addEventListener('click', (e) => { const b = e.target.closest('[data-atab]'); if (b) adminSwitch(b.dataset.atab); });
  $('#reportSave').addEventListener('click', saveReport);
  $('#adminView').addEventListener('click', async (e) => {
    const go = e.target.closest('[data-goto]');
    if (go) return adminSwitch(go.dataset.goto);
    if (e.target.closest('[data-act=scan]')) return startNetScan();
    const add = e.target.closest('[data-addtv]');
    if (add) {
      add.disabled = true;
      try {
        const r = await api('/api/devices', { method: 'POST', body: { host: add.dataset.addtv } });
        toast('TV added', 'ok');
        select(r.id);
      } catch (err) { toast(err.message, 'err'); add.disabled = false; }
      return;
    }
    const open = e.target.closest('[data-opentv]');
    if (open) { select(open.dataset.opentv); return; }
    const tools = e.target.closest('[data-tools]');
    if (tools) useTools(tools.dataset.tools);
  });
  $('#netScanBtn').addEventListener('click', startNetScan);
  $('#netSelect').addEventListener('change', (e) => { A.network = e.target.value; });
  $('#netHistory').addEventListener('change', (e) => { if (e.target.value) loadScan(e.target.value); });
  $('#netFilter').addEventListener('input', (e) => { A.netFilter = e.target.value; renderNetwork(); });
  $('#tvsReload').addEventListener('click', loadTvs);
  $('#overviewReload').addEventListener('click', loadOverview);
  $('#toolPick').addEventListener('click', (e) => {
    const b = e.target.closest('[data-tool]');
    if (!b) return;
    A.tool = b.dataset.tool;
    store.set('tvc.tool', A.tool);
    renderTools();
  });
  $('#toolForm').addEventListener('submit', (e) => { e.preventDefault(); runTool(); });
  $('#logLevel').value = A.logLevel;
  $('#logLevel').addEventListener('change', (e) => { A.logLevel = e.target.value; store.set('tvc.loglevel', A.logLevel); renderLog(); });
  $('#logSearch').addEventListener('input', (e) => { A.logSearch = e.target.value; renderLog(); });
  $('#logReload').addEventListener('click', loadLog);
  $('#logAuto').addEventListener('change', (e) => { stopLogTimer(); if (e.target.checked) A.logTimer = setInterval(loadLog, 4000); });
  $('#logFolder').addEventListener('click', async () => {
    try { await api('/api/admin/open-folder', { method: 'POST', body: { which: 'data' } }); } catch (e) { toast(e.message, 'err'); }
  });
}

wireAdmin();
