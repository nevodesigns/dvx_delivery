"""Settings: built-in defaults, with an optional YAML file on top."""
import copy
import json
import os

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CONFIG = os.path.join(HERE, 'data', 'dvx_delivery.yaml')
DEFAULT_STORES = os.path.join(HERE, 'data', 'stores.json')
WEB_DIR = os.path.join(HERE, 'web')


def _merge(base, extra):
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def load(path=None):
    with open(DEFAULT_CONFIG) as f:
        cfg = yaml.safe_load(f)
    if path:
        with open(os.path.expanduser(path)) as f:
            _merge(cfg, yaml.safe_load(f) or {})
    return cfg


def load_stores(cfg):
    path = cfg.get('stores_file') or DEFAULT_STORES
    with open(os.path.expanduser(path)) as f:
        return json.load(f)


def public_view(cfg):
    """The settings the customer page may see."""
    return {
        'robot_name': cfg['robot_name'],
        'app_name': cfg['app_name'],
        'currency': cfg['currency'],
        'delivery_fee': cfg['delivery_fee'],
        'rider_fee': cfg['rider_fee'],
        'speed_mps': cfg['navigation']['speed_mps'],
    }


def copy_cfg(cfg):
    return copy.deepcopy(cfg)
