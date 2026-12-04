"""A simulated robot for rehearsals and for trying the app without ROS.

It lives in a made-up hall. Like the real robot running SLAM, it only knows what its
lidar has seen: the map starts as the area around it and grows as it drives. Like Nav2,
it refuses goals outside the map it has so far and plans through unknown space.
"""
import heapq
import math
import threading
import time

from .gridmap import GridMap, UNKNOWN

RES = 0.1          # metres per cell
ROBOT_RADIUS = 0.2


def _hall():
    """A 16 m x 11 m hall with tables, pillars and a side room. Returns (w, h, ox, oy, cells)."""
    w, h = 160, 110
    ox, oy = -3.0, -5.5
    cells = bytearray(w * h)

    def box(x0, y0, x1, y1):
        i0, j0 = int((x0 - ox) / RES), int((y0 - oy) / RES)
        i1, j1 = int((x1 - ox) / RES), int((y1 - oy) / RES)
        for j in range(max(0, j0), min(h, j1 + 1)):
            for i in range(max(0, i0), min(w, i1 + 1)):
                cells[j * w + i] = 100

    # outer walls
    box(-3.0, -5.5, 13.0, -5.4)
    box(-3.0, 5.4, 13.0, 5.5)
    box(-3.0, -5.5, -2.9, 5.5)
    box(12.9, -5.5, 13.0, 5.5)
    # side room on the right with a doorway
    box(8.5, 1.0, 8.6, 5.5)
    box(8.5, 1.0, 10.5, 1.1)
    box(11.5, 1.0, 13.0, 1.1)
    # tables (rows where judges sit) and pillars
    for tx in (1.5, 4.5):
        for ty in (-3.5, 2.5):
            box(tx, ty, tx + 1.6, ty + 0.8)
    box(7.0, -2.0, 7.3, -1.7)
    box(7.0, 3.5, 7.3, 3.8)
    box(10.5, -4.0, 12.0, -2.5)   # stage
    box(10.0, 3.0, 11.2, 3.6)     # desk in the side room
    return w, h, ox, oy, cells


