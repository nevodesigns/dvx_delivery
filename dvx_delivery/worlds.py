"""Practice worlds for the simulated robot, the fake ROS robot and Gazebo.

Each world is a list of boxes (x0, y0, x1, y1, height) in metres. The 2D lidar scans at
about 0.35 m, so only boxes taller than that block it: a desk is its four legs, not its top.

hall:   a 16 m x 11 m hall with tables, pillars and a side room.
nithub: a NitHub-like co-working floor (approximate: no floor plan of the real NitHub was
        available). Lobby and reception, open co-working desks for about 40 people, a
        meeting room, a presentation area with rows of chairs, pillars and a kitchenette.
        The real map comes from the robot's lidar on the day; this is for rehearsing.
"""
import math

RES = 0.1          # metres per cell for the simulated lidar and planner
LIDAR_HEIGHT = 0.35


def _walls(x0, y0, x1, y1, t=0.15, h=2.8):
    return [(x0, y0, x1, y0 + t, h), (x0, y1 - t, x1, y1, h),
            (x0, y0, x0 + t, y1, h), (x1 - t, y0, x1, y1, h)]


def _desk(x, y, w=1.4, d=0.7, leg=0.08, h=0.75):
    """A desk seen by the lidar as its four legs (the top is above the scan plane)."""
    return [(x, y, x + leg, y + leg, h), (x + w - leg, y, x + w, y + leg, h),
            (x, y + d - leg, x + leg, y + d, h), (x + w - leg, y + d - leg, x + w, y + d, h)]


def _chair(x, y, s=0.45, leg=0.06):
    return [(x, y, x + leg, y + leg, 0.9), (x + s - leg, y, x + s, y + leg, 0.9),
            (x, y + s - leg, x + leg, y + s, 0.9), (x + s - leg, y + s - leg, x + s, y + s, 0.9)]


def hall():
    b = _walls(-3.0, -5.5, 13.0, 5.5)
    # side room on the right with a doorway
    b += [(8.5, 1.0, 8.6, 5.5, 2.8), (8.5, 1.0, 10.5, 1.1, 2.8), (11.5, 1.0, 13.0, 1.1, 2.8)]
    for tx in (1.5, 4.5):
        for ty in (-3.5, 2.5):
            b.append((tx, ty, tx + 1.6, ty + 0.8, 0.75))     # solid tables (cloth to the floor)
    b += [(7.0, -2.0, 7.3, -1.7, 2.8), (7.0, 3.5, 7.3, 3.8, 2.8),
          (10.5, -4.0, 12.0, -2.5, 0.6), (10.0, 3.0, 11.2, 3.6, 0.75)]
    return {'name': 'hall', 'bounds': (-3.0, -5.5, 13.0, 5.5), 'start': (0.0, 0.0, 0.0), 'boxes': b}


def nithub():
    """About 22 m x 14 m. The robot starts in the lobby by the entrance, facing in (+x)."""
    X0, Y0, X1, Y1 = -2.0, -7.0, 20.0, 7.0
    b = []
    # outer walls, with the entrance gap on the left wall (y -1 .. 1)
    t, h = 0.2, 3.0
    b += [(X0, Y0, X1, Y0 + t, h), (X0, Y1 - t, X1, Y1, h), (X1 - t, Y0, X1, Y1, h),
          (X0, Y0, X0 + t, -1.0, h), (X0, 1.0, X0 + t, Y1, h)]
    # lobby: reception counter (solid) on the upper side, a sofa below
    b += [(1.0, 3.0, 3.2, 3.7, 1.1)]
    b += [(0.8, -5.6, 2.8, -4.8, 0.8)]
    # glass partition between lobby and co-working, with a 2 m opening (glass: lidar sees the frame)
    b += [(4.5, -7.0, 4.6, -1.0, 2.5), (4.5, 1.0, 4.6, 7.0, 2.5)]
    # pillars
    for px in (8.0, 13.0):
        for py in (-3.5, 3.5):
            b.append((px, py, px + 0.4, py + 0.4, 3.0))
    # open co-working: 3 rows of desk pairs with chairs, top half
    for row, dy in enumerate((1.2, 3.0, 4.8)):
        for dx in (5.6, 7.3, 9.4, 11.1):
            b += _desk(dx, dy)
            b += _chair(dx + 0.45, dy - 0.55) if row % 2 == 0 else _chair(dx + 0.45, dy + 0.8)
    # meeting room (closed, door at the bottom) in the upper right corner
    b += [(14.5, 2.0, 14.6, 7.0, 2.8), (14.5, 2.0, 16.6, 2.1, 2.8), (17.6, 2.0, 20.0, 2.1, 2.8)]
    b += [(16.0, 3.8, 18.5, 5.0, 0.75)]           # meeting table, solid base
    # presentation area: screen wall and rows of chairs, bottom half
    b += [(18.8, -6.0, 19.0, -1.5, 2.0)]          # screen stand
    for cx in (12.0, 13.0, 14.0, 15.0):
        for cy in (-6.0, -5.2, -4.4, -3.6, -2.8, -2.0):
            b += _chair(cx, cy)
    # long judges' table (cloth to the floor) facing the chairs
    b += [(17.2, -5.5, 18.0, -2.0, 0.75)]
    # kitchenette counter, bottom of the co-working side
    b += [(6.0, -6.8, 9.0, -6.2, 0.9)]
    # bins and a plant the lidar sees
    b += [(10.0, -5.0, 10.4, -4.6, 0.6), (4.0, 5.8, 4.4, 6.2, 1.2)]
    return {'name': 'nithub', 'bounds': (X0, Y0, X1, Y1), 'start': (0.0, 0.0, 0.0), 'boxes': b}


