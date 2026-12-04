/* Shared helpers: API calls, money, toasts, map data cache. */
'use strict';

const DVX = {
  config: null,
  stores: [],
  teamPin: localStorage.getItem('dvx_team_pin') || '',
};

async function api(path, body, opts) {
  opts = opts || {};
  const init = { method: body === undefined ? 'GET' : 'POST', headers: {} };
  if (body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  if (opts.team) init.headers['X-Team-Pin'] = DVX.teamPin;
  const res = await fetch(path, init);
  let data = null;
  try { data = await res.json(); } catch (e) { data = null; }
  if (!res.ok || (data && data.ok === false)) {
    const err = new Error((data && (data.error || data.message)) || ('Request failed (' + res.status + ')'));
    err.status = res.status;
    throw err;
  }
  return data;
}

function money(n) {
  const cur = (DVX.config && DVX.config.currency) || '₦';
  return cur + Math.round(n).toLocaleString('en-NG');
}

function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[c]));
}

let toastTimer = null;
function toast(msg, isErr) {
  let el = document.getElementById('toast');
  if (!el) {
    el = document.createElement('div');
    el.id = 'toast';
    el.className = 'toast';
    document.body.appendChild(el);
  }
  el.textContent = msg;
  el.classList.toggle('err', !!isErr);
  el.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 2800);
}

function fmtEta(sec) {
  if (sec == null || !isFinite(sec)) return '...';
  if (sec < 60) return Math.max(5, Math.round(sec / 5) * 5) + ' s';
  return Math.round(sec / 60) + ' min';
}

function fmtDist(m) {
  if (m == null || !isFinite(m)) return '...';
  return m < 10 ? m.toFixed(1) + ' m' : Math.round(m) + ' m';
}

/* Keeps the latest map; fetches it again only when the server says it changed. */
const MapData = {
  version: -1,
  map: null,
  loading: false,
  lastFetch: 0,
  listeners: [],
  // One listener at a time: the map view on screen now.
  onChange(fn) { this.listeners = [fn]; if (this.map) fn(this.map); },
  async update(version) {
    if (version === this.version || this.loading) return;
    if (this.map && Date.now() - this.lastFetch < 1500) return;
    this.loading = true;
    try {
      const m = await api('/api/map');
      this.lastFetch = Date.now();
      if (m && m.width) {
        this.version = m.version;
        this.map = m;
        this.listeners.forEach(fn => fn(m));
      } else {
        this.version = version;
      }
    } catch (e) { /* try again next poll */ }
    this.loading = false;
  },
};

const BOT_SVG = '<svg viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg">' +
  '<rect x="10" y="14" width="44" height="30" rx="7" fill="currentColor"/>' +
  '<rect x="18" y="22" width="28" height="12" rx="4" fill="#fff" opacity=".9"/>' +
  '<circle cx="26" cy="28" r="2.6" fill="#2340d8"/><circle cx="38" cy="28" r="2.6" fill="#2340d8"/>' +
  '<rect x="29" y="6" width="6" height="9" rx="3" fill="currentColor"/>' +
  '<circle cx="19" cy="50" r="7" fill="currentColor"/><circle cx="45" cy="50" r="7" fill="currentColor"/></svg>';
