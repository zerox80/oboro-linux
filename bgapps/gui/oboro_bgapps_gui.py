#!/usr/bin/env python3
"""Background Apps: every program that runs, also without a window, and a way
to quit it completely.

GNOME has no place for programs that keep running once their window is
closed: a chat program, a password manager, a VPN's window. They go on in the
background unseen, often with a dozen helper processes. This window lists every
program of the session, one row each however many processes it has, and a
right-click on one quits it with all of them. Which processes belong to a
program, and how it is ended, is in ``oboro_bgapps``; here are only the widgets.
"""
from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

try:                            # GLib 2.86 moved it, and PyGObject warns about the old place
    gi.require_version("GioUnix", "2.0")
    from gi.repository import GioUnix  # noqa: E402
    DesktopAppInfo = GioUnix.DesktopAppInfo
except (ImportError, ValueError):
    DesktopAppInfo = Gio.DesktopAppInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from oboro_bgapps import programs  # noqa: E402
from oboro_bgapps import stop as stopping  # noqa: E402
from oboro_bgapps.text import _, n_  # noqa: E402

APP_ID = "org.oboro.BackgroundApps"
REFRESH_MS = 2000
CORES = os.cpu_count() or 1
FALLBACK_ICON = "application-x-executable"
INTRO = ("Everything you started that is still running, also programs whose window is closed. "
         "Right-click a program to quit it completely, with every process it started.")

# Soft sage and mist, light and dark: nothing in the window asks for attention
# until something is being quit. libadwaita's colours are overridden for this
# window alone; which set applies follows its style manager, which goes by the
# system's choice of light or dark.
PALETTE = {
    "window-bg": ("#eef2ee", "#1b2220"),
    "window-fg": ("#2e3b36", "#dbe5df"),
    "view-bg": ("#f6f8f5", "#1f2724"),
    "view-fg": ("#2e3b36", "#dbe5df"),
    "headerbar-bg": ("#eef2ee", "#1b2220"),
    "headerbar-fg": ("#2e3b36", "#dbe5df"),
    "headerbar-backdrop": ("#eef2ee", "#1b2220"),
    "headerbar-shade": ("rgb(46 59 54 / 6%)", "rgb(0 0 0 / 25%)"),
    "card-bg": ("#fbfcfa", "#242d2a"),
    "card-fg": ("#2e3b36", "#dbe5df"),
    "popover-bg": ("#fbfcfa", "#27302d"),
    "popover-fg": ("#2e3b36", "#dbe5df"),
    "dialog-bg": ("#f6f8f5", "#222a27"),
    "dialog-fg": ("#2e3b36", "#dbe5df"),
    "accent-bg": ("#5e8b7e", "#5e8b7e"),
    "accent-fg": ("#ffffff", "#ffffff"),
    "accent": ("#43705f", "#93c2b2"),
    "destructive-bg": ("#b9776c", "#a8665c"),
    "destructive-fg": ("#ffffff", "#ffffff"),
    "destructive": ("#9c5a50", "#e0a59b"),
    "toast-bg": ("#3b4b45", "#33403b"),
}

CSS = """
.intro { line-height: 1.4; }
.programs > row { padding-top: 4px; padding-bottom: 4px; }
.pill {
    padding: 2px 10px;
    border-radius: 999px;
    font-size: smaller;
    font-weight: 600;
    color: var(--accent-color);
    background-color: color-mix(in srgb, var(--accent-bg-color) 16%, transparent);
}
.memory { min-width: 72px; }
toast { background-color: var(--toast-bg-color); color: #f4f7f3; }
"""


def stylesheet(dark: bool) -> str:
    colours = "\n".join(f"    --{name}-color: {pair[dark]};" for name, pair in PALETTE.items())
    return f":root {{\n{colours}\n}}\n{CSS}"


def desktop_entry(load, where: str) -> DesktopAppInfo | None:
    try:
        return load(where)
    except TypeError:           # PyGObject's word for a constructor that found nothing
        return None


