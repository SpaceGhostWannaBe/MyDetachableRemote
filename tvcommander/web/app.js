'use strict';
/* TV Commander's page: the TV list, one TV (remote, apps and inputs, announce, screen, settings),
   all TVs together, and the dialogs. admin.js adds the admin panel and shares the helpers and state
   defined here. The look of everything is described in DESIGN.md. */

/* ================================================================ helpers */
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;
const capitalize = (s) => (s ? s[0].toUpperCase() + s.slice(1) : s);
/* The rows of a <dl class="facts"> from [label, value] pairs. A value is HTML: escape what a TV sent. */
const factRows = (rows) => rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join('');
const loadingHtml = (text = 'Loading…') => `<div class="placeholder"><div class="spinner"></div>${text}</div>`;

/* Sets an element's HTML only when it changed. The page repaints on every status update from a TV;
   this keeps scrolling, a slider in mid-drag and half-loaded images as they are. When it does
   repaint, the keyboard focus goes back to the control that had it. */
function paint(el, html) {
  if (el.painted === html) return false;
  const held = el.contains(document.activeElement) ? sameControl(document.activeElement) : null;
  el.innerHTML = html;
  el.painted = html;
  if (held) el.querySelector(held)?.focus({ preventScroll: true });
  return true;
}

/* A selector that finds a control again after its HTML was rebuilt: by its id, or by what it does. */
function sameControl(node) {
  if (node.id) return `#${CSS.escape(node.id)}`;
  const does = [...node.attributes].filter((a) => a.name.startsWith('data-'));
  return does.length ? node.localName + does.map((a) => `[${a.name}="${CSS.escape(a.value)}"]`).join('') : null;
}

const ICONS = {
  tv: '<rect x="2" y="4" width="20" height="13" rx="2"/><path d="M8 21h8M12 17v4"/>',
  tvs: '<rect x="7" y="3" width="15" height="11" rx="2"/><path d="M2 8v9a2 2 0 0 0 2 2h13"/>',
  remote: '<rect x="7" y="2" width="10" height="20" rx="3"/><circle cx="12" cy="8" r="2"/><path d="M10.5 14h.01M13.5 14h.01M10.5 17.5h.01M13.5 17.5h.01"/>',
  megaphone: '<path d="M3 11l18-5v12L3 14z"/><path d="M11.6 16.8a3 3 0 1 1-5.8-1.6"/>',
  radar: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><path d="M12 12l6.4-6.4"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  minus: '<path d="M5 12h14"/>',
  power: '<path d="M12 3v8"/><path d="M6.3 6.3a8 8 0 1 0 11.4 0"/>',
  'power-off': '<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>',
  input: '<path d="M10 17l5-5-5-5"/><path d="M15 12H3"/><path d="M14 3h5a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-5"/>',
  sliders: '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>',
  'chev-up': '<path d="M6 15l6-6 6 6"/>',
  'chev-down': '<path d="M6 9l6 6 6-6"/>',
  'chev-left': '<path d="M15 6l-6 6 6 6"/>',
  'chev-right': '<path d="M9 6l6 6-6 6"/>',
  back: '<path d="M9 14L4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/>',
  home: '<path d="M3 10.5L12 3l9 7.5"/><path d="M5 9v11h14V9"/><path d="M10 20v-6h4v6"/>',
  menu: '<path d="M4 6h16M4 12h16M4 18h16"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5v.01"/>',
  mute: '<path d="M11 5L6 9H2v6h4l5 4z"/><path d="M22 9l-6 6M16 9l6 6"/>',
  vol: '<path d="M11 5L6 9H2v6h4l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7M19 5a10 10 0 0 1 0 14"/>',
  playpause: '<path d="M4 5l9 7-9 7z"/><path d="M16 5v14M20 5v14"/>',
  stop: '<rect x="6" y="6" width="12" height="12" rx="1.5"/>',
  rew: '<path d="M11 18L3 12l8-6z"/><path d="M21 18l-8-6 8-6z"/>',
  ff: '<path d="M13 18l8-6-8-6z"/><path d="M3 18l8-6-8-6z"/>',
  next: '<path d="M5 5l10 7-10 7z"/><path d="M19 5v14"/>',
  prev: '<path d="M19 5L9 12l10 7z"/><path d="M5 5v14"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>',
  cc: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M10.5 10.2a2.2 2.2 0 1 0 0 3.6M17 10.2a2.2 2.2 0 1 0 0 3.6"/>',
  rec: '<circle cx="12" cy="12" r="6" fill="currentColor"/>',
  del: '<path d="M21 5H9l-6 7 6 7h12z"/><path d="M17 9l-6 6M11 9l6 6"/>',
  grid: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
  refresh: '<path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4v7h-7"/>',
  link: '<path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7"/><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7"/>',
  send: '<path d="M22 2L11 13"/><path d="M22 2l-7 20-4-9-9-4z"/>',
  bell: '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.9 1.9 0 0 0 3.4 0"/>',
  trash: '<path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14"/>',
  shield: '<path d="M12 3l8 3v6c0 4.5-3.4 8.3-8 9-4.6-.7-8-4.5-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
  file: '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6M8 13h8M8 17h5"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7"/>',
  film: '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M7 3v18M17 3v18M3 8h4M17 8h4M3 16h4M17 16h4M10 9.5l4.5 2.5-4.5 2.5z"/>',
  terminal: '<rect x="2" y="4" width="20" height="16" rx="2"/><path d="M6 9l3 3-3 3M12 15h6"/>',
};
const icon = (name) =>
  `<svg class="i" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ''}</svg>`;
const hydrateIcons = (root = document) => $$('[data-icon]', root).forEach((el) => { el.innerHTML = icon(el.dataset.icon); });

const store = {
  get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* private mode */ } },
};

async function api(path, { method = 'GET', body } = {}) {
  const init = { method, headers: {} };
  if (body !== undefined) {
    init.body = JSON.stringify(body);
    init.headers['Content-Type'] = 'application/json';
  }
  if (method !== 'GET') init.headers['X-TVC'] = '1';
  let res;
  try { res = await fetch(path, init); } catch {
    throw new Error("Can't reach TV Commander. Check that the computer it runs on is switched on.");
  }
  let data = {};
  try { data = await res.json(); } catch { /* empty body */ }
  if (!res.ok) throw new Error(data.error || `TV Commander hit a problem (error ${res.status}). Try again.`);
  return data;
}
const devicePath = (id, rest = '') => `/api/devices/${encodeURIComponent(id)}${rest}`;

const recentToasts = new Map();
function toast(message, kind = '') {
  const now = Date.now();
  if (recentToasts.get(message) > now - 2500) return;
  recentToasts.set(message, now);
  const box = $('#toasts');
  while (box.children.length >= 3) box.firstChild.remove();   // a burst of presses must not bury the page
  const el = document.createElement('div');
  el.className = `toast ${kind}`;
  el.textContent = message;
  box.appendChild(el);
  setTimeout(() => el.remove(), kind === 'err' ? 5200 : 3200);
}

/* ================================================================ state */
const TABS = ['apps', 'plex', 'say', 'screen', 'settings'];   // a TV's sections beside the remote

const S = {
  devices: new Map(),           // id -> TV, in the order the hub lists them
  view: 'tv',                   // 'tv' (one TV) | 'all' (all TVs) | 'admin'; follows the address's #hash
  selected: store.get('tvc.selected', null),
  tab: store.get('tvc.tab', 'apps'),        // the section last opened; sectionFor() copes with one a TV lacks
  front: store.get('tvc.front', 'remote'),  // narrow screens show one thing: 'remote', or the section in `tab`
  picked: null,                 // ids ticked on the All TVs page; filled in on each visit
  problems: new Map(),          // id -> why the last All TVs command failed on that TV
  lists: { apps: new Map(), inputs: new Map(), settings: new Map(), status: new Map() },  // id -> {loading} | {error} | {items}
  appFilter: '',
  scanning: false,
  scanBefore: null,             // ids known when a search for TVs ended, to tell which ones are new
  finding: null,                // the Add a TV dialog, while it waits for that search
  askedScan: false,
  loaded: false,
  infoFor: null,
  ws: null,
  volDragging: false,
  speaking: false,
};

// Same width as in app.css: below it the remote stops being a column and becomes the first tab.
const narrow = matchMedia('(max-width: 1140px)');

const MEDIA_KEYS = ['PLAY', 'PAUSE', 'PLAY_PAUSE', 'STOP', 'REWIND', 'FAST_FORWARD', 'NEXT', 'PREV'];

/* What differs between a TV and a games console: whether it has a remote, and the words for it. */
const KINDS = {
  tv: {
    noun: 'TV', hasRemote: true, standby: 'Standby', off: 'Off', offTitle: 'Turn off', unpaired: 'needs pairing', pairNow: 'Pair now',
    turningOff: (d) => `Turning off ${d.name}…`,
    pairWhy: (d, conn) => `Pair ${conn.label} to unlock the full remote`,
  },
  console: {
    noun: 'console', hasRemote: false, standby: 'Rest mode', off: 'Rest', offTitle: 'Put in rest mode', unpaired: 'not linked', pairNow: 'Link now',
    turningOff: (d) => `Putting ${d.name} in rest mode…`,
    pairWhy: (d) => `Link ${d.name} to wake it and put it in rest mode`,
  },
};
const kindOf = (d) => KINDS[d.kind] || KINDS.tv;
const thing = (d) => kindOf(d).noun;

const POWER_LABEL = { on: 'On', off: 'Off', unknown: 'State unknown' };
const powerOf = (d) => d.state.power || 'unknown';
const powerLabel = (d, power) => (power === 'standby' ? kindOf(d).standby : POWER_LABEL[power] || power);

const current = () => S.devices.get(S.selected);
const devices = () => [...S.devices.values()];
const picked = () => devices().filter((d) => S.picked.has(d.id));

function keyAvailable(d, key) {
  if (key === 'VOL_UP' || key === 'VOL_DOWN') return d.caps.includes('volume');
  if (key === 'MUTE') return d.caps.includes('mute');
  if (key === 'CH_UP' || key === 'CH_DOWN') return d.caps.includes('channel');
  if (MEDIA_KEYS.includes(key)) return (d.media_keys || []).includes(key);
  return d.keys.includes(key);
}

/* The connection that still has to be paired before the remote works, if any. */
function pendingPairing(d) {
  if (d.keys.length) return null;
  return d.connections.find((c) => c.pairing && !c.paired) || null;
}

/* Which TV, whether it is on, what is on it: the same words in the list, the header and All TVs. */
function statusText(d, long = false) {
  const power = powerOf(d);
  const parts = [powerLabel(d, power)];
  if (power !== 'on') return parts.join(' · ');
  const m = d.state.media || {};
  const app = m.app || d.state.app || '';
  const title = m.title || d.state.channel || '';
  if (app) parts.push(app);
  if (title && title !== app && (long || !app)) parts.push(title);
  if (long) {
    if (m.subtitle) parts.push(m.subtitle);
    if (m.state && m.state !== 'playing') parts.push(capitalize(m.state));
    if (d.state.sleep_timer) parts.push(`Sleep timer: ${d.state.sleep_timer}`);
  }
  return parts.join(' · ');
}

