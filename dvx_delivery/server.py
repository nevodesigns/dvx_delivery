"""DVX Delivery: the web app and its link to the robot.

    ros2 run dvx_delivery server                 # real robot (ROS 2 sourced)
    ros2 run dvx_delivery server --sim           # simulated robot
    python3 -m dvx_delivery --sim                # same, from the source folder

Customer page: http://<this computer's IP>:8000/
Team page:     http://<this computer's IP>:8000/team
Store page:    http://<this computer's IP>:8000/store
"""
import argparse
import collections
import hmac
import io
import json
import math
import mimetypes
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import config as config_mod
from .orders import Orders
from .spots import Spots
from .stack import Stack


class App:
    def __init__(self, cfg):
        self.cfg = cfg
        self.logs = collections.deque(maxlen=300)
        self.stores = config_mod.load_stores(cfg)
        backend = cfg['backend']
        if backend == 'sim':
            from .driver_sim import SimDriver
            self.driver = SimDriver(cfg['sim'], log=self.log)
        else:
            try:
                from .driver_ros import RosDriver
            except ImportError as e:
                sys.exit('Could not load ROS 2 (%s).\nSource your ROS 2 setup first, '
                         'or run with --sim to try the app without a robot.' % e)
            self.driver = RosDriver(cfg['ros'], log=self.log)
        self.orders = Orders(self.driver, cfg, self.stores, self.log)
        self.stack = Stack(cfg['stack'], self.log)
        self.spots = Spots(os.path.join(cfg['maps_dir'], 'spots.json'), self.log)
        self.port = cfg['http']['port']
        self.log('DVX Delivery started with the %s robot' % backend)

    def log(self, msg):
        line = '%s  %s' % (time.strftime('%H:%M:%S'), msg)
        self.logs.append(line)
        print(line, flush=True)

    def urls(self):
        now = time.time()
        if getattr(self, '_urls', None) and now - self._urls[0] < 15:
            return self._urls[1]
        self._urls = (now, self._find_urls())
        return self._urls[1]

    def _find_urls(self):
        """This computer's addresses that phones can reach: Wi-Fi first, then wired. Virtual
        machine, container and VPN networks are left out (phones cannot reach them)."""
        ips = []
        skip = ('lo', 'virbr', 'docker', 'br-', 'veth', 'tun', 'tap', 'wg', 'zt', 'tailscale')
        try:
            out = subprocess.run(['ip', '-4', '-o', 'addr', 'show'], capture_output=True,
                                 text=True, timeout=2)
            found = []
            for line in out.stdout.splitlines():
                parts = line.split()
                if len(parts) < 4 or parts[2] != 'inet':
                    continue
                dev, ip = parts[1], parts[3].split('/')[0]
                if dev.startswith(skip):
                    continue
                found.append((0 if dev.startswith('wl') else 1, ip))
            ips = [ip for _, ip in sorted(found)]
        except Exception:
            pass
        if not ips:
            try:
                out = subprocess.run(['hostname', '-I'], capture_output=True, text=True, timeout=2)
                ips = [ip for ip in out.stdout.split() if ':' not in ip]
            except Exception:
                pass
        if not ips:
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.connect(('10.255.255.255', 1))
                ips = [s.getsockname()[0]]
                s.close()
            except Exception:
                ips = ['127.0.0.1']
        return ['http://%s:%d/' % (ip, self.port) for ip in ips]

    def robot_view(self):
        pose = self.driver.pose()
        gm = self.driver.map()
        return {
            'pose': None if pose is None else [round(pose[0], 3), round(pose[1], 3),
                                               round(pose[2], 3)],
            'map_version': gm.version if gm else 0,
            'path': self.driver.path(),
        }

    def public_state(self):
        snap = self.orders.snapshot()
        robot = self.robot_view()
        if robot['pose'] is None:
            availability = 'offline'
        elif snap['held']:
            availability = 'paused'
        elif snap['robot_order'] or snap['queue_length']:
            availability = 'busy'
        else:
            availability = 'available'
        shift = snap['shift']
        battery = self.orders.battery_state()
        if availability == 'available' and battery['low']:
            availability = 'charging'
        return {
            'robot': robot,
            'availability': availability,
            'shift': shift,
            'closed_stores': [s['id'] for s in self.stores
                              if shift == 'night' and not s.get('on_campus', True)],
            'locked': snap['locked'],
            'open': snap['open'],
            'queue_length': snap['queue_length'],
            'home': snap['home'],
            'store': snap['store'],
            'spots': self.spots.list(),
            'app_url': self.urls()[0],
        }

    def team_state(self):
        st = self.orders.snapshot(team=True)
        st['robot'] = self.robot_view()
        st['health'] = self.driver.health()
        st['stack'] = {'running': self.stack.running(), 'procs': self.stack.status()}
        st['log'] = list(self.logs)[-80:]
        st['stack_log'] = self.stack.tail(120)
        st['urls'] = self.urls()
        st['teleop'] = self.cfg['teleop']
        st['teleop_allowed'] = self.orders.teleop_allowed()
        st['spots'] = self.spots.list()
        st['battery'] = self.orders.battery_state()
        st['partners'] = [p.get('name') for p in (self.cfg.get('partners') or [])]
        return st

    def resolve_drop(self, drop):
        """A delivery target from {'spot': id or name} or {'x', 'y', 'label'}."""
        drop = drop or {}
        if drop.get('spot'):
            key = str(drop['spot']).strip()
            sp = self.spots.get(key) or next(
                (s for s in self.spots.list() if s['name'].lower() == key.lower()), None)
            if sp is None:
                raise ValueError('Unknown spot "%s". Known spots: %s' % (
                    key, ', '.join(s['name'] for s in self.spots.list()) or 'none yet'))
            return {'x': sp['x'], 'y': sp['y'], 'label': sp['name']}
        return drop

    def partner_for(self, key):
        for p in self.cfg.get('partners') or []:
            k = str(p.get('key') or '')
            if k and key and hmac.compare_digest(k, key):
                return p
        return None

    def track_url(self, oid):
        return self.urls()[0] + '#/track/' + oid

    def team_action(self, action, body):
        o = self.orders
        if action == 'start':
            return self.stack.start()
        if action == 'stop_stack':
            return self.stack.stop()
        if action == 'hold':
            o.set_hold(bool(body.get('on', True)))
            return True, 'Holding' if body.get('on', True) else 'Resumed'
        if action == 'teleop':
            if not o.teleop_allowed():
                return False, 'The robot is busy. Press STOP first to drive by hand.'
            t = self.cfg['teleop']
            v = max(-1.0, min(1.0, float(body.get('v', 0)))) * float(t['max_linear'])
            w = max(-1.0, min(1.0, float(body.get('w', 0)))) * float(t['max_angular'])
            self.driver.teleop(v, w)
            return True, ''
        if action == 'home_here':
            o.set_home_here()
            return True, 'Home set'
        if action == 'store_here':
            o.set_store_here()
            return True, 'Store spot set'
        if action == 'clear_store':
            o.clear_store()
            return True, 'Store spot cleared'
        if action == 'send_home':
            o.send_home()
            return True, 'Going home'
        if action == 'goto':
            o.goto(float(body['x']), float(body['y']))
            return True, 'Going there'
        if action == 'cancel_goto':
            with o.lock:
                o.manual_goal = None
            return True, 'Canceled'
        if action == 'open':
            o.set_open(bool(body.get('open')))
            return True, 'Open' if body.get('open') else 'Closed'
        if action == 'mode':
            o.set_mode(body.get('mode'))
            return True, 'Mode: %s' % body.get('mode')
        if action == 'save_map':
            d = os.path.expanduser(self.cfg['maps_dir'])
            os.makedirs(d, exist_ok=True)
            path = os.path.join(d, time.strftime('map_%Y%m%d_%H%M%S'))
            return self.driver.save_map(path)
        if action == 'spot_add':
            if body.get('x') is not None and body.get('y') is not None:
                x, y = float(body['x']), float(body['y'])
            else:
                p = self.driver.pose()
                if p is None:
                    return False, 'Robot position unknown'
                x, y = p[0], p[1]
            spot = self.spots.add(body.get('name'), x, y)
            return True, 'Saved "%s"' % spot['name']
        if action == 'spot_delete':
            self.spots.delete(body.get('id'))
            return True, 'Spot deleted'
        if action == 'retarget':
            o.retarget(body.get('id'), float(body['x']), float(body['y']),
                       by=str(body.get('by') or 'team')[:40])
            return True, 'New destination set'
        if action == 'complete':
            o.complete(body.get('id'), by=str(body.get('by') or 'team')[:40])
            return True, 'Completed'
        if action == 'shift':
            o.set_shift(body.get('setting'))
            return True, 'Shift: %s' % body.get('setting')
        if action == 'gate_order':
            # A rider (or anyone at the gate) hands in a parcel for someone inside.
            by = (str(body.get('by') or '').strip() or 'gate')[:40]
            data = {'name': body.get('name'), 'description': body.get('description'),
                    'target': self.resolve_drop(body.get('drop')),
                    'store_name': (str(body.get('from') or '').strip() or 'Rider at the gate')[:60],
                    'store_id': 'gate'}
            order = o.place_external('gate', by, data)
            order['track_url'] = self.track_url(order['id'])
            return True, order
        if action == 'cancel':
            o.cancel(body.get('id'), by='team')
            return True, 'Canceled'
        if action == 'loaded':
            o.loaded(body.get('id'), by=str(body.get('by') or 'store')[:40])
            return True, 'Sent'
        return False, 'Unknown action'

    def shutdown(self):
        self.orders.shutdown()
        if self.stack.running():
            self.stack.stop()
        self.driver.shutdown()


