"""Occupancy grid helpers shared by the ROS and simulated robots.

Cell values follow nav_msgs/OccupancyGrid, stored as unsigned bytes:
0..100 = probability of an obstacle, 255 = unknown (-1 in the message).
"""
import base64
import heapq
import math

UNKNOWN = 255
OCCUPIED_AT = 50

_offset_cache = {}


def _disc_offsets(radius_cells):
    """Cell offsets inside a disc, sorted nearest first."""
    key = radius_cells
    if key not in _offset_cache:
        r = radius_cells
        offs = []
        for dj in range(-r, r + 1):
            for di in range(-r, r + 1):
                d2 = di * di + dj * dj
                if d2 <= r * r:
                    offs.append((d2, di, dj))
        offs.sort()
        _offset_cache[key] = [(di, dj) for _, di, dj in offs]
    return _offset_cache[key]


class GridMap:
    def __init__(self, width, height, resolution, origin_x, origin_y, data, version=0):
        self.width = int(width)
        self.height = int(height)
        self.resolution = float(resolution)
        self.ox = float(origin_x)
        self.oy = float(origin_y)
        self.data = bytes(data)
        self.version = version

    # ---- geometry
    @property
    def max_x(self):
        return self.ox + self.width * self.resolution

    @property
    def max_y(self):
        return self.oy + self.height * self.resolution

    def to_cell(self, x, y):
        return (int(math.floor((x - self.ox) / self.resolution)),
                int(math.floor((y - self.oy) / self.resolution)))

    def to_world(self, i, j):
        return (self.ox + (i + 0.5) * self.resolution, self.oy + (j + 0.5) * self.resolution)

    def in_cells(self, i, j):
        return 0 <= i < self.width and 0 <= j < self.height

    def inside(self, x, y, margin=0.0):
        return (self.ox + margin <= x <= self.max_x - margin and
                self.oy + margin <= y <= self.max_y - margin)

    def value(self, i, j):
        if not self.in_cells(i, j):
            return UNKNOWN
        return self.data[j * self.width + i]

    def occupied(self, i, j):
        v = self.value(i, j)
        return v != UNKNOWN and v >= OCCUPIED_AT

    def value_at(self, x, y):
        return self.value(*self.to_cell(x, y))

    def is_clear(self, i, j, clearance_cells):
        for di, dj in _disc_offsets(clearance_cells):
            if self.occupied(i + di, j + dj):
                return False
        return True

    # ---- goal helpers
    def snap(self, x, y, clearance_m, max_radius_m, known_only=False, avoid=()):
        """Nearest point to (x, y), inside the map, with no obstacle within clearance_m.

        Unknown cells are allowed unless known_only (Nav2 plans through unknown space by
        default). avoid: (x, y, radius) circles to skip, e.g. spots where the robot got stuck.
        Returns (x, y) or None.
        """
        ci, cj = self.to_cell(x, y)
        clear_cells = max(0, int(math.ceil(clearance_m / self.resolution)))
        max_cells = max(1, int(math.ceil(max_radius_m / self.resolution)))
        margin = clear_cells  # keep away from the map border too
        for di, dj in _disc_offsets(max_cells):
            i, j = ci + di, cj + dj
            if not (margin <= i < self.width - margin and margin <= j < self.height - margin):
                continue
            v = self.value(i, j)
            if v != UNKNOWN and v >= OCCUPIED_AT:
                continue
            if known_only and v == UNKNOWN:
                continue
            if avoid:
                wx, wy = self.to_world(i, j)
                if any(math.hypot(wx - ax, wy - ay) < ar for ax, ay, ar in avoid):
                    continue
            if self.is_clear(i, j, clear_cells):
                return self.to_world(i, j)
        return None

    def clip_toward(self, rx, ry, gx, gy, margin):
        """The point on the segment robot->goal that is farthest along it while still
        inside the map shrunk by margin. Falls back to the nearest point of that box."""
        x0, y0 = self.ox + margin, self.oy + margin
        x1, y1 = self.max_x - margin, self.max_y - margin
        if x0 >= x1 or y0 >= y1:
            return None
        dx, dy = gx - rx, gy - ry
        t0, t1 = 0.0, 1.0
        ok = True
        for p, q in ((-dx, rx - x0), (dx, x1 - rx), (-dy, ry - y0), (dy, y1 - ry)):
            if p == 0:
                if q < 0:
                    ok = False
                    break
                continue
            t = q / p
            if p < 0:
                t0 = max(t0, t)
            else:
                t1 = min(t1, t)
        if ok and t0 <= t1:
            return (rx + dx * t1, ry + dy * t1)
        return (min(max(gx, x0), x1), min(max(gy, y0), y1))

    # ---- route with room to spare
    def route(self, start, goal, clearance_m, step_m=0.1, unknown_cost=0.5, free_start_m=0.6):
        """A path start -> goal that keeps clearance_m from every obstacle seen so far.

        Works on a coarse grid (step_m) so it stays quick in Python. Unknown space may be
        crossed at a higher cost. Gaps narrower than twice the clearance (between chair
        legs, say) are closed, which is the point: Nav2 may try them, the robot cannot fit.
        Cells near the start are always allowed so a robot wedged in clutter can get out.
        Returns a list of (x, y) or None.
        """
        k = max(1, int(round(step_m / self.resolution)))
        st = k * self.resolution
        W = (self.width + k - 1) // k
        H = (self.height + k - 1) // k
        n = W * H
        occ = bytearray(n)
        unk = bytearray(n)
        data, w = self.data, self.width
        for J in range(H):
            for I in range(W):
                any_occ, all_unk = False, True
                for j in range(J * k, min(self.height, J * k + k)):
                    row = j * w
                    for i in range(I * k, min(w, I * k + k)):
                        v = data[row + i]
                        if v != UNKNOWN:
                            all_unk = False
                            if v >= OCCUPIED_AT:
                                any_occ = True
                c = J * W + I
                occ[c] = any_occ
                unk[c] = all_unk
        # Distance to the nearest obstacle (two-pass chamfer), in coarse cells.
        big = 1e9
        dist = [0.0 if occ[c] else big for c in range(n)]
        d2 = 1.4142
        for J in range(H):
            for I in range(W):
                c = J * W + I
                d = dist[c]
                if d == 0.0:
                    continue
                if I > 0:
                    d = min(d, dist[c - 1] + 1)
                if J > 0:
                    d = min(d, dist[c - W] + 1)
                    if I > 0:
                        d = min(d, dist[c - W - 1] + d2)
                    if I < W - 1:
                        d = min(d, dist[c - W + 1] + d2)
                dist[c] = d
        for J in range(H - 1, -1, -1):
            for I in range(W - 1, -1, -1):
                c = J * W + I
                d = dist[c]
                if d == 0.0:
                    continue
                if I < W - 1:
                    d = min(d, dist[c + 1] + 1)
                if J < H - 1:
                    d = min(d, dist[c + W] + 1)
                    if I < W - 1:
                        d = min(d, dist[c + W + 1] + d2)
                    if I > 0:
                        d = min(d, dist[c + W - 1] + d2)
                dist[c] = d

        def cell(x, y):
            return (min(W - 1, max(0, int((x - self.ox) / st))),
                    min(H - 1, max(0, int((y - self.oy) / st))))

        sx, sy = start[0], start[1]
        si, sj = cell(sx, sy)
        gi, gj = cell(goal[0], goal[1])
        need = clearance_m / st
        soft = need + 0.3 / st

        def passable(I, J):
            c = J * W + I
            if occ[c]:
                return False
            if dist[c] >= need:
                return True
            cx, cy = self.ox + (I + 0.5) * st, self.oy + (J + 0.5) * st
            return math.hypot(cx - sx, cy - sy) <= free_start_m

        if not passable(gi, gj):
            return None
        nbrs = ((1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
                (1, 1, d2), (1, -1, d2), (-1, 1, d2), (-1, -1, d2))
        cost = {(si, sj): 0.0}
        came = {(si, sj): None}
        openq = [(0.0, 0.0, si, sj)]
        found = False
        while openq:
            _, g, i, j = heapq.heappop(openq)
            if i == gi and j == gj:
                found = True
                break
            if g > cost.get((i, j), big):
                continue
            for di, dj, dc in nbrs:
                ni, nj = i + di, j + dj
                if not (0 <= ni < W and 0 <= nj < H) or not passable(ni, nj):
                    continue
                c = nj * W + ni
                step = dc * (1.0 + (unknown_cost if unk[c] else 0.0))
                if dist[c] < soft:
                    step += dc * 2.0 * (soft - dist[c]) / (soft - need + 1e-6)
                ng = g + step
                if ng < cost.get((ni, nj), big):
                    cost[(ni, nj)] = ng
                    came[(ni, nj)] = (i, j)
                    heapq.heappush(openq, (ng + math.hypot(gi - ni, gj - nj), ng, ni, nj))
        if not found:
            return None
        cells = []
        key = (gi, gj)
        while key is not None:
            cells.append(key)
            key = came[key]
        cells.reverse()
        pts = [(self.ox + (i + 0.5) * st, self.oy + (j + 0.5) * st) for i, j in cells]
        pts[-1] = (goal[0], goal[1])
        return pts

    # ---- transport
    def to_json(self):
        return {
            'version': self.version,
            'width': self.width,
            'height': self.height,
            'resolution': self.resolution,
            'origin': [self.ox, self.oy],
            'data': base64.b64encode(self.data).decode('ascii'),
        }


def occupancy_bytes(values):
    """Turn an int8 sequence (OccupancyGrid.data) into bytes, -1 becoming 255."""
    tobytes = getattr(values, 'tobytes', None)
    if tobytes is not None:
        return tobytes()
    return bytes((v & 0xFF) for v in values)
