/* The robot's map on a canvas: drag to pan, pinch or buttons to zoom, tap to pick a spot. */
'use strict';

class MapView {
  constructor(wrap, opts) {
    this.wrap = wrap;
    this.opts = opts || {};
    this.canvas = document.createElement('canvas');
    wrap.insertBefore(this.canvas, wrap.firstChild);
    this.ctx = this.canvas.getContext('2d');
    this.img = null;          // offscreen canvas with the map cells
    this.map = null;
    this.robot = null;        // [x, y, yaw]
    this.pin = null;          // {x, y}
    this.path = [];
    this.markers = {};        // name -> {x, y, label, color}
    this.scale = 40;          // pixels per metre
    this.cx = 0; this.cy = 0; // world point at the centre
    this.auto = true;         // keep fitting until the user pans or zooms
    this.rot = 0;             // view rotation: world angle rot is drawn as 'right' turned by rot
    this.pointers = new Map();
    this.dirty = true;
    this._bind();
    this.ro = new ResizeObserver(() => this._resize());
    this.ro.observe(wrap);
    this._resize();
    const loop = () => {
      if (this.dead) return;
      if (this.dirty) this._draw();
      requestAnimationFrame(loop);
    };
    requestAnimationFrame(loop);
  }

  destroy() { this.dead = true; this.ro.disconnect(); }

  /* ---------- data ---------- */
  setMap(m) {
    this.map = m;
    const raw = atob(m.data);
    const w = m.width, h = m.height;
    const off = document.createElement('canvas');
    off.width = w; off.height = h;
    const octx = off.getContext('2d');
    const im = octx.createImageData(w, h);
    const d = im.data;
    for (let j = 0; j < h; j++) {
      const row = (h - 1 - j) * w;   // map row 0 is the bottom
      for (let i = 0; i < w; i++) {
        const v = raw.charCodeAt(j * w + i);
        const k = (row + i) * 4;
        if (v === 255) {             // unknown: transparent, the grid shows through
          d[k + 3] = 0;
        } else if (v >= 50) {        // obstacle
          d[k] = 31; d[k + 1] = 41; d[k + 2] = 55; d[k + 3] = 255;
        } else {                     // free floor, slightly darker when uncertain
          const g = 255 - Math.round(v * 1.2);
          d[k] = g; d[k + 1] = g; d[k + 2] = g; d[k + 3] = 255;
        }
      }
    }
    octx.putImageData(im, 0, 0);
    this.img = off;
    if (this.auto) this.fit();
    this.dirty = true;
  }

  setRobot(pose) { this.robot = pose; if (this.auto && !this.map) this.fit(); this.dirty = true; }
  setPin(p) { this.pin = p; this.dirty = true; }
  setPath(pts) { this.path = pts || []; this.dirty = true; }
  setMarker(name, m) { if (m) this.markers[name] = m; else delete this.markers[name]; this.dirty = true; }
  clearMarkers(prefix) { Object.keys(this.markers).forEach(k => { if (k.startsWith(prefix)) delete this.markers[k]; }); this.dirty = true; }

  /* Turn the map so that a world heading points up on screen (null: world +y up). */
  setHeadingUp(yaw) {
    this.rot = yaw == null ? 0 : Math.PI / 2 - yaw;
    if (this.auto) this.fit();
    this.dirty = true;
  }

  /* What is at a world point: 'free', 'obstacle' or 'unknown'. */
  cellAt(x, y) {
    const m = this.map;
    if (!m) return 'unknown';
    const i = Math.floor((x - m.origin[0]) / m.resolution);
    const j = Math.floor((y - m.origin[1]) / m.resolution);
    if (i < 0 || j < 0 || i >= m.width || j >= m.height) return 'unknown';
    if (!this._raw || this._rawFor !== m) { this._raw = atob(m.data); this._rawFor = m; }
    // look at a small disc: a tap next to a wall counts as the wall
    let unknown = 0, total = 0, obstacle = false;
    const r = Math.max(1, Math.round(0.25 / m.resolution));
    for (let dj = -r; dj <= r; dj++) {
      for (let di = -r; di <= r; di++) {
        if (di * di + dj * dj > r * r) continue;
        const ii = i + di, jj = j + dj;
        total++;
        if (ii < 0 || jj < 0 || ii >= m.width || jj >= m.height) { unknown++; continue; }
        const v = this._raw.charCodeAt(jj * m.width + ii);
        if (v === 255) unknown++;
        else if (v >= 50) obstacle = true;
      }
    }
    if (obstacle) return 'obstacle';
    if (unknown > total / 2) return 'unknown';
    return 'free';
  }

