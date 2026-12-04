/* DVX Delivery team control page. */
'use strict';

const T = { state: null, view: null, goal: null, qrFor: '', ordersKey: '', joy: { v: 0, w: 0, on: false } };

const TASK_TEXT = {
  idle: ['Robot idle', 'ok'],
  delivering: ['Delivering', 'busy'],
  to_store: ['Going to the store', 'busy'],
  to_gate: ['Going to the gate', 'busy'],
  at_gate: ['Waiting at the gate to be loaded', 'busy'],
  at_store: ['Waiting at the store', 'busy'],
  waiting: ['Waiting for the customer', 'busy'],
  returning: ['Going home', 'blue'],
  test: ['Driving to test goal', 'blue'],
};

function team(action, body) {
  return api('/api/team/' + action, body || {}, { team: true });
}

async function act(action, body, okMsg) {
  try {
    const r = await team(action, body);
    if (okMsg !== false) toast(okMsg || r.message || 'Done');
    refresh();
    return r;
  } catch (e) {
    if (e.status === 403) return showGate();
    toast(e.message, true);
  }
}

/* ---------------------------------------------------------------- PIN */
function showGate() {
  document.getElementById('app').classList.add('hidden');
  document.getElementById('gate').classList.remove('hidden');
  document.getElementById('pinIn').focus();
}

async function tryPin(pin) {
  DVX.teamPin = pin;
  try {
    await api('/api/team/state', undefined, { team: true });
    localStorage.setItem('dvx_team_pin', pin);
    document.getElementById('gate').classList.add('hidden');
    document.getElementById('app').classList.remove('hidden');
    startApp();
  } catch (e) {
    if (e.status === 403) { toast('Wrong PIN', true); showGate(); }
    else toast('Cannot reach the DVX app: ' + e.message, true);
  }
}

