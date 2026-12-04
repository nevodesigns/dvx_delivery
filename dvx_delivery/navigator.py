"""Drive to a point, even one outside the map built so far.

Nav2 rejects goals outside the current map. So while the goal is outside, the robot is
sent to open floor it has already seen at the map edge in the goal's direction; the map
grows as it drives, and once the goal is inside, it is sent itself. A goal on an obstacle
(a chair, the person standing there) is moved to the nearest open floor.

If the robot stops making progress (e.g. it drove into rows of chairs that looked open
from far away, and now every direction is blocked so Nav2 cannot plan out), the app takes
over: it turns toward the path the robot came along, which is known to be clear, creeps
back out, marks that spot to avoid and tries another way. From then on, for the rest of
the trip, the app plans its own route that keeps real clearance from everything the lidar
has seen (so gaps between chair legs count as closed) and leads Nav2 along it with
waypoints a couple of metres apart. This does not depend on how Nav2 is tuned.

The robot driver used here needs: pose(), map(), send_goal(x, y, yaw) -> token,
goal_state(token), goal_feedback(token), cancel(), teleop(v, w).
"""
import math
import time


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _angle(a):
    return math.atan2(math.sin(a), math.cos(a))


class NavResult:
    def __init__(self, status, reason='', final_pose=None):
        self.status = status          # 'arrived', 'closest', 'failed', 'canceled'
        self.reason = reason
        self.final_pose = final_pose

    @property
    def reached(self):
        return self.status in ('arrived', 'closest')

    def __repr__(self):
        return 'NavResult(%s, %r)' % (self.status, self.reason)


