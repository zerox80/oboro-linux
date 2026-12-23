"""Quitting, once with processes made up in a directory, once with real ones.

Real cgroups are never touched: a unit here is a directory whose cgroup.procs
lists processes these tests started themselves.
"""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from oboro_bgapps.programs import Process
from oboro_bgapps.stop import Outcome, Result, Timing, stop

QUICK = Timing(grace=1.0, rest=1.0, kill=2.0, poll=0.02)


# --- made up: which process is signalled when -------------------------------------

class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


@pytest.fixture
def program(tmp_path):
    """A browser: its main process, a helper it started, and the helper's child."""
    proc, unit = tmp_path / "proc", tmp_path / "app-gnome-browser-100.scope"
    for pid, ppid in [(100, 1), (101, 100), (102, 101)]:
        (proc / str(pid)).mkdir(parents=True)
        (proc / str(pid) / "stat").write_text(f"{pid} (browser) S {ppid} 1 1\n")
    unit.mkdir()
    (unit / "cgroup.procs").write_text("100\n101\n102\n")
    return unit, proc


def end(proc, pid):
    (proc / str(pid) / "stat").unlink(missing_ok=True)


def test_the_program_is_asked_first_and_closes_its_helpers_itself(program):
    unit, proc = program
    sent = []

    def kill(pid, number):
        sent.append((pid, number))
        if pid == 100:                      # the browser closes, and its helpers with it
            for each in (100, 101, 102):
                end(proc, each)

    clock = Clock()
    outcome = stop([unit], timing=QUICK, proc=proc, kill=kill, clock=clock, sleep=clock.sleep)
    assert outcome == Outcome(Result.CLOSED)
    assert sent == [(100, signal.SIGTERM)]


def test_what_the_program_leaves_behind_is_asked_next(program):
    unit, proc = program
    sent = []

    def kill(pid, number):
        sent.append((pid, number))
        end(proc, pid)                      # each process ends, but only itself

    clock = Clock()
    assert stop([unit], timing=QUICK, proc=proc, kill=kill, clock=clock, sleep=clock.sleep).result is Result.CLOSED
    assert sent == [(100, signal.SIGTERM), (101, signal.SIGTERM), (102, signal.SIGTERM)]
    assert clock.now == pytest.approx(QUICK.grace, abs=QUICK.poll * 2)


def test_what_does_not_listen_is_killed(program):
    unit, proc = program
    sent = []

    def kill(pid, number):
        sent.append((pid, number))
        if number == signal.SIGKILL:
            end(proc, pid)

    clock = Clock()
    outcome = stop([unit], timing=QUICK, proc=proc, kill=kill, clock=clock, sleep=clock.sleep)
    assert outcome == Outcome(Result.FORCED)
    assert [number for _pid, number in sent] == [signal.SIGTERM] * 4 + [signal.SIGKILL] * 3


def test_force_quit_kills_at_once_and_the_whole_cgroup(program):
    unit, proc = program
    (unit / "cgroup.kill").write_text("")
    sent = []

    def kill(pid, number):
        sent.append((pid, number))
        end(proc, pid)

    clock = Clock()
    assert stop([unit], force=True, timing=QUICK, proc=proc, kill=kill, clock=clock,
                sleep=clock.sleep).result is Result.FORCED
    assert {number for _pid, number in sent} == {signal.SIGKILL}
    assert (unit / "cgroup.kill").read_text() == "1"
    assert clock.now <= QUICK.poll          # no time given to be asked


def test_processes_that_may_not_be_signalled_remain(program):
    unit, proc = program

    def kill(pid, number):
        raise PermissionError(1, "Operation not permitted")

    clock = Clock()
    outcome = stop([unit], timing=QUICK, proc=proc, kill=kill, clock=clock, sleep=clock.sleep)
    assert outcome == Outcome(Result.REMAINS, remaining=3, refused=3)
    assert clock.now == pytest.approx(QUICK.grace + QUICK.rest + QUICK.kill, abs=QUICK.poll * 3)


def test_a_program_that_has_ended_meanwhile_is_closed(program):
    unit, proc = program
    for pid in (100, 101, 102):
        end(proc, pid)
    assert stop([unit], timing=QUICK, proc=proc, kill=None) == Outcome(Result.CLOSED)