WORLDS = {'hall': hall, 'nithub': nithub}


def get(name):
    if name not in WORLDS:
        raise ValueError('Unknown world %r (choose from %s)' % (name, ', '.join(WORLDS)))
    return WORLDS[name]()


def rasterize(world, res=RES, min_height=LIDAR_HEIGHT * 0.9):
    """Occupancy cells (100 = blocked at lidar height) for the world. Returns w, h, ox, oy, cells."""
    x0, y0, x1, y1 = world['bounds']
    ox, oy = x0 - res, y0 - res
    w = int(math.ceil((x1 - x0) / res)) + 2
    h = int(math.ceil((y1 - y0) / res)) + 2
    cells = bytearray(w * h)
    for bx0, by0, bx1, by1, bh in world['boxes']:
        if bh < min_height:
            continue
        i0, j0 = int(math.floor((bx0 - ox) / res)), int(math.floor((by0 - oy) / res))
        i1 = max(i0, int(math.ceil((bx1 - ox) / res)) - 1)
        j1 = max(j0, int(math.ceil((by1 - oy) / res)) - 1)
        for j in range(max(0, j0), min(h, j1 + 1)):
            for i in range(max(0, i0), min(w, i1 + 1)):
                cells[j * w + i] = 100
    return w, h, ox, oy, cells


def to_sdf(world):
    """The world as a Gazebo (SDF 1.9) world: ground, light and one static box per obstacle."""
    links = []
    for n, (x0, y0, x1, y1, hgt) in enumerate(world['boxes']):
        sx, sy = max(0.01, x1 - x0), max(0.01, y1 - y0)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        geo = '<box><size>%.3f %.3f %.3f</size></box>' % (sx, sy, hgt)
        links.append(
            '    <link name="b%d"><pose>%.3f %.3f %.3f 0 0 0</pose>'
            '<collision name="c">%s</collision>'
            '<visual name="v"><geometry>%s</geometry><material><ambient>0.75 0.77 0.8 1</ambient>'
            '<diffuse>0.75 0.77 0.8 1</diffuse></material></visual></link>'
            % (n, cx, cy, hgt / 2, '<geometry>%s</geometry>' % geo, geo))
    return '''<?xml version="1.0"?>
<!-- %s practice world for DVX Delivery, generated by dvx_delivery/worlds.py. Approximate layout. -->
<sdf version="1.9">
  <world name="%s">
    <physics name="1ms" type="ignored"><max_step_size>0.001</max_step_size><real_time_factor>1.0</real_time_factor></physics>
    <plugin filename="gz-sim-physics-system" name="gz::sim::systems::Physics"/>
    <plugin filename="gz-sim-user-commands-system" name="gz::sim::systems::UserCommands"/>
    <plugin filename="gz-sim-scene-broadcaster-system" name="gz::sim::systems::SceneBroadcaster"/>
    <plugin filename="gz-sim-sensors-system" name="gz::sim::systems::Sensors"><render_engine>ogre2</render_engine></plugin>
    <plugin filename="gz-sim-imu-system" name="gz::sim::systems::Imu"/>
    <light type="directional" name="sun"><cast_shadows>true</cast_shadows><pose>0 0 10 0 0 0</pose>
      <diffuse>0.9 0.9 0.9 1</diffuse><specular>0.2 0.2 0.2 1</specular><direction>-0.4 0.2 -0.9</direction></light>
    <model name="ground"><static>true</static><link name="l">
      <collision name="c"><geometry><plane><normal>0 0 1</normal><size>60 60</size></plane></geometry></collision>
      <visual name="v"><geometry><plane><normal>0 0 1</normal><size>60 60</size></plane></geometry>
        <material><ambient>0.55 0.5 0.45 1</ambient><diffuse>0.55 0.5 0.45 1</diffuse></material></visual></link></model>
    <model name="%s_layout"><static>true</static>
%s
    </model>
  </world>
</sdf>
''' % (world['name'], world['name'], world['name'], '\n'.join(links))


if __name__ == '__main__':
    import sys
    w = get(sys.argv[1] if len(sys.argv) > 1 else 'nithub')
    sys.stdout.write(to_sdf(w))
