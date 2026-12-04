"""Order flows without a robot: gate handover, shifts, custody log, battery, cargo lock."""
import time

import pytest

from dvx_delivery import config
from dvx_delivery.navigator import NavResult
from dvx_delivery.orders import Orders


class FakeDriver:
    def __init__(self):
        self.p = (0.0, 0.0, 0.0)
        self.batt = None
        self.locks = []

    def pose(self):
        return self.p

    def map(self):
        return object()

    def stop_motion(self):
        pass

    def battery(self):
        return self.batt

    def set_lock(self, locked):
        self.locks.append(locked)
        return True, 'ok'


def make(**orders_cfg):
    cfg = config.load()
    cfg['orders'].update(orders_cfg)
    stores = config.load_stores(cfg)
    drv = FakeDriver()
    o = Orders(drv, cfg, stores, log=lambda m: None)

    def navigate(x, y, control, progress=None):
        drv.p = (x, y, 0.0)          # arrives at once
        return NavResult('arrived', '', drv.p)
    o.nav.navigate = navigate
    return o, drv


def wait_for(o, oid, status, timeout=5.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if o.public(oid)['status'] == status:
            return
        time.sleep(0.05)
    raise AssertionError('order %s is %s, not %s' % (oid, o.public(oid)['status'], status))


def whats(o, oid):
    return [e['what'] for e in o.public(oid)['events']]


def test_gate_order_waits_for_loading_then_delivers():
    o, drv = make()
    o.home = {'x': 0.0, 'y': 0.0, 'yaw': 0.0}
    order = o.place_external('gate', 'Guard Musa', {
        'name': 'Ada', 'description': 'Parcel from Jumia', 'target': {'x': 3, 'y': 1, 'label': 'Hostel B'}})
    assert order['mode'] == 'gate'
    wait_for(o, order['id'], 'at_gate')
    assert drv.locks[-1] is False                 # bay open for loading
    o.loaded(order['id'], by='Guard Musa')
    wait_for(o, order['id'], 'arrived')
    assert drv.locks[-1] is True                  # locked for the trip
    with pytest.raises(ValueError):
        o.received(order['id'], 'wrong')
    o.received(order['id'], order['code'])
    wait_for(o, order['id'], 'delivered')
    assert drv.locks[-1] is False                 # unlocked by the code
    ev = o.public(order['id'])['events']
    names = [e['what'] for e in ev]
    for step in ('placed', 'at_gate', 'loaded', 'delivering', 'arrived', 'wrong code',
                 'opened with code', 'delivered'):
        assert step in names, step
    loaded = [e for e in ev if e['what'] == 'loaded'][0]
    assert loaded['by'] == 'Guard Musa'
    o.shutdown()


def test_gate_order_drives_to_the_gate_first():
    o, drv = make()
    o.home = {'x': 5.0, 'y': 0.0, 'yaw': 0.0}
    order = o.place_external('gate', 'gate', {'target': {'x': 1, 'y': 1}})
    wait_for(o, order['id'], 'at_gate')
    assert 'to_gate' in whats(o, order['id'])
    assert drv.p[:2] == (5.0, 0.0)
    o.cancel(order['id'], by='team')
    wait_for(o, order['id'], 'canceled')
    o.shutdown()


def test_night_shift_only_campus_shops():
    o, _ = make(shift='night')
    target = {'x': 1, 'y': 1}
    with pytest.raises(ValueError, match='closed at night'):
        o.place({'store_id': 'mama-ada', 'items': [{'id': 'jollof', 'qty': 1}], 'target': target})
    with pytest.raises(ValueError, match='gate is closed'):
        o.place_external('gate', 'gate', {'target': target})
    campus = [s for s in o.stores.values() if s.get('on_campus')][0]
    item = campus['menu'][0]['id']
    order = o.place({'store_id': campus['id'], 'items': [{'id': item, 'qty': 1}], 'target': target})
    assert order['shift'] == 'night'
    o.set_shift('day')
    o.place({'store_id': 'mama-ada', 'items': [{'id': 'jollof', 'qty': 1}], 'target': target})
    o.shutdown()


def test_auto_shift_follows_the_clock():
    o, _ = make(shift='auto', night_start='00:00', night_end='23:59')
    assert o.shift() == 'night'
    o.cfg['orders'].update(night_start='23:59', night_end='00:00')
    assert o.shift() in ('day', 'night')          # just must not crash on a wrap-around window
    o.shutdown()


def test_low_battery_stops_new_orders():
    o, drv = make()
    drv.batt = {'voltage': 10.1, 'percent': None}
    with pytest.raises(ValueError, match='charging'):
        o.place_external('gate', 'gate', {'target': {'x': 1, 'y': 1}})
    drv.batt = {'voltage': 11.8, 'percent': None}
    o.place_external('gate', 'gate', {'target': {'x': 1, 'y': 1}})
    o.shutdown()


def test_lockout_after_five_wrong_codes():
    o, _ = make()
    order = o.place({'store_id': 'campus-bites', 'items': [{'id': o.stores['campus-bites']['menu'][0]['id'], 'qty': 1}],
                     'target': {'x': 2, 'y': 2}})
    wait_for(o, order['id'], 'arrived')
    for _ in range(5):
        with pytest.raises(ValueError):
            o.received(order['id'], 'xxxx')
    with pytest.raises(ValueError, match='Too many'):
        o.received(order['id'], order['code'])
    assert 'locked out' in whats(o, order['id'])
    o.complete(order['id'], by='Victor')
    wait_for(o, order['id'], 'delivered')
    assert 'handed over by the team' in whats(o, order['id'])
    o.shutdown()