class Entries:
    """Desktop entries by application id, looked up once each."""

    def __init__(self):
        self.cache: dict[str, programs.Entry | None] = {}
        self.autostart = [Path(GLib.get_user_config_dir(), "autostart")] + [
            Path(directory, "autostart") for directory in GLib.get_system_config_dirs()]

    def __call__(self, app_id: str) -> programs.Entry | None:
        if app_id not in self.cache:
            self.cache[app_id] = self.find(app_id)
        return self.cache[app_id]

    def find(self, app_id: str) -> programs.Entry | None:
        name = f"{app_id}.desktop"
        listed = desktop_entry(DesktopAppInfo.new, name)
        started = None              # how the session autostarts it, if it does
        for directory in self.autostart:
            if (directory / name).is_file():
                started = desktop_entry(DesktopAppInfo.new_from_filename, str(directory / name))
                break
        info = listed or started
        if info is None:
            return None
        # What GNOME's session starts as a part of the desktop, and restarts
        # when it ends, is not a program of the user's.
        desktop_part = any(entry is not None and (entry.get_boolean("X-GNOME-AutoRestart")
                                                  or entry.has_key("X-GNOME-Autostart-Phase"))
                           for entry in (listed, started))
        shown = listed is not None and listed.should_show()
        return programs.Entry(info.get_name() or app_id, info.get_icon(), desktop_part, shown)


class ProgramRow(Adw.ActionRow):
    """One program: its icon and name, how much it runs, and its menu, which
    a right-click, a long press, the button or Enter opens."""

    def __init__(self, program: programs.Program, on_quit):
        super().__init__(activatable=True, use_markup=False)
        self.app_id = program.app_id
        self.name = program.name
        self.on_quit = on_quit
        self.busy = False
        self.background = False

        self.icon = Gtk.Image(pixel_size=32)
        self.add_prefix(self.icon)

        self.pill = Gtk.Label(label=_("In Background"), valign=Gtk.Align.CENTER, visible=False)
        self.pill.add_css_class("pill")
        self.memory = Gtk.Label(valign=Gtk.Align.CENTER, xalign=1, tooltip_text=_("Memory in use"))
        for name in ("memory", "numeric", "dim-label"):
            self.memory.add_css_class(name)
        self.spinner = Adw.Spinner(valign=Gtk.Align.CENTER, visible=False)
        self.menu_button = Gtk.MenuButton(icon_name="view-more-symbolic", valign=Gtk.Align.CENTER,
                                          tooltip_text=_("Options"))
        self.menu_button.add_css_class("flat")
        for widget in (self.pill, self.memory, self.spinner, self.menu_button):
            self.add_suffix(widget)

        self.actions = Gio.SimpleActionGroup()
        for name, force in (("quit", False), ("force", True)):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", self.on_action, force)
            self.actions.add_action(action)
        self.insert_action_group("program", self.actions)

        menu = Gio.Menu()
        menu.append(_("Quit Completely"), "program.quit")
        last = Gio.Menu()
        last.append(_("Force Quit"), "program.force")
        menu.append_section(None, last)
        self.menu_button.set_menu_model(menu)

        # The same menu where the pointer is, for a right-click.
        self.context = Gtk.PopoverMenu.new_from_model(menu)
        self.context.set_has_arrow(False)
        self.context.set_halign(Gtk.Align.START)
        self.context.set_parent(self)

        click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        click.connect("pressed", self.on_secondary_click)
        self.add_controller(click)
        hold = Gtk.GestureLongPress(touch_only=True)
        hold.connect("pressed", self.on_long_press)
        self.add_controller(hold)
        self.connect("activated", lambda _row: self.open_menu())

    def show(self, program: programs.Program, cpu: float | None) -> None:
        self.name = program.name
        self.set_title(program.name)
        icon = program.entry.icon if program.entry else None
        if icon is not None:
            self.icon.set_from_gicon(icon)
        else:
            self.icon.set_from_icon_name(FALLBACK_ICON)
        if not self.busy:
            parts = [n_("{n} process", "{n} processes", len(program.processes))]
            if cpu is not None and cpu >= 1:
                parts.append(_("CPU {percent} %").format(percent=round(cpu)))
            self.set_subtitle(" · ".join(parts))
        self.memory.set_label(GLib.format_size(program.memory))
        names = [f"{name} ×{count}" if count > 1 else name for name, count in program.process_names()]
        self.set_tooltip_text("\n".join(names[:12] + (["…"] if len(names) > 12 else [])))

    def set_background(self, background: bool) -> None:
        self.background = background
        self.pill.set_visible(background and not self.busy)

    def set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.spinner.set_visible(busy)
        self.memory.set_visible(not busy)
        self.pill.set_visible(self.background and not busy)
        self.menu_button.set_sensitive(not busy)
        for name in ("quit", "force"):
            self.actions.lookup_action(name).set_enabled(not busy)
        if busy:
            self.context.popdown()
            self.set_subtitle(_("Quitting …"))

    def open_menu(self, x: float | None = None, y: float | None = None) -> None:
        if self.busy:
            return
        if x is None:
            self.menu_button.popup()
            return
        spot = Gdk.Rectangle()
        spot.x, spot.y, spot.width, spot.height = int(x), int(y), 1, 1
        self.context.set_pointing_to(spot)
        self.context.popup()

    def on_secondary_click(self, gesture: Gtk.GestureClick, _presses: int, x: float, y: float) -> None:
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self.open_menu(x, y)

    def on_long_press(self, gesture: Gtk.GestureLongPress, x: float, y: float) -> None:
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self.open_menu(x, y)

    def on_action(self, _action, _parameter, force: bool) -> None:
        self.on_quit(self, force)

    def release(self) -> None:
        """Before the row goes: a popover has to be let go of by hand."""
        self.context.popdown()
        self.context.unparent()


