/* DVX Delivery customer app: stores, basket, checkout, pick your spot, live tracking. */
'use strict';

const S = {
  pub: null,
  cart: JSON.parse(localStorage.getItem('dvx_cart') || 'null') || { store: null, items: {} },
  loc: JSON.parse(sessionStorage.getItem('dvx_loc') || 'null'),
  name: localStorage.getItem('dvx_name') || '',
  orderId: localStorage.getItem('dvx_order') || '',
  order: null,
  category: 'All',
  search: '',
  view: null,        // MapView on screen, if any
  viewName: '',
  trackKey: '',
};

const $view = document.getElementById('view');
const ACTIVE_ST = ['queued', 'to_store', 'at_store', 'to_gate', 'at_gate', 'delivering', 'arrived'];
function isClosed(id) { return !!(S.pub && (S.pub.closed_stores || []).includes(id)); }

function saveCart() { localStorage.setItem('dvx_cart', JSON.stringify(S.cart)); }
function saveLoc() { sessionStorage.setItem('dvx_loc', JSON.stringify(S.loc)); }
function storeById(id) { return DVX.stores.find(s => s.id === id); }
function initials(name) { return name.split(/\s+/).filter(w => /^[A-Za-z]/.test(w)).slice(0, 2).map(w => w[0]).join('').toUpperCase(); }

function cartLines() {
  const st = storeById(S.cart.store);
  if (!st) return [];
  return st.menu.filter(m => S.cart.items[m.id] > 0).map(m => ({ ...m, qty: S.cart.items[m.id] }));
}
function cartCount() { return cartLines().reduce((a, l) => a + l.qty, 0); }
function cartTotal() { return cartLines().reduce((a, l) => a + l.qty * l.price, 0); }

function setQty(storeId, itemId, qty) {
  if (S.cart.store !== storeId) {
    if (cartCount() > 0) toast('Started a new basket for this store');
    S.cart = { store: storeId, items: {} };
  }
  if (qty <= 0) delete S.cart.items[itemId]; else S.cart.items[itemId] = Math.min(20, qty);
  saveCart();
}

function showSpots(view) {
  if (!view) return;
  view.clearMarkers('spot:');
  ((S.pub && S.pub.spots) || []).forEach(sp => view.setMarker('spot:' + sp.id, { x: sp.x, y: sp.y, tag: sp.name }));
}

function locLabel() {
  return S.loc && S.loc.label ? S.loc.label : 'Pinned on DVX\'s map';
}

/* A table code was scanned: #/spot/<id> */
async function useSpot(id) {
  try {
    const spots = await api('/api/spots');
    const sp = spots.find(x => x.id === id);
    if (!sp) throw new Error('That table code is not set up any more');
    S.loc = { x: sp.x, y: sp.y, label: sp.name, spot: sp.id };
    saveLoc();
    toast('Delivering to ' + sp.name);
    location.replace(cartCount() ? '#/checkout' : '#/');
  } catch (e) {
    toast(e.message, true);
    location.replace('#/');
  }
}

function dropView() {
  if (S.view) { S.view.destroy(); S.view = null; }
}

/* ---------------------------------------------------------------- status pill */
function updatePill() {
  const pill = document.getElementById('botPill');
  const p = S.pub;
  let cls = 'pill', text = 'Connecting';
  if (p) {
    if (!p.open) { text = 'Not taking orders'; }
    else if (p.availability === 'available') { cls += ' ok'; text = 'DVX available'; }
    else if (p.availability === 'busy') { cls += ' busy'; text = 'DVX on a delivery'; }
    else if (p.availability === 'paused') { cls += ' busy'; text = 'DVX paused'; }
    else if (p.availability === 'charging') { cls += ' busy'; text = 'DVX charging'; }
    else { cls += ' bad'; text = 'DVX offline'; }
  }
  pill.className = cls;
  pill.lastElementChild.textContent = text;
  const tl = document.getElementById('trackLink');
  const active = S.order && ACTIVE_ST.includes(S.order.status);
  tl.classList.toggle('hidden', !active || S.viewName === 'track');
  if (active) tl.href = '#/track/' + S.order.id;
}

