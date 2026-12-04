"""Orders and what the robot does for them.

express: the item is already on the robot. It drives to the customer, waits for the
         code, then goes home.
pickup:  it drives to the store spot first, waits for the store to tap "Loaded", then
         delivers. If no store spot is set, the order runs as express.
gate:    the parcel comes from outside (a rider or a partner app). DVX waits at its base
         station by the gate (Home), the gate screen taps "Loaded", then it delivers.

Day and night shift: at night only on-campus shops take orders and the gate is closed.

Every order keeps a chain of custody: who placed it, who loaded it, every wrong code,
who opened it, who changed or canceled it, each with the time.

One robot, so orders queue. Everything here runs on one worker thread.
"""
import math
import random
import threading
import time

from .navigator import Navigator

STATUS_TEXT = {
    'queued': 'Waiting for the robot',
    'to_store': 'Robot is going to the store',
    'at_store': 'Robot is at the store, being loaded',
    'to_gate': 'Robot is going to the gate',
    'at_gate': 'At the gate, waiting for your parcel to be loaded',
    'delivering': 'On the way to you',
    'arrived': 'Your DVX has arrived',
    'delivered': 'Delivered',
    'canceled': 'Canceled',
    'failed': 'Delivery failed',
}
ACTIVE = ('queued', 'to_store', 'at_store', 'to_gate', 'at_gate', 'delivering', 'arrived')
MODES = ('express', 'pickup', 'gate')


def _new_id():
    return ''.join(random.choice('ABCDEFGHJKLMNPQRSTUVWXYZ23456789') for _ in range(6))


