"""Attendant — an inbox & calendar agent you can walk away from.

Usage:
  python -m attendant run [--backend fixture|gws] [--fixture-dir DIR]
                          [--run-dir DIR] [--confirm] [--max-unread N]
                          [--sweep] [--sweep-delay SECONDS]
  python -m attendant kill     # trigger the kill switch (create STOP)
  python -m attendant arm      # clear the kill switch
  python -m attendant status [--run-dir DIR]   # live status

Default backend is `fixture` (sandbox, no credentials). Real Gmail +
Calendar need ATTENDANT_BACKEND=gws and connected accounts.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from attendant import killswitch  # noqa: E402
from attendant.agent import Agent  # noqa: E402
from attendant.policy import Policy  # noqa: E402
from attendant.tools import FixtureBackend, GwsBackend, ToolBus  # noqa: E402
from attendant.trace import Trace  # noqa: E402


def load_config() -> dict:
    cfg = {"backend": os.environ.get("ATTENDANT_BACKEND", "fixture"),
           "vip_senders": [], "allowlist": []}
    path = os.path.join(os.getcwd(), "config.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            cfg.update(json.load(f))
    # Explicit env var wins over the config file (the documented
    # invocation is ATTENDANT_BACKEND=gws ... run).
    if os.environ.get("ATTENDANT_BACKEND"):
        cfg["backend"] = os.environ["ATTENDANT_BACKEND"]
    return cfg


def cmd_run(args) -> int:
    config = load_config()
    backend_name = args.backend or config["backend"]
    run_dir = args.run_dir or os.path.join(
        "traces", "run-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S"))
    trace = Trace(run_dir, verbose=True)
    policy = Policy(allowlist=config.get("allowlist", []),
                    confirm_sends=args.confirm)
    if backend_name == "gws":
        backend = GwsBackend()
    else:
        backend = FixtureBackend(
            args.fixture_dir or os.path.join(os.getcwd(), "fixtures"), run_dir)
    bus = ToolBus(backend, trace)
    agent = Agent(bus, trace, policy, config, run_dir)
    result = agent.run(max_unread=args.max_unread, sweep=args.sweep,
                       sweep_delay=args.sweep_delay)
    print(json.dumps(result, indent=2))
    print(f"trace: {trace.jsonl_path}")
    print(f"briefing: {os.path.join(run_dir, 'briefing.md')}")
    return 0 if result["state"] == "DONE" else 130


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="attendant")
    sub = ap.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run")
    run.add_argument("--backend", choices=["fixture", "gws"], default=None)
    run.add_argument("--fixture-dir", default=None)
    run.add_argument("--run-dir", default=None)
    run.add_argument("--confirm", action="store_true",
                     help="allow sends to non-allowlisted recipients this run")
    run.add_argument("--max-unread", type=int, default=10)
    run.add_argument("--sweep", action="store_true",
                     help="slow sweep mode (kill-switch demo)")
    run.add_argument("--sweep-delay", type=float, default=0.5)
    sub.add_parser("kill")
    sub.add_parser("arm")
    st = sub.add_parser("status")
    st.add_argument("--run-dir", default=None)
    args = ap.parse_args(argv)
    if args.cmd == "run":
        return cmd_run(args)
    if args.cmd == "kill":
        print("kill switch triggered:", killswitch.trigger())
        return 0
    if args.cmd == "arm":
        killswitch.clear()
        print("kill switch cleared")
        return 0
    if args.cmd == "status":
        run_dir = args.run_dir
        if not run_dir:
            traces = sorted(os.listdir("traces")) if os.path.exists("traces") else []
            run_dir = os.path.join("traces", traces[-1]) if traces else None
        if not run_dir or not os.path.exists(os.path.join(run_dir, "status.json")):
            print("no run found")
            return 1
        with open(os.path.join(run_dir, "status.json")) as f:
            print(f.read())
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
