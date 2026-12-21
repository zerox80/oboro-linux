#!/usr/bin/env python3
"""Updates: the window of the Oboro OS updater.

It shows what the updater's service reports in /run/oboro-updater/status.json
and starts that service's units. It installs nothing itself, so closing the
window, logging out or restarting does not interrupt an update.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

STATUS_FILE = Path("/run/oboro-updater/status.json")
LAST_CHECK_FILE = Path("/var/lib/oboro-updater/last-check.json")
LOG_FILE = Path("/var/log/oboro-updater.log")
BUSY = ("checking", "snapshot", "downloading", "installing", "finishing")
RECHECK_AFTER_SECONDS = 6 * 3600


def read_status() -> dict:
    for path in (STATUS_FILE, LAST_CHECK_FILE):
        try:
            return json.loads(path.read_text())
        except (OSError, ValueError):
            continue
    return {}


def is_live_session() -> bool:
    try:
        return "rd.live.image" in Path("/proc/cmdline").read_text().split()
    except OSError:
        return False


def start_unit(name: str) -> None:
    subprocess.Popen(["systemctl", "start", "--no-block", name],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def escape(text: str) -> str:
    return GLib.markup_escape_text(text)


def size_text(kib: int) -> str:
    if kib >= 1024 * 1024:
        return f"{kib / 1024 / 1024:.1f} GB"
    if kib >= 1024:
        return f"{kib / 1024:.0f} MB"
    return f"{kib} kB" if kib else ""


def restore_point_date(name: str) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.strptime(name, "update-%Y%m%d-%H%M%S"))
    except (ValueError, TypeError):
        return name or ""


class Window(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application):
        super().__init__(application=app, title="Updates", default_width=720, default_height=640)
        self.shown: str | None = None
        self.requested_at = 0.0
        self.pulsing = False

        self.banner = Adw.Banner(revealed=False)
        self.banner.connect("button-clicked", self.on_banner)
        self.banner_action = ""

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vexpand=True)

        # --- a single message with at most two buttons ---
        self.page = Adw.StatusPage()
        self.primary = Gtk.Button(halign=Gtk.Align.CENTER)
        self.primary.add_css_class("pill")
        self.primary.add_css_class("suggested-action")
        self.primary.connect("clicked", self.on_primary)
        self.secondary = Gtk.Button(label="Show details", halign=Gtk.Align.CENTER)
        self.secondary.add_css_class("pill")
        self.secondary.connect("clicked", self.on_details)
        buttons = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        buttons.append(self.primary)
        buttons.append(self.secondary)
        self.page.set_child(buttons)
        self.primary_action = ""
        self.stack.add_named(self.page, "message")

        # --- the list of pending updates ---
        self.list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24,
                                margin_top=24, margin_bottom=24, margin_start=12, margin_end=12)
        scrolled = Gtk.ScrolledWindow(vexpand=True, child=Adw.Clamp(maximum_size=640, child=self.list_box))
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        install = Gtk.Button(label="Install updates")
        install.add_css_class("suggested-action")
        install.connect("clicked", lambda _b: self.request("oboro-updater-apply.service"))
        again = Gtk.Button(label="Check again")
        again.connect("clicked", lambda _b: self.request("oboro-updater-check.service"))
        bar = Gtk.ActionBar()
        bar.pack_start(again)
        bar.pack_end(install)
        updates = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        updates.append(scrolled)
        updates.append(bar)
        self.stack.add_named(updates, "updates")

        # --- progress while the service works ---
        self.progress_page = Adw.StatusPage()
        self.progress_bar = Gtk.ProgressBar(halign=Gtk.Align.CENTER, width_request=360)
        note = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, max_width_chars=52,
                         label="You can close this window. The update continues in the background, "
                               "and after a restart it carries on where it stopped.")
        note.add_css_class("dim-label")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        box.append(self.progress_bar)
        box.append(note)
        self.progress_page.set_child(box)
        self.stack.add_named(self.progress_page, "progress")

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.append(self.banner)
        content.append(self.stack)
        view = Adw.ToolbarView(content=content)
        view.add_top_bar(Adw.HeaderBar())
        self.set_content(view)

        self.refresh()
        GLib.timeout_add(1000, self.refresh)

        status = read_status()
        checked = status.get("checked_at")
        stale = True
        if checked:
            try:
                stale = time.time() - time.mktime(time.strptime(checked[:19], "%Y-%m-%dT%H:%M:%S")) > RECHECK_AFTER_SECONDS
            except ValueError:
                pass
        if not is_live_session() and stale and status.get("phase") not in BUSY:
            self.request("oboro-updater-check.service")

    # --- actions ---------------------------------------------------------------

    def request(self, unit: str) -> None:
        """Ask the service to do something; show it as busy until it reports."""
        self.requested_at = time.monotonic()
        start_unit(unit)
        self.refresh()

    def on_primary(self, _button) -> None:
        if self.primary_action == "restart":
            subprocess.Popen(["systemctl", "reboot"])
        elif self.primary_action:
            self.request(self.primary_action)

    def on_banner(self, _banner) -> None:
        if self.banner_action == "restart":
            subprocess.Popen(["systemctl", "reboot"])
        elif self.banner_action:
            self.request(self.banner_action)

    def on_details(self, _button) -> None:
        try:
            lines = LOG_FILE.read_text(errors="replace").splitlines()[-300:]
        except OSError as exc:
            lines = [f"The log cannot be read: {exc}"]
        text = Gtk.TextView(editable=False, monospace=True, cursor_visible=False,
                            left_margin=12, right_margin=12, top_margin=12, bottom_margin=12)
        text.get_buffer().set_text("\n".join(lines))
        window = Adw.Window(transient_for=self, modal=True, title="Details",
                            default_width=760, default_height=520)
        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=text))
        view.add_top_bar(Adw.HeaderBar())
        window.set_content(view)
        window.present()

    # --- drawing ---------------------------------------------------------------

    def message(self, icon: str, title: str, text: str, button: str = "", action: str = "",
                details: bool = False) -> None:
        self.page.set_icon_name(icon)
        self.page.set_title(title)
        self.page.set_description(escape(text))
        self.primary.set_visible(bool(button))
        self.primary.set_label(button)
        self.primary_action = action
        self.secondary.set_visible(details)
        self.stack.set_visible_child_name("message")

    def group(self, title: str, description: str, rows: list[tuple[str, str, str]]):
        group = Adw.PreferencesGroup(title=title, description=description)
        for name, detail, suffix in rows:
            row = Adw.ActionRow(title=escape(name), subtitle=escape(detail))
            if suffix:
                label = Gtk.Label(label=suffix)
                label.add_css_class("dim-label")
                row.add_suffix(label)
            group.add(row)
        return group

    def draw_updates(self, updates: dict, notes: str = "") -> None:
        while (child := self.list_box.get_first_child()) is not None:
            self.list_box.remove(child)
        if notes:
            label = Gtk.Label(label=notes, wrap=True, xalign=0)
            label.add_css_class("dim-label")
            self.list_box.append(label)
        system = updates.get("system", [])
        if system:
            rows = []
            for item in system:
                if item.get("action") == "new":
                    detail = f"new: {item['new']}"
                else:
                    detail = f"{item.get('old') or '?'} → {item['new']}"
                if not item.get("binary"):
                    detail += " · built on this computer"
                rows.append((item["name"].split("/", 1)[-1], detail, size_text(item.get("size_kib", 0))))
            total = sum(item.get("size_kib", 0) for item in system)
            self.list_box.append(self.group(
                "System", f"{len(system)} packages, {size_text(total) or 'nothing'} to download", rows))
        apps = updates.get("flatpak", [])
        if apps:
            rows = [(a["name"], a.get("new") or a.get("branch", ""), a.get("size", "")) for a in apps]
            self.list_box.append(self.group("Applications", f"{len(apps)} from Flathub", rows))
        firmware = updates.get("firmware", [])
        if firmware:
            rows = [(f["name"], f.get("new", ""), "") for f in firmware]
            self.list_box.append(self.group(
                "Firmware", "Shown for information. Install these in Software.", rows))

    def refresh(self) -> bool:
        status = read_status()
        phase = status.get("phase", "idle")
        # Between the click and the service's first report, show it as started.
        if time.monotonic() - self.requested_at < 4 and phase not in BUSY:
            phase = "requested"
        key = json.dumps([phase, status.get("message"), status.get("progress"), status.get("updates"),
                          status.get("error"), status.get("restart_required"),
                          status.get("running_snapshot"), status.get("kept_snapshot"),
                          status.get("failed_packages"), status.get("notes")], sort_keys=True)
        if key == self.shown:
            if self.pulsing:
                self.progress_bar.pulse()     # keeps moving between reports
            return True
        self.shown = key
        self.pulsing = False

        snapshot = status.get("running_snapshot")
        if snapshot and status.get("kept_snapshot"):
            # Kept once; asking again would set aside the system that was just set aside.
            self.banner.set_title("This restore point is now the system. Restart to finish.")
            self.banner.set_button_label("Restart")
            self.banner_action = "restart"
            self.banner.set_revealed(True)
        elif snapshot:
            self.banner.set_title(f"This is the restore point from {restore_point_date(snapshot)}. "
                                  "It lasts until the next start unless you keep it.")
            self.banner.set_button_label("Keep this state")
            self.banner_action = "oboro-updater-keep.service"
            self.banner.set_revealed(True)
        elif status.get("restart_required"):
            self.banner.set_title("Restart to finish.")
            self.banner.set_button_label("Restart")
            self.banner_action = "restart"
            self.banner.set_revealed(True)
        else:
            self.banner.set_revealed(False)

        updates = status.get("updates") or {}
        # What "Install updates" installs. Firmware is listed for information only.
        pending = sum(len(updates.get(kind) or []) for kind in ("system", "flatpak"))
        notes = " ".join(status.get("notes") or [])

        if is_live_session():
            self.message("drive-harddisk-symbolic", "Not installed yet",
                         "Updates are looked for once Oboro OS is installed on a disk.")
        elif snapshot:
            # Nothing is installed from a restore point; the service refuses too.
            self.message("dialog-information-symbolic", "This is a restore point",
                         "Updates are installed from the normal system. Restart to go back to it, "
                         "or keep this state with the button above.")
        elif phase in ("checking", "requested"):
            self.progress_page.set_title("Looking for updates")
            self.progress_page.set_description("")
            self.pulsing = True
            self.progress_bar.pulse()
            self.stack.set_visible_child_name("progress")
        elif phase in BUSY:
            progress = status.get("progress") or {}
            self.progress_page.set_title(status.get("message") or "Working")
            if progress.get("total"):
                self.progress_page.set_description(escape(
                    f"{progress['current']} of {progress['total']}: {progress.get('item', '')}"))
                self.progress_bar.set_fraction(max(0.02, (progress["current"] - 0.5) / progress["total"]))
            else:
                self.progress_page.set_description("")
                self.pulsing = True
                self.progress_bar.pulse()
            self.stack.set_visible_child_name("progress")
        elif phase == "failed":
            self.message("dialog-warning-symbolic", "The update did not work",
                         status.get("error") or "", "Try again", "oboro-updater-check.service",
                         details=True)
        elif phase == "ready" and pending:
            self.draw_updates(updates, notes)
            self.stack.set_visible_child_name("updates")
        elif phase == "done":
            failed = status.get("failed_packages") or []
            if failed:
                self.message("dialog-warning-symbolic", "Updates installed, with exceptions",
                             ("These could not be updated: " + ", ".join(failed)
                              + ". The details say why. " + notes).strip(),
                             "Check again", "oboro-updater-check.service", details=True)
            elif status.get("restart_required"):
                self.message("object-select-symbolic", "Updates installed",
                             ("Some of it, such as a new kernel, is used after a restart. "
                              + notes).strip(),
                             "Restart", "restart")
            else:
                self.message("object-select-symbolic", "Updates installed",
                             ("The system is up to date. " + notes).strip(),
                             "Check again", "oboro-updater-check.service")
        else:
            checked = (status.get("checked_at") or "")[:16].replace("T", " ")
            # Someone who holds the newest state back cannot be told from a
            # quiet month; the date is what there is to see.
            own = status.get("own_packages_from")
            firmware = updates.get("firmware") or []
            extra = (f" Firmware updates are available for {len(firmware)} device(s). "
                     "Install them in Software.") if firmware else ""
            self.message("dialog-warning-symbolic" if notes else "object-select-symbolic",
                         "Nothing new found" if notes else "Up to date",
                         ((status.get("message") or "") + (f" Last checked {checked}." if checked else "")
                          + (f" Oboro OS's own packages are from {own}." if own else "")
                          + extra + (" " + notes if notes else "")).strip(),
                         "Check for updates", "oboro-updater-check.service")
        return True


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id="org.oboro.Updater", flags=Gio.ApplicationFlags.DEFAULT_FLAGS)

    def do_activate(self):
        window = self.props.active_window or Window(self)
        window.present()


if __name__ == "__main__":
    sys.exit(App().run(sys.argv))