  /* ---------- view ---------- */
  fit() {
    const W = this.cssW || 300, H = this.cssH || 300;
    let x0, y0, x1, y1;
    if (this.map) {
      const m = this.map;
      x0 = m.origin[0]; y0 = m.origin[1];
      x1 = x0 + m.width * m.resolution; y1 = y0 + m.height * m.resolution;
    } else {
      const r = this.robot || [0, 0];
      x0 = r[0] - 5; x1 = r[0] + 5; y0 = r[1] - 5; y1 = r[1] + 5;
    }
    if (this.pin) {
      x0 = Math.min(x0, this.pin.x - 1); x1 = Math.max(x1, this.pin.x + 1);
      y0 = Math.min(y0, this.pin.y - 1); y1 = Math.max(y1, this.pin.y + 1);
    }
    const pad = 1.0;
    this.cx = (x0 + x1) / 2; this.cy = (y0 + y1) / 2;
    const c = Math.cos(this.rot), sn = Math.sin(this.rot);
    let u0 = Infinity, u1 = -Infinity, v0 = Infinity, v1 = -Infinity;
    [[x0, y0], [x1, y0], [x0, y1], [x1, y1]].forEach(([x, y]) => {
      const dx = x - this.cx, dy = y - this.cy;
      const u = dx * c - dy * sn, v = dx * sn + dy * c;
      u0 = Math.min(u0, u); u1 = Math.max(u1, u); v0 = Math.min(v0, v); v1 = Math.max(v1, v);
    });
    this.scale = Math.max(4, Math.min(200, Math.min(W / (u1 - u0 + pad * 2), H / (v1 - v0 + pad * 2))));
    this.dirty = true;
  }

  recenter() { this.auto = true; this.fit(); }

  zoom(f, sx, sy) {
    this.auto = false;
    if (sx === undefined) { sx = this.cssW / 2; sy = this.cssH / 2; }
    const before = this.toWorld(sx, sy);
    this.scale = Math.max(4, Math.min(300, this.scale * f));
    const after = this.toWorld(sx, sy);
    this.cx += before.x - after.x; this.cy += before.y - after.y;
    this.dirty = true;
  }

  toScreen(x, y) {
    const dx = x - this.cx, dy = y - this.cy, c = Math.cos(this.rot), s = Math.sin(this.rot);
    return { x: this.cssW / 2 + (dx * c - dy * s) * this.scale, y: this.cssH / 2 - (dx * s + dy * c) * this.scale };
  }
  toWorld(sx, sy) {
    const u = (sx - this.cssW / 2) / this.scale, v = -(sy - this.cssH / 2) / this.scale;
    const c = Math.cos(this.rot), s = Math.sin(this.rot);
    return { x: this.cx + u * c + v * s, y: this.cy - u * s + v * c };
  }

  _resize() {
    const r = this.wrap.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    this.cssW = Math.max(50, r.width); this.cssH = Math.max(50, r.height);
    this.canvas.width = Math.round(this.cssW * dpr);
    this.canvas.height = Math.round(this.cssH * dpr);
    this.dpr = dpr;
    if (this.auto) this.fit();
    this.dirty = true;
  }

