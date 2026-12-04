"""Tests for the map helpers and the drive-to-a-point logic (no ROS needed)."""
import math
import time

from dvx_delivery.driver_sim import SimDriver
from dvx_delivery.gridmap import GridMap, UNKNOWN
from dvx_delivery.navigator import Navigator

NAV_CFG = {
    'speed_mps': 1.5, 'goal_clearance_m': 0.45, 'snap_radius_m': 1.5, 'edge_margin_m': 0.5,
    'close_enough_m': 1.2, 'replan_period_s': 1.0, 'max_retries': 3, 'timeout_s': 120,
}


def room(w=40, h=30, res=0.1):
    """A free room with a wall of obstacles at x = 2.0 m (column 20), y from 0 to 2 m."""
    data = bytearray(w * h)
    for j in range(0, 20):
        data[j * w + 20] = 100
    return GridMap(w, h, res, 0.0, 0.0, data)


def test_inside_and_cells():
    m = room()
    assert m.inside(1.0, 1.0)
    assert not m.inside(5.0, 1.0)
    assert m.to_cell(0.25, 0.35) == (2, 3)
    assert m.occupied(20, 5)
    assert not m.occupied(10, 5)
    assert m.value(-1, 0) == UNKNOWN


def test_snap_moves_off_obstacle():
    m = room()
    p = m.snap(2.05, 1.0, 0.35, 1.5)
    assert p is not None
    i, j = m.to_cell(*p)
    assert m.is_clear(i, j, 4)
    assert abs(p[0] - 2.05) >= 0.35


def test_snap_keeps_free_point():
    m = room()
    p = m.snap(1.0, 1.0, 0.35, 1.5)
    assert math.hypot(p[0] - 1.0, p[1] - 1.0) < 0.1


def test_clip_toward_outside_goal():
    m = room()
    p = m.clip_toward(1.0, 1.5, 10.0, 1.5, 0.5)
    assert abs(p[0] - 3.5) < 1e-6 and abs(p[1] - 1.5) < 1e-6
    assert m.inside(p[0], p[1], 0.49)


def test_explores_to_goal_outside_first_map():
    sim = SimDriver({'speed_mps': 1.5, 'lidar_range_m': 8.0})
    try:
        time.sleep(0.5)
        goal = (11.8, 4.2)              # in the side room, not visible from the start
        assert not sim.map().inside(*goal)
        res = Navigator(sim, NAV_CFG, log=lambda m: None).navigate(goal[0], goal[1], lambda: 'go')
        assert res.reached, res
        x, y, _ = sim.pose()
        assert math.hypot(x - goal[0], y - goal[1]) < 0.6
    finally:
        sim.shutdown()


def test_cancel_stops_navigation():
    sim = SimDriver({'speed_mps': 0.5, 'lidar_range_m': 8.0})
    try:
        time.sleep(0.5)
        t0 = time.time()
        res = Navigator(sim, NAV_CFG, log=lambda m: None).navigate(
            5.0, 0.0, lambda: 'cancel' if time.time() - t0 > 1.0 else 'go')
        assert res.status == 'canceled'
    finally:
        sim.shutdown()


def test_route_keeps_clear_of_chair_rows():
    """The detour route must go around a block of chairs, not through the gaps between legs."""
    from dvx_delivery import worlds
    w, h, ox, oy, cells = worlds.rasterize(worlds.nithub(), res=0.05)
    gm = GridMap(w, h, 0.05, ox, oy, bytes(cells))
    path = gm.route((11.9, -4.3, 0.5), (16.5, -3.8), 0.32)   # a pose, with heading
    assert path is not None
    # chair block is x 12 .. 15.45, y -6 .. -1.55
    assert not any(12.0 < x < 15.45 and -6.0 < y < -1.55 for x, y in path)