/* ================================================================ views */
const viewFromHash = () => ({ '#all': 'all', '#admin': 'admin' }[location.hash] || 'tv');

/* Opens a view. All TVs and the admin panel get a history entry, so a phone's Back button returns to the TV. */
function go(view) {
  if (view !== viewFromHash()) {
    if (view === 'tv' && history.state === 'tvc') { history.back(); return; }   // popstate finishes the job
    const url = view === 'tv' ? location.pathname + location.search : `#${view}`;
    if (S.view === 'tv') history.pushState('tvc', '', url);
    else history.replaceState(history.state, '', url);
  }
  applyView();
}

function applyView() {
  const was = S.view;
  S.view = viewFromHash();
  if (S.view === 'all' && S.loaded && S.devices.size < 2) S.view = 'tv';
  if (S.view !== 'all') { S.picked = null; S.problems.clear(); }
  if (was === 'admin' && S.view !== 'admin') adminLeave();
  renderAll();
  if (S.view === 'admin' && was !== 'admin') adminEnter();
  if (S.view !== was) { $('#main').scrollTop = 0; window.scrollTo(0, 0); }
}

function select(id) {
  if (!S.devices.has(id)) return;
  if (id !== S.selected) {
    S.selected = id;
    store.set('tvc.selected', id);
    S.appFilter = '';
    $('#appFilter').value = '';
    $('#screenImg').removeAttribute('src');
    $('#screenMsg').hidden = false;
    $('#screenMsg').textContent = 'Loading…';
    sendFocus();
  }
  go('tv');
}

/* ================================================================ websocket */
let offlineTimer = null;
function connectWS() {
  const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`);
  ws.onopen = () => {
    S.ws = ws;
    clearTimeout(offlineTimer);
    offlineTimer = null;
    $('#offlineBanner').hidden = true;
    sendFocus();
  };
  ws.onmessage = (e) => {
    let ev;
    try { ev = JSON.parse(e.data); } catch { return; }
    handleEvent(ev);
  };
  ws.onclose = () => {
    S.ws = null;
    // A blip (the PC waking up, Wi-Fi roaming) mends itself: only say so when it lasts.
    offlineTimer ??= setTimeout(() => { $('#offlineBanner').hidden = false; }, 4000);
    setTimeout(connectWS, 1500);
  };
}

function sendFocus() {
  if (S.ws && S.ws.readyState === 1) S.ws.send(JSON.stringify({ type: 'focus', id: S.selected }));
}

function handleEvent(ev) {
  if (ev.type === 'devices') {
    S.devices = new Map(ev.devices.map((d) => [d.id, d]));
    S.scanning = !!ev.scanning;
    S.loaded = true;
    if (!S.devices.has(S.selected)) {
      S.selected = ev.devices[0]?.id ?? null;
      store.set('tvc.selected', S.selected);
    }
    if (S.picked) for (const id of [...S.picked]) if (!S.devices.has(id)) S.picked.delete(id);
    applyView();
    if (S.scanBefore) {
      const added = ev.devices.filter((d) => !S.scanBefore.has(d.id));
      S.scanBefore = null;
      scanFinished(added);
    }
  } else if (ev.type === 'device') {
    const d = ev.device;
    const prev = S.devices.get(d.id);
    S.devices.set(d.id, d);
    if (prev) {
      const capsChanged = prev.caps.join() !== d.caps.join();   // pairing just finished, or was removed
      const cameOn = prev.state.power !== 'on' && d.state.power === 'on';
      for (const list of Object.values(S.lists)) {
        const entry = list.get(d.id);
        // A list that failed or came back empty while the TV was off is out of date once it is on.
        if (entry && (capsChanged || (cameOn && (entry.error || !(entry.items || []).length)))) list.delete(d.id);
      }
      // Changed from somewhere else (the TV's own remote, another phone): show the new sleep timer.
      if ((prev.state.sleep_timer || null) !== (d.state.sleep_timer || null)) S.lists.settings.delete(d.id);
    }
    renderList();
    if (S.view === 'all') renderGroup();
    else if (S.view === 'tv' && d.id === S.selected) renderDevice();
  } else if (ev.type === 'netscan') {
    adminEvent(ev);
  } else if (ev.type === 'scan') {
    S.scanning = ev.state === 'running';
    // The full list follows this event: whatever is not in the list we have now is new.
    if (ev.state === 'done') S.scanBefore = new Set(S.devices.keys());
    renderAll();
  }
}

/* A search for TVs ended: tell the Add a TV dialog if it is waiting, otherwise say so in a toast. */
function scanFinished(added) {
  const tell = S.finding;
  const asked = S.askedScan;
  S.finding = null;
  S.askedScan = false;
  if (tell && tell(added)) return;
  if (added.length) toast(`Found ${plural(added.length, 'new TV')}: ${added.map((d) => d.name).join(', ')}`, 'ok');
  else if (asked || tell) toast('No new TVs found');
}

function findTvs() {
  S.askedScan = true;
  return api('/api/scan', { method: 'POST' }).catch((e) => { S.askedScan = false; toast(e.message, 'err'); });
}

/* ================================================================ rendering */
function renderAll() {
  renderList();
  renderMain();
}

function renderList() {
  const ds = devices();
  const row = (attrs, isCurrent, lead, name, meta) =>
    `<button class="tv-row" ${attrs} ${isCurrent ? 'aria-current="true"' : ''}><span class="lead">${lead}</span>
      <span class="txt"><span class="nm">${esc(name)}</span><span class="meta">${meta}</span></span></button>`;
  const rows = [];
  if (ds.length > 1) {
    const on = ds.filter((d) => d.state.power === 'on').length;
    rows.push(row('data-view="all"', S.view === 'all', icon('tvs'), 'All TVs', `${on} of ${ds.length} on`));
  }
  for (const d of ds) {
    const todo = pendingPairing(d) ? ` · <span class="warn-text">${kindOf(d).unpaired}</span>` : '';
    const meta = esc(statusText(d)) + todo;
    rows.push(row(`data-id="${esc(d.id)}"`, S.view === 'tv' && d.id === S.selected, `<span class="dot ${esc(powerOf(d))}"></span>`, d.name, meta));
  }
  if (S.scanning) rows.push('<div class="scan-row"><div class="spinner"></div>Looking for TVs…</div>');
  const list = $('#deviceList');
  paint(list, rows.join(''));
  // On a phone the sidebar is a strip that scrolls sideways: bring a newly chosen TV into sight.
  const key = `${S.view}:${S.selected}`;
  const chosen = list.dataset.shown !== key && $('[aria-current]', list);
  if (chosen) {
    list.dataset.shown = key;
    const strip = list.parentElement;
    const box = strip.getBoundingClientRect();
    const at = chosen.getBoundingClientRect();
    if (at.left < box.left || at.right > box.right) strip.scrollLeft += at.left - box.left - 16;
  }
  $$('[data-admin]').forEach((b) => b.setAttribute('aria-pressed', String(S.view === 'admin')));
}

function renderMain() {
  const has = S.devices.size > 0;
  const admin = S.view === 'admin';
  $('#adminView').hidden = !admin;
  $('#emptyState').hidden = admin || has || !S.loaded;
  $('#deviceView').hidden = admin || !has || S.view !== 'tv';
  $('#groupView').hidden = admin || !has || S.view !== 'all';
  if (admin) return;
  if (!has) {
    $('#emptyTitle').textContent = S.scanning ? 'Looking for TVs…' : 'No TVs found yet';
    $('#emptyText').textContent = S.scanning
      ? 'Searching your network for Samsung, LG, Sony, Vizio, Roku, Android TV, Google TV, Fire TV and Cast TVs.'
      : 'Make sure your TVs are switched on and connected to the same network as this computer, then look again. You can also add a TV by its IP address.';
    $('#emptyScan').disabled = S.scanning;
    return;
  }
  if (S.view === 'all') renderGroup();
  else renderDevice();
}

/* ---------------------------------------------------------------- power */
const pendingPower = new Map();   // id -> {on, timer}: a press the TV has not caught up with yet

/* The two buttons of a power switch. Explicit targets, because the page's idea of on or off can lag. */
function powerSwitch(d) {
  const can = { on: d.caps.includes('power_on'), off: d.caps.includes('power_off') };
  if (!can.on && !can.off) return '';
  const power = powerOf(d);
  const pend = pendingPower.get(d.id);
  if (pend && pend.on === (power === 'on')) { clearTimeout(pend.timer); pendingPower.delete(d.id); }
  const button = (target, label, title) => {
    const isState = power !== 'unknown' && (power === 'on') === (target === 'on');
    const waiting = pendingPower.get(d.id)?.on === (target === 'on');
    return `<button type="button" data-power="${target}" data-id="${esc(d.id)}" title="${title}" aria-pressed="${isState}"
      ${waiting ? 'class="pending"' : ''} ${can[target] ? '' : 'disabled'}>${label}</button>`;
  };
  return button('off', kindOf(d).off, kindOf(d).offTitle) + button('on', 'On', 'Turn on');
}

async function setPower(id, on) {
  const d = S.devices.get(id);
  if (!d) return;
  clearTimeout(pendingPower.get(id)?.timer);
  const forget = () => { pendingPower.delete(id); renderMain(); };
  pendingPower.set(id, { on, timer: setTimeout(forget, 15000) });
  renderMain();
  const res = await act('power', on, { quiet: true, id });
  if (!res) { clearTimeout(pendingPower.get(id)?.timer); forget(); }
  else if (!res.note) toast(on ? `Turning on ${d.name}…` : kindOf(d).turningOff(d));
}

/* ---------------------------------------------------------------- one TV */
function renderDevice() {
  const d = current();
  if (!d) return;
  const power = powerOf(d);
  $('#devName').textContent = d.name;
  $('#devDot').className = `dot ${power}`;
  $('#devStatus').textContent = statusText(d, true);
  const art = $('#nowArt');
  const image = power === 'on' && d.state.media && d.state.media.image;
  art.hidden = !image;
  art.style.backgroundImage = image ? `url("${String(image).replace(/["\\]/g, '')}")` : '';
  const buttons = powerSwitch(d);
  paint($('#powerSwitch'), buttons);
  $('#powerSwitch').hidden = !buttons;

  const pend = pendingPairing(d);
  $('#pairBanner').hidden = !pend;
  if (pend) {
    $('#pairBannerTitle').textContent = kindOf(d).pairWhy(d, pend);
    $('#pairBannerText').textContent = `One-time setup. ${pend.pairing_help || ''}`;
    $('#pairBannerBtn').dataset.conn = pend.key;
    $('#pairBannerBtn').textContent = kindOf(d).pairNow;
  }

  // Remote: dim a key this TV lacks; drop a whole group when it has none of them.
  $$('#remote [data-key]').forEach((b) => { b.disabled = !keyAvailable(d, b.dataset.key); });
  $$('#remote [data-keyset]').forEach((g) => { g.hidden = $$('[data-key]', g).every((b) => b.disabled); });
  $('#moreLabel').textContent = $('#numpad').hidden ? 'More buttons' : 'Number pad and more buttons';
  $('#muteBtn').classList.toggle('on', !!d.state.muted);
  $('#textForm').hidden = !d.caps.includes('text');

  const slider = $('#volSlider');
  const canSet = d.caps.includes('volume_set');
  const vol = d.state.volume;
  slider.disabled = !canSet || vol == null;
  if (!S.volDragging) {
    slider.max = d.state.volume_max || 100;
    slider.value = vol ?? 0;
    paintSlider(slider);
    $('#volNum').textContent = vol == null ? '–' : (d.state.muted ? 'M' : vol);
  }
  $('#volumeBox').hidden = !canSet && vol == null;

  renderTabs(d);
}

