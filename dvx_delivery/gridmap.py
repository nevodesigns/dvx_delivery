"""Occupancy grid helpers shared by the ROS and simulated robots.

Cell values follow nav_msgs/OccupancyGrid, stored as unsigned bytes:
0..100 = probability of an obstacle, 255 = unknown (-1 in the message).
"""
import base64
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
    def snap(self, x, y, clearance_m, max_radius_m):
        """Nearest point to (x, y), inside the map, with no obstacle within clearance_m.

        Unknown cells are allowed (Nav2 plans through unknown space by default).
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
            if self.occupied(i, j):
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