class Navigator:
    def __init__(self, driver, cfg, log=print):
        self.driver = driver
        self.cfg = cfg
        self.log = log

    def _c(self, key, default):
        return float(self.cfg.get(key, default))

    def navigate(self, gx, gy, control, progress=None):
        """Drive to (gx, gy). Blocks until done.

        control() returns 'go', 'hold' (stop and wait) or 'cancel'.
        progress(dict) is called with distance, eta and phase as the robot moves.
        """
        goal = (gx, gy)
        speed = max(0.05, self._c('speed_mps', 0.25))
        stuck_s = self._c('stuck_s', 20.0)
        deadline = time.time() + self._c('timeout_s', 300)
        st = {'token': None, 'target': None, 'final': False, 'last_choice': 0.0,
              'failures': 0, 'fail_pose': None, 'stuck_hops': 0, 'hop_start': None,
              'avoid': [], 'trail': [], 'moved_at': time.time(), 'moved_from': None,
              'note': '', 'detour': False, 'closer': 0}

        def note(msg):
            if msg != st['note']:
                self.log(msg)
                st['note'] = msg

        def finish_closest(reason):
            pose = self.driver.pose()
            if pose and _dist(pose, goal) <= self._c('close_enough_m', 1.2):
                return NavResult('closest', reason, pose)
            return NavResult('failed', reason, pose)

        def failed_here(pose, why):
            """Count a failure; failures far apart do not add up (exploring is like that)."""
            if st['fail_pose'] is not None and _dist(pose, st['fail_pose']) > 1.0:
                st['failures'] = 0
            st['fail_pose'] = pose
            st['failures'] += 1
            # Avoid the spot it was heading for, unless that is the goal itself seen from
            # afar: then the way there was the problem, not the spot.
            if st['target'] is not None and (not st['final'] or _dist(pose, st['target']) < 1.5):
                st['avoid'].append((st['target'][0], st['target'][1], 0.8))
            st['token'] = None
            if not st['detour']:
                st['detour'] = True
                self.log('Switching to routes with room to spare')
            note('%s (%d)' % (why, st['failures']))

        while True:
            ctl = control()
            if ctl == 'cancel':
                self.driver.cancel()
                return NavResult('canceled', 'canceled')
            if ctl == 'hold':
                if st['token'] is not None:
                    self.driver.cancel()
                    st['token'] = None
                held_at = time.time()
                while control() == 'hold':
                    time.sleep(0.2)
                deadline += time.time() - held_at
                st['moved_at'] = time.time()
                continue
            if time.time() > deadline:
                self.driver.cancel()
                return finish_closest('Took too long to get there')

            pose = self.driver.pose()
            gm = self.driver.map()
            now = time.time()
            if pose is None or gm is None:
                note('Waiting for the robot position and map')
                if progress:
                    progress({'phase': 'waiting', 'distance': None, 'eta': None})
                time.sleep(0.5)
                continue

            # Trail of where the robot has been: known to be drivable.
            if not st['trail'] or _dist(st['trail'][-1], pose) > 0.3:
                st['trail'].append((pose[0], pose[1]))
            # Progress watchdog
            if st['moved_from'] is None or _dist(st['moved_from'], pose) > 0.25:
                st['moved_from'] = pose
                st['moved_at'] = now

            # Creeping about right next to the final spot (Nav2 fussing over the last
            # few centimetres or the heading): that is arrived, no need to wait long.
            near_end = (st['final'] and st['target'] is not None and
                        _dist(pose, st['target']) < 0.3)
            if st['token'] is not None and now - st['moved_at'] > (
                    min(stuck_s, 6.0) if near_end else stuck_s):
                self.driver.cancel()
                # Stalled right next to the spot (often the last turn in a tight aisle):
                # that is arrived, not stuck.
                if st['final'] and _dist(pose, st['target']) < 0.5:
                    return NavResult('arrived' if _dist(st['target'], goal) <= 0.5 else 'closest',
                                     '', pose)
                if _dist(pose, goal) <= self._c('close_enough_m', 1.2):
                    return NavResult('closest', 'Stopped as close as it could get', pose)
                failed_here(pose, 'Not making progress, backing out along the way it came')
                self._escape(st['trail'], control)
                st['moved_at'] = time.time()
                st['moved_from'] = None
                if st['failures'] > int(self.cfg.get('max_retries', 3)):
                    return finish_closest('Got stuck %d times' % st['failures'])
                continue

            # (Re)choose where to send the robot now and then: the map keeps growing.
            if st['token'] is None or now - st['last_choice'] >= self._c('replan_period_s', 2.0):
                st['last_choice'] = now
                choice = self._choose(gm, pose, goal, st['avoid'], st['detour'])
                if choice is None:
                    if st['token'] is None:
                        self.driver.cancel()
                        return finish_closest('No open floor near that spot')
                else:
                    new_target, is_final = choice
                    if (st['token'] is None or is_final != st['final'] or
                            _dist(new_target, st['target']) > 0.3):
                        if not is_final and _dist(new_target, pose) < 0.35:
                            # At the edge of what is mapped and the map is not growing.
                            st['stuck_hops'] += 1
                            if st['stuck_hops'] >= 3:
                                self.driver.cancel()
                                return finish_closest('Could not find a way into that area')
                            time.sleep(1.0)
                            continue
                        yaw = math.atan2(goal[1] - pose[1], goal[0] - pose[0])
                        if not is_final and st['detour']:
                            yaw = math.atan2(new_target[1] - pose[1], new_target[0] - pose[0])
                        if is_final and _dist(new_target, goal) > 0.05:
                            yaw = math.atan2(goal[1] - new_target[1], goal[0] - new_target[0])
                        st['token'] = self.driver.send_goal(new_target[0], new_target[1], yaw)
                        st['target'], st['final'] = new_target, is_final
                        st['hop_start'] = pose
                        note('Heading to (%.2f, %.2f)%s' % (
                            new_target[0], new_target[1],
                            '' if is_final else ' to explore toward the goal'))

            token = st['token']
            state = self.driver.goal_state(token) if token is not None else 'failed'
            fb = self.driver.goal_feedback(token) if token is not None else {}

            if progress:
                if st['final'] and fb.get('distance'):
                    dist = fb['distance']
                    eta = fb.get('eta') or dist / speed
                else:
                    dist = _dist(pose, goal)
                    eta = dist / speed
                progress({'phase': 'driving' if st['final'] else 'exploring',
                          'distance': dist, 'eta': eta})

            if state == 'succeeded':
                if st['final']:
                    pose = self.driver.pose() or pose
                    if _dist(st['target'], goal) <= 0.5:
                        return NavResult('arrived', '', pose)
                    # Short of the pin: the map has grown on the way, so look once more.
                    again = self._choose_target(self.driver.map() or gm, pose, goal, st['avoid'])
                    if (again is not None and st['closer'] < 3 and
                            _dist(again[0], goal) < _dist(st['target'], goal) - 0.3):
                        st['closer'] += 1
                        st['token'] = None
                        continue
                    return NavResult('closest', 'Stopped at the nearest open spot', pose)
                if st['hop_start'] is not None and _dist(st['hop_start'], pose) < 0.3:
                    st['stuck_hops'] += 1
                else:
                    st['stuck_hops'] = 0
                if st['stuck_hops'] >= 3:
                    return finish_closest('Could not find a way into that area')
                st['token'] = None
                continue
            if state in ('failed', 'canceled'):
                failed_here(pose, 'Navigation attempt failed, trying again')
                if st['failures'] > int(self.cfg.get('max_retries', 3)):
                    return finish_closest('Navigation failed %d times' % st['failures'])
                time.sleep(1.0)
                continue
            time.sleep(0.2)

    def _choose(self, gm, pose, goal, avoid, detour=False):
        choice = self._choose_target(gm, pose, goal, avoid)
        if choice is None or not detour:
            return choice
        target, is_final = choice
        path = gm.route(pose, target, self._c('detour_clearance_m', 0.32))
        if not path:
            return choice
        # A waypoint about lookahead metres along the route; the target itself near the end.
        ahead = self._c('detour_lookahead_m', 2.0)
        run = 0.0
        for a, b in zip(path, path[1:]):
            run += _dist(a, b)
            if run >= ahead:
                if _dist(b, target) < 0.5:
                    break
                return b, False
        return target, is_final

    def _choose_target(self, gm, pose, goal, avoid):
        clearance = self._c('goal_clearance_m', 0.45)
        if gm.inside(goal[0], goal[1], clearance):
            # Prefer floor the lidar has seen: the inside of a solid table or counter stays
            # unknown (only its outline is seen) and Nav2 cannot plan into it. Unknown floor
            # is used only while nothing seen is near enough; this is re-checked every few
            # seconds as the map grows.
            radius = self._c('snap_radius_m', 1.5)
            p = gm.snap(goal[0], goal[1], clearance, radius, known_only=True, avoid=avoid)
            if p is None:
                p = gm.snap(goal[0], goal[1], clearance, radius, avoid=avoid)
            if p is not None:
                return p, True
            return None
        edge = gm.clip_toward(pose[0], pose[1], goal[0], goal[1], self._c('edge_margin_m', 0.5))
        if edge is None:
            return None
        # Explore through open floor the robot has seen, with room to spare: aiming into
        # unknown space can lead into clutter (rows of chairs look open from far away).
        hop_clear = self._c('explore_clearance_m', 0.6)
        p = gm.snap(edge[0], edge[1], hop_clear, 2.0, known_only=True, avoid=avoid)
        if p is None:
            p = gm.snap(edge[0], edge[1], clearance, 1.0, avoid=avoid)
        if p is None:
            return None
        return p, False

    def _escape(self, trail, control):
        """Turn toward a point about a metre back on the trail and creep out to it."""
        pose = self.driver.pose()
        if pose is None or len(trail) < 2:
            return
        back = None
        for p in reversed(trail):
            if _dist(p, pose) >= 0.9:
                back = p
                break
        if back is None:
            back = trail[0]
        heading = math.atan2(back[1] - pose[1], back[0] - pose[0])
        t0 = time.time()
        while time.time() - t0 < 6.0 and control() == 'go':      # turn on the spot
            pose = self.driver.pose() or pose
            err = _angle(heading - pose[2])
            if abs(err) < 0.25:
                break
            self.driver.teleop(0.0, 0.7 if err > 0 else -0.7)
            time.sleep(0.1)
        start = self.driver.pose() or pose
        t0 = time.time()
        while time.time() - t0 < 6.0 and control() == 'go':      # creep out
            pose = self.driver.pose() or pose
            if _dist(pose, start) > 0.6 or _dist(pose, back) < 0.2:
                break
            err = _angle(heading - pose[2])
            self.driver.teleop(0.1, max(-0.5, min(0.5, 1.5 * err)))
            time.sleep(0.1)
        self.driver.teleop(0.0, 0.0)
        time.sleep(0.5)