/* Fills a slider's track up to its thumb: the stylesheet draws the fill from --pct. */
function paintSlider(slider) {
  const min = Number(slider.min || 0);
  const max = Number(slider.max || 100);
  slider.style.setProperty('--pct', `${max > min ? ((slider.value - min) / (max - min)) * 100 : 0}%`);
}

function tabsFor(d) {
  const can = (cap) => d.caps.includes(cap);
  return {
    remote: kindOf(d).hasRemote,
    apps: can('apps') || can('inputs'),
    plex: can('play_video'),
    say: can('play_audio') || can('notify'),
    screen: can('screen') || can('status'),
    settings: true,
  };
}

/* The section to show for this TV: the one last chosen, or its first when it lacks that one. */
function sectionFor(d) {
  const has = tabsFor(d);
  return has[S.tab] ? S.tab : TABS.find((t) => has[t]);
}

/* The tab that is showing for this TV. On a wide screen the remote is always there beside the tabs,
   so it is one of the sections; on a narrow one the remote is a tab too, and the first. */
function shownTab(d) {
  return narrow.matches && S.front === 'remote' && tabsFor(d).remote ? 'remote' : sectionFor(d);
}

function renderTabs(d) {
  const has = tabsFor(d);
  const showing = shownTab(d);
  let count = 0;
  $$('#tabs [data-tab]').forEach((b) => {
    const tab = b.dataset.tab;
    b.hidden = !has[tab] || (tab === 'remote' && !narrow.matches);
    if (!b.hidden) count++;
    b.setAttribute('aria-selected', String(tab === showing));
  });
  $('#tabs').hidden = count < 2;
  $('#remote').hidden = !has.remote || (narrow.matches && showing !== 'remote');
  $('#deviceView').classList.toggle('no-remote', !has.remote);
  $$('#deviceView .tab-body').forEach((p) => { p.hidden = p.dataset.panel !== showing; });
  if (showing === 'apps') renderApps(d);
  if (showing === 'plex') renderPlex(d);
  if (showing === 'say') renderSay(d);
  $('#tabScreenLabel').textContent = d.caps.includes('screen') ? 'Screen' : "What's on";
  if (showing === 'screen') renderScreen(d);
  if (showing === 'settings') renderSettings(d);
}

function openTab(tab) {
  if (tab !== 'remote') {
    S.tab = tab;
    store.set('tvc.tab', tab);
  }
  if (narrow.matches) {
    S.front = tab === 'remote' ? 'remote' : 'panel';
    store.set('tvc.front', S.front);
  }
  const d = current();
  if (d) renderTabs(d);
  // Scrolled past the TV's name in a long section: start the new section from its top.
  const view = $('#deviceView');
  if (view.getBoundingClientRect().top < 0) view.scrollIntoView();
}

/* ---------------------------------------------------------------- lists a TV reports (apps, inputs, settings) */
function listFor(kind, d) {
  if (!S.lists[kind].has(d.id)) loadList(kind, d.id);   // marks it as loading before its first await
  return S.lists[kind].get(d.id);
}

async function loadList(kind, id, spinner = true) {
  if (spinner || !S.lists[kind].has(id)) S.lists[kind].set(id, { loading: true });
  let entry;
  try {
    const res = await api(devicePath(id, `/${kind}`));
    entry = { items: res[kind] || [], driver: res.driver, at: Date.now() };
  } catch (e) {
    entry = { error: e.message };
  }
  S.lists[kind].set(id, entry);
  if (S.selected === id && S.view === 'tv') renderDevice();
}

const unavailable = (entry) => !entry.loading && !!(entry.error || !entry.items.length);

/* What a list shows while it loads or after it failed; null when it has something to show. */
function listNotice(kind, entry) {
  if (entry.loading) return loadingHtml(`Loading ${kind}…`);
  if (entry.error) return `<div class="placeholder">${esc(entry.error)}<button class="btn" data-reload="${kind}">Try again</button></div>`;
  return null;
}

const turnOnNotice = (d, why) => `<div class="placeholder">Turn the ${thing(d)} on to ${why}.${d.caps.includes('power_on')
  ? `<button class="btn primary" data-power="on" data-id="${esc(d.id)}">Turn on</button>` : ''}</div>`;

function renderApps(d) {
  const kinds = ['inputs', 'apps'].filter((k) => d.caps.includes(k));
  // A TV that is off usually cannot list either: say so once, with the way forward.
  const off = d.state.power !== 'on' && kinds.every((k) => unavailable(listFor(k, d)));
  $('#appsOff').hidden = !off;
  if (off) paint($('#appsOff'), turnOnNotice(d, `see its ${kinds.join(' and ')}`));
  $('#inputsBlock').hidden = off || !kinds.includes('inputs');
  $('#appsBlock').hidden = off || !kinds.includes('apps');
  if (!$('#inputsBlock').hidden) renderInputs(d);
  if (!$('#appsBlock').hidden) renderAppGrid(d);
}

function renderInputs(d) {
  const entry = listFor('inputs', d);
  paint($('#inputList'), listNotice('inputs', entry) ?? (entry.items.map((i) => {
    const cur = i.id === d.state.input || i.name === d.state.app;
    const sub = i.connected === true ? 'Connected' : i.connected === false ? 'Nothing plugged in' : '';
    return `<button class="input-btn ${cur ? 'current' : ''}" data-input="${esc(i.id)}" data-name="${esc(i.name)}">${icon('input')}<span>${esc(i.name)}${sub ? `<span class="sub">${sub}</span>` : ''}</span></button>`;
  }).join('') || `<div class="placeholder">This ${thing(d)} reported no inputs.</div>`));
}

function renderAppGrid(d) {
  const entry = listFor('apps', d);
  const grid = $('#appGrid');
  $('#customApp').hidden = !['androidtv', 'adb'].includes(entry.driver);
  if (!paint(grid, listNotice('apps', entry) ?? appTiles(d, entry))) return;
  // Show the app's first letter behind an icon the TV did not hand over.
  $$('.app-icon img', grid).forEach((img) => img.addEventListener('error', () => {
    img.parentElement.textContent = img.closest('.app-tile').title.trim()[0] || '?';
  }, { once: true }));
}

/* The tiles of a TV's apps. A TV can have over a hundred, and status updates arrive several times
   a second, so the result is kept on the list until the filter, the recent apps or the open app change. */
function appTiles(d, entry) {
  const filter = S.appFilter.trim().toLowerCase();
  const recent = store.get(`tvc.recentApps.${d.id}`, []);
  const key = JSON.stringify([filter, recent, d.state.app_id, d.state.app]);
  if (entry.tilesKey === key) return entry.tiles;
  entry.tilesKey = key;
  // Recently opened apps first (per TV), the rest in the TV's own order.
  const rank = (a) => { const i = recent.indexOf(a.id); return i < 0 ? recent.length : i; };
  const apps = entry.items.filter((a) => !filter || a.name.toLowerCase().includes(filter))
    .map((a, i) => [a, i]).sort((x, y) => rank(x[0]) - rank(y[0]) || x[1] - y[1]).map(([a]) => a);
  entry.tiles = apps.map((a) => {
    const isCurrent = a.id === d.state.app_id || (d.state.app && a.name === d.state.app);
    const letter = esc((a.name || '?').trim()[0] || '?');
    const hue = [...a.name].reduce((h, c) => (h * 31 + c.charCodeAt(0)) % 360, 7);
    const img = a.icon ? `<img alt="" loading="lazy" src="${devicePath(d.id, `/icon?app=${encodeURIComponent(a.id)}`)}">` : '';
    return `<button class="app-tile ${isCurrent ? 'current' : ''}" data-app="${esc(a.id)}" title="${esc(a.name)}">
      <span class="app-icon" style="background:hsl(${hue} 45% 38%)">${img || letter}</span>
      <span class="app-name">${esc(a.name)}</span></button>`;
  }).join('') || `<div class="placeholder">${filter ? 'No apps match.' : `This ${thing(d)} reported no apps.`}</div>`;
  return entry.tiles;
}

/* ---------------------------------------------------------------- announce */
function renderSay(d) {
  const speak = d.caps.includes('play_audio');
  const show = d.caps.includes('notify');
  const off = ['off', 'standby'].includes(d.state.power);
  $('#sayVoice').hidden = $('#speakBtn').hidden = !speak;
  $('#notifyBtn').hidden = !show;
  $('#speakBtn').disabled = off || S.speaking;
  $('#notifyBtn').disabled = off;
  $('#speakBtn').classList.toggle('primary', speak);
  $('#notifyBtn').classList.toggle('primary', !speak);
  $('#sayHelp').textContent = off ? `Turn the ${thing(d)} on first: a message can only play while it is on.`
    : speak && show ? 'Speak reads your message out loud through the TV. Show on screen puts it up as a notice instead.'
      : speak ? 'Reads your message out loud through the TV. It takes over from what is playing.'
        : 'Puts your message up as a notice on the TV screen.';
  if (speak) loadVoices();
}

// Not store.get: the page used to save the voice as plain text, and a choice made then still counts.
const savedVoice = () => { try { return (localStorage.getItem('tvc.voice') || '').replace(/^"|"$/g, ''); } catch { return ''; } };
let voicesLoaded = false;
async function loadVoices() {
  if (voicesLoaded) return;
  voicesLoaded = true;
  try {
    const { voices } = await api('/api/voices');
    const saved = savedVoice();
    $$('[data-voices]').forEach((sel) => {
      sel.innerHTML = voices.map((v) => `<option value="${esc(v.id)}">${esc(v.name)}</option>`).join('');
      if (voices.some((v) => v.id === saved)) sel.value = saved;
    });
  } catch {
    voicesLoaded = false;
  }
}

/* Speaks on each TV, with the Speak buttons out of action until it is over; resolves to
   [id, 'ok' or the reason it failed] pairs. */
async function speakOn(ids, text, voice) {
  S.speaking = true;
  renderMain();
  toast('Speaking…');
  try {
    return await Promise.all(ids.map(async (id) => {
      try {
        await api(devicePath(id, '/speak'), { method: 'POST', body: { text, voice } });
        return [id, 'ok'];
      } catch (e) {
        return [id, e.message];
      }
    }));
  } finally {
    S.speaking = false;
    renderMain();
  }
}

async function say(how) {
  const d = current();
  const input = $('#sayInput');
  const text = input.value.trim();
  if (!d || !text) { input.focus(); return; }
  if (how === 'notify') {
    if (await act('notify', text, { quiet: true })) { toast(`Shown on ${d.name}`, 'ok'); input.value = ''; }
    return;
  }
  if (S.speaking) return;
  const [[, result]] = await speakOn([d.id], text, $('#sayVoice').value);
  if (result === 'ok') { toast(`Said on ${d.name}`, 'ok'); input.value = ''; } else toast(result, 'err');
}