  /* ---------- input ---------- */
  _bind() {
    const c = this.canvas;
    let start = null, moved = false, pinch = null;
    const pos = e => { const r = c.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; };
    c.addEventListener('pointerdown', e => {
      c.setPointerCapture(e.pointerId);
      this.pointers.set(e.pointerId, pos(e));
      if (this.pointers.size === 1) { start = { p: pos(e), cx: this.cx, cy: this.cy }; moved = false; }
      if (this.pointers.size === 2) {
        const [a, b] = [...this.pointers.values()];
        pinch = { d: Math.hypot(a.x - b.x, a.y - b.y), scale: this.scale };
        moved = true;
      }
    });
    c.addEventListener('pointermove', e => {
      if (!this.pointers.has(e.pointerId)) return;
      this.pointers.set(e.pointerId, pos(e));
      if (this.pointers.size === 2 && pinch) {
        const [a, b] = [...this.pointers.values()];
        const d = Math.hypot(a.x - b.x, a.y - b.y);
        const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
        this.zoom((pinch.scale * d / pinch.d) / this.scale, mid.x, mid.y);
        return;
      }
      if (start && this.pointers.size === 1) {
        const p = pos(e);
        const dx = p.x - start.p.x, dy = p.y - start.p.y;
        if (Math.hypot(dx, dy) > 6) moved = true;
        if (moved) {
          this.auto = false;
          const u = dx / this.scale, v = -dy / this.scale;
          const c = Math.cos(this.rot), sn = Math.sin(this.rot);
          this.cx = start.cx - (u * c + v * sn);
          this.cy = start.cy - (-u * sn + v * c);
          this.dirty = true;
        }
      }
    });
    const up = e => {
      if (!this.pointers.has(e.pointerId)) return;
      const p = pos(e);
      this.pointers.delete(e.pointerId);
      if (this.pointers.size === 0) {
        if (!moved && start && this.opts.onTap) {
          const w = this.toWorld(p.x, p.y);
          this.opts.onTap(w.x, w.y);
        }
        start = null; pinch = null;
      }
    };
    c.addEventListener('pointerup', up);
    c.addEventListener('pointercancel', e => { this.pointers.delete(e.pointerId); start = null; pinch = null; });
    c.addEventListener('wheel', e => {
      e.preventDefault();
      const p = pos(e);
      this.zoom(e.deltaY < 0 ? 1.15 : 1 / 1.15, p.x, p.y);
    }, { passive: false });
  }

