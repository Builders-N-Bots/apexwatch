"""Configuration loading.

The config is a YAML file (see config.example.yaml).  Any string value of the
form ``${ENV_NAME}`` or ``${ENV_NAME:-default}`` is expanded from the
environment so secrets (bot tokens, SMTP passwords, ...) can stay out of the
file.
"""
from __future__ import annotations

import copy
import os
import re
from pathlib import Path
from typing import Any

import yaml

_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
_missing_env: set[str] = set()   # names referenced in the config but not set (reported by validate)

DEFAULTS: dict[str, Any] = {
    "general": {
        "name": "apexcam",
        "log_level": "INFO",
        "log_file": None,
        "data_dir": "./recordings",
        "timezone": None,
    },
    "camera": {
        # jieli_ctp | ffmpeg | mjpeg_http
        "type": "jieli_ctp",
        "host": "192.168.1.1",
        "ctp_port": 3333,
        "udp_port": 2224,
        "transport": "udp",            # udp | tcp
        "width": 1280,
        "height": 720,
        "fps": 25,
        "format": 0,                   # 0 = JPEG stream (what we parse), 1 = H.264 (not supported here)
        "keepalive_seconds": 10,
        "stale_seconds": 5,
        "reconnect_min_seconds": 2,
        "reconnect_max_seconds": 30,
        # ffmpeg source (rtsp:// http:// /dev/videoN  dshow/v4l2)
        "url": None,
        "ffmpeg_input_args": [],
        "ffmpeg_fps": 10,
        "ffmpeg_scale": None,
    },
    "wifi": {
        "auto_connect": False,
        "ssid": None,
        "password": "12345678",
        "interface": None,
        "check_interval_seconds": 15,
    },
    "detection": {
        "enabled": True,
        "analysis_width": 320,
        "sensitivity": 25,            # pixel delta (0-255) that counts as changed
        "min_changed_percent": 1.5,   # % of analysed pixels that must change
        "min_frames": 2,              # consecutive motion frames needed to start an event
        "background_seconds": 2.0,    # background adaptation time constant
        "frame_skip": 0,              # analyse every (n+1)-th frame
        "zones": [],                  # list of {x,y,w,h, mode: include|exclude} in percent
        "schedule": [],               # list of {days: [mon..sun], start: "22:00", end: "06:00"} empty = always
        "armed": True,
    },
    "recording": {
        "enabled": True,
        "mode": "event",             # event | fixed
        "pre_roll_seconds": 5,
        "post_roll_seconds": 10,
        "fixed_seconds": 30,
        "max_clip_seconds": 120,
        "min_clip_seconds": 2,
        "cooldown_seconds": 5,
        "container": "mp4",          # mp4 | mkv | avi
        "encode": "h264",            # h264 | copy  (copy keeps MJPEG, zero CPU; avi fallback without ffmpeg)
        "h264_crf": 23,
        "h264_preset": "veryfast",
        "snapshot": True,
        "filename": "{name}_{date}_{time}",
        "retention_days": 14,
        "retention_max_gb": None,
    },
    "notifications": {
        "attach_video": True,
        "attach_snapshot": True,
        "max_attachment_mb": 45,
        "retry_attempts": 5,
        "retry_backoff_seconds": 10,
        "queue_file": None,          # defaults to <data_dir>/notify-queue.jsonl
        "message": "Motion detected on {name} at {datetime} (clip {duration:.0f}s)",
        "destinations": [],
    },
    "server": {
        "enabled": True,
        "bind": "0.0.0.0",
        "port": 8080,
        "username": None,
        "password": None,
        "stream_fps": 0,            # 0 = pass-through
        "stream_quality": 0,        # 0 = pass-through jpeg, else re-encode quality
    },
    "rtsp_publish": {
        "enabled": False,
        "url": "rtsp://127.0.0.1:8554/apexcam",
        "fps": 15,
    },
}


def _expand_env(value: Any) -> Any:
    if isinstance(value, str):
        def repl(m: re.Match) -> str:
            name, default = m.group(1), m.group(2)
            v = os.environ.get(name)
            if v is None:
                if default is not None:
                    return default
                _missing_env.add(name)
                return ""
            return v
        return _ENV_RE.sub(repl, value)
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    return value


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


class Config(dict):
    """dict with attribute-style access for the top-level sections."""

    path: Path | None = None

    def __getattr__(self, item: str) -> Any:
        try:
            return self[item]
        except KeyError as e:
            raise AttributeError(item) from e

    @property
    def data_dir(self) -> Path:
        p = Path(self["general"]["data_dir"]).expanduser()
        p.mkdir(parents=True, exist_ok=True)
        return p


def load_config(path: str | os.PathLike | None) -> Config:
    raw: dict = {}
    p: Path | None = None
    if path:
        p = Path(path).expanduser()
        if not p.exists():
            raise FileNotFoundError(f"config file not found: {p}")
        with open(p, "r", encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
    cfg = Config(_merge(DEFAULTS, _expand_env(raw)))
    cfg.path = p
    validate(cfg)
    return cfg


def validate(cfg: Config) -> None:
    cam = cfg["camera"]
    if cam["type"] not in ("jieli_ctp", "ffmpeg", "mjpeg_http"):
        raise ValueError(f"camera.type must be jieli_ctp, ffmpeg or mjpeg_http (got {cam['type']})")
    if cam["type"] in ("ffmpeg", "mjpeg_http") and not cam.get("url"):
        raise ValueError(f"camera.url is required for camera.type={cam['type']}")
    rec = cfg["recording"]
    if rec["mode"] not in ("event", "fixed"):
        raise ValueError("recording.mode must be event or fixed")
    if rec["container"] not in ("mp4", "mkv", "avi"):
        raise ValueError("recording.container must be mp4, mkv or avi")
    for i, d in enumerate(cfg["notifications"]["destinations"]):
        if "type" not in d:
            raise ValueError(f"notifications.destinations[{i}] is missing 'type'")
    if _missing_env:
        import logging
        logging.getLogger(__name__).debug("unset environment variables referenced in config: %s",
                                          ", ".join(sorted(_missing_env)))


def example_config_text() -> str:
    here = Path(__file__).resolve().parent.parent / "config.example.yaml"
    if here.exists():
        return here.read_text(encoding="utf-8")
    return yaml.safe_dump(DEFAULTS, sort_keys=False)