/* ---------------------------------------------------------------- Plex */
const P = {
  status: null,                 // {signed_in, server, link} from the hub, or {error}
  nav: [{ kind: 'home', title: 'Home' }],      // where the section is: a root (home, a library, a search), then a show, then a season
  cache: new Map(),             // API path -> {loading} | {error} | the answer
  items: new Map(),             // rating key -> the title, for the play dialog
  routes: new Map(),            // TV id -> {route: 'app' | 'cast' | null, player}
  pages: 1,                     // pages of the open library shown so far
  linkTimer: null,
};
const PLEX_PLAYABLE = ['movie', 'episode'];
const plexImg = (path, w, h) => (path ? `/api/plex/photo?path=${encodeURIComponent(path)}&w=${w}&h=${h}` : '');
const plexHere = () => P.nav[P.nav.length - 1];

function plexRepaint() {
  const d = current();
  if (d && S.view === 'tv' && shownTab(d) === 'plex') renderPlex(d);
}

async function loadPlexStatus() {
  try { P.status = await api('/api/plex'); } catch (e) { P.status = { error: e.message }; }
  clearTimeout(P.linkTimer);
  if (['waiting', 'finding'].includes(P.status.link?.state)) P.linkTimer = setTimeout(loadPlexStatus, 2000);
  if (P.status.signed_in && P.status.link?.state === 'done') toast(`Signed in to Plex (${P.status.server})`, 'ok');
  plexRepaint();
}

/* A GET the section shows, asked for once and kept; a repaint follows when it arrives. */
function plexData(path) {
  if (!P.cache.has(path)) {
    P.cache.set(path, { loading: true });
    api(path).then((r) => P.cache.set(path, r), (e) => P.cache.set(path, { error: e.message })).finally(plexRepaint);
  }
  return P.cache.get(path);
}
const plexNotice = (entry, what) => (entry.loading ? loadingHtml(`Loading ${what}…`)
  : entry.error ? `<div class="placeholder">${esc(entry.error)}<button class="btn" data-plex-retry>Try again</button></div>` : null);

function plexRoute(d) {
  if (!P.routes.has(d.id)) {
    P.routes.set(d.id, { route: 'cast' });
    api(devicePath(d.id, '/plex')).then((r) => P.routes.set(d.id, r), () => {}).finally(plexRepaint);
  }
  return P.routes.get(d.id);
}

function renderPlex(d) {
  if (!P.status) { P.status = { loading: true }; loadPlexStatus(); }
  const signedIn = !!P.status.signed_in;
  $('#plexSignin').hidden = signedIn;
  $('#plexBrowse').hidden = !signedIn;
  if (!signedIn) { renderPlexSignin(); return; }

  const home = plexData('/api/plex/home');
  const root = P.nav[0];
  const picks = [{ kind: 'home', label: 'Home' }, ...(home.libraries || []).map((l) => ({
    kind: 'lib', key: l.key, label: l.title, count: l.count, type: l.type }))];
  paint($('#plexPick'), picks.map((p) => {
    const on = root.kind === p.kind && (p.kind !== 'lib' || root.key === p.key);
    return `<button role="tab" aria-selected="${on}" data-plex-root="${p.kind}" data-key="${esc(p.key || '')}" data-label="${esc(p.label)}" data-lib-type="${esc(p.type || '')}">${esc(p.label)}${p.count != null ? ` <span class="muted">${p.count}</span>` : ''}</button>`;
  }).join(''));

  const crumb = $('#plexCrumb');
  crumb.hidden = P.nav.length < 2;
  if (P.nav.length > 1) {
    paint(crumb, P.nav.slice(0, -1).map((n, i) => `<button class="link" data-plex-up="${i}">${icon('chev-left')}${esc(n.title)}</button>`).join('<span class="muted">/</span>')
      + `<span class="muted">/</span><span class="here">${esc(plexHere().title)}</span>`);
  }

  const here = plexHere();
  const filterBar = $('#plexFilters');
  filterBar.hidden = here.kind !== 'lib';
  if (here.kind === 'lib') paint(filterBar, plexFilterBar(here));
  let html;
  if (here.kind === 'home') html = plexHome(home);
  else if (here.kind === 'lib') html = plexLibrary(here);
  else if (here.kind === 'search') html = plexSearch(here);
  else html = plexChildren(here);
  paint($('#plexBody'), html);

  const r = plexRoute(d);
  const off = ['off', 'standby'].includes(d.state.power);
  const how = r.route === 'app' ? `Plays in the Plex app on ${esc(d.name)}.`
    : `Plays on ${esc(d.name)} through Google Cast; the remote's play keys pause it.`;
  paint($('#plexFoot'), `${off ? `Turn the ${thing(d)} on to play something. ` : ''}${how} Library from ${esc(P.status.server || 'Plex')} · <button class="link" data-plex-signout>Sign out</button>`);
}

function renderPlexSignin() {
  const st = P.status;
  const link = st.link || {};
  let html;
  if (st.loading) html = loadingHtml('Checking Plex…');
  else if (st.error) html = `<div class="placeholder">${esc(st.error)}<button class="btn" data-plex-retry>Try again</button></div>`;
  else if (link.state === 'waiting') {
    html = `<div class="plex-link card">
      <h3 class="section-title">Sign in to Plex</h3>
      <p class="muted">On a phone or computer, open <a href="https://plex.tv/link" target="_blank" rel="noopener">plex.tv/link</a>, sign in, and enter this code:</p>
      <div class="plex-code" aria-label="Code">${esc(link.code)}</div>
      <div class="wait"><div class="spinner"></div><div class="muted small">Waiting for the code… it works for 10 minutes.</div></div>
    </div>`;
  } else if (link.state === 'finding') html = loadingHtml('Signed in. Looking for your Plex server…');
  else {
    const why = link.state === 'expired' ? 'The code ran out before it was entered. Get a new one.'
      : link.state === 'error' ? esc(link.error) : 'Sign in once to browse your movies and shows here and play them on any TV.';
    html = `<div class="placeholder">${icon('film')}<span>${why}</span><button class="btn primary" data-plex-link>Sign in to Plex</button></div>`;
  }
  paint($('#plexSignin'), html);
}

/* One title on a poster: movies, shows, seasons; a bar shows how far in a part-watched one is. */
function poster(it) {
  P.items.set(it.key, it);
  const pct = it.duration && it.offset ? Math.min(100, Math.round((it.offset / it.duration) * 100)) : 0;
  const img = it.poster ? `<img alt="" loading="lazy" src="${plexImg(it.poster, 240, 360)}">` : esc((it.title || '?')[0]);
  // A season's card is named by the season ("Season 2", "10 episodes"); the rest by the title.
  const [title, second] = it.type === 'season' ? it.subtitle.split(' · ') : [it.title, it.subtitle];
  return `<button class="poster" data-plex="${esc(it.key)}" data-type="${esc(it.type)}" title="${esc(it.title)}">
    <span class="poster-img">${img}${pct ? `<span class="poster-bar"><span style="width:${pct}%"></span></span>` : ''}${it.watched ? `<span class="poster-seen" title="Watched">${icon('check')}</span>` : ''}</span>
    <span class="poster-title">${esc(title)}</span>${second ? `<span class="poster-sub">${esc(second)}</span>` : ''}</button>`;
}
const posterGrid = (items, empty) => (items.length ? `<div class="poster-grid">${items.map(poster).join('')}</div>`
  : `<div class="placeholder">${empty}</div>`);

function plexHome(home) {
  const wait = plexNotice(home, 'Plex');
  if (wait) return wait;
  const shelf = (title, items) => (items.length ? `<section class="block"><h3 class="section-title">${title}</h3>${posterGrid(items)}</section>` : '');
  return shelf('Continue watching', home.on_deck || []) + shelf('Recently added', home.recent || [])
    || '<div class="placeholder">Nothing to continue or recently added. Pick a library above.</div>';
}

/* Filters per library, remembered in this browser: sort, genre, age rating, decade, picture, unwatched. */
const PLEX_FILTERS = [
  ['genre', 'Genre', 'Any genre'],
  ['contentRating', 'Age rating', 'Any age rating'],
  ['decade', 'Decade', 'Any decade'],
  ['resolution', 'Picture', 'Any picture'],
];
const plexFiltersOf = (key) => store.get(`tvc.plexFilters.${key}`, {});
const plexFilterCount = (f) => PLEX_FILTERS.filter(([k]) => f[k]).length + (f.unwatched ? 1 : 0);

function plexFilterQuery(here) {
  const f = plexFiltersOf(here.key);
  const q = new URLSearchParams({ sort: f.sort || 'titleSort', type: here.type || '' });
  PLEX_FILTERS.forEach(([k]) => { if (f[k]) q.set(k, f[k]); });
  if (f.unwatched) q.set('unwatched', '1');
  if (f.sort === 'random') q.set('seed', f.seed || 0);   // a new shuffle each time it is picked
  return q.toString();
}

function plexFilterBar(here) {
  const opts = plexData(`/api/plex/filters/${encodeURIComponent(here.key)}`);
  if (opts.loading || opts.error) return '';
  const f = plexFiltersOf(here.key);
  const select = (key, label, any, list) => (list.length ? `<label class="plex-filter"><span class="field-label">${label}</span>
    <select class="input" id="plexF-${key}" data-plex-filter="${key}">${any ? `<option value="">${any}</option>` : ''}${list.map((o) =>
      `<option value="${esc(o.value)}" ${f[key] === o.value ? 'selected' : ''}>${esc(o.label)}</option>`).join('')}</select></label>` : '');
  const noun = here.type === 'show' ? 'shows' : 'movies';
  const n = plexFilterCount(f);
  const open = plexFiltersOpen();
  return `<div class="plex-filter-head">${select('sort', 'Sort by', '', opts.sorts)}
    <button class="btn" id="plexF-toggle" data-plex-filters-toggle aria-expanded="${open}" aria-controls="plexFilterMore">${icon('sliders')}Filters${n ? ` (${n})` : ''}</button>
    ${n ? '<button class="link" data-plex-clear>Clear filters</button>' : ''}</div>
    <div class="plex-filter-more" id="plexFilterMore" ${open ? '' : 'hidden'}>${PLEX_FILTERS.map(([k, label, any]) => select(k, label, any, opts[k] || [])).join('')}
    <button class="btn" id="plexF-unwatched" data-plex-unwatched aria-pressed="${!!f.unwatched}">${f.unwatched ? icon('check') : ''}Unwatched ${noun}</button></div>`;
}
// The filters stay open or closed as they were left; at first, open on a wide screen and closed on a phone.
const plexFiltersOpen = () => store.get('tvc.plexFiltersOpen', !matchMedia('(max-width: 760px)').matches);

function plexSetFilter(here, key, value) {
  const f = { ...plexFiltersOf(here.key), [key]: value };
  if (key === 'sort' && value === 'random') f.seed = Date.now();
  if (!value) delete f[key];
  store.set(`tvc.plexFilters.${here.key}`, f);
  P.pages = 1;
  plexRepaint();
}