/* ---------------------------------------------------------------- render */
function render() {
  const s = T.state;
  if (!s) return;
  const held = s.held;

  // header pill
  const [txt, cls] = held ? ['STOPPED (holding)', 'bad'] : (TASK_TEXT[s.robot_task] || [s.robot_task, '']);
  const pill = document.getElementById('taskPill');
  pill.className = 'pill ' + cls;
  pill.lastElementChild.textContent = s.robot.pose ? txt : 'No robot position';

  // stop button
  const sb = document.getElementById('stopBtn');
  sb.textContent = held ? 'RESUME' : 'STOP';
  sb.classList.toggle('resume', held);
  document.getElementById('stopHint').textContent = held
    ? 'Robot is holding. Deliveries are paused; you can drive it by hand. Press RESUME to continue.'
    : 'Stops the robot at once and pauses deliveries.';

  // software
  const sp = document.getElementById('stackPill');
  const isSim = s.health.backend === 'sim';
  sp.className = 'pill ' + (s.stack.running ? 'ok' : '');
  sp.textContent = isSim ? 'Simulated robot' : (s.stack.running ? 'Running' : 'Not started here');
  document.getElementById('startStack').disabled = isSim || s.stack.running;
  document.getElementById('stopStack').disabled = isSim || !s.stack.running;
  document.getElementById('checks').innerHTML = s.health.checks.map(c =>
    `<li><span class="lamp ${c.ok ? 'on' : ''}"></span><span class="grow">${esc(c.name)}</span><span class="muted tiny">${esc(c.detail)}</span></li>`).join('');
  document.getElementById('cmdType').textContent =
    (s.health.distro ? 'ROS 2 ' + s.health.distro + ' · ' : '') + 'manual driving sends ' + s.health.cmd_vel_type;
  setLog('stackLog', s.stack_log);
  setLog('appLog', s.log);

  // joystick
  document.getElementById('joy').classList.toggle('off', !s.teleop_allowed);
  document.getElementById('joyHint').textContent = s.teleop_allowed
    ? 'Drag the blue knob, or use the arrow keys / W A S D.'
    : 'Robot is busy. Press STOP to drive by hand.';

  // orders
  document.getElementById('openSw').classList.toggle('on', s.open);
  document.querySelectorAll('#modeSeg button').forEach(b => b.classList.toggle('on', b.dataset.mode === s.mode));
  document.querySelectorAll('#shiftSeg button').forEach(b => b.classList.toggle('on', b.dataset.shift === s.shift_setting));
  document.getElementById('shiftHint').textContent = (s.shift === 'night'
    ? 'Night now: only on-campus shops take orders; the gate is closed.' : 'Day now: all shops and the gate are open.') +
    (s.shift_setting === 'auto' ? ' (follows the clock)' : '');
  const b = s.battery || {};
  const batt = !b.measured ? 'Battery: not measured on this robot' :
    'Battery: ' + [b.voltage != null ? b.voltage.toFixed(2) + ' V' : '', b.percent != null ? Math.round(b.percent) + '%' : ''].filter(Boolean).join(', ') +
    (b.low ? ' (LOW: new orders refused)' : '');
  document.getElementById('powerLine').textContent = batt + ' · Cargo bay: ' + (s.locked == null ? 'no lock fitted' : (s.locked ? 'locked' : 'open'));
  // spots
  const skey = JSON.stringify(s.spots);
  if (skey !== T.spotsKey) {
    T.spotsKey = skey;
    document.getElementById('spotList').innerHTML = s.spots.length ? s.spots.map(sp => `
      <div class="row between" style="padding:7px 0;border-bottom:1px solid var(--line)">
        <span><b>${esc(sp.name)}</b> <span class="tiny muted">(${sp.x.toFixed(1)}, ${sp.y.toFixed(1)})</span></span>
        <button class="btn light sm" data-delspot="${esc(sp.id)}">Delete</button>
      </div>`).join('') : '<div class="tiny muted">No spots yet.</div>';
    T.view.clearMarkers('spot:');
    s.spots.forEach(sp => T.view.setMarker('spot:' + sp.id, { x: sp.x, y: sp.y, tag: sp.name }));
  }

  const ACT = ['queued', 'to_store', 'at_store', 'to_gate', 'at_gate', 'delivering', 'arrived'];
  const key = JSON.stringify(s.orders.map(o => [o.id, o.status, o.note, !!T.goal]));
  if (key !== T.ordersKey) {
    T.ordersKey = key;
    const list = s.orders.filter(o => ACT.includes(o.status))
      .concat(s.orders.filter(o => !ACT.includes(o.status)).slice(0, 8));
    document.getElementById('orders').innerHTML = list.length ? list.map(o => `
      <div class="order-row">
        <div class="row between"><span class="id">${esc(o.id)}</span><span class="pill ${statusCls(o.status)}">${esc(o.status_text)}</span></div>
        <div class="small" style="margin-top:6px"><b>${esc(o.name)}</b> &middot; ${esc(o.store_name)} &middot; ${money(o.total)} &middot; code <b>${esc(o.code)}</b></div>
        <div class="tiny muted">${o.items.map(i => i.qty + ' x ' + esc(i.name)).join(', ')} &middot; to ${o.target.label ? '<b>' + esc(o.target.label) + '</b> ' : ''}(${o.target.x.toFixed(1)}, ${o.target.y.toFixed(1)}) &middot; ${esc(o.mode)}${o.note ? ' &middot; ' + esc(o.note) : ''}</div>
        <div class="row" style="margin-top:8px;flex-wrap:wrap">
          ${['at_store', 'at_gate'].includes(o.status) ? `<button class="btn green sm" data-act="loaded" data-id="${esc(o.id)}">Loaded, send</button>` : ''}
          ${o.status === 'arrived' ? `<button class="btn green sm" data-act="complete" data-id="${esc(o.id)}">Mark delivered</button>` : ''}
          ${['queued', 'delivering', 'arrived'].includes(o.status) && T.goal ? `<button class="btn sm" data-act="retarget" data-id="${esc(o.id)}">Send to tapped point</button>` : ''}
          ${ACT.includes(o.status) ? `<button class="btn light sm" data-act="cancel" data-id="${esc(o.id)}">Cancel</button>` : ''}
        </div>
      </div>`).join('') : '<div class="muted small" style="margin-top:12px">No orders yet.</div>';
  }

  // links + QR
  document.getElementById('urls').innerHTML = s.urls.map(u => `<div style="margin-bottom:6px"><a href="${esc(u)}" target="_blank"><b>${esc(u)}</b></a></div>`).join('') +
    '<div class="tiny muted">The team page is this address + /team, the store screen + /store.</div>';
  const url = s.urls[0];
  if (url && url !== T.qrFor) {
    T.qrFor = url;
    const img = document.getElementById('qr');
    img.onerror = () => { img.replaceWith(Object.assign(document.createElement('div'), { className: 'tiny muted', textContent: 'Install python3-qrcode for a QR code here.' })); };
    img.src = '/api/team/qr.svg?text=' + encodeURIComponent(url);
  }

  // map
  const v = T.view;
  v.setRobot(s.robot.pose);
  v.setPath(s.robot.path);
  v.setMarker('home', s.home ? { x: s.home.x, y: s.home.y, label: 'H', color: '#111827' } : null);
  v.setMarker('store', s.store ? { x: s.store.x, y: s.store.y, label: 'S', color: '#d97706' } : null);
  const active = s.orders.find(o => o.id === s.robot_order);
  if (T.goal) v.setPin({ x: T.goal.x, y: T.goal.y, label: 'Test goal' });
  else if (active) v.setPin({ x: active.target.x, y: active.target.y, label: active.name });
  else v.setPin(null);
  MapData.update(s.robot.map_version);
}