/* ---------------------------------------------------------------- home */
function renderHome() {
  const cats = ['All', ...new Set(DVX.stores.map(s => s.category))];
  const q = S.search.trim().toLowerCase();
  const list = DVX.stores.filter(s =>
    (S.category === 'All' || s.category === S.category) &&
    (!q || s.name.toLowerCase().includes(q) || s.category.toLowerCase().includes(q) ||
      s.menu.some(m => m.name.toLowerCase().includes(q))));
  const fee = money(DVX.config.delivery_fee);
  $view.innerHTML = `
  <div class="page">
    <div class="hero">
      <h1>Your order, delivered by DVX.</h1>
      <p>Contactless robot delivery inside the gate. No calls, no waiting at the gate, no rider.</p>
      <div class="tags"><span>${fee} delivery</span><span>Live tracking</span><span>Open 24/7</span></div>
      <div class="bot">${BOT_SVG}</div>
    </div>
    ${S.pub && S.pub.shift === 'night' ? `<div class="hint" style="margin-top:14px"><span>&#127769;</span><span class="grow">Night shift: campus shops deliver all night. Shops outside the gate open again in the morning.</span></div>` : ''}
    ${S.loc ? `<div class="hint ok" style="margin-top:14px"><span>&#128205;</span><span class="grow">Delivering to <b>${esc(locLabel())}</b></span><a href="#/locate" class="small">Change</a></div>` : ''}
    <div class="search">
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>
      <input class="field" id="q" placeholder="Search food, drinks, pharmacy..." value="${esc(S.search)}" autocomplete="off">
    </div>
    <div class="chips">${cats.map(c => `<button class="chip ${c === S.category ? 'on' : ''}" data-cat="${esc(c)}">${esc(c)}</button>`).join('')}</div>
    <div class="section-title">${S.category === 'All' ? 'Stores near you' : esc(S.category)}</div>
    <div class="stores">
      ${list.map(s => `
        <div class="store-card" data-store="${esc(s.id)}" style="${isClosed(s.id) ? 'opacity:.55' : ''}">
          <div class="banner" style="background:${esc(s.color)}">
            <div class="initials">${esc(initials(s.name))}</div>
            <div class="badge">${isClosed(s.id) ? 'Closed tonight' : (s.on_campus ? 'On campus · DVX' : 'DVX delivery')}</div>
          </div>
          <div class="body">
            <h4>${esc(s.name)}</h4>
            <div class="muted small" style="margin-top:3px">${esc(s.tagline)}</div>
            <div class="meta"><span><span class="star">&#9733;</span> ${s.rating}</span><span>${s.prep_min} min prep</span><span>${fee} delivery</span></div>
          </div>
        </div>`).join('') || '<div class="muted">Nothing matches your search.</div>'}
    </div>
  </div>
  ${cartBar()}`;
  const qi = document.getElementById('q');
  qi.addEventListener('input', () => { S.search = qi.value; const pos = qi.selectionStart; renderHome(); const n = document.getElementById('q'); n.focus(); n.setSelectionRange(pos, pos); });
  $view.querySelectorAll('[data-cat]').forEach(b => b.onclick = () => { S.category = b.dataset.cat; renderHome(); });
  $view.querySelectorAll('[data-store]').forEach(c => c.onclick = () => { location.hash = '#/store/' + c.dataset.store; });
  bindCartBar();
}

function cartBar() {
  const n = cartCount();
  if (!n) return '';
  const st = storeById(S.cart.store);
  return `<div class="bottom-bar"><div class="inner">
    <button class="btn big block" id="toCheckout">View basket &middot; ${n} item${n > 1 ? 's' : ''} from ${esc(st ? st.name : '')} &middot; ${money(cartTotal())}</button>
  </div></div>`;
}
function bindCartBar() {
  const b = document.getElementById('toCheckout');
  if (b) b.onclick = () => { location.hash = '#/checkout'; };
}

/* ---------------------------------------------------------------- store */
function renderStore(id) {
  const s = storeById(id);
  if (!s) { location.hash = '#/'; return; }
  $view.innerHTML = `
  <div class="page">
    <div class="row" style="margin-bottom:12px"><a href="#/" class="btn light sm">&larr; Stores</a></div>
    <div class="store-head" style="background:${esc(s.color)}">
      <div class="tiny" style="opacity:.85;font-weight:700;letter-spacing:.4px;text-transform:uppercase">${esc(s.category)}</div>
      <h2>${esc(s.name)}</h2>
      <div style="opacity:.9;margin-top:4px">${esc(s.tagline)}</div>
      <div class="row" style="margin-top:10px;gap:14px;font-size:14px"><span>&#9733; ${s.rating}</span><span>${s.prep_min} min prep</span><span>Delivered by DVX</span></div>
    </div>
    ${isClosed(s.id) ? '<div class="hint" style="margin-top:14px"><span>&#127769;</span><span class="grow">This shop is outside the gate and closed at night. Campus shops still deliver with DVX.</span></div>' : ''}
    <div class="card" style="margin-top:14px;padding-top:4px;padding-bottom:4px" id="menu"></div>
  </div>
  <div id="barSlot"></div>`;
  const drawMenu = () => {
    document.getElementById('menu').innerHTML = s.menu.map(m => {
      const qty = S.cart.store === s.id ? (S.cart.items[m.id] || 0) : 0;
      return `<div class="menu-item">
        <div class="info"><div class="name">${esc(m.name)}</div><div class="muted small">${esc(m.desc)}</div><div class="price">${money(m.price)}</div></div>
        ${qty ? `<div class="stepper"><button data-dec="${esc(m.id)}">&minus;</button><span>${qty}</span><button data-inc="${esc(m.id)}">+</button></div>`
          : `<button class="add-btn" data-inc="${esc(m.id)}">Add</button>`}
      </div>`;
    }).join('');
    document.getElementById('barSlot').innerHTML = cartBar();
    bindCartBar();
    $view.querySelectorAll('[data-inc]').forEach(b => b.onclick = () => {
      if (isClosed(s.id)) { toast('Closed at night. Try a campus shop.', true); return; }
      const cur = S.cart.store === s.id ? (S.cart.items[b.dataset.inc] || 0) : 0;
      setQty(s.id, b.dataset.inc, cur + 1); drawMenu();
    });
    $view.querySelectorAll('[data-dec]').forEach(b => b.onclick = () => {
      setQty(s.id, b.dataset.dec, (S.cart.items[b.dataset.dec] || 0) - 1); drawMenu();
    });
  };
  drawMenu();
}

/* ---------------------------------------------------------------- checkout */
function estimateMinutes() {
  const p = S.pub && S.pub.robot && S.pub.robot.pose;
  if (!p || !S.loc) return null;
  const d = Math.hypot(S.loc.x - p[0], S.loc.y - p[1]) * 1.4;
  return Math.max(1, Math.round((d / DVX.config.speed_mps + 20) / 60));
}

function renderCheckout() {
  const lines = cartLines();
  if (!lines.length) {
    $view.innerHTML = `<div class="page"><div class="card stack" style="text-align:center;padding:30px">
      <h3>Your basket is empty</h3><p class="muted">Pick a store and add something first.</p>
      <a class="btn" href="#/">Browse stores</a></div></div>`;
    return;
  }
  const st = storeById(S.cart.store);
  const sub = cartTotal();
  const fee = DVX.config.delivery_fee;
  const mins = estimateMinutes();
  $view.innerHTML = `
  <div class="page stack">
    <div class="row"><a href="#/store/${esc(st.id)}" class="btn light sm">&larr; ${esc(st.name)}</a></div>
    <h2 style="font-size:22px">Checkout</h2>

    <div class="card">
      <h3>Your basket</h3>
      ${lines.map(l => `<div class="menu-item" style="padding:10px 0">
        <div class="info"><div class="name">${esc(l.name)}</div><div class="muted small">${money(l.price)} each</div></div>
        <div class="stepper"><button data-dec="${esc(l.id)}">&minus;</button><span>${l.qty}</span><button data-inc="${esc(l.id)}">+</button></div>
      </div>`).join('')}
    </div>

    <div class="card">
      <h3>Deliver to</h3>
      ${S.loc ? `
        <div class="loc-preview map-wrap" id="locPreview"></div>
        <div class="row between" style="margin-top:10px">
          <div class="small"><b>${esc(locLabel())}</b><span class="muted">${mins ? ` &middot; about ${mins} min away` : ''}</span></div>
          <a href="#/locate" class="btn ghost sm">Change</a>
        </div>`
      : `<p class="muted small" style="margin-top:0">Easiest: scan the DVX code on your table with your phone camera. Or pick your spot from a list or on DVX's live map.</p>
         <a href="#/locate" class="btn block big">&#128205; Set my location</a>`}
    </div>

    <div class="card">
      <h3>Delivery method</h3>
      <button class="method on" type="button">
        <div class="radio"></div>
        <div class="grow">
          <div class="title">DVX Robot <span class="tag">Default</span></div>
          <div class="muted small" style="margin-top:4px">Contactless, no phone calls, live tracking, unlock with your code.${mins ? ` Arrives in about ${mins} min.` : ''}</div>
        </div>
        <div class="fee">${money(fee)}</div>
      </button>
      <button class="method off" type="button" disabled>
        <div class="radio"></div>
        <div class="grow">
          <div class="title">Motorbike rider <span class="tag grey">Unavailable</span></div>
          <div class="muted small" style="margin-top:4px">Commercial bikes are not allowed past the gate.</div>
        </div>
        <div class="fee">${money(DVX.config.rider_fee)}</div>
      </button>
    </div>

    <div class="card">
      <h3>Your name</h3>
      <input class="field" id="name" placeholder="So DVX knows who it is meeting" value="${esc(S.name)}" maxlength="40" autocomplete="name">
      <div class="muted small" style="margin-top:10px">Payment: pay on delivery (demo)</div>
    </div>

    <div class="card">
      <div class="sumrow"><span class="muted">Subtotal</span><span>${money(sub)}</span></div>
      <div class="sumrow"><span class="muted">DVX delivery</span><span>${money(fee)}</span></div>
      <div class="sumrow total"><span>Total</span><span>${money(sub + fee)}</span></div>
    </div>
  </div>
  <div class="bottom-bar"><div class="inner">
    <button class="btn big block" id="place" ${S.loc ? '' : 'disabled'}>${S.loc ? 'Place order &middot; ' + money(sub + fee) : 'Set your location to order'}</button>
  </div></div>`;

  $view.querySelectorAll('[data-inc]').forEach(b => b.onclick = () => { setQty(st.id, b.dataset.inc, (S.cart.items[b.dataset.inc] || 0) + 1); renderCheckout(); });
  $view.querySelectorAll('[data-dec]').forEach(b => b.onclick = () => { setQty(st.id, b.dataset.dec, (S.cart.items[b.dataset.dec] || 0) - 1); renderCheckout(); });
  const nameIn = document.getElementById('name');
  nameIn.oninput = () => { S.name = nameIn.value; localStorage.setItem('dvx_name', S.name); };

  if (S.loc) {
    const wrap = document.getElementById('locPreview');
    S.view = new MapView(wrap, {});
    S.view.setPin({ x: S.loc.x, y: S.loc.y, label: 'You' });
    MapData.onChange(m => S.view && S.view.setMap(m));
    if (S.pub) S.view.setRobot(S.pub.robot.pose);
    showSpots(S.view);
  }

  document.getElementById('place').onclick = async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      const res = await api('/api/orders', {
        store_id: st.id,
        items: lines.map(l => ({ id: l.id, qty: l.qty })),
        name: S.name,
        target: { x: S.loc.x, y: S.loc.y, label: S.loc.label || '' },
      });
      S.orderId = res.order.id;
      S.order = res.order;
      localStorage.setItem('dvx_order', S.orderId);
      S.cart = { store: null, items: {} };
      saveCart();
      location.hash = '#/track/' + S.orderId;
    } catch (err) {
      toast(err.message, true);
      btn.disabled = false;
    }
  };
}

/* ---------------------------------------------------------------- locate */
function renderLocate() {
  let pick = S.loc ? { x: S.loc.x, y: S.loc.y, label: S.loc.label, spot: S.loc.spot } : null;
  let turned = false;
  $view.innerHTML = `
  <div class="locate-page">
    <div class="locate-head">
      <button class="btn light sm" id="back">&larr; Back</button>
      <div class="grow"><b>Where are you?</b><div class="tiny muted">Tap your spot on DVX's live map</div></div>
    </div>
    <div class="map-wrap" id="locMap">
      <div class="map-note" id="mapNote">The blue arrow is DVX. Dark shapes are walls, tables and people it can see. Tap where you are.</div>
      <button class="btn light sm" id="turnBtn" style="position:absolute;left:10px;bottom:56px;box-shadow:var(--shadow)">&#8635; Turn map to DVX's view</button>
      <div class="map-legend">
        <span><i style="background:#2340d8;border-radius:50%"></i>DVX</span>
        <span><i style="background:#fff;box-shadow:inset 0 0 0 1px #ccc"></i>Open floor</span>
        <span><i style="background:#1f2937"></i>Objects</span>
        <span><i style="background:#dfe3ea;box-shadow:inset 0 0 0 1px #c5cad3"></i>Not seen yet</span>
      </div>
    </div>
    <div class="locate-sheet stack">
      <div id="spotBox" class="hidden">
        <div class="small muted" style="margin-bottom:6px">Pick your table or area:</div>
        <div class="chips" id="spotChips" style="padding-top:0"></div>
      </div>
      <div id="pickHint" class="hint info">Tap the map where you are, or pick a spot above.</div>
      <button class="btn big block" id="usePick" disabled>Deliver here</button>
    </div>
  </div>`;
  const wrap = document.getElementById('locMap');
  const update = () => {
    const hint = document.getElementById('pickHint');
    const btn = document.getElementById('usePick');
    if (!pick) return;
    S.view.setPin({ x: pick.x, y: pick.y, label: 'You' });
    document.querySelectorAll('#spotChips .chip').forEach(c => c.classList.toggle('on', c.dataset.spot === pick.spot));
    btn.disabled = false;
    document.getElementById('mapNote').classList.add('hidden');
    if (pick.spot) {
      hint.className = 'hint ok';
      hint.textContent = pick.label + ': a spot the DVX team saved. DVX knows exactly where this is.';
      return;
    }
    const kind = S.view.cellAt(pick.x, pick.y);
    const r = S.pub && S.pub.robot.pose;
    const dist = r ? Math.hypot(pick.x - r[0], pick.y - r[1]) : null;
    const far = dist != null ? ` About ${fmtDist(dist)} from DVX.` : '';
    if (kind === 'free') { hint.className = 'hint ok'; hint.textContent = 'Open floor. DVX can drive right here.' + far; }
    else if (kind === 'obstacle') { hint.className = 'hint warn'; hint.textContent = 'That is on an object (a table, a chair or you). DVX will stop at the nearest open spot beside it.' + far; }
    else { hint.className = 'hint info'; hint.textContent = 'DVX has not seen this area yet. It will explore its way there and map it as it goes.' + far; }
  };
  S.view = new MapView(wrap, { onTap: (x, y) => { pick = { x, y }; update(); }, robotLabel: 'DVX' });
  mapTools(S.view);
  MapData.onChange(m => { if (S.view) { S.view.setMap(m); if (pick) update(); } });
  if (S.pub) S.view.setRobot(S.pub.robot.pose);
  showSpots(S.view);
  const spots = (S.pub && S.pub.spots) || [];
  if (spots.length) {
    document.getElementById('spotBox').classList.remove('hidden');
    document.getElementById('spotChips').innerHTML = spots.map(sp =>
      `<button class="chip" data-spot="${esc(sp.id)}">${esc(sp.name)}</button>`).join('');
    document.querySelectorAll('#spotChips .chip').forEach(c => c.onclick = () => {
      const sp = spots.find(x => x.id === c.dataset.spot);
      pick = { x: sp.x, y: sp.y, label: sp.name, spot: sp.id };
      update();
    });
  }
  const turnBtn = document.getElementById('turnBtn');
  turnBtn.onclick = () => {
    const r = S.pub && S.pub.robot.pose;
    turned = !turned && !!r;
    S.view.setHeadingUp(turned ? r[2] : null);
    S.view.recenter();
    turnBtn.innerHTML = turned ? '&#8635; Back to normal view' : '&#8635; Turn map to DVX\'s view';
    if (turned) toast('Up on the map is where DVX is facing now');
  };
  if (pick) update();
  document.getElementById('back').onclick = () => history.length > 1 ? history.back() : (location.hash = '#/checkout');
  document.getElementById('usePick').onclick = () => {
    S.loc = { x: pick.x, y: pick.y, label: pick.spot ? pick.label : '', spot: pick.spot || '' };
    saveLoc();
    location.hash = '#/checkout';
  };
}

/* ---------------------------------------------------------------- tracking */
const STEP_LABELS = {
  queued: 'Order placed',
  to_store: 'DVX is going to the store',
  at_store: 'Loading your order',
  to_gate: 'DVX is going to the gate',
  at_gate: 'Loading your parcel at the gate',
  delivering: 'On the way to you',
  arrived: 'DVX has arrived',
  delivered: 'Delivered',
};

function renderTrack(id) {
  S.trackKey = '';
  $view.innerHTML = `
  <div class="page stack" style="padding-top:12px">
    <div class="map-wrap track-map" id="trackMap"></div>
    <div id="trackBody"><div class="card muted">Loading your order...</div></div>
  </div>`;
  S.view = new MapView(document.getElementById('trackMap'), { robotLabel: 'DVX' });
  mapTools(S.view);
  showSpots(S.view);
  MapData.onChange(m => S.view && S.view.setMap(m));
  if (S.pub) S.view.setRobot(S.pub.robot.pose);
  if (S.order && S.order.id === id) drawTrack(S.order);
  pollOrder(id);
}

function drawTrack(o) {
  const body = document.getElementById('trackBody');
  if (!body) return;
  S.view.setPin({ x: o.target.x, y: o.target.y, label: 'You' });
  const key = o.status + '|' + o.queue_position;
  if (key !== S.trackKey) {
    S.trackKey = key;
    const steps = o.mode === 'pickup'
      ? ['queued', 'to_store', 'at_store', 'delivering', 'arrived', 'delivered']
      : o.mode === 'gate' ? ['queued', 'to_gate', 'at_gate', 'delivering', 'arrived', 'delivered']
      : ['queued', 'delivering', 'arrived', 'delivered'];
    const idx = steps.indexOf(o.status);
    const ended = o.status === 'failed' || o.status === 'canceled';
    let title = o.status_text;
    let sub = '';
    if (o.status === 'queued') {
      title = o.robot_busy_with_other || o.queue_position > 1 ? 'DVX is finishing another delivery' : 'Getting DVX ready';
      if (o.queue_position > 1) sub = `You are number ${o.queue_position} in line.`;
    }
    if (o.status === 'delivering') sub = 'DVX is driving to your pin. If you move, stay close to it.';
    if (o.status === 'at_gate') sub = 'Your parcel is being put into DVX at the gate. It leaves in a moment.';
    if (o.status === 'to_gate') sub = 'DVX is going to the gate to collect your parcel.';
    if (o.status === 'arrived') title = 'DVX is here!';
    if (o.status === 'failed') sub = (o.note || 'DVX could not reach you.') + ' A team member will help you.';
    if (o.status === 'canceled') sub = o.note || '';

    const codeDigits = o.code.split('').map(d => `<span>${d}</span>`).join('');
    body.innerHTML = `
      ${o.status === 'arrived' ? `
      <div class="card arrived-card stack">
        <div class="status-big">DVX is here!</div>
        <div class="muted">${o.note ? esc(o.note) + '. ' : ''}Enter your 4-digit code to unlock the cargo bay and take your order.</div>
        <input class="field code-input" id="codeIn" inputmode="numeric" maxlength="4" placeholder="----" autocomplete="one-time-code">
        <button class="btn green big block" id="unlock">Unlock and receive</button>
        <div class="small muted">Your code: <b>${esc(o.code)}</b></div>
      </div>` : ''}
      ${o.status === 'delivered' ? `
      <div class="card stack" style="text-align:center;padding:26px">
        <div style="width:64px;height:64px;margin:0 auto;border-radius:50%;background:var(--green-soft);color:var(--green);display:grid;place-items:center;font-size:34px">&#10003;</div>
        <div class="status-big">Enjoy your order!</div>
        <div class="muted">Delivered by DVX. No calls, no gate, no rider.</div>
        <button class="btn block" id="again">Order something else</button>
      </div>` : ''}
      ${o.status !== 'arrived' && o.status !== 'delivered' ? `
      <div class="card">
        <div class="tiny muted" style="font-weight:700;letter-spacing:.4px;text-transform:uppercase">Order ${esc(o.id)} &middot; ${esc(o.store_name)}</div>
        <div class="status-big" style="margin-top:6px;${ended ? 'color:var(--red)' : ''}">${esc(title)}</div>
        ${sub ? `<div class="muted" style="margin-top:6px">${esc(sub)}</div>` : ''}
        <div class="eta ${['delivering', 'to_store'].includes(o.status) ? '' : 'hidden'}" id="etaBox">
          <div><b id="etaT">...</b><span>arriving in</span></div>
          <div><b id="etaD">...</b><span>to go</span></div>
        </div>
        ${ended ? '<a class="btn block" style="margin-top:14px" href="#/" id="again2">Back to stores</a>' : ''}
      </div>` : ''}
      ${!ended && o.status !== 'delivered' ? `
      <div class="card">
        <h3>Your unlock code</h3>
        <div class="code-box">${codeDigits}</div>
        <div class="small muted" style="margin-top:8px">You will type this when DVX arrives. No calls needed.</div>
      </div>
      <div class="card">
        <ul class="steps">
          ${steps.filter(s => s !== 'delivered' || o.status === 'delivered').map((s, i) => `
            <li class="${i < idx ? 'done' : (i === idx ? 'now' : '')}"><div class="b">${i < idx ? '&#10003;' : ''}</div><div>${STEP_LABELS[s]}</div></li>`).join('')}
        </ul>
        ${o.status === 'queued' ? '<button class="btn light block" id="cancelOrder" style="margin-top:10px">Cancel order</button>' : ''}
      </div>` : ''}
      <div class="card small">
        <div class="row between"><b>${esc(o.store_name)}</b><span class="muted">${o.items.reduce((a, i) => a + i.qty, 0)} item(s)</span></div>
        ${o.items.map(i => `<div class="sumrow"><span class="muted">${i.qty} &times; ${esc(i.name)}</span><span>${money(i.price * i.qty)}</span></div>`).join('')}
        <div class="sumrow"><span class="muted">DVX delivery</span><span>${money(o.fee)}</span></div>
        <div class="sumrow total"><span>Total</span><span>${money(o.total)}</span></div>
      </div>`;

    const unlock = document.getElementById('unlock');
    if (unlock) {
      const ci = document.getElementById('codeIn');
      ci.focus();
      const go = async () => {
        unlock.disabled = true;
        try {
          await api('/api/orders/' + o.id + '/received', { code: ci.value });
          toast('Unlocked. Enjoy!');
          pollOrder(o.id);
        } catch (err) { toast(err.message, true); unlock.disabled = false; ci.select(); }
      };
      unlock.onclick = go;
      ci.onkeydown = e => { if (e.key === 'Enter') go(); };
    }
    const again = document.getElementById('again') || document.getElementById('again2');
    if (again) again.onclick = () => { localStorage.removeItem('dvx_order'); S.orderId = ''; S.order = null; location.hash = '#/'; };
    const cancel = document.getElementById('cancelOrder');
    if (cancel) cancel.onclick = async () => {
      try { await api('/api/orders/' + o.id + '/cancel', {}); toast('Order canceled'); pollOrder(o.id); }
      catch (err) { toast(err.message, true); }
    };
  }
  const et = document.getElementById('etaT');
  if (et) {
    et.textContent = fmtEta(o.eta);
    document.getElementById('etaD').textContent = fmtDist(o.distance);
  }
}

async function pollOrder(id) {
  try {
    const o = await api('/api/orders/' + id);
    S.order = o;
    if (S.viewName === 'track' && location.hash === '#/track/' + id) drawTrack(o);
  } catch (err) {
    if (err.status === 404 && S.orderId === id) {
      localStorage.removeItem('dvx_order'); S.orderId = ''; S.order = null;
      if (S.viewName === 'track') { toast('That order no longer exists', true); location.hash = '#/'; }
    }
  }
  updatePill();
}

/* ---------------------------------------------------------------- router + polling */
function route() {
  dropView();
  window.scrollTo(0, 0);
  const h = location.hash.replace(/^#/, '') || '/';
  const parts = h.split('/').filter(Boolean);
  S.viewName = parts[0] || 'home';
  if (parts[0] === 'store') renderStore(parts[1]);
  else if (parts[0] === 'checkout') renderCheckout();
  else if (parts[0] === 'locate') renderLocate();
  else if (parts[0] === 'track') renderTrack(parts[1]);
  else if (parts[0] === 'spot') { $view.innerHTML = '<div class="page"><div class="card muted">Setting your location...</div></div>'; useSpot(parts[1]); }
  else { S.viewName = 'home'; renderHome(); }
  updatePill();
}

async function pollPublic() {
  try {
    S.pub = await api('/api/public');
    MapData.update(S.pub.robot.map_version);
    if (S.view) {
      S.view.setRobot(S.pub.robot.pose);
      const mine = S.viewName === 'track' && S.order &&
        ['delivering', 'to_store'].includes(S.order.status);
      S.view.setPath(mine ? S.pub.robot.path : []);
    }
  } catch (e) { S.pub = null; }
  updatePill();
}

async function start() {
  try {
    const c = await api('/api/config');
    DVX.config = c.config;
    DVX.stores = c.stores;
  } catch (e) {
    $view.innerHTML = '<div class="page"><div class="card">Cannot reach DVX Delivery. Check that you are on the same Wi-Fi, then reload.</div></div>';
    return;
  }
  document.title = DVX.config.app_name;
  window.addEventListener('hashchange', route);
  await pollPublic();
  if (S.orderId) await pollOrder(S.orderId);
  if (!location.hash && S.order && ACTIVE_ST.includes(S.order.status)) {
    location.hash = '#/track/' + S.order.id;
  }
  route();
  setInterval(pollPublic, 1000);
  setInterval(() => { if (S.orderId) pollOrder(S.orderId); }, 1500);
}

start();