function plexLibrary(here) {
  const items = [];
  let total = 0;
  const query = plexFilterQuery(here);
  for (let i = 0; i < P.pages; i++) {
    const page = plexData(`/api/plex/library/${encodeURIComponent(here.key)}?start=${i * 60}&${query}`);
    const wait = plexNotice(page, here.title);
    if (wait) return items.length ? posterGrid(items) + wait : wait;
    items.push(...page.items);
    total = page.total ?? items.length;
  }
  const filtered = plexFilterCount(plexFiltersOf(here.key));
  const noun = here.type === 'show' ? 'show' : 'movie';
  const count = `<p class="muted small" role="status">${plural(total, noun)}${filtered ? (total === 1 ? ' matches' : ' match') : ''}</p>`;
  const more = items.length < total
    ? `<button class="btn wide-btn" data-plex-more>Show more (${items.length} of ${total})</button>` : '';
  const empty = filtered ? 'Nothing matches these filters. <button class="btn" data-plex-clear>Clear filters</button>' : 'This library is empty.';
  return count + posterGrid(items, empty) + more;
}

function plexSearch(here) {
  const res = plexData(`/api/plex/search?q=${encodeURIComponent(here.q)}`);
  return plexNotice(res, 'results') ?? posterGrid(res.items, `Nothing in Plex matches “${esc(here.q)}”.`);
}

function plexChildren(here) {
  const res = plexData(`/api/plex/children/${encodeURIComponent(here.key)}`);
  const wait = plexNotice(res, here.kind === 'show' ? 'seasons' : 'episodes');
  if (wait) return wait;
  const about = res.parent?.summary ? `<p class="muted plex-about">${esc(res.parent.summary)}</p>` : '';
  if (here.kind === 'show') return about + posterGrid(res.items, 'This show has no seasons in Plex.');
  res.items.forEach((it) => P.items.set(it.key, it));
  return about + (res.items.map((it) => {
    const pct = it.duration && it.offset ? Math.min(100, Math.round((it.offset / it.duration) * 100)) : 0;
    const name = it.subtitle.replace(/^S\S+ /, '');
    const mins = it.duration ? `${Math.round(it.duration / 60000)} min` : '';
    return `<button class="ep-row" data-plex="${esc(it.key)}" data-type="episode">
      <span class="ep-img">${it.still ? `<img alt="" loading="lazy" src="${plexImg(it.still, 320, 180)}">` : ''}${pct ? `<span class="poster-bar"><span style="width:${pct}%"></span></span>` : ''}</span>
      <span class="ep-text"><span class="ep-title">${esc(name)}</span><span class="ep-meta">${[mins, it.watched ? 'Watched' : pct ? `${pct}% watched` : ''].filter(Boolean).join(' · ')}</span>
      ${it.summary ? `<span class="ep-sum">${esc(it.summary)}</span>` : ''}</span></button>`;
  }).join('') || '<div class="placeholder">This season has no episodes in Plex.</div>');
}

