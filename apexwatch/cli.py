"""apexwatch command line."""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
from pathlib import Path

from . import __version__
from .config import example_config_text, load_config
from .log import setup_logging


def cmd_run(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    setup_logging(args.log_level or cfg["general"]["log_level"], cfg["general"].get("log_file"))
    from .pipeline import Pipeline
    p = Pipeline(cfg)

    def _stop(*_):
        p.running = False
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _stop)
        except (ValueError, OSError):
            pass
    p.run_forever()
    return 0


def cmd_probe(args: argparse.Namespace) -> int:
    setup_logging(args.log_level or "INFO")
    from .probe import print_report, run_probe
    rep = run_probe(args.host, args.seconds, args.skip_stream)
    print_report(rep)
    return 0 if rep.get("suggested_config", {}).get("camera") else 1


def cmd_init(args: argparse.Namespace) -> int:
    dest = Path(args.path)
    if dest.exists() and not args.force:
        print(f"{dest} already exists (use --force to overwrite)", file=sys.stderr)
        return 1
    dest.write_text(example_config_text(), encoding="utf-8")
    print(f"wrote {dest}; edit it, then run: apexwatch run -c {dest}")
    return 0


def _notification_from_args(cfg, args) -> "Notification":
    from .notify import Notification
    n = cfg["notifications"]
    video = Path(args.file) if args.file and Path(args.file).suffix.lower() in (".mp4", ".mkv", ".avi", ".mov", ".webm") else None
    snap = Path(args.snapshot) if args.snapshot else (Path(args.file) if args.file and not video else None)
    name = cfg["general"]["name"]
    ts = time.time()
    msg = args.message or str(n.get("message", "")).format(
        name=name, datetime=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)), date=time.strftime("%Y-%m-%d"),
        time=time.strftime("%H:%M:%S"), duration=0.0, peak=0.0, event_id=args.event_id or "external")
    return Notification(title=args.title or f"Motion: {name}", message=msg, event_id=args.event_id or f"ext-{int(ts)}",
                        timestamp=ts, video=video, snapshot=snap, attach_video=bool(n.get("attach_video", True)),
                        attach_snapshot=bool(n.get("attach_snapshot", True)),
                        max_attachment_bytes=int(float(n.get("max_attachment_mb", 45)) * 1024 * 1024),
                        meta={"name": name, "source": "cli"})


def cmd_notify(args: argparse.Namespace) -> int:
    """Fan a file out to every destination - used from motion/motionEye hooks (on_movie_end %f)."""
    cfg = load_config(args.config)
    setup_logging(args.log_level or cfg["general"]["log_level"], cfg["general"].get("log_file"))
    from .notify import Dispatcher, build_destinations
    dests = build_destinations(cfg["notifications"]["destinations"])
    if not dests:
        print("no destinations configured", file=sys.stderr)
        return 1
    n = cfg["notifications"]
    d = Dispatcher(dests, int(n["retry_attempts"]), float(n["retry_backoff_seconds"]),
                   Path(n.get("queue_file") or cfg.data_dir / "notify-queue.jsonl"))
    note = _notification_from_args(cfg, args)
    results = d.dispatch_sync(note, only=args.only)
    d.shutdown()
    ok = True
    for name, success, msg in results:
        print(f"{name}: {'ok' if success else 'FAILED'} - {msg}")
        ok &= success
    return 0 if ok else 2


def cmd_test_notify(args: argparse.Namespace) -> int:
    args.file = None
    args.snapshot = None
    args.title = "apexwatch test"
    args.message = "Test notification from apexwatch. If you can read this, delivery works."
    args.event_id = "test"
    return cmd_notify(args)