  /* ---------- drawing ---------- */
  _draw() {
    this.dirty = false;
    const ctx = this.ctx, W = this.cssW, H = this.cssH, s = this.scale;
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.fillStyle = '#dfe3ea';
    ctx.fillRect(0, 0, W, H);

    // 1 m grid (in world coordinates, so it turns with the map)
    const corners = [this.toWorld(0, 0), this.toWorld(W, 0), this.toWorld(0, H), this.toWorld(W, H)];
    const gx0 = Math.min(...corners.map(p => p.x)), gx1 = Math.max(...corners.map(p => p.x));
    const gy0 = Math.min(...corners.map(p => p.y)), gy1 = Math.max(...corners.map(p => p.y));
    const step = s < 8 ? 5 : 1;
    ctx.strokeStyle = 'rgba(17,24,39,.07)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let x = Math.floor(gx0 / step) * step; x <= gx1; x += step) {
      const a = this.toScreen(x, gy0), b = this.toScreen(x, gy1); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y);
    }
    for (let y = Math.floor(gy0 / step) * step; y <= gy1; y += step) {
      const a = this.toScreen(gx0, y), b = this.toScreen(gx1, y); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y);
    }
    ctx.stroke();

    if (this.img && this.map) {
      const m = this.map;
      const p = this.toScreen(m.origin[0], m.origin[1] + m.height * m.resolution);
      ctx.save();
      ctx.translate(p.x, p.y);
      ctx.rotate(-this.rot);
      ctx.imageSmoothingEnabled = false;
      ctx.drawImage(this.img, 0, 0, m.width * m.resolution * s, m.height * m.resolution * s);
      ctx.restore();
    }

    // planned path
    if (this.path && this.path.length > 1) {
      ctx.strokeStyle = 'rgba(35,64,216,.75)';
      ctx.lineWidth = 3;
      ctx.setLineDash([7, 6]);
      ctx.lineCap = 'round';
      ctx.beginPath();
      this.path.forEach((pt, i) => {
        const q = this.toScreen(pt[0], pt[1]);
        if (i) ctx.lineTo(q.x, q.y); else ctx.moveTo(q.x, q.y);
      });
      ctx.stroke();
      ctx.setLineDash([]);
    }

    // markers (home, store)
    Object.values(this.markers).forEach(mk => {
      const q = this.toScreen(mk.x, mk.y);
      if (mk.tag) {   // a named spot: small dot with its name
        ctx.fillStyle = mk.color || '#5d5fef';
        ctx.beginPath(); ctx.arc(q.x, q.y, 6, 0, Math.PI * 2); ctx.fill();
        ctx.strokeStyle = '#fff'; ctx.lineWidth = 2; ctx.stroke();
        ctx.font = '600 11.5px system-ui, sans-serif';
        ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
        const tw = ctx.measureText(mk.tag).width + 10;
        ctx.fillStyle = 'rgba(255,255,255,.92)';
        ctx.fillRect(q.x + 9, q.y - 9, tw, 18);
        ctx.fillStyle = '#3b3dbf';
        ctx.fillText(mk.tag, q.x + 14, q.y + .5);
        return;
      }
      ctx.fillStyle = mk.color || '#111827';
      ctx.beginPath(); ctx.arc(q.x, q.y, 12, 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = '#fff';
      ctx.font = 'bold 12px system-ui, sans-serif';
      ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillText(mk.label, q.x, q.y + .5);
    });

    // delivery pin
    if (this.pin) {
      const q = this.toScreen(this.pin.x, this.pin.y);
      ctx.fillStyle = 'rgba(220,38,38,.18)';
      ctx.beginPath(); ctx.arc(q.x, q.y, 16, 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = '#dc2626';
      ctx.beginPath();
      ctx.moveTo(q.x, q.y);
      ctx.bezierCurveTo(q.x - 14, q.y - 18, q.x - 12, q.y - 36, q.x, q.y - 36);
      ctx.bezierCurveTo(q.x + 12, q.y - 36, q.x + 14, q.y - 18, q.x, q.y);
      ctx.fill();
      ctx.fillStyle = '#fff';
      ctx.beginPath(); ctx.arc(q.x, q.y - 24, 5, 0, Math.PI * 2); ctx.fill();
      if (this.pin.label) {
        ctx.font = 'bold 12px system-ui, sans-serif';
        ctx.textAlign = 'center'; ctx.textBaseline = 'bottom';
        const tw = ctx.measureText(this.pin.label).width + 12;
        ctx.fillStyle = 'rgba(17,24,39,.85)';
        ctx.fillRect(q.x - tw / 2, q.y - 58, tw, 18);
        ctx.fillStyle = '#fff';
        ctx.fillText(this.pin.label, q.x, q.y - 42);
      }
    }

    // robot: body roughly to scale, never smaller than a finger can see
    if (this.robot) {
      const [x, y, yaw] = this.robot;
      const q = this.toScreen(x, y);
      const r = Math.max(11, 0.2 * s);
      ctx.save();
      ctx.translate(q.x, q.y);
      ctx.fillStyle = 'rgba(35,64,216,.18)';
      ctx.beginPath(); ctx.arc(0, 0, r + 8, 0, Math.PI * 2); ctx.fill();
      ctx.rotate(-(yaw + this.rot));
      ctx.fillStyle = '#2340d8';
      ctx.strokeStyle = '#fff';
      ctx.lineWidth = 2.5;
      ctx.beginPath(); ctx.arc(0, 0, r, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
      ctx.fillStyle = '#fff';
      ctx.beginPath();
      ctx.moveTo(r * 0.75, 0);
      ctx.lineTo(-r * 0.35, -r * 0.45);
      ctx.lineTo(-r * 0.1, 0);
      ctx.lineTo(-r * 0.35, r * 0.45);
      ctx.closePath(); ctx.fill();
      ctx.restore();
      if (this.opts.robotLabel) {
        ctx.font = 'bold 11px system-ui, sans-serif';
        ctx.textAlign = 'center'; ctx.textBaseline = 'top';
        ctx.fillStyle = '#1a2fa3';
        ctx.fillText(this.opts.robotLabel, q.x, q.y + r + 6);
      }
    }

    // scale bar
    const meters = s > 60 ? 1 : (s > 15 ? 2 : 5);
    ctx.fillStyle = 'rgba(17,24,39,.75)';
    ctx.fillRect(W - 16 - meters * s, H - 18, meters * s, 3);
    ctx.font = '11px system-ui, sans-serif';
    ctx.textAlign = 'right'; ctx.textBaseline = 'bottom';
    ctx.fillText(meters + ' m', W - 16, H - 22);
  }
}

function mapTools(view) {
  const box = document.createElement('div');
  box.className = 'map-tools';
  box.innerHTML = '<button class="icon-btn" data-z="in" title="Zoom in">+</button>' +
    '<button class="icon-btn" data-z="out" title="Zoom out">&minus;</button>' +
    '<button class="icon-btn" data-z="fit" title="Show everything" style="font-size:12px">Fit</button>';
  box.addEventListener('click', e => {
    const b = e.target.closest('button');
    if (!b) return;
    if (b.dataset.z === 'in') view.zoom(1.3);
    else if (b.dataset.z === 'out') view.zoom(1 / 1.3);
    else view.recenter();
  });
  view.wrap.appendChild(box);
}