const clock = (ms) => {
  const s = Math.floor(ms / 1000);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}` : `${m}:${String(s % 60).padStart(2, '0')}`;
};

function plexOpen(key, type) {
  const it = P.items.get(key);
  if (!it) return;
  if (PLEX_PLAYABLE.includes(type)) { plexPlayModal(it); return; }
  const title = type === 'season' ? it.subtitle.split(' · ')[0] : it.title;
  P.nav.push({ kind: type, key, title });
  plexRepaint();
  $('#plexBrowse').scrollIntoView({ block: 'nearest' });
}

function plexPlayModal(it) {
  const d = current();
  if (!d) return;
  const r = plexRoute(d);
  const off = ['off', 'standby'].includes(d.state.power);
  const resume = it.offset > 60000 && it.duration && it.offset < it.duration - 60000;
  const meta = [it.type === 'episode' ? it.subtitle : it.subtitle, it.duration ? `${Math.round(it.duration / 60000)} min` : ''].filter(Boolean).join(' · ');
  const art = it.still || it.art;   // an episode's own picture before its show's
  const ctx = openModal(it.title);
  const body = `${art ? `<div class="plex-art"><img alt="" src="${plexImg(art, 960, 540)}"></div>` : ''}
    ${meta ? `<p><b>${esc(meta)}</b></p>` : ''}${it.summary ? `<p class="plex-summary">${esc(it.summary)}</p>` : ''}
    <p class="small">${off ? `${esc(d.name)} is off. Turn it on first.` : r.route === 'app'
      ? `Plays in the Plex app on ${esc(d.name)}.` : `Plays on ${esc(d.name)} through Google Cast. It takes over from what is on.`}</p>`;
  const play = async (fromStart) => {
    ctx.body(waitHtml(`Starting ${esc(it.title)} on ${esc(d.name)}…`)).actions([]);
    try {
      const res = await api(devicePath(d.id, '/plex'), { method: 'POST', body: { key: it.key, resume: !fromStart } });
      toast(`Playing on ${d.name}${res.via === 'app' ? ' in Plex' : ''}`, 'ok');
      ctx.close();
      P.cache.delete('/api/plex/home');   // Continue watching changes
    } catch (e) {
      if (ctx.closed) { toast(e.message, 'err'); return; }
      ctx.body(`${body}<div class="banner warn">${esc(e.message)}</div>`).actions(actions);
    }
  };
  const actions = off
    ? [{ label: 'Cancel' }, ...(d.caps.includes('power_on') ? [{ label: 'Turn on', primary: true, onClick: (c) => { c.close(); setPower(d.id, true); } }] : [])]
    : [{ label: 'Cancel' },
      ...(resume ? [{ label: 'Play from the start', onClick: () => play(true) }, { label: `Resume from ${clock(it.offset)}`, primary: true, onClick: () => play(false) }]
        : [{ label: 'Play', primary: true, onClick: () => play(true) }])];
  ctx.body(body).actions(actions);
}

function plexGoRoot(root) {
  P.nav = [root];
  P.pages = 1;
  if (root.kind !== 'search') $('#plexSearch').value = '';
  plexRepaint();
}

function wirePlex() {
  $('#plexPick').addEventListener('click', (e) => {
    const b = e.target.closest('[data-plex-root]');
    if (b) plexGoRoot(b.dataset.plexRoot === 'home' ? { kind: 'home', title: 'Home' } : { kind: 'lib', key: b.dataset.key, title: b.dataset.label, type: b.dataset.libType });
  });
  $('#plexSearchForm').addEventListener('submit', (e) => {
    e.preventDefault();
    const q = $('#plexSearch').value.trim();
    plexGoRoot(q ? { kind: 'search', q, title: `“${q}”` } : { kind: 'home', title: 'Home' });
  });
  $('#plexFilters').addEventListener('change', (e) => {
    const sel = e.target.closest('[data-plex-filter]');
    if (sel && plexHere().kind === 'lib') plexSetFilter(plexHere(), sel.dataset.plexFilter, sel.value);
  });
  $('#plexSearch').addEventListener('search', () => { if (!$('#plexSearch').value && P.nav[0].kind === 'search') plexGoRoot({ kind: 'home', title: 'Home' }); });
  $('[data-panel="plex"]').addEventListener('click', async (e) => {
    const t = e.target.closest('[data-plex], [data-plex-up], [data-plex-more], [data-plex-retry], [data-plex-link], [data-plex-signout], [data-plex-unwatched], [data-plex-clear], [data-plex-filters-toggle]');
    if (!t) return;
    const here = plexHere();
    if (t.hasAttribute('data-plex-filters-toggle')) { store.set('tvc.plexFiltersOpen', !plexFiltersOpen()); plexRepaint(); }
    else if (t.hasAttribute('data-plex-unwatched')) plexSetFilter(here, 'unwatched', plexFiltersOf(here.key).unwatched ? '' : '1');
    else if (t.hasAttribute('data-plex-clear')) {
      const { sort, seed } = plexFiltersOf(here.key);
      store.set(`tvc.plexFilters.${here.key}`, sort ? { sort, seed } : {});
      P.pages = 1;
      plexRepaint();
    } else if (t.dataset.plex) plexOpen(t.dataset.plex, t.dataset.type);
    else if (t.dataset.plexUp !== undefined) { P.nav = P.nav.slice(0, Number(t.dataset.plexUp) + 1); plexRepaint(); }
    else if (t.hasAttribute('data-plex-more')) { P.pages++; plexRepaint(); }
    else if (t.hasAttribute('data-plex-retry')) {
      [...P.cache].forEach(([k, v]) => { if (v.error) P.cache.delete(k); });
      if (P.status?.error) P.status = null;
      plexRepaint();
    } else if (t.hasAttribute('data-plex-link')) {
      t.disabled = true;
      try { P.status = await api('/api/plex/link', { method: 'POST' }); } catch (err) { toast(err.message, 'err'); t.disabled = false; return; }
      loadPlexStatus();
    } else if (t.hasAttribute('data-plex-signout')) {
      confirmModal('Sign out of Plex?', 'The Plex section stops working on every TV until someone signs in again.', 'Sign out', async () => {
        try { P.status = await api('/api/plex/signout', { method: 'POST' }); } catch (err) { toast(err.message, 'err'); }
        P.cache.clear();
        P.nav = [{ kind: 'home', title: 'Home' }];
        plexRepaint();
      });
    }
  });
}

/* ---------------------------------------------------------------- settings */
function renderSettings(d) {
  const list = $('#settingsList');
  list.hidden = !d.caps.includes('settings');
  if (!list.hidden) renderTvSettings(d, list);

  if (S.infoFor !== d.id) {
    S.infoFor = d.id;
    $('#infoName').value = d.name || '';
    $('#infoMac').value = d.mac || '';
  }
  paint($('#connList'), d.connections.map((c) => {
    let action = '';
    if (c.pairing && !c.paired) action = `<button class="btn primary" data-pair="${esc(c.key)}">Pair</button>`;
    else if (c.pairing) action = `<button class="btn" data-pair="${esc(c.key)}">Re-pair</button> <button class="btn danger" data-unpair="${esc(c.key)}">Unpair</button>`;
    return `<div class="conn"><span class="dot ${connDot(c)}"></span>
      <div><div class="title">${esc(c.label)}</div><div class="state">${esc(connState(c))}</div></div>
      <div class="row gap">${action}</div></div>`;
  }).join(''));
  const tips = d.connections.map((c) => c.setup_help).filter(Boolean);
  if (!d.mac) tips.unshift(`Add the MAC address above so TV Commander can turn this ${thing(d)} on over the network (Wake-on-LAN).`);
  paint($('#tips'), tips.map((t) => `<div class="tip">${esc(t)}</div>`).join(''));
  const seen = d.last_seen ? new Date(d.last_seen * 1000).toLocaleTimeString() : 'never';
  const facts = [['Brand', d.brand], ['Model', d.model], ['IP address', d.host], ['MAC address', d.mac || 'unknown'], ['Last seen', seen],
    ...(d.state.details || [])];
  paint($('#facts'), factRows(facts.map(([k, v]) => [k, esc(v || '—')])));
  $('#removeTvLabel').textContent = `Remove this ${thing(d)}`;
}

const connDot = (c) => (!c.paired ? 'standby' : c.status === 'ready' ? 'on' : '');
function connState(c) {
  if (c.pairing && !c.paired) return 'Not paired';
  const state = { ready: 'Connected', idle: 'Waiting', offline: 'Not reachable', unavailable: 'Not available on this TV', error: 'Error' }[c.status] || c.status;
  const why = c.error && c.error.toLowerCase() !== state.toLowerCase() ? `: ${c.error}` : '';   // drivers often report just "Not reachable"
  return state + why;
}

function renderTvSettings(d, list) {
  const entry = listFor('settings', d);
  if (d.state.power !== 'on' && unavailable(entry)) { paint(list, turnOnNotice(d, 'change its settings')); return; }
  const notice = listNotice('settings', entry);
  if (notice != null) { paint(list, notice); return; }
  if (!entry.items.length) {
    paint(list, `<div class="placeholder">This ${thing(d)} reported no settings.<button class="btn" data-reload="settings">Reload</button></div>`);
    return;
  }
  entry.html ??= settingsHtml(entry.items);   // stays the same until the list is loaded again
  if (paint(list, entry.html)) $$('input[type=range]', list).forEach(paintSlider);
}

/* The controls for a TV's own settings, under the headings the TV sorts them into. */
function settingsHtml(items) {
  const groups = [];
  for (const st of items) {
    let g = groups.find((x) => x.name === st.group);
    if (!g) groups.push(g = { name: st.group, items: [] });
    g.items.push(st);
  }
  return groups.map((g) => `<section class="settings-group"><h3 class="section-title">${esc(g.name)}</h3>${
    g.items.map((st) => {
      const id = `set-${esc(st.id)}`;
      let control = '';
      if (st.kind === 'choice') {
        control = `<select class="input" id="${id}" data-setting="${esc(st.id)}">${st.options.map((o) =>
          `<option ${String(o) === String(st.value) ? 'selected' : ''}>${esc(o)}</option>`).join('')}</select>`;
      } else if (st.kind === 'range') {
        control = `<div class="row gap setting-range"><input type="range" id="${id}" data-setting="${esc(st.id)}"
          min="${Number(st.min)}" max="${Number(st.max)}" step="${Number(st.step) || 1}" value="${Number(st.value)}">
          <output class="mono" for="${id}">${esc(st.value)}</output></div>`;
      } else {
        control = `<button class="btn" id="${id}" data-setting-action="${esc(st.id)}">${esc(st.label)}</button>`;
      }
      const label = st.kind === 'action' ? '' : `<label class="field-label" for="${id}">${esc(st.label)}</label>`;
      const help = st.help ? `<p class="muted small">${esc(st.help)}</p>` : '';
      return `<div class="setting">${label}${control}${help}</div>`;
    }).join('')}</section>`).join('');
}

async function changeSetting(settingId, value, label) {
  const id = S.selected;
  if (await act('setting', { id: settingId, value }, { quiet: true })) toast(value === undefined ? `${label}: done` : `${label}: ${value}`, 'ok');
  else $('#settingsList').painted = null;   // put the control back to what the TV really has
  if (id) loadList('settings', id, false);
}

/* ---------------------------------------------------------------- all TVs */
function renderGroup() {
  const ds = devices();
  S.picked ??= new Set(ds.filter((d) => kindOf(d).hasRemote).map((d) => d.id));   // a console takes none of the keys: it starts unticked
  $('#groupSummary').textContent = `${ds.filter((d) => d.state.power === 'on').length} of ${ds.length} on`;
  paint($('#groupList'), ds.map((d) => {
    const buttons = powerSwitch(d);
    const problem = S.problems.get(d.id);
    return `<div class="group-row">
      <label class="tick" title="Include ${esc(d.name)}"><input type="checkbox" data-pick="${esc(d.id)}" ${S.picked.has(d.id) ? 'checked' : ''}
        aria-label="Include ${esc(d.name)}"></label>
      <button class="row-open" data-open="${esc(d.id)}" title="Open ${esc(d.name)}"><span class="nm">${esc(d.name)}</span>
        <span class="meta"><span class="dot ${esc(powerOf(d))}"></span>${esc(statusText(d))}</span>
        ${problem ? `<span class="problem">${esc(problem)}</span>` : ''}</button>
      ${buttons ? `<div class="power-switch" role="group" aria-label="Power for ${esc(d.name)}">${buttons}</div>` : ''}
    </div>`;
  }).join(''));
  const chosen = picked();
  const speakers = chosen.filter((d) => d.caps.includes('play_audio'));
  $('#groupTitle').textContent = chosen.length ? `Control the ${plural(chosen.length, 'ticked TV')}` : 'Tick the TVs you want to control';
  $$('#groupActions [data-group]').forEach((b) => { b.disabled = !chosen.length; });
  $('#groupSayLabel').textContent = !chosen.length || speakers.length === chosen.length ? 'Announce on the ticked TVs'
    : speakers.length ? `Announce on the ticked TVs (${speakers.length} of ${chosen.length} can speak)`
      : 'None of the ticked TVs can speak';
  $('#groupSpeakBtn').disabled = !speakers.length || S.speaking;
  if (speakers.length) loadVoices();
}

/* What an All TVs command did: the total in a toast, and each failure on its own TV's row. */
function showGroupResults(results, did = 'Done') {
  const failed = results.filter(([, r]) => r !== 'ok');
  if (S.view === 'all') { S.problems = new Map(failed); renderGroup(); }
  const ok = results.length - failed.length;
  if (!failed.length) toast(`${did} on ${plural(ok, 'TV')}`, 'ok');
  else toast(`${did} on ${ok} of ${plural(results.length, 'TV')}. The list shows what went wrong.`, 'err');
}

/* ================================================================ actions */
/* Shows a button as pressed for a moment: a press from the keyboard, or one a finger has already left. */
function flash(button) {
  button.classList.add('pressed');
  setTimeout(() => button.classList.remove('pressed'), 140);
}

/* Sends one command to a TV. Resolves to the hub's answer, or null after showing why it failed. */
async function act(action, value, { quiet = false, id = S.selected } = {}) {
  if (!id) return null;
  try {
    const res = await api(devicePath(id, '/do'), { method: 'POST', body: { action, value } });
    if (res.note) toast(res.note, 'ok');
    else if (!quiet && action !== 'key') toast('Done', 'ok');
    return res;
  } catch (e) {
    toast(e.message, 'err');
    return null;
  }
}

function sendKey(key) {
  const d = current();
  if (!d || !keyAvailable(d, key)) return;
  $$(`[data-key="${key}"]`).forEach(flash);
  if (navigator.vibrate) navigator.vibrate(8);
  act('key', key, { quiet: true });
}

function bindPress(btn) {
  let delay = null;
  let repeat = null;
  const stop = () => { clearTimeout(delay); clearInterval(repeat); delay = repeat = null; };
  btn.addEventListener('pointerdown', (e) => {
    if (btn.disabled || e.button !== 0) return;
    e.preventDefault();
    sendKey(btn.dataset.key);
    if (btn.hasAttribute('data-repeat')) {
      delay = setTimeout(() => { repeat = setInterval(() => sendKey(btn.dataset.key), 170); }, 450);
    }
  });
  ['pointerup', 'pointerleave', 'pointercancel', 'blur'].forEach((ev) => btn.addEventListener(ev, stop));
  btn.addEventListener('keydown', (e) => {
    if ((e.key === 'Enter' || e.key === ' ') && !e.repeat) { e.preventDefault(); sendKey(btn.dataset.key); }
  });
  btn.addEventListener('contextmenu', (e) => e.preventDefault());
}

const KEYBOARD = {
  ArrowUp: 'UP', ArrowDown: 'DOWN', ArrowLeft: 'LEFT', ArrowRight: 'RIGHT', Enter: 'OK',
  Backspace: 'BACK', h: 'HOME', H: 'HOME', m: 'MUTE', M: 'MUTE', ' ': 'PLAY_PAUSE',
  '+': 'VOL_UP', '=': 'VOL_UP', '-': 'VOL_DOWN', _: 'VOL_DOWN', PageUp: 'CH_UP', PageDown: 'CH_DOWN',
};

function onKeydown(e) {
  if (!$('#modal').hidden) {
    if (e.key === 'Escape') closeModal();
    return;
  }
  const t = e.target;
  if (t.matches('input, textarea, select') || t.isContentEditable) return;
  if (t.matches('button, summary, a') && (e.key === 'Enter' || e.key === ' ')) return;
  // The keyboard is the remote only while the remote is on screen.
  if (e.ctrlKey || e.metaKey || e.altKey || $('#deviceView').hidden || $('#remote').hidden) return;
  let key = KEYBOARD[e.key];
  if (!key && /^[0-9]$/.test(e.key)) key = `DIGIT_${e.key}`;
  if (!key) return;
  e.preventDefault();
  sendKey(key);
}

/* ================================================================ dialogs */
let modalCtx = null;
let modalReturn = null;   // what had the focus before a dialog opened
function openModal(title) {
  if (!modalCtx) modalReturn = document.activeElement;
  $('#modalTitle').textContent = title;
  $('#modal').hidden = false;
  $('#app').inert = true;
  const ctx = {
    body(html) { $('#modalBody').innerHTML = html; hydrateIcons($('#modalBody')); return ctx; },
    actions(list) {
      const box = $('#modalActions');
      box.innerHTML = '';
      list.forEach((a) => {
        const b = document.createElement('button');
        b.className = `btn ${a.primary ? 'primary' : ''} ${a.danger ? 'danger' : ''}`;
        b.textContent = a.label;
        b.type = 'button';
        b.addEventListener('click', () => (a.onClick ? a.onClick(ctx) : closeModal()));
        box.appendChild(b);
      });
      return ctx;
    },
    close() { if (modalCtx === ctx) closeModal(); },
    get closed() { return modalCtx !== ctx; },   // closed by the person, or replaced by another dialog
  };
  modalCtx = ctx;
  ctx.body('').actions([]);
  $('.modal-card').focus();
  return ctx;
}
function closeModal() {
  modalCtx = null;
  $('#modal').hidden = true;
  $('#app').inert = false;
  if (modalReturn && modalReturn.isConnected) modalReturn.focus();
  modalReturn = null;
}

const waitHtml = (html) => `<div class="wait"><div class="spinner"></div><div>${html}</div></div>`;

function confirmModal(title, text, label, onYes) {
  openModal(title).body(`<p>${esc(text)}</p>`).actions([
    { label: 'Cancel' },
    { label, danger: true, onClick: async (ctx) => { ctx.close(); await onYes(); } },
  ]);
}

/* One place to add a TV: look for TVs on the network, or give one's address. */
function addTvModal() {
  const ctx = openModal('Add a TV');
  const retry = (message, again) => {
    if (!ctx.closed) ctx.body(`<p>${esc(message)}</p>`).actions([{ label: 'Close' }, { label: 'Try again', primary: true, onClick: again }]);
  };
  const start = () => {
    ctx.body(`<p>TV Commander can look for TVs on your home network. They need to be switched on and on the same network as this computer.</p>
      <button class="btn primary wide-btn" id="findTvs" type="button">${icon('radar')}Find TVs</button>
      <form class="stack" id="ipForm">
        <label class="field-label" for="ipInput">Or add one by its IP address</label>
        <div class="row gap"><input class="input mono grow" id="ipInput" placeholder="192.168.1.50" inputmode="decimal" autocomplete="off">
          <button class="btn">Add TV</button></div>
        <p class="small">The address is on the TV under Settings › Network, or in your router's list of devices.</p>
      </form>`).actions([{ label: 'Close' }]);
    $('#findTvs').addEventListener('click', find);
    $('#ipForm').addEventListener('submit', (e) => {
      e.preventDefault();
      const host = $('#ipInput').value.trim();
      if (host) addByIp(host);
      else $('#ipInput').focus();
    });
  };
  const addByIp = async (host) => {
    ctx.body(waitHtml(`Looking for a TV at <b>${esc(host)}</b>…`)).actions([]);
    try {
      const res = await api('/api/devices', { method: 'POST', body: { host } });
      if (ctx.closed) return;
      ctx.close();
      select(res.id);
      toast('TV added', 'ok');
    } catch (e) {
      retry(e.message, start);
    }
  };
  const find = async () => {
    ctx.body(waitHtml('Looking for TVs on your network…')).actions([{ label: 'Close' }]);
    S.finding = (added) => {
      if (ctx.closed) return false;
      if (added.length) {
        const names = added.map((d) => `<b>${esc(d.name)}</b>`).join(', ');
        const pair = added.some(pendingPairing) ? '<p class="small">Some TVs ask for a one-time pairing before the remote works. Open the TV here and follow the banner.</p>' : '';
        ctx.body(`<p>Found ${plural(added.length, 'new TV')}: ${names}.</p>${pair}`).actions([
          { label: 'Done' },
          { label: `Open ${added[0].name}`, primary: true, onClick: () => { ctx.close(); select(added[0].id); } },
        ]);
      } else {
        ctx.body(`<p>No new TVs found.</p>
          <p class="small">Check that the TV is switched on and on the same network as this computer. Some TVs only answer when you add them by their IP address.</p>`)
          .actions([{ label: 'Close' }, { label: 'Add by IP address', onClick: start }, { label: 'Look again', primary: true, onClick: find }]);
      }
      return true;
    };
    try {
      await api('/api/scan', { method: 'POST' });
    } catch (e) {
      S.finding = null;
      retry(e.message, find);
    }
  };
  if (S.scanning) find();
  else start();
}

async function pairModal(connKey) {
  const d = current();
  const c = d && d.connections.find((x) => x.key === connKey);
  if (!c || !c.pairing) return;
  const id = d.id;
  const ctx = openModal(`Pair ${c.label}`);
  const help = `<p>${esc(c.pairing_help)}</p>${c.setup_help ? `<p class="small">${esc(c.setup_help)}</p>` : ''}`;
  const pairCall = (step, code) => api(devicePath(id, '/pair'), { method: 'POST', body: { protocol: c.key, step, code } });
  const done = () => {
    ctx.close();
    S.lists.apps.delete(id);
    S.lists.inputs.delete(id);
    toast(`${c.label} paired`, 'ok');
  };
  const fail = (e) => {
    if (ctx.closed) return;
    ctx.body(`<p>${esc(e.message)}</p>${c.setup_help ? `<p class="small">${esc(c.setup_help)}</p>` : ''}`)
      .actions([{ label: 'Close' }, { label: 'Try again', primary: true, onClick: () => pairModal(connKey) }]);
  };
  const askCode = (message, placeholder, isPsk) => {
    ctx.body(`<p>${esc(message)}</p><input class="input ${isPsk ? 'mono' : 'code-input'}" id="codeInput" placeholder="${esc(placeholder)}" autocomplete="off"
      aria-label="${isPsk ? 'Pre-Shared Key' : 'Pairing code'}">`);
    const finish = async () => {
      const code = $('#codeInput').value.trim();
      if (!code) return;
      ctx.body(waitHtml('Checking…')).actions([]);
      try { await pairCall('finish', code); done(); } catch (e) { fail(e); }
    };
    ctx.actions([{ label: 'Cancel' }, { label: isPsk ? 'Save key' : 'Pair', primary: true, onClick: finish }]);
    const input = $('#codeInput');
    input.focus();
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') finish(); });
  };

  if (c.pairing === 'psk') {
    askCode(c.pairing_help, 'Pre-Shared Key', true);
    return;
  }
  if (c.pairing === 'psn') {
    // PlayStation: sign in to PSN in the browser (we only receive the account ID), then the PS5's code.
    $('#modalTitle').textContent = `Link ${d.name}`;
    const signIn = c.has_account ? '' : `
      <p><b>1.</b> <a href="${esc(c.login_url)}" target="_blank" rel="noopener">Sign in to PlayStation Network</a>
        (opens Sony's site in your browser). After signing in you land on a page whose address starts with
        <span class="mono small">remoteplay.dl.playstation.net/remoteplay/redirect</span>. Copy that whole address and paste it here:</p>
      <input class="input mono" id="psnRedirect" placeholder="https://remoteplay.dl.playstation.net/remoteplay/redirect?code=…" autocomplete="off"
        aria-label="The address of the page you land on after signing in">
      <p class="small muted">TV Commander never sees your password. It keeps only your account ID, not the sign-in token.</p>`;
    ctx.body(`${signIn}
      <p><b>${c.has_account ? '' : '2. '}</b>With the PS5 on, open <b>Settings &gt; System &gt; Remote Play &gt; Link Device</b> and type the 8-digit code it shows:</p>
      <input class="input code-input" id="psnPin" placeholder="12345678" inputmode="numeric" maxlength="8" autocomplete="off" aria-label="8-digit code from the PS5">`);
    ctx.actions([{ label: 'Cancel' }, {
      label: 'Link', primary: true, onClick: async () => {
        const redirect = c.has_account ? '' : $('#psnRedirect').value.trim();
        const pin = $('#psnPin').value.replace(/\D/g, '');
        if ((!c.has_account && !redirect) || pin.length !== 8) { toast('Paste the sign-in address and the 8-digit code', 'err'); return; }
        ctx.body(waitHtml('Linking with the PS5…')).actions([]);
        try {
          await pairCall('finish', JSON.stringify({ redirect_url: redirect, pin }));
          ctx.close();
          toast('PS5 linked: you can now wake it and put it in rest mode', 'ok');
        } catch (e) { fail(e); }
      },
    }]);
    return;
  }
  ctx.body(help).actions([
    { label: 'Cancel' },
    {
      label: 'Start pairing', primary: true, onClick: async () => {
        const msg = c.pairing === 'prompt'
          ? 'Look at your TV and choose <b>Allow</b> / <b>Accept</b> with the TV remote. This can take up to a minute.'
          : 'Asking the TV for a pairing code…';
        ctx.body(waitHtml(msg)).actions([{ label: 'Cancel' }]);
        try {
          const res = await pairCall('start');
          if (ctx.closed) return;
          if (res.needs_code) askCode(res.message || 'Enter the code shown on the TV', c.key === 'vizio' ? '1234' : 'A1B2C3', false);
          else done();
        } catch (e) { fail(e); }
      },
    },
  ]);
}

/* ================================================================ what's on */
// For a TV that cannot send a picture of its screen: what it is showing, as far as it says, and
// under that every value it reports about itself. Read again every 30 seconds while it is open.
const WHATS_ON_EVERY = 30000;
let whatsOnTimer = null;

function renderScreen(d) {
  const live = d.caps.includes('screen');
  $('#screenLiveBox').hidden = !live;
  $('#whatsOn').hidden = live;
  if (live) startScreen();
  else renderWhatsOn(d);
}

function renderWhatsOn(d) {
  const st = d.state;
  const power = powerOf(d);
  const on = power === 'on';
  const m = (on && st.media) || {};
  const app = m.app || st.app || '';
  const title = on ? (m.title || st.channel || app || (st.input ? `Input ${st.input}` : 'On')) : `The ${thing(d)} is ${powerLabel(d, power).toLowerCase()}`;
  const kicker = !on ? '' : m.title ? `${m.state && m.state !== 'playing' ? capitalize(m.state) : 'Playing'}${app ? ` on ${app}` : ''}`
    : st.input && app ? `Input ${st.input}` : 'On the TV now';
  const sub = on ? [m.subtitle, mediaTime(m)].filter(Boolean).join(' · ') : '';
  const image = m.image ? String(m.image).replace(/["\\]/g, '') : '';
  paint($('#woFrame'), `${image ? `<div class="wo-art" style="background-image:url(&quot;${esc(image)}&quot;)"></div>` : ''}
    <div class="wo-body">${kicker ? `<span class="wo-kicker">${esc(kicker)}</span>` : ''}
    <strong class="wo-title">${esc(title)}</strong>${sub ? `<span class="wo-sub">${esc(sub)}</span>` : ''}</div>`);
  $('#woFrame').classList.toggle('off', !on);
  $('#woFrame').classList.toggle('plain', !image);   // no artwork: a short banner, not an empty 16:9 box

  const chips = [['Power', powerLabel(d, power)]];
  if (on) {
    if (st.input) chips.push(['Input', st.input]);
    if (st.volume != null) chips.push(['Volume', st.muted ? `${st.volume} (muted)` : st.volume]);
    else if (st.muted) chips.push(['Sound', 'Muted']);
    if (st.sleep_timer) chips.push(['Sleep timer', st.sleep_timer]);
  }
  for (const c of d.connections) chips.push([c.label, connState(c)]);
  paint($('#woChips'), chips.map(([k, v]) => `<span class="wo-chip"><small>${esc(k)}</small>${esc(v)}</span>`).join(''));

  const box = $('#woGroups');
  const entry = listFor('status', d);
  $('#woTime').textContent = entry.at ? `Read ${new Date(entry.at).toLocaleTimeString()}` : '';
  if (!on && unavailable(entry)) paint(box, turnOnNotice(d, 'see everything it reports'));
  else if (entry.loading || entry.error) paint(box, listNotice('status', entry));
  else {
    paint(box, entry.items.map((g) => `<section class="wo-group"><h3 class="section-title">${esc(g.title)}</h3>
      <dl class="facts">${factRows(g.items.map(([k, v]) => [k, esc(v)]))}</dl></section>`).join(''));
  }
  whatsOnTimer ??= setInterval(() => {
    const now = current();
    if (!now || S.view !== 'tv' || document.hidden || now.caps.includes('screen') || shownTab(now) !== 'screen') {
      clearInterval(whatsOnTimer);
      whatsOnTimer = null;
    } else if (powerOf(now) === 'on' && !S.lists.status.get(now.id)?.loading) loadList('status', now.id, false);
  }, WHATS_ON_EVERY);
}

/* "12:04 of 48:30" for something that is playing, when the TV says where it is. */
function mediaTime(m) {
  const clock = (s) => {
    const t = Math.max(0, Math.round(s));
    const h = Math.floor(t / 3600);
    const mm = String(Math.floor((t % 3600) / 60)).padStart(h ? 2 : 1, '0');
    return `${h ? `${h}:` : ''}${mm}:${String(t % 60).padStart(2, '0')}`;
  };
  if (!m.duration) return '';
  return m.position != null ? `${clock(m.position)} of ${clock(m.duration)}` : clock(m.duration);
}

/* ================================================================ screen view */
// Captures the TV picture while the Screen section is on screen: one request at a time, about once
// a second, stopping when the section, TV, window or view changes.
const screen = { running: false, url: null, failures: 0 };
function screenWanted() {
  const d = current();
  return !!d && S.view === 'tv' && d.caps.includes('screen') && shownTab(d) === 'screen' && !document.hidden;
}
async function captureScreen() {
  const id = S.selected;
  const res = await fetch(devicePath(id, '/screen'), { cache: 'no-store' });
  if (!res.ok) {
    let msg = `The TV did not send a picture (error ${res.status}).`;
    try { msg = (await res.json()).error || msg; } catch { /* not JSON */ }
    throw new Error(msg);
  }
  const blob = await res.blob();
  if (id !== S.selected) return;
  if (screen.url) URL.revokeObjectURL(screen.url);
  screen.url = URL.createObjectURL(blob);
  $('#screenImg').src = screen.url;
  $('#screenMsg').hidden = true;
  $('#screenTime').textContent = `Captured ${new Date().toLocaleTimeString()}`;
}
async function startScreen() {
  if (screen.running) return;
  screen.running = true;
  try {
    do {
      const t0 = Date.now();
      try {
        await captureScreen();
        screen.failures = 0;
      } catch (err) {
        screen.failures++;
        const msg = $('#screenMsg');
        msg.hidden = false;
        msg.textContent = err.message;
        if (screen.failures >= 3) $('#screenLive').checked = false; // TV off or unreachable: stop retrying
      }
      if (!$('#screenLive').checked) break;
      await new Promise((r) => setTimeout(r, Math.max(300, 1000 - (Date.now() - t0))));
    } while (screenWanted());
  } finally {
    screen.running = false;
  }
}

/* ================================================================ wiring */
function wire() {
  hydrateIcons();
  wirePlex();
  $$('[data-key]').forEach(bindPress);

  // A press with the mouse or a finger hands the keyboard back to the remote, so Enter is OK again
  // and not a second press of that button. A press made with the keyboard keeps its focus.
  document.addEventListener('click', (e) => {
    const held = document.activeElement;
    if (e.detail && held?.matches('button, summary') && !held.closest('#modal')) held.blur();
  });

  // Controls that appear in more than one place.
  document.addEventListener('click', (e) => {
    const power = e.target.closest('[data-power]');
    if (power) { setPower(power.dataset.id, power.dataset.power === 'on'); return; }
    if (e.target.closest('[data-add]')) { addTvModal(); return; }
    if (e.target.closest('[data-admin]')) { go(S.view === 'admin' ? 'tv' : 'admin'); return; }
    const reload = e.target.closest('[data-reload]');
    if (reload && S.selected) { loadList(reload.dataset.reload, S.selected); renderMain(); }
  });
  window.addEventListener('popstate', applyView);
  narrow.addEventListener('change', renderMain);

  $('#deviceList').addEventListener('click', (e) => {
    const row = e.target.closest('.tv-row');
    if (!row) return;
    if (row.dataset.view) go(row.dataset.view);
    else select(row.dataset.id);
  });
  $('#emptyScan').addEventListener('click', findTvs);
  $('#pairBannerBtn').addEventListener('click', (e) => pairModal(e.currentTarget.dataset.conn));

  // Volume slider: live while dragging (throttled), final value on release.
  const slider = $('#volSlider');
  const sendVolume = () => act('volume_set', Number(slider.value), { quiet: true });
  let lastSent = 0;
  let pending = null;
  slider.addEventListener('input', () => {
    S.volDragging = true;
    paintSlider(slider);
    $('#volNum').textContent = slider.value;
    const now = Date.now();
    clearTimeout(pending);
    if (now - lastSent > 250) { lastSent = now; sendVolume(); }
    else pending = setTimeout(sendVolume, 260);
  });
  slider.addEventListener('change', () => {
    clearTimeout(pending);
    sendVolume();
    setTimeout(() => { S.volDragging = false; }, 800);
  });

  $('#textForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const text = $('#textInput').value;
    if (text && await act('text', text, { quiet: true })) { toast('Text sent', 'ok'); $('#textInput').value = ''; }
  });

  $('#tabs').addEventListener('click', (e) => {
    const b = e.target.closest('[data-tab]');
    if (b) openTab(b.dataset.tab);
  });

  // Apps and inputs
  $('#appFilter').addEventListener('input', (e) => { S.appFilter = e.target.value; const d = current(); if (d) renderAppGrid(d); });
  $('#appsReload').addEventListener('click', () => { if (S.selected) { loadList('apps', S.selected); renderMain(); } });
  $('#appGrid').addEventListener('click', async (e) => {
    const tile = e.target.closest('[data-app]');
    if (!tile) return;
    const id = S.selected;
    if (await act('launch', tile.dataset.app, { quiet: true })) {
      toast(`Opening ${tile.title}`, 'ok');
      const key = `tvc.recentApps.${id}`;
      store.set(key, [tile.dataset.app, ...store.get(key, []).filter((x) => x !== tile.dataset.app)].slice(0, 8));
    }
  });
  $('#customApp').addEventListener('submit', async (e) => {
    e.preventDefault();
    const v = $('#customAppId').value.trim();
    if (v && await act('launch', v, { quiet: true })) toast('Opening…', 'ok');
  });
  $('#inputList').addEventListener('click', async (e) => {
    const b = e.target.closest('[data-input]');
    if (b && await act('input', b.dataset.input, { quiet: true })) toast(`Switched to ${b.dataset.name}`, 'ok');
  });

  // Announce
  $('#sayForm').addEventListener('click', (e) => {
    const b = e.target.closest('[data-say]');
    if (b) say(b.dataset.say);
  });
  $('#sayForm').addEventListener('submit', (e) => e.preventDefault());
  $('#sayInput').addEventListener('keydown', (e) => {
    if (e.key !== 'Enter' || !(e.ctrlKey || e.metaKey)) return;
    e.preventDefault();
    say($('#speakBtn').hidden ? 'notify' : 'speak');
  });
  document.addEventListener('change', (e) => {
    if (!e.target.matches('[data-voices]')) return;
    store.set('tvc.voice', e.target.value);
    $$('[data-voices]').forEach((sel) => { sel.value = e.target.value; });
  });

  // Settings
  $('#settingsList').addEventListener('change', (e) => {
    const el = e.target.closest('[data-setting]');
    if (!el) return;
    const st = (S.lists.settings.get(S.selected)?.items || []).find((x) => x.id === el.dataset.setting);
    const value = el.type === 'range' ? Number(el.value) : el.value;
    changeSetting(el.dataset.setting, value, st ? st.label : 'Setting');
  });
  $('#settingsList').addEventListener('input', (e) => {
    if (e.target.type !== 'range') return;
    paintSlider(e.target);
    const out = e.target.parentElement.querySelector('output');
    if (out) out.textContent = e.target.value;
  });
  $('#settingsList').addEventListener('click', (e) => {
    const b = e.target.closest('[data-setting-action]');
    if (b) changeSetting(b.dataset.settingAction, undefined, b.textContent.trim());
  });
  $('#infoForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      await api(devicePath(S.selected), { method: 'PATCH', body: { name: $('#infoName').value, mac: $('#infoMac').value } });
      toast('Saved', 'ok');
    } catch (err) { toast(err.message, 'err'); }
  });
  $('#detectMac').addEventListener('click', async () => {
    try {
      const res = await api(devicePath(S.selected, '/detect-mac'), { method: 'POST' });
      $('#infoMac').value = res.mac;
      toast('MAC address found. Save to keep it.', 'ok');
    } catch (err) { toast(err.message, 'err'); }
  });
  $('#connList').addEventListener('click', (e) => {
    const pair = e.target.closest('[data-pair]');
    if (pair) { pairModal(pair.dataset.pair); return; }
    const unpair = e.target.closest('[data-unpair]');
    if (!unpair) return;
    const id = S.selected;
    confirmModal('Unpair?', 'TV Commander will forget this pairing. You can pair again at any time.', 'Unpair', async () => {
      try { await api(devicePath(id, '/pair'), { method: 'POST', body: { protocol: unpair.dataset.unpair, step: 'remove' } }); }
      catch (err) { toast(err.message, 'err'); }
    });
  });
  $('#removeTv').addEventListener('click', () => {
    const d = current();
    if (!d) return;
    confirmModal(`Remove ${d.name}?`, 'It will be forgotten along with its pairings. Find TVs will find it again.', 'Remove', async () => {
      try { await api(devicePath(d.id), { method: 'DELETE' }); toast(`${d.name} removed`); }
      catch (err) { toast(err.message, 'err'); }
    });
  });

  // All TVs
  $('#groupView').addEventListener('change', (e) => {
    const box = e.target.closest('[data-pick]');
    if (!box) return;
    if (box.checked) S.picked.add(box.dataset.pick);
    else S.picked.delete(box.dataset.pick);
    renderGroup();
  });
  $('#groupView').addEventListener('click', async (e) => {
    const open = e.target.closest('[data-open]');
    if (open) { select(open.dataset.open); return; }
    const b = e.target.closest('[data-group]');
    if (!b) return;
    const [action, raw] = b.dataset.group.split(':');
    const value = raw === 'true' ? true : raw === 'false' ? false : raw;
    flash(b);
    try {
      const res = await api('/api/group', { method: 'POST', body: { ids: [...S.picked], action, value } });
      showGroupResults(Object.entries(res.results));
    } catch (err) { toast(err.message, 'err'); }
  });
  $('#groupSayForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const input = $('#groupSayInput');
    const text = input.value.trim();
    const ids = picked().filter((d) => d.caps.includes('play_audio')).map((d) => d.id);
    if (!text) { input.focus(); return; }
    if (!ids.length || S.speaking) return;
    const results = await speakOn(ids, text, $('#groupVoice').value);
    showGroupResults(results, 'Said');
    if (results.every(([, r]) => r === 'ok')) input.value = '';
  });
  $('#groupSayInput').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); $('#groupSayForm').requestSubmit(); }
  });

  // Screen
  $('#woRefresh').addEventListener('click', () => { if (S.selected) { loadList('status', S.selected); renderMain(); } });
  $('#screenRefresh').addEventListener('click', () => { screen.failures = 0; if (!screen.running) startScreen(); });
  $('#screenLive').addEventListener('change', (e) => { if (e.target.checked) { screen.failures = 0; if (screenWanted()) startScreen(); } });
  document.addEventListener('visibilitychange', () => { if (screenWanted()) startScreen(); });

  $('#modal').addEventListener('click', (e) => { if (e.target.id === 'modal') closeModal(); });
  document.addEventListener('keydown', onKeydown);
}

async function init() {
  wire();
  S.view = viewFromHash();
  // The Android app runs the server on the phone itself: hide what only makes sense on a PC.
  api('/api/info').then((i) => { document.documentElement.dataset.platform = i.platform || 'desktop'; }).catch(() => {});
  try {
    const st = await api('/api/state');
    if (st.lan_url) {
      const el = $('#lanUrl');
      el.hidden = false;
      el.textContent = `On your phone: ${st.lan_url}`;
    }
    handleEvent({ type: 'devices', ...st });
  } catch (e) {
    toast(e.message, 'err');
  }
  if (S.view === 'admin') adminEnter();
  connectWS();
}

// After admin.js has loaded too: the two files call each other.
document.addEventListener('DOMContentLoaded', init);
