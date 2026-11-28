"""Server configuration: YAML file (default /etc/gpibremote/server.yaml) plus command-line overrides."""

import copy
import os

import yaml

from .devicetypes import parse_seconds

APP_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DEFAULTS = {
    "listen": {"host": "0.0.0.0", "port": 9000},
    "web": {"enabled": True, "host": "0.0.0.0", "port": 8080, "root": os.path.join(APP_DIR, "web"),
            "allowed_origins": []},
    "boards": [{"board": 0, "backend": "linuxgpib"}],
    "data_dir": "/var/lib/gpibremote/data",
    "builtin_types": os.path.join(APP_DIR, "devices", "types"),
    "git": {"enabled": True},
    "locks": {"idle_timeout": "15min"},
    "log_level": "INFO",
    # A simulated board beside the real ones: an instance created on it gets an instrument
    # simulated from its type, for trying a type without hardware. null turns it off.
    "sim_board": 9,
    # Device helpers (docs/design-device-helpers.md): the sandboxed runtime and its limits.
    "helpers": {},
}

# Simulated bench used by `--backend sim` when the config names no instruments.
DEFAULT_SIM = {1: "hp.3455a", 5: "agilent.e3631a", 6: "hp.6632a", 16: "hp.8714es", 17: "hp.3456a", 22: "hp.3457a"}


def _merge(base, over):
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def load(path=None, overrides=None):
    cfg = copy.deepcopy(DEFAULTS)
    if path:
        with open(path, encoding="utf-8") as fh:
            _merge(cfg, yaml.safe_load(fh) or {})
    _merge(cfg, overrides or {})
    cfg["locks"]["idle_timeout"] = parse_seconds(cfg["locks"].get("idle_timeout"), 900.0)
    return cfg
