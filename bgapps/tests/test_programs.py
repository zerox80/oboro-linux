from pathlib import Path

import pytest

from oboro_bgapps.programs import (TICK_USEC, Entry, Process, Program, app_slice, candidates, fallback_name,
                             read_memory, read_process, resolve, scan, unescape)

# Desktop entries as a session has them.
ENTRIES = {
    "discord": Entry("Discord", "discord"),
    "mullvad-vpn": Entry("Mullvad VPN", "mullvad-vpn"),
    "com.bitwarden.desktop": Entry("Bitwarden", "com.bitwarden.desktop"),
    "org.chromium.Chromium": Entry("Chromium", "org.chromium.Chromium"),
    "org.gnome.Nautilus": Entry("Files", "org.gnome.Nautilus"),
    "org.gnome.SettingsDaemon.DiskUtilityNotify": Entry("Disk Utility Notify", None, desktop_part=True),
    "org.gnome.TextEditor": Entry("Text Editor", "org.gnome.TextEditor"),
    "org.gnome.Console": Entry("Console", "org.gnome.Console"),
    "org.gnome.Shell": Entry("GNOME Shell", None, shown=False),
}
lookup = ENTRIES.get


# --- unit names -> programs -----------------------------------------------------

@pytest.mark.parametrize("unit, app_id", [
    # GNOME Shell, for what it starts
    ("app-gnome-discord-3990.scope", "discord"),
    ("app-gnome-mullvad\\x2dvpn-31255.scope", "mullvad-vpn"),
    ("app-gnome-org.chromium.Chromium-2211.scope", "org.chromium.Chromium"),
    # Chromium and Electron, for their main process, the id's dashes as they are
    ("app-discord-3995.scope", "discord"),
    ("app-mullvad-vpn-31255.scope", "mullvad-vpn"),
    # Flatpak, for each sandbox
    ("app-flatpak-com.bitwarden.desktop-1426846973.scope", "com.bitwarden.desktop"),
    # systemd, for what is autostarted
    ("app-gnome-org.gnome.Nautilus@autostart.service", "org.gnome.Nautilus"),
    # GLib, for what a program opens
    ("app-glib-org.gnome.Nautilus-5120.scope", "org.gnome.Nautilus"),
    ("app-discord@autostart.service", "discord"),
    # dbus-broker, for an application started by D-Bus
    ("dbus-:1.2-org.gnome.Nautilus@0.service", "org.gnome.Nautilus"),
])
def test_a_unit_is_the_program_its_name_says(unit, app_id):
    assert resolve(unit, lookup)[0] == app_id


def test_an_id_without_desktop_entry_is_taken_as_the_unit_gives_it():
    assert resolve("app-gnome-org.example.Tool-12.scope", lookup) == ("org.example.Tool", None)
    assert resolve("app-sleeper-7.scope", lookup) == ("sleeper", None)
    assert resolve("app-ai.opencode.desktop-42315.scope", lookup) == ("ai.opencode.desktop", None)


def test_an_id_that_starts_like_a_launcher_is_kept_when_it_has_an_entry():
    entries = {"gnome-tweaks": Entry("Tweaks")}
    assert resolve("app-gnome-tweaks-41.scope", entries.get) == ("gnome-tweaks", entries["gnome-tweaks"])
    assert resolve("app-gnome-gnome\\x2dtweaks-41.scope", entries.get)[0] == "gnome-tweaks"


@pytest.mark.parametrize("unit", [
    "dconf.service", "gnome-software.service", "xdg-desktop-portal-gnome.service",
    "app-gnome\\x2dsession\\x2dmanager.slice", "vte-spawn-d4e0fe17-cd7d.scope",
    "org.gnome.Shell@user.service", "app.slice",
])
def test_what_is_not_an_application_is_no_program(unit):
    assert candidates(unit) is None
    assert resolve(unit, lookup) is None


def test_a_dbus_service_counts_only_with_an_application_behind_it():
    assert resolve("dbus-:1.2-org.freedesktop.Tracker3.Miner@0.service", lookup) is None


def test_escapes_stand_for_the_bytes_they_name():
    assert unescape("mullvad\\x2dvpn") == "mullvad-vpn"
    assert unescape("caf\\xc3\\xa9") == "café"
    assert unescape("no\\xzzescape") == "no\\xzzescape"


def test_a_program_without_entry_is_named_after_its_id():
    assert fallback_name("org.example.MyTool") == "MyTool"
    assert fallback_name("mullvad-vpn") == "mullvad-vpn"
    assert fallback_name("ai.opencode") == "ai.opencode"


# --- what runs ------------------------------------------------------------------

