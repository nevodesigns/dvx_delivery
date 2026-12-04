"""Starts and stops the robot's own software (SLAM + Nav2) from the team page.

The commands come from the config, so any robot's launch files can be used.
"""
import collections
import os
import re
import signal
import subprocess
import threading
import time

_ANSI = re.compile(r'\x1b\[[0-9;]*[A-Za-z]')


class Stack:
    def __init__(self, cfg, log):
        self.cfg = cfg
        self.log = log
        self.procs = []
        self.lines = collections.deque(maxlen=500)
        self.lock = threading.Lock()

    def running(self):
        with self.lock:
            return any(p.poll() is None for p, _ in self.procs)

    def status(self):
        with self.lock:
            return [{'cmd': cmd, 'running': p.poll() is None,
                     'exit': p.poll()} for p, cmd in self.procs]

    def _reader(self, proc, tag):
        for raw in iter(proc.stdout.readline, b''):
            line = _ANSI.sub('', raw.decode('utf-8', 'replace').rstrip())
            if line:
                self.lines.append('[%s] %s' % (tag, line))
        code = proc.wait()
        self.lines.append('[%s] exited with code %s' % (tag, code))

    def start(self):
        if self.running():
            return False, 'Already running'
        cmds = [c for c in (self.cfg.get('start') or []) if c and c.strip()]
        if not cmds:
            return False, 'No start commands in the config (stack.start)'
        setup = (self.cfg.get('setup') or '').strip()
        workdir = os.path.expanduser(self.cfg.get('workdir') or '~')
        with self.lock:
            self.procs = []
            for n, cmd in enumerate(cmds):
                full = '%s && %s' % (setup, cmd) if setup else cmd
                p = subprocess.Popen(['bash', '-c', full], cwd=workdir, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, start_new_session=True)
                self.procs.append((p, cmd))
                threading.Thread(target=self._reader, args=(p, 'cmd%d' % (n + 1)),
                                 daemon=True).start()
                self.log('Started: %s' % cmd)
        return True, 'Started %d command(s)' % len(cmds)

    def stop(self):
        with self.lock:
            procs = list(self.procs)
        if not procs:
            return True, 'Nothing running'
        # Ctrl-C first, as ros2 launch expects, then harder.
        for sig, wait in ((signal.SIGINT, 10.0), (signal.SIGTERM, 5.0), (signal.SIGKILL, 2.0)):
            alive = [p for p, _ in procs if p.poll() is None]
            if not alive:
                break
            for p in alive:
                try:
                    os.killpg(p.pid, sig)
                except ProcessLookupError:
                    pass
            t0 = time.time()
            while time.time() - t0 < wait and any(p.poll() is None for p in alive):
                time.sleep(0.2)
        self.log('Stopped the robot software')
        return True, 'Stopped'

    def tail(self, n=150):
        return list(self.lines)[-n:]
