"""Ending a program and every process it started.

A program is asked first, the way systemd asks a scope it stops: its own
processes, those whose parent is not part of the program, get SIGTERM, and
have a few seconds to close what they started and save what they have to.
Sending it to every process at once would have the main process see its
helpers die under it, which a browser, for one, takes for a crash. What is
left after that gets SIGTERM too, and what is still left after that SIGKILL,
which no process can refuse. "Force Quit" starts there.

A program's units are ended as whole cgroups at last, which also takes what
they fork meanwhile. Its loose processes, those outside its units, are not:
they share a cgroup with other things, the session bus, the shell. They are
signalled one by one, each only while it is still the process it was.
"""
from __future__ import annotations

import enum
import os
import signal
import time
from dataclasses import dataclass
from pathlib import Path

from .programs import PROC, Process, running


@dataclass(frozen=True)
class Timing:
    grace: float = 4.0      # for the program to close by itself
    rest: float = 2.0       # for what it left behind, after SIGTERM to all of it
    kill: float = 3.0       # for SIGKILL to be done
    poll: float = 0.1


class Result(enum.Enum):
    CLOSED = "closed"       # ended when asked
    FORCED = "forced"       # SIGKILL ended it
    REMAINS = "remains"     # still running: processes we may not signal, or stuck in the kernel


@dataclass(frozen=True)
class Outcome:
    result: Result
    remaining: int = 0      # processes still running
    refused: int = 0        # processes that could not be signalled


def send(pids, number: int, kill=os.kill) -> int:
    """Signals processes; returns how many may not be signalled."""
    refused = 0
    for pid in pids:
        try:
            kill(pid, number)
        except ProcessLookupError:
            pass
        except PermissionError:
            refused += 1
    return refused


def stop(units: list[Path], force: bool = False, timing: Timing = Timing(),
         proc: Path = PROC, kill=os.kill, clock=time.monotonic, sleep=time.sleep,
         loose: list[Process] = ()) -> Outcome:
    """Ends every process in these cgroups, and these loose processes. Takes
    a few seconds at most."""

    def members() -> dict:
        return running(units, proc, loose)

    def wait(seconds: float) -> dict:
        deadline = clock() + seconds
        while (left := members()) and clock() < deadline:
            sleep(timing.poll)
        return left

    if not force:
        left = members()
        if not left:
            return Outcome(Result.CLOSED)
        own = [pid for pid, process in left.items() if process.ppid not in left]
        send(own, signal.SIGTERM, kill)
        if not (left := wait(timing.grace)):
            return Outcome(Result.CLOSED)
        send(left, signal.SIGTERM, kill)
        if not (left := wait(timing.rest)):
            return Outcome(Result.CLOSED)

    # The kernel ends a whole cgroup at once, also what is forked meanwhile.
    for unit in units:
        try:
            fd = os.open(unit / "cgroup.kill", os.O_WRONLY)
        except OSError:
            continue
        try:
            os.write(fd, b"1")
        except OSError:
            pass
        finally:
            os.close(fd)
    refused = 0
    deadline = clock() + timing.kill
    while left := members():
        refused = send(left, signal.SIGKILL, kill)
        if clock() >= deadline:
            return Outcome(Result.REMAINS, len(left), refused)
        sleep(timing.poll)
    return Outcome(Result.FORCED)