def make_process(proc, pid, ppid, name, state="S", start=0, ticks=0, anon_kb=0):
    (proc / str(pid)).mkdir(parents=True, exist_ok=True)
    # pid (name) state ppid pgrp session tty tpgid flags minflt cminflt majflt cmajflt
    # utime stime cutime cstime priority nice threads itrealvalue starttime
    (proc / str(pid) / "stat").write_text(
        f"{pid} ({name}) {state} {ppid} 1 1 0 -1 4194560 0 0 0 0 {ticks} 0 0 0 20 0 1 0 {start}\n")
    (proc / str(pid) / "status").write_text(f"Name:\t{name}\nRssAnon:\t{anon_kb} kB\nRssFile:\t999 kB\n"
                                           f"RssShmem:\t0 kB\n")


def make_unit(app_slice, name, pids, memory=0, cpu=0, below=None):
    unit = Path(app_slice, name)
    unit.mkdir(parents=True)
    (unit / "cgroup.procs").write_text("".join(f"{pid}\n" for pid in pids))
    (unit / "memory.current").write_text(f"{memory}\n")
    (unit / "cpu.stat").write_text(f"usage_usec {cpu}\nuser_usec {cpu}\nsystem_usec 0\n")
    if below:
        sub = unit / "sub"
        sub.mkdir()
        (sub / "cgroup.procs").write_text("".join(f"{pid}\n" for pid in below))
    return unit


@pytest.fixture
def session(tmp_path):
    """A session as GNOME has it: Discord with its launcher script, two
    Bitwarden sandboxes, a part of the desktop, services and a closing scope."""
    proc, slice_ = tmp_path / "proc", tmp_path / "app.slice"
    for pid, ppid, name in [(3990, 1, "bash"), (3995, 3990, "Discord"), (4118, 3995, "Discord"),
                            (1935, 1, "bwrap"), (2287, 1935, "xdg-dbus-proxy"), (2444, 1, "bwrap"),
                            (1893, 1, "gsd-disk-utilit"), (1831, 1, "dconf-service")]:
        make_process(proc, pid, ppid, name)
    make_process(proc, 777, 1, "defunct", state="Z")
    make_unit(slice_, "app-gnome-discord-3990.scope", [3990], memory=1000, cpu=10)
    make_unit(slice_, "app-discord-3995.scope", [3995, 4118], memory=5000, cpu=90)
    make_unit(slice_, "app-flatpak-com.bitwarden.desktop-1426846973.scope", [1935, 2287], memory=200)
    make_unit(slice_, "app-flatpak-com.bitwarden.desktop-2655432401.scope", [], memory=100, below=[2444])
    make_unit(slice_, "app-gnome-org.gnome.SettingsDaemon.DiskUtilityNotify-1893.scope", [1893])
    make_unit(slice_, "dconf.service", [1831])
    make_unit(slice_, "app-gnome-org.example.Gone-555.scope", [555, 777])     # only a zombie left
    (slice_ / "cgroup.procs").write_text("")
    return slice_, proc


def listed(session):
    slice_, proc = session
    return scan(slice_, lookup, proc)


def test_every_unit_of_a_program_is_one_program(session):
    found = {program.app_id: program for program in listed(session)}
    assert sorted(found) == ["com.bitwarden.desktop", "discord"]
    discord = found["discord"]
    assert discord.name == "Discord"
    assert [unit.name for unit in discord.units] == ["app-discord-3995.scope", "app-gnome-discord-3990.scope"]
    assert sorted(process.pid for process in discord.processes) == [3990, 3995, 4118]
    assert (discord.memory, discord.cpu_usec) == (6000, 100)


def test_processes_in_cgroups_below_a_unit_count(session):
    bitwarden = next(p for p in listed(session) if p.app_id == "com.bitwarden.desktop")
    assert sorted(process.pid for process in bitwarden.processes) == [1935, 2287, 2444]
    assert bitwarden.memory == 300


def test_parts_of_the_desktop_services_and_finished_programs_are_left_out(session):
    names = {program.app_id for program in listed(session)}
    assert "org.gnome.SettingsDaemon.DiskUtilityNotify" not in names
    assert "org.example.Gone" not in names


def test_programs_come_in_the_order_of_their_names(session):
    assert [program.name for program in listed(session)] == ["Bitwarden", "Discord"]


def test_no_slice_is_no_programs(tmp_path):
    assert scan(tmp_path / "missing", lookup, tmp_path) == []


def test_a_process_name_may_hold_brackets_and_spaces(tmp_path):
    make_process(tmp_path, 42, 7, "Web Content (x)")
    assert read_process(42, tmp_path) == Process(42, 7, "Web Content (x)")
    assert read_process(43, tmp_path) is None


def test_memory_is_what_quitting_gives_back_not_the_file_cache(tmp_path):
    (tmp_path / "memory.current").write_text("9000\n")
    (tmp_path / "memory.stat").write_text("anon 3000\nfile 5000\nkernel 300\nshmem 1600\nslab 280\n")
    assert read_memory(tmp_path) == 3000 + 1600 + 300


def test_before_the_kernel_counted_its_own_part_it_is_added_up(tmp_path):
    (tmp_path / "memory.stat").write_text("anon 3000\nfile 5000\nshmem 0\nslab 200\n"
                                          "kernel_stack 20\npagetables 30\nsock 5\n")
    assert read_memory(tmp_path) == 3255