@pytest.fixture
def loose(tmp_path):
    """A program the session bus started: one process in the bus's cgroup,
    with the bus beside it."""
    proc, bus = tmp_path / "proc", tmp_path / "dbus.service"
    for pid, ppid, name in [(1712, 1, "dbus-daemon"), (500, 1, "editor")]:
        (proc / str(pid)).mkdir(parents=True)
        (proc / str(pid) / "stat").write_text(f"{pid} ({name}) S {ppid} " + "0 " * 17 + "777\n")
    bus.mkdir()
    (bus / "cgroup.procs").write_text("1712\n500\n")
    (bus / "cgroup.kill").write_text("")
    return proc, bus


def test_a_loose_process_is_ended_alone_never_its_cgroup(loose):
    proc, bus = loose
    sent = []

    def kill(pid, number):
        sent.append((pid, number))
        if number == signal.SIGKILL:
            end(proc, pid)

    clock = Clock()
    outcome = stop([], timing=QUICK, proc=proc, kill=kill, clock=clock, sleep=clock.sleep,
                   loose=[Process(500, 1, "editor", 777)])
    assert outcome == Outcome(Result.FORCED)
    assert {pid for pid, _number in sent} == {500}
    assert (bus / "cgroup.kill").read_text() == ""


def test_a_pid_that_another_process_got_meanwhile_is_left_alone(loose):
    proc, _bus = loose
    sent = []
    clock = Clock()
    outcome = stop([], timing=QUICK, proc=proc, kill=lambda *a: sent.append(a), clock=clock,
                   sleep=clock.sleep, loose=[Process(500, 1, "editor", 111)])
    assert outcome == Outcome(Result.CLOSED)
    assert sent == []


# --- real processes ---------------------------------------------------------------

def children_of(pid):
    found = []
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                stat = (entry / "stat").read_text()
            except OSError:
                continue
            if int(stat.rpartition(")")[2].split()[1]) == pid:
                found.append(int(entry.name))
    return found


@pytest.fixture
def started(tmp_path):
    """Starts a process with its children in a made-up unit; kills whatever
    is left of them afterwards."""
    pids = []

    def start(script, children=0, ready=False):
        process = subprocess.Popen(script, shell=isinstance(script, str),
                                   stdout=subprocess.PIPE if ready else None, text=True)
        if ready:
            assert process.stdout.readline() == "ready\n"      # its handler is in place
        deadline = time.monotonic() + 5
        while len(kids := children_of(process.pid)) < children and time.monotonic() < deadline:
            time.sleep(0.02)
        assert len(kids) >= children
        pids.extend([process.pid, *kids])
        unit = tmp_path / f"app-test-{process.pid}.scope"
        unit.mkdir()
        (unit / "cgroup.procs").write_text("".join(f"{pid}\n" for pid in pids))
        return unit, process

    yield start
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def alive(pid):
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0]
    except OSError:
        return False
    return state != "Z"


def test_a_real_program_and_its_children_are_closed(started):
    unit, shell = started("sleep 60 & sleep 60 & wait", children=2)
    pids = [int(pid) for pid in (unit / "cgroup.procs").read_text().split()]
    assert stop([unit], timing=QUICK).result is Result.CLOSED
    assert not any(alive(pid) for pid in pids)
    shell.wait(timeout=5)


def test_a_real_program_that_ignores_sigterm_is_killed(started):
    unit, process = started([sys.executable, "-c",
                             "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                             "print('ready', flush=True); time.sleep(60)"], ready=True)
    assert stop([unit], timing=QUICK).result is Result.FORCED
    assert process.wait(timeout=5) == -signal.SIGKILL


def test_a_real_loose_process_is_ended(started):
    from oboro_bgapps.programs import read_process
    unit, shell = started("sleep 60 & wait", children=1)
    child = int((unit / "cgroup.procs").read_text().split()[1])
    loose = [read_process(shell.pid), read_process(child)]
    assert stop([], timing=QUICK, loose=loose).result is Result.CLOSED
    assert not alive(shell.pid) and not alive(child)
    shell.wait(timeout=5)


def test_force_quit_gives_a_real_program_no_time(started, tmp_path):
    marker = tmp_path / "asked"
    unit, process = started([sys.executable, "-c",
                             "import signal, sys, time\n"
                             f"signal.signal(signal.SIGTERM, lambda *a: (open({str(marker)!r}, 'w'), sys.exit(0)))\n"
                             "print('ready', flush=True); time.sleep(60)"], ready=True)
    assert stop([unit], force=True, timing=QUICK).result is Result.FORCED
    assert process.wait(timeout=5) == -signal.SIGKILL
    assert not marker.exists()