def cmd_gdrive_auth(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    from .notify.gdrive import GoogleDriveDestination
    dests = [d for d in cfg["notifications"]["destinations"] if str(d.get("type")).lower() in ("gdrive", "google_drive")]
    if not dests:
        print("no gdrive destination in config", file=sys.stderr)
        return 1
    g = GoogleDriveDestination(dests[0])
    p = g.interactive_auth(args.port)
    print(f"token stored at {p}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    import requests
    cfg = load_config(args.config)
    s = cfg["server"]
    url = f"http://127.0.0.1:{s['port']}/api/status"
    auth = (s["username"], s["password"]) if s.get("username") else None
    r = requests.get(url, auth=auth, timeout=5)
    print(json.dumps(r.json(), indent=2))
    return 0


def cmd_simulate(args: argparse.Namespace) -> int:
    from .simulator.jieli_sim import main as sim_main
    sim_main(["--port", str(args.port), "--udp-dest-port", str(args.udp_port), "--fps", str(args.fps),
              "--motion-every", str(args.motion_every)])
    return 0


def cmd_version(_: argparse.Namespace) -> int:
    print(f"apexwatch {__version__}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="apexwatch", description="Security monitor for Wi-Fi action cameras")
    ap.add_argument("-c", "--config", default=os.environ.get("APEXWATCH_CONFIG", "config.yaml"))
    ap.add_argument("--log-level", default=None)
    # the same options are accepted after the sub-command too (apexwatch run -c config.yaml)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-c", "--config", default=argparse.SUPPRESS)
    common.add_argument("--log-level", default=argparse.SUPPRESS)
    _sub = ap.add_subparsers(dest="cmd", required=True)

    class _Sub:
        def add_parser(self, name, **kw):
            return _sub.add_parser(name, parents=[common], **kw)
    sub = _Sub()

    s = sub.add_parser("run", help="run the monitor (live bridge + motion recording + notifications)")
    s.set_defaults(fn=cmd_run)

    s = sub.add_parser("probe", help="discover how the camera can be reached and suggest config")
    s.add_argument("--host", default="192.168.1.1")
    s.add_argument("--seconds", type=float, default=6.0, help="how long to sample the live stream")
    s.add_argument("--skip-stream", action="store_true")
    s.set_defaults(fn=cmd_probe)

    s = sub.add_parser("init", help="write an example config.yaml")
    s.add_argument("path", nargs="?", default="config.yaml")
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_init)

    s = sub.add_parser("notify", help="send a file to all destinations (for motion/motionEye hooks)")
    s.add_argument("--file", "-f", help="video (mp4/mkv/avi) or image path")
    s.add_argument("--snapshot", help="optional jpg to attach alongside the video")
    s.add_argument("--title")
    s.add_argument("--message")
    s.add_argument("--event-id")
    s.add_argument("--only", action="append", help="only these destination names/types (repeatable)")
    s.set_defaults(fn=cmd_notify)

    s = sub.add_parser("test-notify", help="send a test message to every destination")
    s.add_argument("--only", action="append")
    s.set_defaults(fn=cmd_test_notify)

    s = sub.add_parser("gdrive-auth", help="one-time Google Drive OAuth login")
    s.add_argument("--port", type=int, default=8765)
    s.set_defaults(fn=cmd_gdrive_auth)

    s = sub.add_parser("status", help="print status of a running instance")
    s.set_defaults(fn=cmd_status)

    s = sub.add_parser("simulate", help="run a fake camera (for testing without hardware)")
    s.add_argument("--port", type=int, default=3333)
    s.add_argument("--udp-port", type=int, default=2224)
    s.add_argument("--fps", type=int, default=10)
    s.add_argument("--motion-every", type=float, default=20)
    s.set_defaults(fn=cmd_simulate)

    s = sub.add_parser("version")
    s.set_defaults(fn=cmd_version)
    return ap


def main(argv: list[str] | None = None) -> None:
    ap = build_parser()
    args = ap.parse_args(argv)
    try:
        sys.exit(args.fn(args))
    except FileNotFoundError as e:
        print(f"error: {e}\nhint: run 'apexwatch init' to create a config file", file=sys.stderr)
        sys.exit(1)
    except (ValueError, KeyError) as e:
        print(f"config error: {e}", file=sys.stderr)
        sys.exit(1)
