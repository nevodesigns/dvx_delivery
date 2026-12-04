"""Drive to a point, even one outside the map built so far.

Nav2 rejects goals outside the current map. So while the goal is outside, the robot is
sent to the map edge in the goal's direction; the map grows as it drives, and once the
goal is inside, it is sent itself. A goal on an obstacle (a chair, the person standing
there) is moved to the nearest open floor. The same logic drives the simulated robot.

The robot driver used here needs: pose(), map(), send_goal(x, y, yaw) -> token,
goal_state(token), goal_feedback(token), cancel().
"""
import math
import time

ACTIVE = ('pending', 'active')


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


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

    def navigate(self, gx, gy, control, progress=None):
        """Drive to (gx, gy). Blocks until done.

        control() returns 'go', 'hold' (stop and wait) or 'cancel'.
        progress(dict) is called with distance, eta and phase as the robot moves.
        """
        c = self.cfg
        goal = (gx, gy)
        speed = max(0.05, float(c['speed_mps']))
        deadline = time.time() + float(c['timeout_s'])
        token = None
        target = None
        target_final = False
        last_choice = 0.0
        failures = 0
        fail_pose = None
        stuck_hops = 0
        hop_start = None
        last_note = ''

        def note(msg):
            nonlocal last_note
            if msg != last_note:
                self.log(msg)
                last_note = msg

        def finish_closest(reason):
            pose = self.driver.pose()
            if pose and _dist(pose, goal) <= float(c['close_enough_m']):
                return NavResult('closest', reason, pose)
            return NavResult('failed', reason, pose)

        while True:
            ctl = control()
            if ctl == 'cancel':
                self.driver.cancel()
                return NavResult('canceled', 'canceled')
            if ctl == 'hold':
                if token is not None:
                    self.driver.cancel()
                    token = None
                held_at = time.time()
                while control() == 'hold':
                    time.sleep(0.2)
                deadline += time.time() - held_at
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

            # (Re)choose where to send the robot now and then: the map keeps growing.
            if token is None or now - last_choice >= float(c['replan_period_s']):
                last_choice = now
                choice = self._choose(gm, pose, goal)
                if choice is None:
                    if token is None:
                        self.driver.cancel()
                        return finish_closest('No open floor near that spot')
                else:
                    new_target, is_final = choice
                    if (token is None or is_final != target_final or
                            _dist(new_target, target) > 0.3):
                        if not is_final and _dist(new_target, pose) < 0.35:
                            # At the edge of what is mapped and the map is not growing.
                            stuck_hops += 1
                            if stuck_hops >= 3:
                                self.driver.cancel()
                                return finish_closest('Could not find a way into that area')
                            time.sleep(1.0)
                            continue
                        yaw = math.atan2(goal[1] - pose[1], goal[0] - pose[0])
                        if is_final and _dist(new_target, goal) > 0.05:
                            yaw = math.atan2(goal[1] - new_target[1], goal[0] - new_target[0])
                        token = self.driver.send_goal(new_target[0], new_target[1], yaw)
                        target, target_final = new_target, is_final
                        hop_start = pose
                        note('Heading to (%.2f, %.2f)%s' % (
                            target[0], target[1], '' if is_final else ' to explore toward the goal'))

            state = self.driver.goal_state(token) if token is not None else 'failed'
            fb = self.driver.goal_feedback(token) if token is not None else {}

            if progress:
                if target_final and fb.get('distance'):
                    dist = fb['distance']
                    eta = fb.get('eta') or dist / speed
                else:
                    dist = _dist(pose, goal)
                    eta = dist / speed
                progress({'phase': 'driving' if target_final else 'exploring',
                          'distance': dist, 'eta': eta})

            if state == 'succeeded':
                if target_final:
                    pose = self.driver.pose() or pose
                    if _dist(target, goal) <= 0.5:
                        return NavResult('arrived', '', pose)
                    return NavResult('closest', 'Stopped at the nearest open spot', pose)
                # Reached an edge point; pick the next one.
                if hop_start is not None and _dist(hop_start, pose) < 0.3:
                    stuck_hops += 1
                else:
                    stuck_hops = 0
                if stuck_hops >= 3:
                    return finish_closest('Could not find a way into that area')
                token = None
                continue
            if state in ('failed', 'canceled'):
                # Only failures in the same place add up: while exploring, a target can
                # turn out to be blocked as the map grows, and that is normal.
                if fail_pose is not None and _dist(pose, fail_pose) > 1.0:
                    failures = 0
                fail_pose = pose
                failures += 1
                token = None
                if failures > int(c['max_retries']):
                    return finish_closest('Navigation failed %d times' % failures)
                note('Navigation attempt failed, retrying (%d)' % failures)
                time.sleep(1.0)
                continue
            time.sleep(0.2)

    def _choose(self, gm, pose, goal):
        c = self.cfg
        clearance = float(c['goal_clearance_m'])
        if gm.inside(goal[0], goal[1], clearance):
            p = gm.snap(goal[0], goal[1], clearance, float(c['snap_radius_m']))
            if p is not None:
                return p, True
            return None
        edge = gm.clip_toward(pose[0], pose[1], goal[0], goal[1], float(c['edge_margin_m']))
        if edge is None:
            return None
        p = gm.snap(edge[0], edge[1], clearance, 1.0)
        if p is None:
            return None
        return p, False
