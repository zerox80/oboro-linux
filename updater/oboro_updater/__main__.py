"""The updater's privileged side, started by its systemd units.

    python -m oboro_updater check [--no-sync]   list pending updates
    python -m oboro_updater refresh-own         fetch only the state of Oboro OS's own
                                                packages (emerge --sync does not)
    python -m oboro_updater apply               install them
    python -m oboro_updater apply --resume      carry on after an interruption
    python -m oboro_updater boot                housekeeping at every start
    python -m oboro_updater keep-snapshot [NAME]  make a restore point permanent
    python -m oboro_updater boot-snapshot NAME    start a restore point once
    python -m oboro_updater status              print the status as JSON
"""
from __future__ import annotations

import json
import sys

from . import overlay, service, snapshots, state


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[1] in ("-h", "--help"):
        print(__doc__, file=sys.stderr)
        return 2
    command, options = argv[1], argv[2:]
    if command == "status":
        print(json.dumps(state.load_status(), indent=1))
        return 0
    updater = service.Updater()
    try:
        if command == "check":
            status = updater.check(sync="--no-sync" not in options)
            return 0 if status["phase"] != "failed" else 1
        if command == "refresh-own":
            notes = updater.refresh_own()
            print("\n".join(notes) or f"Oboro OS's own packages: number {overlay.serial(overlay.REPO)}")
            return 1 if notes else 0
        if command == "apply":
            status = updater.apply(resume="--resume" in options)
            return 0 if status["phase"] != "failed" else 1
        if command == "boot":
            updater.boot()
            return 0
        if command == "keep-snapshot":
            print(updater.keep_snapshot(options[0] if options else None))
            return 0
        if command == "boot-snapshot" and options:
            updater.snapshots.boot_once(options[0])
            return 0
    except (service.UpdateError, snapshots.SnapshotError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