function statusCls(st) {
  if (st === 'delivered') return 'ok';
  if (st === 'failed' || st === 'canceled') return 'bad';
  if (st === 'queued') return '';
  return 'busy';
}

function setLog(id, lines) {
  const el = document.getElementById(id);
  const atBottom = el.scrollTop + el.clientHeight >= el.scrollHeight - 20;
  const text = (lines || []).join('\n');
  if (el.textContent !== text) {
    el.textContent = text;
    if (atBottom) el.scrollTop = el.scrollHeight;
  }
}

async function refresh() {
  try {
    T.state = await api('/api/team/state', undefined, { team: true });
    render();
  } catch (e) {
    if (e.status === 403) showGate();
    else {
      const pill = document.getElementById('taskPill');
      pill.className = 'pill bad';
      pill.lastElementChild.textContent = 'App not reachable';
    }
  }
}

/* ---------------------------------------------------------------- joystick */
function setupJoystick() {
  const joy = document.getElementById('joy');
  const knob = joy.querySelector('.knob');
  const R = 60;
  let active = false;
  const move = (e) => {
    const r = joy.getBoundingClientRect();
    let dx = e.clientX - (r.left + r.width / 2);
    let dy = e.clientY - (r.top + r.height / 2);
    const d = Math.hypot(dx, dy);
    if (d > R) { dx *= R / d; dy *= R / d; }
    knob.style.transform = `translate(${dx}px, ${dy}px)`;
    T.joy.v = -dy / R;
    T.joy.w = -dx / R;
  };
  const end = () => {
    active = false; T.joy.on = false; T.joy.v = 0; T.joy.w = 0;
    knob.style.transform = '';
  };
  joy.addEventListener('pointerdown', e => { active = true; T.joy.on = true; joy.setPointerCapture(e.pointerId); move(e); });
  joy.addEventListener('pointermove', e => { if (active) move(e); });
  joy.addEventListener('pointerup', end);
  joy.addEventListener('pointercancel', end);

  const keys = new Set();
  const map = { ArrowUp: 'f', KeyW: 'f', ArrowDown: 'b', KeyS: 'b', ArrowLeft: 'l', KeyA: 'l', ArrowRight: 'r', KeyD: 'r' };
  const fromKeys = () => {
    if (active) return;
    T.joy.v = (keys.has('f') ? 1 : 0) - (keys.has('b') ? 1 : 0);
    T.joy.w = (keys.has('l') ? 1 : 0) - (keys.has('r') ? 1 : 0);
    T.joy.on = keys.size > 0;
  };
  window.addEventListener('keydown', e => {
    if (e.target.tagName === 'INPUT' || !map[e.code]) return;
    e.preventDefault(); keys.add(map[e.code]); fromKeys();
  });
  window.addEventListener('keyup', e => { if (map[e.code]) { keys.delete(map[e.code]); fromKeys(); } });
  window.addEventListener('blur', () => { keys.clear(); fromKeys(); });

  // While held, send 10 times a second; the robot stops by itself if these stop coming.
  let warned = 0;
  setInterval(async () => {
    if (!T.joy.on) return;
    try { await team('teleop', { v: T.joy.v, w: T.joy.w }); }
    catch (e) { if (Date.now() - warned > 3000) { warned = Date.now(); toast(e.message, true); } }
  }, 100);
}