def qr_svg(text):
    """An SVG QR code if the optional 'qrcode' module is installed, else None."""
    try:
        import qrcode
        import qrcode.image.svg
    except ImportError:
        return None
    img = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathFillImage, box_size=10, border=2)
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue()


def make_handler(app):
    web = config_mod.WEB_DIR
    pages = {'/': 'index.html', '/team': 'team.html', '/store': 'store.html',
             '/gate': 'gate.html', '/desk': 'desk.html'}

    class Handler(BaseHTTPRequestHandler):
        server_version = 'DVXDelivery/1.0'

        def log_message(self, fmt, *args):
            pass

        # ---- helpers
        def _send(self, code, body, ctype='application/json'):
            if isinstance(body, (dict, list)):
                body = json.dumps(body, allow_nan=False, default=_json_default).encode('utf-8')
            elif isinstance(body, str):
                body = body.encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code=200):
            self._send(code, _clean(obj))

        def _error(self, msg, code=400):
            self._send(code, {'ok': False, 'error': msg})

        def _body(self):
            n = int(self.headers.get('Content-Length') or 0)
            if n <= 0:
                return {}
            if n > 100000:
                raise ValueError('Request too large')
            data = json.loads(self.rfile.read(n).decode('utf-8') or '{}')
            if not isinstance(data, dict):
                raise ValueError('Expected a JSON object')
            return data

        def _team_ok(self):
            pin = self.headers.get('X-Team-Pin', '')
            if pin != str(app.cfg['team_pin']):
                self._error('Wrong team PIN', 403)
                return False
            return True

        def _partner(self):
            p = app.partner_for(self.headers.get('X-Partner-Key', ''))
            if p is None:
                self._error('Unknown partner key', 403)
            return p

        def _static(self, rel):
            path = os.path.normpath(os.path.join(web, rel))
            if not path.startswith(web + os.sep) or not os.path.isfile(path):
                self._error('Not found', 404)
                return
            ctype = mimetypes.guess_type(path)[0] or 'application/octet-stream'
            if ctype.startswith('text/') or ctype in ('application/javascript',):
                ctype += '; charset=utf-8'
            with open(path, 'rb') as f:
                self._send(200, f.read(), ctype)

        # ---- routes
        def do_GET(self):
            url = urlparse(self.path)
            p = url.path
            try:
                if p in pages:
                    return self._static(pages[p])
                if p.startswith('/static/'):
                    return self._static(p[len('/static/'):])
                if p == '/api/config':
                    return self._json({'config': config_mod.public_view(app.cfg),
                                       'stores': app.stores})
                if p == '/api/public':
                    return self._json(app.public_state())
                if p == '/api/map':
                    gm = app.driver.map()
                    return self._json(gm.to_json() if gm else {'version': 0})
                if p.startswith('/api/orders/'):
                    o = app.orders.public(p.split('/')[3])
                    if o is None:
                        return self._error('Order not found', 404)
                    return self._json(o)
                if p.startswith('/api/partner/orders/'):
                    partner = self._partner()
                    if partner is None:
                        return
                    o = app.orders.public(p.split('/')[4])
                    if o is None or o.get('source') != 'partner' or o.get('store_name') != partner['name']:
                        return self._error('Order not found', 404)
                    keep = ('id', 'ref', 'status', 'status_text', 'note', 'eta', 'distance', 'events',
                            'target', 'created')
                    return self._json({k: o.get(k) for k in keep})
                if p == '/api/team/state':
                    if self._team_ok():
                        self._json(app.team_state())
                    return
                if p == '/spots/print':
                    return self._static('spots.html')
                if p == '/api/spots':
                    return self._json(app.spots.list())
                if p == '/api/qr.svg' or p == '/api/team/qr.svg':
                    text = parse_qs(url.query).get('text', [''])[0][:300]
                    svg = qr_svg(text) if text else None
                    if svg is None:
                        return self._error('QR codes need the python3 qrcode module', 404)
                    return self._send(200, svg, 'image/svg+xml')
                return self._error('Not found', 404)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:
                app.log('GET %s failed: %s' % (p, e))
                self._error(str(e), 500)

        def do_POST(self):
            p = urlparse(self.path).path
            try:
                body = self._body()
                if p == '/api/orders':
                    return self._json({'ok': True, 'order': app.orders.place(body)})
                if p.startswith('/api/orders/'):
                    parts = p.split('/')
                    if len(parts) != 5:
                        return self._error('Not found', 404)
                    oid, action = parts[3], parts[4]
                    if action == 'received':
                        app.orders.received(oid, body.get('code', ''))
                        return self._json({'ok': True})
                    if action == 'cancel':
                        app.orders.cancel(oid)
                        return self._json({'ok': True})
                    return self._error('Not found', 404)
                if p == '/api/partner/orders':
                    partner = self._partner()
                    if partner is None:
                        return
                    data = {'name': body.get('customer_name') or body.get('name'),
                            'items': body.get('items'), 'description': body.get('description'),
                            'target': app.resolve_drop(body.get('drop')),
                            'ref': body.get('ref'), 'store_name': partner['name'],
                            'store_id': 'partner', 'on_campus': bool(partner.get('on_campus'))}
                    o = app.orders.place_external('partner', partner['name'], data)
                    return self._json({'ok': True, 'order': {
                        'id': o['id'], 'ref': o['ref'], 'code': o['code'], 'status': o['status'],
                        'status_text': o['status_text'], 'track_url': app.track_url(o['id'])}})
                if p.startswith('/api/team/'):
                    if not self._team_ok():
                        return
                    ok, msg = app.team_action(p[len('/api/team/'):], body)
                    if isinstance(msg, dict):
                        return self._json({'ok': True, 'order': msg})
                    return self._json({'ok': ok, 'message': msg, 'error': '' if ok else msg},
                                      200 if ok else 400)
                return self._error('Not found', 404)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except (ValueError, KeyError, TypeError) as e:
                self._error(str(e) or 'Bad request')
            except Exception as e:
                app.log('POST %s failed: %s' % (p, e))
                self._error(str(e), 500)

    return Handler