class SimDriver:
    def __init__(self, cfg, log=print):
        self.cfg = cfg
        self.log = log
        self.speed = float(cfg.get('speed_mps', 0.35))
        self.lidar_range = float(cfg.get('lidar_range_m', 8.0))
        self.w, self.h, self.ox, self.oy, self.truth = _hall()
        self.known = bytearray([UNKNOWN]) * (self.w * self.h)
        self.lock = threading.RLock()
        self.x, self.y, self.yaw = 0.0, 0.0, 0.0
        self._map = None
        self._map_version = 0
        self._dirty = True
        self._goal = None           # (token, x, y, yaw)
        self._goal_state = {}
        self._path = []
        self._next_token = 1
        self._teleop = (0.0, 0.0, 0.0)
        self._last_scan = 0.0
        self._last_plan = 0.0
        self._running = True
        self._reveal()
        self._build_map()
        threading.Thread(target=self._loop, daemon=True).start()

    # ---- world
    def _truth_occ(self, i, j):
        if not (0 <= i < self.w and 0 <= j < self.h):
            return True
        return self.truth[j * self.w + i] >= 50

    def _reveal(self):
        changed = False
        steps = int(self.lidar_range / (RES * 0.5))
        for a in range(0, 360, 1):
            ang = math.radians(a)
            ca, sa = math.cos(ang), math.sin(ang)
            for s in range(1, steps):
                d = s * RES * 0.5
                i = int((self.x + ca * d - self.ox) / RES)
                j = int((self.y + sa * d - self.oy) / RES)
                if not (0 <= i < self.w and 0 <= j < self.h):
                    break
                k = j * self.w + i
                if self.truth[k] >= 50:
                    if self.known[k] != 100:
                        self.known[k] = 100
                        changed = True
                    break
                if self.known[k] != 0:
                    self.known[k] = 0
                    changed = True
        if changed:
            self._dirty = True

    def _build_map(self):
        """Crop the known cells to their bounding box, like a SLAM map that grows."""
        w = self.w
        i0, j0, i1, j1 = w, self.h, -1, -1
        for j in range(self.h):
            row = self.known[j * w:(j + 1) * w]
            if row.count(UNKNOWN) == w:
                continue
            j0 = min(j0, j)
            j1 = j
            for i in range(w):
                if row[i] != UNKNOWN:
                    i0 = min(i0, i)
                    break
            for i in range(w - 1, -1, -1):
                if row[i] != UNKNOWN:
                    i1 = max(i1, i)
                    break
        if i1 < 0:
            return
        cw, ch = i1 - i0 + 1, j1 - j0 + 1
        data = bytearray(cw * ch)
        for j in range(ch):
            src = (j0 + j) * w + i0
            data[j * cw:(j + 1) * cw] = self.known[src:src + cw]
        self._map_version += 1
        self._map = GridMap(cw, ch, RES, self.ox + i0 * RES, self.oy + j0 * RES, data,
                            self._map_version)
        self._dirty = False

    # ---- planning (A* over known cells, unknown counts as free, like Nav2's default)
    def _blocked(self, i, j, infl):
        for dj in range(-infl, infl + 1):
            for di in range(-infl, infl + 1):
                if di * di + dj * dj > infl * infl:
                    continue
                ii, jj = i + di, j + dj
                if not (0 <= ii < self.w and 0 <= jj < self.h):
                    return True
                if self.known[jj * self.w + ii] == 100:
                    return True
        return False

    def _plan(self, gx, gy):
        infl = int(math.ceil(ROBOT_RADIUS / RES))
        si, sj = int((self.x - self.ox) / RES), int((self.y - self.oy) / RES)
        gi, gj = int((gx - self.ox) / RES), int((gy - self.oy) / RES)
        if self._blocked(gi, gj, infl):
            return None
        blocked_cache = {}

        def blocked(i, j):
            k = (i, j)
            if k not in blocked_cache:
                blocked_cache[k] = self._blocked(i, j, infl)
            return blocked_cache[k]

        openq = [(0.0, 0.0, si, sj)]
        came = {(si, sj): None}
        cost = {(si, sj): 0.0}
        nbrs = [(1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
                (1, 1, 1.414), (1, -1, 1.414), (-1, 1, 1.414), (-1, -1, 1.414)]
        found = False
        while openq:
            _, g, i, j = heapq.heappop(openq)
            if (i, j) == (gi, gj):
                found = True
                break
            if g > cost.get((i, j), 1e18):
                continue
            for di, dj, dc in nbrs:
                ni, nj = i + di, j + dj
                if not (0 <= ni < self.w and 0 <= nj < self.h):
                    continue
                # Inside the inflated zone (e.g. after driving close by hand) the robot may
                # still move, so it can get out.
                if blocked(ni, nj) and not blocked(i, j):
                    continue
                ng = g + dc
                if ng < cost.get((ni, nj), 1e18):
                    cost[(ni, nj)] = ng
                    came[(ni, nj)] = (i, j)
                    hh = math.hypot(gi - ni, gj - nj)
                    heapq.heappush(openq, (ng + hh, ng, ni, nj))
        if not found:
            return None
        cells = []
        k = (gi, gj)
        while k is not None:
            cells.append(k)
            k = came[k]
        cells.reverse()
        pts = [(self.ox + (i + 0.5) * RES, self.oy + (j + 0.5) * RES) for i, j in cells[::3]]
        pts.append((gx, gy))
        return pts

    # ---- main loop
    def _loop(self):
        dt = 0.05
        while self._running:
            t = time.time()
            with self.lock:
                self._step(dt)
                if t - self._last_scan > 0.3:
                    self._last_scan = t
                    self._reveal()
                    if self._dirty:
                        self._build_map()
            time.sleep(dt)

    def _step(self, dt):
        v, w, stamp = self._teleop
        if time.time() - stamp < 0.5 and (v or w):
            self.yaw = (self.yaw + w * dt + math.pi) % (2 * math.pi) - math.pi
            nx = self.x + v * dt * math.cos(self.yaw)
            ny = self.y + v * dt * math.sin(self.yaw)
            if not self._blocked(int((nx - self.ox) / RES), int((ny - self.oy) / RES), 1):
                self.x, self.y = nx, ny
            return
        if not self._goal:
            return
        token, gx, gy, gyaw = self._goal
        now = time.time()
        if now - self._last_plan > 1.0 or not self._path:
            self._last_plan = now
            path = self._plan(gx, gy)
            if path is None:
                self._goal_state[token]['state'] = 'failed'
                self._goal = None
                self._path = []
                return
            self._path = path
        # follow the path
        step = self.speed * dt
        while self._path and step > 0:
            px, py = self._path[0]
            d = math.hypot(px - self.x, py - self.y)
            if d <= step:
                self.x, self.y = px, py
                self._path.pop(0)
                step -= d
            else:
                self.yaw = math.atan2(py - self.y, px - self.x)
                self.x += (px - self.x) / d * step
                self.y += (py - self.y) / d * step
                step = 0
        remaining = sum(math.hypot(b[0] - a[0], b[1] - a[1])
                        for a, b in zip([(self.x, self.y)] + self._path, self._path))
        st = self._goal_state[token]
        st['distance'] = remaining
        st['eta'] = remaining / self.speed
        if not self._path:
            self.yaw = gyaw
            st['state'] = 'succeeded'
            self._goal = None

    # ---- driver interface
    def pose(self):
        with self.lock:
            return (self.x, self.y, self.yaw)

    def map(self):
        with self.lock:
            return self._map

    def path(self):
        with self.lock:
            return [[round(p[0], 2), round(p[1], 2)] for p in self._path]

    def send_goal(self, x, y, yaw):
        with self.lock:
            token = self._next_token
            self._next_token += 1
            if self._goal:
                self._goal_state[self._goal[0]]['state'] = 'canceled'
            self._goal_state[token] = {'state': 'active'}
            # Like Nav2: a goal outside the current map is rejected.
            if self._map is None or not self._map.inside(x, y):
                self._goal_state[token]['state'] = 'failed'
                return token
            self._goal = (token, x, y, yaw)
            self._path = []
            self._last_plan = 0
            return token

    def goal_state(self, token):
        with self.lock:
            return self._goal_state.get(token, {}).get('state', 'failed')

    def goal_feedback(self, token):
        with self.lock:
            st = self._goal_state.get(token, {})
            return {'distance': st.get('distance'), 'eta': st.get('eta')}

    def cancel(self):
        with self.lock:
            if self._goal:
                self._goal_state[self._goal[0]]['state'] = 'canceled'
            self._goal = None
            self._path = []

    def teleop(self, v, w):
        with self.lock:
            self._teleop = (float(v), float(w), time.time())

    def stop_motion(self):
        with self.lock:
            self._teleop = (0.0, 0.0, 0.0)
            self.cancel()

    def health(self):
        return {
            'backend': 'sim',
            'checks': [
                {'name': 'Simulated robot', 'ok': True, 'detail': 'no ROS needed'},
                {'name': 'Lidar', 'ok': True, 'detail': 'simulated, %.0f m' % self.lidar_range},
                {'name': 'Map', 'ok': self._map is not None, 'detail': 'grows as it drives'},
                {'name': 'Navigation', 'ok': True, 'detail': 'simulated planner'},
            ],
            'cmd_vel_type': 'sim',
        }

    def save_map(self, path):
        return True, 'Simulated robot: nothing to save'

    def shutdown(self):
        self._running = False
