"""The programs the user runs, as systemd keeps them apart.

GNOME Shell starts every application in a scope of its own in the user's
``app.slice``, named after the application (``app-gnome-<id>-<pid>.scope``).
Flatpak does the same for each sandbox (``app-flatpak-<id>-<instance>.scope``),
Chromium and Electron move their main process into one more
(``app-<id>-<pid>.scope``, the dashes of the id left as they are), and
systemd starts what is autostarted as ``app-<id>@autostart.service``. A scope
holds every process the application started, also those it leaves running
when its window is closed, and nothing else. So a program here is every such
unit with the same application id, and quitting it ends every process in them.

Not every program gets a scope. An application the session bus starts, as
GNOME starts Files, Settings or Text Editor (``--gapplication-service``), runs
where dbus-daemon runs, among the bus's own services; GNOME Software runs as
a service of its own. Such a program is known by the D-Bus name it holds,
which is its application id. And a process a program started may sit outside
its scope, as Electron's helpers do when they are forked before the program
has moved into it; it belongs to the program by its parent. Those processes
are a program's loose ones: quitting signals them one by one, never their
cgroup, which holds other things.

The desktop's own services (session.slice, the shell, D-Bus services without
an application behind them) are not programs and are not listed.
"""
from __future__ import annotations

import os
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

CGROUP_ROOT = Path("/sys/fs/cgroup")
PROC = Path("/proc")

# The launchers that put their name in front of the application id
# (systemd.io/DESKTOP_ENVIRONMENTS).
LAUNCHERS = ("gnome", "flatpak", "kde", "glib")

SCOPE = re.compile(r"app-(?P<rest>.+)-[^-]+\.scope")
SERVICE = re.compile(r"app-(?P<rest>[^@]+?)(?:@[^@]*)?\.service")
# dbus-broker starts a D-Bus activated application as such a service.
DBUS_SERVICE = re.compile(r"dbus-:[0-9.]+-(?P<rest>[^@]+?)(?:@[^@]*)?\.service")


@dataclass(frozen=True)
class Entry:
    """What the application's desktop entry says about it."""
    name: str
    icon: object = None             # whatever the window shows it with
    desktop_part: bool = False      # started by the session as a part of the desktop
    shown: bool = True              # in the list of applications, not hidden (NoDisplay)


@dataclass(frozen=True)
class Process:
    pid: int
    ppid: int
    name: str
    start: int = 0                  # clock ticks after boot: a pid is used again, this is not


@dataclass
class Unit:
    name: str
    path: Path


@dataclass
class Program:
    app_id: str
    entry: Entry | None
    units: list[Unit] = field(default_factory=list)
    processes: list[Process] = field(default_factory=list)      # all, also the loose ones
    loose: list[Process] = field(default_factory=list)          # those outside its units
    memory: int = 0                 # bytes that quitting gives back (read_memory)
    cpu_usec: int = 0               # CPU time used so far

    @property
    def name(self) -> str:
        return self.entry.name if self.entry else fallback_name(self.app_id)

    def process_names(self) -> list[tuple[str, int]]:
        """Which processes run, the most frequent first."""
        counts = Counter(process.name for process in self.processes)
        return sorted(counts.items(), key=lambda item: (-item[1], item[0].lower()))


Lookup = Callable[[str], "Entry | None"]


def unescape(text: str) -> str:
    """systemd's ``\\xNN`` escapes in a unit name, as the bytes they stand for."""
    out = bytearray()
    i = 0
    while i < len(text):
        if text.startswith("\\x", i) and re.fullmatch(r"[0-9a-fA-F]{2}", text[i + 2:i + 4]):
            out.append(int(text[i + 2:i + 4], 16))
            i += 4
        else:
            out += text[i].encode()
            i += 1
    return out.decode("utf-8", "replace")