def _clean(obj):
    """Replace NaN and infinity (from ROS feedback) with None so the JSON is valid."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean(v) for v in obj]
    return obj


def _json_default(o):
    return str(o)


def main(argv=None):
    ap = argparse.ArgumentParser(description='DVX Delivery web app')
    ap.add_argument('--config', help='YAML file with your settings (merged over the defaults)')
    ap.add_argument('--sim', action='store_true', help='use the simulated robot (no ROS)')
    ap.add_argument('--port', type=int, help='web port (default 8000)')
    # ros2 run / ros2 launch add their own arguments after --ros-args: ignore them.
    args, _ = ap.parse_known_args(argv)

    cfg = config_mod.load(args.config)
    if args.sim:
        cfg['backend'] = 'sim'
    if args.port:
        cfg['http']['port'] = args.port

    # Claim the port first, so a busy port fails cleanly before ROS starts.
    try:
        server = ThreadingHTTPServer((cfg['http']['host'], cfg['http']['port']), None)
    except OSError as e:
        sys.exit('Cannot use port %d (%s). Is DVX Delivery already running? '
                 'Use --port to pick another.' % (cfg['http']['port'], e.strerror))
    server.daemon_threads = True
    app = App(cfg)
    server.RequestHandlerClass = make_handler(app)

    def stop(*_):
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)

    for u in app.urls():
        app.log('Customer app: %s   Team: %steam   Gate: %sgate   Desk: %sdesk' % (u, u, u, u))
    app.log('Team PIN: %s' % cfg['team_pin'])
    try:
        server.serve_forever(poll_interval=0.3)
    finally:
        app.log('Shutting down')
        app.shutdown()


if __name__ == '__main__':
    main()