def test_without_memory_stat_the_current_figure_counts(tmp_path):
    (tmp_path / "memory.current").write_text("9000\n")
    assert read_memory(tmp_path) == 9000
    assert read_memory(tmp_path / "missing") == 0


# --- programs outside app.slice ---------------------------------------------------

@pytest.fixture
def desktop(session):
    """The same session, and what runs elsewhere: the shell, with helpers of
    Discord that were forked before it moved into its scope; the session bus,
    with the applications it started; a terminal's shell."""
    slice_, proc = session
    manager = slice_.parent
    for pid, ppid, name, ticks, anon in [
            (1764, 1, "gnome-shell", 0, 0), (2024, 1764, "Xwayland", 0, 0),
            (4000, 3995, "Discord", 50, 300), (4043, 4000, "Discord", 25, 100),
            (1712, 1, "dbus-daemon", 0, 0), (55277, 1, "gnome-text-edit", 10, 2000),
            (43967, 1, "kgx", 0, 1000), (2002, 1, "gjs", 0, 0),
            (8000, 43967, "bash", 0, 500), (8001, 8000, "make", 0, 100)]:
        make_process(proc, pid, ppid, name, ticks=ticks, anon_kb=anon)
    make_unit(manager, "session.slice/org.gnome.Shell@user.service", [1764, 2024, 4000, 4043])
    make_unit(manager, "session.slice/dbus.service", [1712, 55277, 43967, 2002])
    make_unit(manager, "session.slice/vte-spawn-d4e0fe17.scope", [8000, 8001])
    bus_names = {1712: ["org.freedesktop.DBus"], 55277: ["org.gnome.TextEditor"],
                 43967: ["org.gnome.Console"], 1764: ["org.gnome.Shell"],
                 2002: ["org.gnome.ScreenSaver"], 3995: ["discord"]}
    return slice_, proc, bus_names


def found_in(desktop):
    slice_, proc, bus_names = desktop
    return {program.app_id: program for program in scan(slice_, lookup, proc, bus_names)}


def test_an_application_the_session_bus_started_is_known_by_its_name(desktop):
    found = found_in(desktop)
    editor = found["org.gnome.TextEditor"]
    assert (editor.name, editor.units) == ("Text Editor", [])
    assert [process.pid for process in editor.loose] == [55277]
    assert editor.memory == 2000 * 1024
    assert editor.cpu_usec == 10 * TICK_USEC


def test_the_bus_its_services_and_the_shell_are_no_programs(desktop):
    found = found_in(desktop)
    assert "org.gnome.Shell" not in found               # hidden entry
    assert "org.gnome.ScreenSaver" not in found         # no entry
    assert all(process.pid not in (1712, 1764, 2024, 2002)
               for program in found.values() for process in program.processes)


def test_what_a_program_started_outside_its_scope_is_its(desktop):
    discord = found_in(desktop)["discord"]
    assert sorted(process.pid for process in discord.loose) == [4000, 4043]
    assert sorted(process.pid for process in discord.processes) == [3990, 3995, 4000, 4043, 4118]
    assert discord.memory == 6000 + 400 * 1024
    assert discord.cpu_usec == 100 + 75 * TICK_USEC


def test_what_runs_in_a_terminal_is_the_terminals(desktop):
    console = found_in(desktop)["org.gnome.Console"]
    assert sorted(process.pid for process in console.loose) == [8000, 8001, 43967]


def test_without_bus_names_only_scopes_count(desktop):
    slice_, proc, _bus_names = desktop
    assert sorted(program.app_id for program in scan(slice_, lookup, proc)) == ["com.bitwarden.desktop", "discord"]


def test_a_process_is_known_by_when_it_started(tmp_path):
    make_process(tmp_path, 42, 7, "x", start=123456)
    assert read_process(42, tmp_path).start == 123456


def test_process_names_are_counted():
    program = Program("x", None, processes=[Process(1, 0, "chrome"), Process(2, 1, "chrome"),
                                            Process(3, 1, "bwrap")])
    assert program.process_names() == [("chrome", 2), ("bwrap", 1)]


# --- where the programs are -------------------------------------------------------

def test_the_slice_is_found_from_the_own_cgroup(tmp_path):
    cgroup = tmp_path / "cgroup"
    cgroup.write_text("0::/user.slice/user-1000.slice/user@1000.service/app.slice/app-x-1.scope\n")
    assert app_slice(1000, cgroup, tmp_path / "fs") == \
        tmp_path / "fs/user.slice/user-1000.slice/user@1000.service/app.slice"


def test_outside_the_users_manager_the_usual_place_is_taken(tmp_path):
    cgroup = tmp_path / "cgroup"
    cgroup.write_text("0::/system.slice/sshd.service\n")
    assert app_slice(1000, cgroup, tmp_path) == tmp_path / "user.slice/user-1000.slice/user@1000.service/app.slice"
