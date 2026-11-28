"""Kill switch (safety bonus #3).

The agent checks for a stop signal BEFORE every tool call and between
every step. Sources, checked in order:
  1. env ATTENDANT_STOP=1
  2. a file named STOP in the current working directory
  3. a file named STOP in ~/.attendant/

Triggering it stops pending work and cancels outstanding tool calls —
it does not merely prevent the next action: the run loop aborts
immediately, writes a KILLED trace entry + final status, and exits 130.

CLI: `python -m attendant kill` creates the STOP file.
     `python -m attendant arm` removes it.
"""
from __future__ import annotations

import os

STOP_FILENAME = "STOP"


def stop_paths(cwd: str | None = None) -> list[str]:
    cwd = cwd or os.getcwd()
    return [
        os.path.join(cwd, STOP_FILENAME),
        os.path.join(os.path.expanduser("~"), ".attendant", STOP_FILENAME),
    ]


def is_stopped(cwd: str | None = None) -> bool:
    if os.environ.get("ATTENDANT_STOP") == "1":
        return True
    return any(os.path.exists(p) for p in stop_paths(cwd))


def trigger(cwd: str | None = None) -> str:
    path = stop_paths(cwd)[0]
    with open(path, "w", encoding="utf-8") as f:
        f.write("STOP\n")
    return path


def clear(cwd: str | None = None) -> None:
    for p in stop_paths(cwd):
        try:
            os.remove(p)
        except FileNotFoundError:
            pass


class KillSwitchTriggered(Exception):
    """Raised by the ToolBus / run loop when the stop signal is seen."""