def candidates(unit: str) -> tuple[list[str], bool] | None:
    """The application ids a unit in app.slice may stand for, the likeliest
    first, and whether it counts only with a desktop entry. None for a unit
    that is not an application's."""
    needs_entry = False
    if match := SCOPE.fullmatch(unit) or SERVICE.fullmatch(unit):
        rest = match["rest"]
    elif match := DBUS_SERVICE.fullmatch(unit):
        rest, needs_entry = match["rest"], True
    else:
        return None
    found = []
    launcher, dash, after = rest.partition("-")
    if dash and after and launcher in LAUNCHERS:
        found.append(unescape(after))
    found.append(unescape(rest))
    return found, needs_entry


def resolve(unit: str, lookup: Lookup) -> tuple[str, Entry | None] | None:
    """The application id of a unit and its desktop entry, if it has one."""
    found = candidates(unit)
    if found is None:
        return None
    ids, needs_entry = found
    for app_id in ids:
        if (entry := lookup(app_id)) is not None:
            return app_id, entry
    return None if needs_entry else (ids[0], None)


def fallback_name(app_id: str) -> str:
    """A name for a program without a desktop entry: the last part of a
    reverse-DNS id, or the id as it is."""
    parts = [part for part in app_id.split(".") if part]
    if len(parts) >= 3:
        return parts[-1]
    return app_id


def read_process(pid: int, proc: Path = PROC) -> Process | None:
    """A process that is running; None for one that is gone or a zombie,
    which nothing can end any more."""
    try:
        stat = (proc / str(pid) / "stat").read_text()
    except OSError:
        return None
    # "pid (name) state ppid ...": the name may hold spaces and brackets.
    left, _, right = stat.rpartition(")")
    fields = right.split()
    if len(fields) < 2 or fields[0] == "Z":
        return None
    try:
        start = int(fields[19]) if len(fields) > 19 else 0
        return Process(pid, int(fields[1]), left.partition("(")[2], start)
    except ValueError:
        return None


def still_running(process: Process, proc: Path = PROC) -> bool:
    """Whether this very process runs, not another that got its pid since."""
    now = read_process(process.pid, proc)
    return now is not None and now.start == process.start


def unit_pids(path: Path) -> list[int]:
    """Every process id in a cgroup and the cgroups below it."""
    pids = []
    for directory, _subdirs, files in os.walk(path):
        if "cgroup.procs" in files:
            try:
                text = Path(directory, "cgroup.procs").read_text()
            except OSError:
                continue
            pids += [int(line) for line in text.split() if line.isdigit()]
    return pids


def running(paths: list[Path], proc: Path = PROC, loose: list[Process] = ()) -> dict[int, Process]:
    """The processes that run in these cgroups, and those of the loose ones
    that still do."""
    found = {}
    for path in paths:
        for pid in unit_pids(path):
            if pid not in found and (process := read_process(pid, proc)) is not None:
                found[pid] = process
    for process in loose:
        if process.pid not in found and still_running(process, proc):
            found[process.pid] = process
    return found


