"""Orders and what the robot does for them.

express: the item is already on the robot. It drives to the customer, waits for the
         code, then goes home.
pickup:  it drives to the store spot first, waits for the store to tap "Loaded", then
         delivers. If no store spot is set, the order runs as express.

One robot, so orders queue. Everything here runs on one worker thread.
"""
import math
import random
import string
import threading
import time

from .navigator import Navigator

STATUS_TEXT = {
    'queued': 'Waiting for the robot',
    'to_store': 'Robot is going to the store',
    'at_store': 'Robot is at the store, being loaded',
    'delivering': 'On the way to you',
    'arrived': 'Your DVX has arrived',
    'delivered': 'Delivered',
    'canceled': 'Canceled',
    'failed': 'Delivery failed',
}
ACTIVE = ('queued', 'to_store', 'at_store', 'delivering', 'arrived')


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
        self._wake = threading.Event()
        self._running = True
        threading.Thread(target=self._worker, daemon=True).start()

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
        target = data.get('target') or {}
        try:
            tx, ty = float(target['x']), float(target['y'])
        except (KeyError, TypeError, ValueError):
            raise ValueError('Set your delivery location on the map')
        if not (math.isfinite(tx) and math.isfinite(ty)) or abs(tx) > 500 or abs(ty) > 500:
            raise ValueError('That location is too far away')
        with self.lock:
            if not self.open:
                raise ValueError('DVX is not taking orders right now')
            subtotal = sum(i['price'] * i['qty'] for i in items)
            fee = self.cfg['delivery_fee']
            oid = _new_id()
            while oid in self.orders:
                oid = _new_id()
            order = {
                'id': oid,
                'created': time.time(),
                'name': (str(data.get('name') or '').strip() or 'Guest')[:40],
                'store_id': store['id'],
                'store_name': store['name'],
                'items': items,
                'subtotal': subtotal,
                'fee': fee,
                'total': subtotal + fee,
                'target': {'x': tx, 'y': ty, 'label': str(target.get('label') or '')[:40]},
                'code': '%04d' % random.randint(0, 9999),
                'mode': self.mode if self.store else 'express',
                'status': 'queued',
                'note': '',
                'history': [['queued', time.time()]],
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
            self.log('Order %s from %s: %s to (%.2f, %.2f)' % (
                oid, order['name'], store['name'], tx, ty))
        self._wake.set()
        return self.public(oid)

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
                raise ValueError('Wrong code, try again')
            o['_received'] = True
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
            if oid in self.queue:
                self.queue.remove(oid)
                self._set(o, 'canceled', 'Canceled by the %s' % by)
        self._wake.set()

    # ---- store / team actions
    def retarget(self, oid, x, y):
        """Team sets a new destination (the customer's pin was off). Re-routes mid-drive."""
        if not (math.isfinite(x) and math.isfinite(y)):
            raise ValueError('Bad location')
        with self.lock:
            o = self.orders.get(oid)
            if o is None or o['status'] not in ('queued', 'to_store', 'at_store', 'delivering', 'arrived'):
                raise ValueError('That order is not active')
            o['target'] = {'x': x, 'y': y, 'label': 'Set by the DVX team'}
            if o['status'] in ('delivering', 'arrived'):
                o['_retarget'] = True
            self.log('Order %s: new destination (%.2f, %.2f)' % (oid, x, y))
        self._wake.set()

    def loaded(self, oid):
        with self.lock:
            o = self.orders.get(oid)
            if o is None or o['status'] != 'at_store':
                raise ValueError('The robot is not waiting at the store for this order')
            o['_loaded'] = True
        self._wake.set()

    def complete(self, oid):
        """Team marks an arrived order as handed over (e.g. the customer lost the code)."""
        with self.lock:
            o = self.orders.get(oid)
            if o is None or o['status'] != 'arrived':
                raise ValueError('Only an arrived order can be completed')
            o['_received'] = True
        self._wake.set()

    def set_hold(self, held):
        with self.lock:
            self.held = bool(held)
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
        if mode not in ('express', 'pickup'):
            raise ValueError('Mode is express or pickup')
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
            }
            if team:
                recent = sorted(self.orders.values(), key=lambda o: -o['created'])[:30]
                out['orders'] = [self.public(o['id']) for o in recent]
                out['active_count'] = len(active)
            return out

    # ---- worker
    def _set(self, o, status, note=''):
        with self.lock:
            o['status'] = status
            o['note'] = note
            o['history'].append([status, time.time()])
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
            if o['mode'] == 'pickup' and self.store:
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