class Orders:
    def __init__(self, driver, cfg, stores, log):
        self.driver = driver
        self.cfg = cfg
        self.stores = {s['id']: s for s in stores}
        self.log = log
        self.nav = Navigator(driver, cfg['navigation'], log=lambda m: log('Nav: ' + m))
        self.lock = threading.RLock()
        self.orders = {}
        self.queue = []
        self.open = bool(cfg['orders'].get('open_on_start', True))
        self.mode = cfg['orders'].get('default_mode', 'express')
        self.home = None
        self.store = None
        self.held = False
        self.robot_task = 'idle'         # idle, delivering, to_store, at_store, waiting, returning, test
        self.robot_order = None
        self.progress = {}
        self.manual_goal = None
        self.shift_setting = cfg['orders'].get('shift', 'day')   # day, night or auto
        self.locked = None               # cargo bay: True, False, or None (no lock fitted)
        self._battery_low_logged = False
        self._wake = threading.Event()
        self._running = True
        threading.Thread(target=self._worker, daemon=True).start()

    # ---- shift, battery
    def shift(self):
        """'day' or 'night'. auto follows the clock (orders.night_start / night_end)."""
        if self.shift_setting in ('day', 'night'):
            return self.shift_setting
        def mins(hhmm):
            h, m = str(hhmm).split(':')
            return int(h) * 60 + int(m)
        now = time.localtime()
        t = now.tm_hour * 60 + now.tm_min
        a = mins(self.cfg['orders'].get('night_start', '21:00'))
        b = mins(self.cfg['orders'].get('night_end', '06:00'))
        night = (a <= t or t < b) if a > b else (a <= t < b)
        return 'night' if night else 'day'

    def set_shift(self, setting):
        if setting not in ('auto', 'day', 'night'):
            raise ValueError('Shift is auto, day or night')
        with self.lock:
            self.shift_setting = setting
        self.log('Shift set to %s (now %s)' % (setting, self.shift()))

    def battery_state(self):
        """{'voltage', 'percent', 'low', 'measured'} from the robot, if it reports one."""
        b = self.driver.battery() if hasattr(self.driver, 'battery') else None
        bc = self.cfg.get('battery') or {}
        if not b:
            return {'measured': False, 'low': False, 'voltage': None, 'percent': None}
        v, pct = b.get('voltage'), b.get('percent')
        low = ((v is not None and v < float(bc.get('low_v', 10.5))) or
               (pct is not None and pct < float(bc.get('low_percent', 20))))
        return {'measured': True, 'low': bool(low), 'voltage': v, 'percent': pct}

    def _check_can_take(self, on_campus, via_gate):
        """Raise ValueError with a customer-facing reason if a new order cannot be taken."""
        if not self.open:
            raise ValueError('DVX is not taking orders right now')
        if self.battery_state()['low']:
            raise ValueError('DVX is charging. Try again in a little while.')
        if self.shift() == 'night':
            if via_gate:
                raise ValueError('The gate is closed at night. Only campus shops deliver now.')
            if not on_campus:
                raise ValueError('This shop is off campus and closed at night. Campus shops still deliver.')

    # ---- customer actions
    def place(self, data):
        store = self.stores.get(data.get('store_id'))
        if store is None:
            raise ValueError('Unknown store')
        menu = {m['id']: m for m in store['menu']}
        items = []
        for it in data.get('items') or []:
            m = menu.get(it.get('id'))
            qty = int(it.get('qty') or 0)
            if m and 0 < qty <= 20:
                items.append({'id': m['id'], 'name': m['name'], 'price': m['price'], 'qty': qty})
        if not items:
            raise ValueError('Your cart is empty')
        target = self._target(data.get('target'))
        with self.lock:
            self._check_can_take(bool(store.get('on_campus', True)), via_gate=False)
            mode = self.mode
            if mode == 'pickup' and not self.store:
                mode = 'express'
            return self._create(name=data.get('name'), source='app', store_id=store['id'],
                                store_name=store['name'], items=items, target=target, mode=mode,
                                by=(str(data.get('name') or '').strip() or 'Guest')[:40])

    def place_external(self, source, by, data):
        """An order that arrives at the gate: from a partner app or a rider at the gate screen.
        items: [{'name', 'qty'}] or a 'description'. drop: target dict."""
        items = []
        for it in data.get('items') or []:
            name = str(it.get('name') or '').strip()[:60]
            qty = int(it.get('qty') or 1)
            if name and 0 < qty <= 50:
                items.append({'id': '', 'name': name, 'price': 0, 'qty': qty})
        desc = str(data.get('description') or '').strip()[:80]
        if not items:
            items = [{'id': '', 'name': desc or 'Parcel', 'price': 0, 'qty': 1}]
        target = self._target(data.get('target'))
        with self.lock:
            self._check_can_take(on_campus=bool(data.get('on_campus', False)),
                                 via_gate=not data.get('on_campus', False))
            mode = 'gate'
            if data.get('on_campus') and self.store:
                mode = 'pickup'
            o = self._create(name=data.get('name'), source=source,
                             store_id=str(data.get('store_id') or source)[:40],
                             store_name=str(data.get('store_name') or by)[:60], items=items,
                             target=target, mode=mode, by=by, fee=0,
                             ref=str(data.get('ref') or '')[:60])
            return o

    def _target(self, target):
        target = target or {}
        try:
            tx, ty = float(target['x']), float(target['y'])
        except (KeyError, TypeError, ValueError):
            raise ValueError('Set the delivery spot')
        if not (math.isfinite(tx) and math.isfinite(ty)) or abs(tx) > 500 or abs(ty) > 500:
            raise ValueError('That location is too far away')
        return {'x': tx, 'y': ty, 'label': str(target.get('label') or '')[:40]}

    def _create(self, name, source, store_id, store_name, items, target, mode, by, fee=None,
                ref=''):
        subtotal = sum(i['price'] * i['qty'] for i in items)
        fee = self.cfg['delivery_fee'] if fee is None else fee
        oid = _new_id()
        while oid in self.orders:
            oid = _new_id()
        now = time.time()
        order = {
            'id': oid,
            'created': now,
            'name': (str(name or '').strip() or 'Guest')[:40],
            'source': source,
            'ref': ref,
            'store_id': store_id,
            'store_name': store_name,
            'items': items,
            'subtotal': subtotal,
            'fee': fee,
            'total': subtotal + fee,
            'target': target,
            'code': '%04d' % random.randint(0, 9999),
            'mode': mode,
            'shift': self.shift(),
            'status': 'queued',
            'note': '',
            'history': [['queued', now]],
            'events': [{'t': now, 'what': 'placed', 'by': by,
                        'detail': '%s, to %s' % (store_name, target.get('label') or 'a pin on the map')}],
            'distance': None,
            'eta': None,
            'wrong_codes': 0,
            '_cancel': False,
            '_loaded': False,
            '_received': False,
            '_retarget': False,
        }
        self.orders[oid] = order
        self.queue.append(oid)
        self.log('Order %s (%s, %s) from %s: %s to (%.2f, %.2f)' % (
            oid, source, mode, order['name'], store_name, target['x'], target['y']))
        self._wake.set()
        return self.public(oid)

    def _event(self, o, what, by='DVX', detail=''):
        with self.lock:
            o['events'].append({'t': time.time(), 'what': what, 'by': by, 'detail': detail})

    def public(self, oid):
        with self.lock:
            o = self.orders.get(oid)
            if o is None:
                return None
            out = {k: v for k, v in o.items() if not k.startswith('_') and k != 'wrong_codes'}
            out['status_text'] = STATUS_TEXT.get(o['status'], o['status'])
            out['queue_position'] = (self.queue.index(oid) + 1) if oid in self.queue else 0
            out['robot_busy_with_other'] = (o['status'] == 'queued' and self.robot_order is not None)
            return out

    def received(self, oid, code):
        with self.lock:
            o = self.orders.get(oid)
            if o is None:
                raise ValueError('Unknown order')
            if o['status'] != 'arrived':
                raise ValueError('The robot has not arrived yet')
            if o['wrong_codes'] >= 5:
                raise ValueError('Too many wrong codes. Ask the DVX team for help.')
            if str(code).strip() != o['code']:
                o['wrong_codes'] += 1
                self._event(o, 'wrong code', o['name'], 'attempt %d of 5' % o['wrong_codes'])
                if o['wrong_codes'] >= 5:
                    self._event(o, 'locked out', 'DVX', '5 wrong codes: the team must hand over')
                raise ValueError('Wrong code, try again')
            o['_received'] = True
            self._event(o, 'opened with code', o['name'])
        self._lock_bay(False)
        self._wake.set()
        return True

    def cancel(self, oid, by='customer'):
        with self.lock:
            o = self.orders.get(oid)
            if o is None:
                raise ValueError('Unknown order')
            if o['status'] not in ACTIVE:
                raise ValueError('This order is already finished')
            if by == 'customer' and o['status'] in ('at_store', 'delivering', 'arrived'):
                raise ValueError('The robot is already on its way')
            o['_cancel'] = True
            self._event(o, 'cancel requested', by)
            if oid in self.queue:
                self.queue.remove(oid)
                self._set(o, 'canceled', 'Canceled by the %s' % by)
        self._wake.set()

    # ---- store / team actions
    def retarget(self, oid, x, y, by='team'):
        """Team sets a new destination (the customer's pin was off). Re-routes mid-drive."""
        if not (math.isfinite(x) and math.isfinite(y)):
            raise ValueError('Bad location')
        with self.lock:
            o = self.orders.get(oid)
            if o is None or o['status'] not in ('queued', 'to_store', 'at_store', 'delivering', 'arrived'):
                raise ValueError('That order is not active')
            o['target'] = {'x': x, 'y': y, 'label': 'Set by the DVX team'}
            self._event(o, 'destination changed', by, '(%.1f, %.1f)' % (x, y))
            if o['status'] in ('delivering', 'arrived'):
                o['_retarget'] = True
            self.log('Order %s: new destination (%.2f, %.2f)' % (oid, x, y))
        self._wake.set()

    def loaded(self, oid, by='store'):
        with self.lock:
            o = self.orders.get(oid)
            if o is None or o['status'] not in ('at_store', 'at_gate'):
                raise ValueError('The robot is not waiting to be loaded for this order')
            o['_loaded'] = True
            self._event(o, 'loaded', (str(by or '').strip() or 'store')[:40],
                        'at the gate' if o['status'] == 'at_gate' else 'at the store')
        self._lock_bay(True)
        self._wake.set()

    def complete(self, oid, by='team'):
        """Team marks an arrived order as handed over (e.g. the customer lost the code)."""
        with self.lock:
            o = self.orders.get(oid)
            if o is None or o['status'] != 'arrived':
                raise ValueError('Only an arrived order can be completed')
            o['_received'] = True
            self._event(o, 'handed over by the team', by)
        self._lock_bay(False)
        self._wake.set()

    def _lock_bay(self, locked):
        """Lock or unlock the cargo bay if the robot has a lock; otherwise nothing."""
        fn = getattr(self.driver, 'set_lock', None)
        if fn is None:
            return
        ok, msg = fn(locked)
        if ok is None:
            return                      # no lock fitted
        with self.lock:
            self.locked = locked if ok else self.locked
        self.log(('Cargo bay %s' % ('locked' if locked else 'unlocked')) if ok else
                 ('Cargo bay lock failed: %s' % msg))

    def set_hold(self, held):
        with self.lock:
            self.held = bool(held)
        if hasattr(self.driver, 'block_nav'):
            self.driver.block_nav = bool(held)
        if held:
            self.driver.stop_motion()
        self.log('STOP pressed: robot holding' if held else 'Resumed')
        self._wake.set()

    def set_home_here(self):
        p = self.driver.pose()
        if p is None:
            raise ValueError('Robot position unknown')
        with self.lock:
            self.home = {'x': p[0], 'y': p[1], 'yaw': p[2]}
        self.log('Home set at (%.2f, %.2f)' % (p[0], p[1]))

    def set_store_here(self):
        p = self.driver.pose()
        if p is None:
            raise ValueError('Robot position unknown')
        with self.lock:
            self.store = {'x': p[0], 'y': p[1], 'yaw': p[2]}
        self.log('Store spot set at (%.2f, %.2f)' % (p[0], p[1]))

    def clear_store(self):
        with self.lock:
            self.store = None
            self.mode = 'express'

    def set_mode(self, mode):
        if mode not in MODES:
            raise ValueError('Mode is express, pickup or gate')
        with self.lock:
            if mode == 'pickup' and not self.store:
                raise ValueError('Set the store spot first (drive there, then "Set store here")')
            self.mode = mode

    def set_open(self, is_open):
        with self.lock:
            self.open = bool(is_open)

    def goto(self, x, y):
        with self.lock:
            if self.robot_order is not None:
                raise ValueError('The robot is on a delivery')
            self.manual_goal = (float(x), float(y))
        self._wake.set()

    def send_home(self):
        with self.lock:
            if self.home is None:
                raise ValueError('Home is not set')
            if self.robot_order is not None:
                raise ValueError('The robot is on a delivery')
            self.manual_goal = (self.home['x'], self.home['y'])
        self._wake.set()

    def teleop_allowed(self):
        with self.lock:
            return self.robot_task in ('idle',) or self.held

    def snapshot(self, team=False):
        with self.lock:
            active = [o for o in self.orders.values() if o['status'] in ACTIVE]
            out = {
                'open': self.open,
                'mode': self.mode,
                'held': self.held,
                'home': self.home,
                'store': self.store,
                'robot_task': self.robot_task,
                'robot_order': self.robot_order,
                'queue_length': len(self.queue),
                'progress': self.progress,
                'shift': self.shift(),
                'shift_setting': self.shift_setting,
                'locked': self.locked,
            }
            if team:
                recent = sorted(self.orders.values(), key=lambda o: -o['created'])[:60]
                out['orders'] = [self.public(o['id']) for o in recent]
                out['active_count'] = len(active)
            return out

    # ---- worker
    def _set(self, o, status, note=''):
        with self.lock:
            o['status'] = status
            o['note'] = note
            o['history'].append([status, time.time()])
            o['events'].append({'t': time.time(), 'what': status, 'by': 'DVX', 'detail': note})
        self.log('Order %s: %s%s' % (o['id'], status, (' (%s)' % note) if note else ''))

    def _control_for(self, o):
        def control():
            with self.lock:
                if o is not None and (o['_cancel'] or o['_retarget']):
                    return 'cancel'
                if self.held:
                    return 'hold'
                if o is None and self.manual_goal is None:
                    return 'cancel'
                return 'go'
        return control

    def _progress_for(self, o):
        def progress(p):
            with self.lock:
                self.progress = p
                if o is not None:
                    o['distance'] = p.get('distance')
                    o['eta'] = p.get('eta')
        return progress

    def _drive(self, o, x, y):
        return self.nav.navigate(x, y, self._control_for(o), self._progress_for(o))

    def _wait_flag(self, o, flag):
        while self._running:
            with self.lock:
                if o['_cancel']:
                    return False
                if o[flag]:
                    return True
            self._wake.wait(0.5)
            self._wake.clear()
        return False

    def _auto_home(self):
        if self.home is None and self.cfg['orders'].get('auto_home', True):
            p = self.driver.pose()
            if p is not None and self.driver.map() is not None:
                with self.lock:
                    if self.home is None:
                        self.home = {'x': p[0], 'y': p[1], 'yaw': p[2]}
                        self.log('Home set automatically where the robot started (%.2f, %.2f)' %
                                 (p[0], p[1]))

    def _worker(self):
        while self._running:
            self._auto_home()
            oid = None
            manual = None
            with self.lock:
                if not self.held:
                    if self.queue:
                        oid = self.queue.pop(0)
                    elif self.manual_goal is not None:
                        manual = self.manual_goal
            if oid:
                try:
                    self._run_order(self.orders[oid])
                except Exception as e:  # keep the worker alive whatever happens
                    self.log('Order %s crashed: %s' % (oid, e))
                    with self.lock:
                        o = self.orders[oid]
                        if o['status'] in ACTIVE:
                            self._set(o, 'failed', 'Internal error')
                        self.robot_order = None
                        self.robot_task = 'idle'
                self._maybe_return()
                continue
            if manual:
                with self.lock:
                    self.robot_task = 'test'
                res = self._drive(None, manual[0], manual[1])
                with self.lock:
                    if self.manual_goal == manual:
                        self.manual_goal = None
                    self.robot_task = 'idle'
                    self.progress = {}
                self.log('Manual goal: %s %s' % (res.status, res.reason))
                continue
            self._wake.wait(0.5)
            self._wake.clear()

    def _run_order(self, o):
        with self.lock:
            if o['_cancel']:
                return
            self.robot_order = o['id']
        try:
            if o['mode'] == 'gate':
                if not self._load_at(o, 'gate'):
                    return
            elif o['mode'] == 'pickup' and self.store:
                with self.lock:
                    self.robot_task = 'to_store'
                    self._set(o, 'to_store')
                res = self._drive(o, self.store['x'], self.store['y'])
                if res.status == 'canceled':
                    self._set(o, 'canceled', 'Canceled')
                    return
                if not res.reached:
                    self._set(o, 'failed', 'Could not reach the store: ' + res.reason)
                    return
                with self.lock:
                    self.robot_task = 'at_store'
                    self._set(o, 'at_store')
                if not self._wait_flag(o, '_loaded'):
                    self._set(o, 'canceled', 'Canceled')
                    return
            if o['mode'] == 'express':
                self._lock_bay(True)
            while True:
                with self.lock:
                    o['_retarget'] = False
                    self.robot_task = 'delivering'
                    self._set(o, 'delivering')
                    t = dict(o['target'])
                res = self._drive(o, t['x'], t['y'])
                with self.lock:
                    again = o['_retarget'] and not o['_cancel']
                if again:
                    continue
                if res.status == 'canceled':
                    self._set(o, 'canceled', 'Canceled')
                    return
                if not res.reached:
                    self._set(o, 'failed', res.reason or 'Could not reach you')
                    return
                with self.lock:
                    self.robot_task = 'waiting'
                    o['distance'], o['eta'] = 0.0, 0.0
                    self._set(o, 'arrived', 'Stopped as close as it could get' if
                              res.status == 'closest' else '')
                while True:
                    with self.lock:
                        if o['_cancel'] or o['_received'] or o['_retarget']:
                            break
                    self._wake.wait(0.5)
                    self._wake.clear()
                with self.lock:
                    if o['_retarget'] and not o['_cancel'] and not o['_received']:
                        continue
                    received = o['_received']
                if not received:
                    self._set(o, 'canceled', 'Canceled at the door')
                    return
                self._set(o, 'delivered')
                return
        finally:
            with self.lock:
                self.robot_order = None
                self.robot_task = 'idle'
                self.progress = {}

    def _load_at(self, o, where):
        """Gate leg: go to the base station (Home) and wait there to be loaded."""
        with self.lock:
            if self.home is None:
                p = self.driver.pose()
                if p is not None:
                    self.home = {'x': p[0], 'y': p[1], 'yaw': p[2]}
                    self.log('No base station set: using where DVX is now')
            home = self.home
        pose = self.driver.pose()
        if home and pose and math.hypot(pose[0] - home['x'], pose[1] - home['y']) > 0.6:
            with self.lock:
                self.robot_task = 'to_gate'
                self._set(o, 'to_gate')
            res = self._drive(o, home['x'], home['y'])
            if res.status == 'canceled':
                self._set(o, 'canceled', 'Canceled')
                return False
            if not res.reached:
                self._set(o, 'failed', 'Could not reach the gate: ' + res.reason)
                return False
        with self.lock:
            self.robot_task = 'at_gate'
            self._set(o, 'at_gate')
        self._lock_bay(False)
        if not self._wait_flag(o, '_loaded'):
            self._set(o, 'canceled', 'Canceled')
            return False
        return True

    def _maybe_return(self):
        with self.lock:
            if self.queue or self.home is None or self.held:
                return
            home = self.home
            self.robot_task = 'returning'

        def control():
            with self.lock:
                if self.held:
                    return 'hold'
                if self.queue or self.manual_goal is not None:
                    return 'cancel'   # a new order: go straight to it
                return 'go'
        res = self.nav.navigate(home['x'], home['y'], control, self._progress_for(None))
        with self.lock:
            self.robot_task = 'idle'
            self.progress = {}
        self.log('Return home: %s %s' % (res.status, res.reason))

    def shutdown(self):
        self._running = False
        self._wake.set()