class Window(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application):
        super().__init__(application=app, title=_("Background Apps"), default_width=600,
                         default_height=680, width_request=360, height_request=400)
        self.slice = programs.app_slice()
        self.entries = Entries()
        self.rows: dict[str, ProgramRow] = {}
        self.found: dict[str, programs.Program] = {}
        self.cpu_seen: dict[str, tuple[int, float]] = {}
        self.background_ids: set[str] = set()
        try:
            self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        except GLib.Error:
            self.bus = None

        self.heading = Adw.WindowTitle(title=_("Background Apps"))
        header = Adw.HeaderBar(title_widget=self.heading)

        intro = Gtk.Label(label=_(INTRO), wrap=True, xalign=0)
        intro.add_css_class("intro")
        intro.add_css_class("dim-label")
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, valign=Gtk.Align.START)
        self.list.add_css_class("boxed-list")
        self.list.add_css_class("programs")
        self.list.set_sort_func(self.order)
        self.list.update_property([Gtk.AccessibleProperty.LABEL], [_("Background Apps")])

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                          margin_top=18, margin_bottom=24, margin_start=18, margin_end=18)
        content.append(intro)
        content.append(self.list)
        scrolled = Gtk.ScrolledWindow(child=Adw.Clamp(child=content, maximum_size=640),
                                      hscrollbar_policy=Gtk.PolicyType.NEVER)

        empty = Adw.StatusPage(
            icon_name="weather-clear-night-symbolic", title=_("Nothing Is Running"),
            description=_("Programs you start appear here, also when they keep running without a window."))
        unavailable = Adw.StatusPage(
            icon_name="dialog-information-symbolic", title=_("Programs Cannot Be Listed"),
            description=_("This session has no systemd user instance that keeps its programs apart."))
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(scrolled, "list")
        self.stack.add_named(empty, "empty")
        self.stack.add_named(unavailable, "unavailable")

        self.toasts = Adw.ToastOverlay(child=self.stack)
        view = Adw.ToolbarView(content=self.toasts)
        view.add_top_bar(header)
        self.set_content(view)

        self.refresh()
        self.timer = GLib.timeout_add(REFRESH_MS, self.on_timer)
        self.connect("close-request", self.on_close)

    # --- what runs -> rows ----------------------------------------------------

    def refresh(self) -> None:
        self.ask_portal()
        if not self.slice.is_dir():
            self.stack.set_visible_child_name("unavailable")
            return
        now = time.monotonic()
        found = {program.app_id: program
                 for program in programs.scan(self.slice, self.entries, bus_names=self.bus_names())
                 if program.app_id != APP_ID}
        for app_id in [app_id for app_id in self.rows if app_id not in found]:
            row = self.rows.pop(app_id)
            row.release()
            self.list.remove(row)
            self.cpu_seen.pop(app_id, None)
        resort = False
        for app_id, program in found.items():
            cpu = None
            if (seen := self.cpu_seen.get(app_id)) is not None and now > seen[1]:
                cpu = max(0, program.cpu_usec - seen[0]) / ((now - seen[1]) * 1e6) / CORES * 100
            self.cpu_seen[app_id] = (program.cpu_usec, now)
            row = self.rows.get(app_id)
            if row is None:
                row = self.rows[app_id] = ProgramRow(program, self.quit)
                row.set_background(app_id in self.background_ids)
                self.list.append(row)
                resort = True
            elif row.name != program.name:
                resort = True
            row.show(program, cpu)
        if resort:
            self.list.invalidate_sort()
        self.found = found
        if found:
            memory = GLib.format_size(sum(program.memory for program in found.values()))
            self.heading.set_subtitle(f"{n_('{n} program', '{n} programs', len(found))} · {memory}")
        else:
            self.heading.set_subtitle("")
        self.stack.set_visible_child_name("list" if found else "empty")

    def bus_names(self) -> dict[int, list[str]]:
        """Which process holds which name on the session bus, for the names
        that are an application's id. An application the bus started holds
        its id there, and only that tells it apart from the bus's other
        services in the cgroup they share."""
        if self.bus is None:
            return {}

        def ask(method, arguments, answer):
            return self.bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus",
                                      "org.freedesktop.DBus", method, arguments,
                                      GLib.VariantType(answer), Gio.DBusCallFlags.NONE,
                                      1000, None).unpack()[0]
        try:
            names = ask("ListNames", None, "(as)")
        except GLib.Error:
            return {}
        found: dict[int, list[str]] = {}
        for name in names:
            if name.startswith(":") or (entry := self.entries(name)) is None or not entry.shown:
                continue
            try:
                found.setdefault(ask("GetConnectionUnixProcessID", GLib.Variant("(s)", (name,)), "(u)"),
                                 []).append(name)
            except GLib.Error:
                pass                # gone meanwhile
        return found

    def ask_portal(self) -> None:
        """Which sandboxed programs run without a window, as the desktop
        portal tells GNOME's own list of background apps. Of other programs
        GNOME tells no one."""
        if self.bus is None:
            return
        self.bus.call("org.freedesktop.background.Monitor", "/org/freedesktop/background/monitor",
                      "org.freedesktop.DBus.Properties", "Get",
                      GLib.Variant("(ss)", ("org.freedesktop.background.Monitor", "BackgroundApps")),
                      GLib.VariantType("(v)"), Gio.DBusCallFlags.NO_AUTO_START, 1000, None,
                      self.on_portal)

    def on_portal(self, bus: Gio.DBusConnection, result: Gio.AsyncResult) -> None:
        try:
            apps = bus.call_finish(result).unpack()[0]
        except GLib.Error:
            apps = []
        ids = {app.get("app_id") for app in apps if isinstance(app, dict)} - {None}
        if ids == self.background_ids:
            return
        self.background_ids = ids
        for app_id, row in self.rows.items():
            row.set_background(app_id in ids)
        self.list.invalidate_sort()

    @staticmethod
    def order(first: ProgramRow, second: ProgramRow) -> int:
        """Programs known to run without a window first, then by name."""
        def key(row):
            return (not row.background, row.name.casefold(), row.app_id)
        return (key(first) > key(second)) - (key(first) < key(second))

    def on_timer(self) -> bool:
        self.refresh()
        return GLib.SOURCE_CONTINUE

    # --- quitting -------------------------------------------------------------

    def quit(self, row: ProgramRow, force: bool) -> None:
        program = self.found.get(row.app_id)
        if program is None or row.busy:
            return
        row.set_busy(True)
        units = [unit.path for unit in program.units]
        loose = list(program.loose)

        def work():
            try:
                outcome = stopping.stop(units, force=force, loose=loose)
            except OSError:
                outcome = stopping.Outcome(stopping.Result.REMAINS)
            GLib.idle_add(self.on_stopped, row, program.name, force, outcome)

        threading.Thread(target=work, daemon=True).start()

    def on_stopped(self, row: ProgramRow, name: str, force: bool, outcome: stopping.Outcome) -> bool:
        row.set_busy(False)
        if outcome.result is stopping.Result.CLOSED:
            text = _("{name} was quit")
        elif outcome.result is stopping.Result.FORCED:
            text = _("{name} was forced to quit") if force else _("{name} did not respond and was forced to quit")
        else:
            text = _("{name} is still running")
        self.toasts.add_toast(Adw.Toast(title=text.format(name=name), use_markup=False))
        self.refresh()
        return GLib.SOURCE_REMOVE

    def on_close(self, _window) -> bool:
        GLib.source_remove(self.timer)
        for row in self.rows.values():
            row.release()
        return False


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)

    def do_startup(self):
        Adw.Application.do_startup(self)
        self.provider = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), self.provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        styles = Adw.StyleManager.get_default()
        styles.connect("notify::dark", self.on_dark)
        self.on_dark(styles)
        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda *_arguments: self.quit())
        self.add_action(quit_action)
        self.set_accels_for_action("app.quit", ["<Control>q"])
        self.set_accels_for_action("window.close", ["<Control>w"])

    def on_dark(self, styles: Adw.StyleManager, *_arguments) -> None:
        self.provider.load_from_string(stylesheet(styles.get_dark()))

    def do_activate(self):
        window = self.props.active_window or Window(self)
        window.present()


if __name__ == "__main__":
    sys.exit(App().run(sys.argv))