/* ---------------------------------------------------------------- wiring */
function startApp() {
  if (T.started) return;
  T.started = true;
  T.view = new MapView(document.getElementById('teamMap'), {
    robotLabel: 'DVX',
    onTap: (x, y) => {
      T.goal = { x, y };
      document.getElementById('goBox').classList.remove('hidden');
      document.getElementById('goText').textContent = `Picked (${x.toFixed(1)}, ${y.toFixed(1)})`;
      render();
    },
  });
  mapTools(T.view);
  MapData.onChange(m => T.view.setMap(m));

  document.getElementById('goBtn').onclick = async () => {
    if (!T.goal) return;
    await act('goto', T.goal, 'Robot is on its way');
  };
  document.getElementById('goClear').onclick = () => {
    T.goal = null;
    document.getElementById('goBox').classList.add('hidden');
    render();
  };
  document.getElementById('stopBtn').onclick = () => act('hold', { on: !(T.state && T.state.held) }, false);
  document.getElementById('startStack').onclick = () => act('start');
  document.getElementById('stopStack').onclick = () => act('stop_stack');
  document.getElementById('homeHere').onclick = () => act('home_here');
  document.getElementById('storeHere').onclick = () => act('store_here');
  document.getElementById('sendHome').onclick = () => act('send_home');
  document.getElementById('saveMap').onclick = () => act('save_map');
  document.getElementById('openSw').onclick = () => act('open', { open: !(T.state && T.state.open) });
  document.querySelectorAll('#modeSeg button').forEach(b => b.onclick = () => act('mode', { mode: b.dataset.mode }));
  document.querySelectorAll('#shiftSeg button').forEach(b => b.onclick = () => act('shift', { setting: b.dataset.shift }));
  document.getElementById('orders').addEventListener('click', e => {
    const b = e.target.closest('[data-act]');
    if (!b) return;
    if (b.dataset.act === 'retarget') {
      if (!T.goal) return toast('Tap the map first', true);
      act('retarget', { id: b.dataset.id, x: T.goal.x, y: T.goal.y });
    } else act(b.dataset.act, { id: b.dataset.id });
  });
  // Space bar = STOP / RESUME
  window.addEventListener('keydown', e => {
    if (e.code === 'Space' && e.target.tagName !== 'INPUT') { e.preventDefault(); document.getElementById('stopBtn').click(); }
  });
  document.getElementById('spotHere').onclick = () => {
    act('spot_add', { name: document.getElementById('spotName').value });
    document.getElementById('spotName').value = '';
  };
  document.getElementById('spotTap').onclick = () => {
    if (!T.goal) return toast('Tap the map where the spot is first', true);
    act('spot_add', { name: document.getElementById('spotName').value, x: T.goal.x, y: T.goal.y });
    document.getElementById('spotName').value = '';
  };
  document.getElementById('spotList').addEventListener('click', e => {
    const b = e.target.closest('[data-delspot]');
    if (b) act('spot_delete', { id: b.dataset.delspot });
  });
  setupJoystick();
  refresh();
  setInterval(refresh, 700);
}

document.getElementById('pinGo').onclick = () => tryPin(document.getElementById('pinIn').value.trim());
document.getElementById('pinIn').onkeydown = e => { if (e.key === 'Enter') document.getElementById('pinGo').click(); };

(async () => {
  try { DVX.config = (await api('/api/config')).config; } catch (e) { /* shown on refresh */ }
  if (DVX.teamPin) tryPin(DVX.teamPin); else showGate();
})();