def read_number(path: Path) -> int:
    try:
        return int(path.read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return 0


def read_memory(path: Path) -> int:
    """The memory a cgroup holds that quitting gives back: its own pages,
    shared memory and what the kernel keeps for it. memory.current counts the
    cache of the files it read too, which stays when it ends and goes anyway
    when memory is needed (for a program that read a lot, gigabytes)."""
    stat = {}
    try:
        for line in (path / "memory.stat").read_text().splitlines():
            key, _, value = line.partition(" ")
            if value.isdigit():
                stat[key] = int(value)
    except OSError:
        pass
    if "anon" not in stat:
        return read_number(path / "memory.current")
    kernel = stat.get("kernel")
    if kernel is None:              # before Linux 5.18
        kernel = sum(stat.get(key, 0) for key in ("slab", "kernel_stack", "pagetables", "sock"))
    return stat["anon"] + stat.get("shmem", 0) + kernel


def process_memory(pid: int, proc: Path = PROC) -> int:
    """What read_memory counts, for one process: its own pages and shared
    memory (the kernel's part is not told per process)."""
    total = 0
    try:
        for line in (proc / str(pid) / "status").read_text().splitlines():
            key, _, value = line.partition(":")
            if key in ("RssAnon", "RssShmem"):
                total += int(value.split()[0]) * 1024
    except (OSError, ValueError, IndexError):
        return 0
    return total


TICK_USEC = 1_000_000 // (os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100)


def process_cpu(pid: int, proc: Path = PROC) -> int:
    """CPU time one process used so far, in microseconds."""
    try:
        fields = (proc / str(pid) / "stat").read_text().rpartition(")")[2].split()
        return (int(fields[11]) + int(fields[12])) * TICK_USEC
    except (OSError, ValueError, IndexError):
        return 0


def read_cpu(path: Path) -> int:
    try:
        for line in (path / "cpu.stat").read_text().splitlines():
            key, _, value = line.partition(" ")
            if key == "usage_usec":
                return int(value)
    except (OSError, ValueError):
        pass
    return 0


def scan(app_slice: Path, lookup: Lookup, proc: Path = PROC,
         bus_names: dict[int, list[str]] | None = None) -> list[Program]:
    """The programs that run, in the order of their names. bus_names are the
    well-known names on the session bus by the process that holds them."""
    programs: dict[str, Program] = {}
    owner: dict[int, Program] = {}          # every process that is a program's
    try:
        children = sorted(app_slice.iterdir())
    except OSError:
        return []
    for path in children:
        if not path.is_dir():
            continue
        resolved = resolve(path.name, lookup)
        if resolved is None:
            continue
        app_id, entry = resolved
        if entry is not None and entry.desktop_part:
            continue
        processes = running([path], proc)
        if not processes:
            continue                # a scope that is just going away
        program = programs.setdefault(app_id, Program(app_id, entry))
        if program.entry is None:
            program.entry = entry
        program.units.append(Unit(path.name, path))
        program.processes += processes.values()
        program.memory += read_memory(path)
        program.cpu_usec += read_cpu(path)
        owner.update(dict.fromkeys(processes, program))

    # Everything else the user's systemd runs: the session's services, the
    # shell, the session bus, terminals.
    others = {pid: process for pid, process in running([app_slice.parent], proc).items()
              if pid not in owner}

    def add_loose(program: Program, process: Process) -> None:
        program.processes.append(process)
        program.loose.append(process)
        program.memory += process_memory(process.pid, proc)
        program.cpu_usec += process_cpu(process.pid, proc)
        owner[process.pid] = program

    # Applications the session bus started, by the name they hold.
    for pid, names in sorted((bus_names or {}).items()):
        if pid not in others or pid in owner:
            continue
        for app_id in names:
            entry = lookup(app_id)
            if entry is not None and entry.shown and not entry.desktop_part:
                program = programs.setdefault(app_id, Program(app_id, entry))
                if program.entry is None:
                    program.entry = entry
                add_loose(program, others[pid])
                break

    # What a program started, wherever it ended up: by its parent, or its
    # parent's parent.
    def program_of(pid: int, seen: set[int]) -> Program | None:
        if pid in owner:
            return owner[pid]
        if pid in seen or pid not in others:
            return None
        seen.add(pid)
        return program_of(others[pid].ppid, seen)

    for pid, process in sorted(others.items()):
        if pid not in owner and (program := program_of(process.ppid, {pid})) is not None:
            add_loose(program, process)
    return sorted(programs.values(), key=lambda program: (program.name.casefold(), program.app_id))


def app_slice(uid: int | None = None, self_cgroup: Path = PROC / "self/cgroup",
              cgroup_root: Path = CGROUP_ROOT) -> Path:
    """The app.slice of the user's systemd instance."""
    uid = os.getuid() if uid is None else uid
    manager = f"user@{uid}.service"
    try:
        for line in self_cgroup.read_text().splitlines():
            if line.startswith("0::"):
                parts = [part for part in line[3:].strip().split("/") if part]
                if manager in parts:
                    return cgroup_root.joinpath(*parts[:parts.index(manager) + 1], "app.slice")
    except OSError:
        pass
    return cgroup_root / f"user.slice/user-{uid}.slice/{manager}/app.slice"
