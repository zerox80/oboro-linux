"""What the updater is doing, kept in two files.

``/run/oboro-updater/status.json`` is the public view, world-readable and
rewritten on every step; the app only ever reads this file. It lives in /run,
so after a reboot it starts from nothing.

``/var/lib/oboro-updater/state.json`` survives a reboot. It exists while an
installation is under way and is how the updater knows, at boot, that it was
cut off and where.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

STATUS_FILE = Path("/run/oboro-updater/status.json")
STATE_FILE = Path("/var/lib/oboro-updater/state.json")
LAST_CHECK_FILE = Path("/var/lib/oboro-updater/last-check.json")
# Written when a restore point is being kept; says in which boot. Keeping twice
# in one boot would set aside the system that the first keep set aside.
KEPT_FILE = Path("/var/lib/oboro-updater/kept.json")
BOOT_ID_FILE = Path("/proc/sys/kernel/random/boot_id")
LOG_FILE = Path("/var/log/oboro-updater.log")

# The phases of an installation, in order. A phase is recorded before it
# starts, so after a power cut the recorded phase is the one to redo.
PHASES = ("snapshot", "downloading", "installing", "finishing")


def write_json(path: Path, data: dict, mode: int = 0o644) -> None:
    """Replace a file in one step, so a reader never sees half of it and a
    power cut leaves either the old or the new contents."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".new")
    with open(temporary, "w") as handle:
        json.dump(data, handle, indent=1)
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(temporary, mode)
    os.replace(temporary, path)


def read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def boot_id() -> str:
    """Tells this start of the machine from every other; empty if unknown."""
    try:
        return BOOT_ID_FILE.read_text().strip()
    except OSError:
        return ""


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def empty_status() -> dict:
    return {
        "phase": "idle",          # idle, checking, ready, the PHASES, done, failed
        "message": "",
        "progress": None,          # {"current": n, "total": n, "item": "..."}
        "updates": {"system": [], "flatpak": [], "firmware": []},
        "checked_at": None,
        "own_packages_from": None,  # the day Oboro OS's own packages were published
        "finished_at": None,
        "restart_required": False,
        "failed_packages": [],     # names of what could not be updated, shown at the end
        "notes": [],               # what the user should know about this result
        "error": None,
        "snapshot": None,
        "running_snapshot": None,  # the restore point this start came from
        "kept_snapshot": None,     # ... and set as the system for good, since this start
        "log": str(LOG_FILE),
    }


def load_status() -> dict:
    """The current status. After a reboot /run is empty; the result of the
    last check is then restored from disk so the app has something to show."""
    status = empty_status()
    saved = read_json(STATUS_FILE) or read_json(LAST_CHECK_FILE)
    status.update({k: v for k, v in saved.items() if k in status})
    return status


def pending_count(status: dict) -> int:
    """What "Install updates" would install. Firmware is only listed: this
    updater does not install it."""
    updates = status.get("updates", {})
    return sum(len(updates.get(kind, [])) for kind in ("system", "flatpak"))


def next_phase(recorded: str | None) -> str:
    """Where an interrupted installation picks up: at the phase it was in."""
    return recorded if recorded in PHASES else PHASES[0]
