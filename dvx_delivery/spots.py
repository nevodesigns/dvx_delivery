"""Named delivery spots ("Judges' table", "Table 3"), each with a QR code to tape on it.

A customer who scans a spot's code gets that spot as their delivery location: no map
reading. Spots are saved to a file. Their coordinates are in the SLAM map frame, which
starts where the robot starts, so they stay valid across restarts as long as the robot
starts from the same marked spot on the floor.
"""
import json
import os
import random
import threading


class Spots:
    def __init__(self, path, log):
        self.path = os.path.expanduser(path)
        self.log = log
        self.lock = threading.Lock()
        self.items = []
        try:
            with open(self.path) as f:
                self.items = [s for s in json.load(f) if {'id', 'name', 'x', 'y'} <= set(s)]
            if self.items:
                self.log('Loaded %d saved spots from %s' % (len(self.items), self.path))
        except (OSError, ValueError):
            pass

    def _save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + '.tmp'
        with open(tmp, 'w') as f:
            json.dump(self.items, f, indent=1)
        os.replace(tmp, self.path)

    def list(self):
        with self.lock:
            return [dict(s) for s in self.items]

    def get(self, sid):
        with self.lock:
            for s in self.items:
                if s['id'] == sid:
                    return dict(s)
        return None

    def add(self, name, x, y):
        name = (str(name or '').strip() or 'Spot %d' % (len(self.items) + 1))[:40]
        with self.lock:
            ids = {s['id'] for s in self.items}
            sid = ''.join(random.choice('abcdefghjkmnpqrstuvwxyz23456789') for _ in range(5))
            while sid in ids:
                sid = ''.join(random.choice('abcdefghjkmnpqrstuvwxyz23456789') for _ in range(5))
            spot = {'id': sid, 'name': name, 'x': round(float(x), 3), 'y': round(float(y), 3)}
            self.items.append(spot)
            self._save()
        self.log('Spot "%s" saved at (%.2f, %.2f)' % (name, x, y))
        return spot

    def delete(self, sid):
        with self.lock:
            before = len(self.items)
            self.items = [s for s in self.items if s['id'] != sid]
            if len(self.items) == before:
                raise ValueError('No such spot')
            self._save()

    def clear(self):
        with self.lock:
            self.items = []
            self._save()
