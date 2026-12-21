"""The updater's work: looking for updates and installing them.

``check`` refreshes the package information and lists what is pending.
``apply`` installs it in phases: restore point, download, install, finish.
The phase is written to disk before it starts. If the machine is switched off
in the middle, ``apply(resume=True)`` at the next start redoes that phase and
goes on from there. Every phase is safe to repeat: packages that are already
up to date are skipped, and a package cut off half-way is installed again.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import subprocess
import time
from pathlib import Path

from . import emerge, flatpak, nvidia, overlay, snapshots, state

LOCK_FILE = Path("/run/oboro-updater/lock")
# Secure Boot: set up by the installer on UEFI (usr/libexec/distro/secureboot).
SECUREBOOT_TOOL = "/usr/libexec/distro/secureboot"
SECUREBOOT_CONFIG = Path("/etc/oboro/secureboot/config")
DOWNLOAD_ATTEMPTS = 6
DOWNLOAD_RETRY_SECONDS = 30
# The package information comes as Gentoo's daily snapshot. Its signature
# covers what is in it, not when it was made: someone between this computer
# and the server can keep the newest ones from it and hand over an older,
# genuinely signed one, and the sync still ends without an error. So a
# refresh only counts when the snapshot is younger than this.
REPO_TIMESTAMP = Path("/var/db/repos/gentoo/metadata/timestamp.x")
SNAPSHOT_MAX_AGE = 3 * 24 * 3600
# Left by a package that switched a service on which only starts with the
# system (see overlay/sys-apps/sexy-oom). In /run: gone after the restart.
RESTART_FILE = Path("/run/oboro-updater/restart-required")


RESTORE_POINT_NOTE = ("This is a restore point. Updates are installed from the normal system, "
                      "so restart first.")
# What a failed download looks like when the cause is the network and not Portage.
_OFFLINE = re.compile(r"unreachable|resolve host|name resolution|timed out|connection (?:refused|reset)"
                      r"|fetch failed|couldn't download|error fetching", re.IGNORECASE)


class UpdateError(Exception):
    """An update step failed in a way the user should be told about."""


# Portage ends a conflict report with a pointer to the handbook; the lines
# before it say what the conflict is.
_BOILERPLATE = re.compile(r"^(For more information about|section of the Gentoo Linux|https://wiki\.gentoo\.org)")


def tail(output: str, lines: int = 6) -> str:
    """The last few lines of a command's output, for an error message."""
    kept = [l for l in output.strip().splitlines() if l.strip() and not _BOILERPLATE.match(l)]
    return "\n".join(kept[-lines:])


def run_logged(argv: list[str], on_line=None) -> tuple[int, str]:
    """Run a command, append its output to the log, return (code, output)."""
    state.LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    output: list[str] = []
    with open(state.LOG_FILE, "a") as log:
        log.write(f"\n[{state.now()}] $ {' '.join(argv)}\n")
        log.flush()
        try:
            process = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       stdin=subprocess.DEVNULL, text=True, errors="replace")
        except OSError as exc:
            log.write(f"{exc}\n")
            return 127, str(exc)
        for line in process.stdout:
            log.write(line)
            output.append(line)
            if on_line:
                on_line(line.rstrip("\n"))
        code = process.wait()
        log.write(f"[exit {code}]\n")
    return code, "".join(output)


def newest_kernel(modules_dir: Path = Path("/lib/modules")) -> str | None:
    def key(name: str):
        return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", name)]
    try:
        names = sorted((p.name for p in modules_dir.iterdir() if p.is_dir()), key=key)
    except OSError:
        return None
    return names[-1] if names else None


def running_kernel() -> str:
    return os.uname().release


def log_note(text: str) -> None:
    """A line of the updater's own in the log, next to the commands' output."""
    try:
        state.LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(state.LOG_FILE, "a") as log:
            log.write(f"\n[{state.now()}] {text}\n")
    except OSError:
        pass


class Updater:
    def __init__(self, run=run_logged, sleep=time.sleep):
        self.run = run
        self.sleep = sleep
        self.snapshots = snapshots.Snapshots(lambda argv: run(argv))
        self.status = state.load_status()
        self.server_unreachable = False
        self.flatpak_updated = False        # set by the last phase of an installation

    def _running_snapshot(self) -> str | None:
        return snapshots.running_snapshot(self.snapshots.root())

    def _restart_needed(self) -> bool:
        """A newer kernel is installed than the one running, or a package waits
        for a restart. Worked out afresh each time: after the restart it has to
        turn false by itself."""
        if RESTART_FILE.exists():
            return True
        newest = newest_kernel()
        return bool(newest and newest != running_kernel())

    def _kept_this_boot(self) -> str | None:
        """The restore point that was made the system since this start."""
        boot_id = state.boot_id()
        saved = state.read_json(state.KEPT_FILE)
        if boot_id and saved.get("boot_id") == boot_id:
            return saved.get("snapshot") or "unknown"
        return None

    # --- status ---------------------------------------------------------------

    def publish(self, **changes) -> None:
        self.status.update(changes)
        state.write_json(state.STATUS_FILE, self.status)

    def _progress(self, phase_message: str):
        def on_line(line: str) -> None:
            found = emerge.parse_progress(line)
            if found:
                step, current, total, item = found
                self.publish(message=phase_message,
                             progress={"current": current, "total": total, "item": item, "step": step})
        return on_line

    def _lock(self):
        LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
        handle = open(LOCK_FILE, "w")
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise UpdateError("the updater is already running") from None
        return handle

    # --- looking --------------------------------------------------------------

    def _pending(self) -> tuple[list[dict], str | None]:
        """What Portage would change, and an error if it cannot work it out.
        With a conflict Portage lists the packages and still exits 1: that list
        is not something that can be installed."""
        code, output = self.run(emerge.pretend_argv())
        self.server_unreachable = emerge.UNREACHABLE in output
        updates = [u.as_dict() for u in emerge.parse_pretend(output)]
        if code != 0:
            return updates, tail(output) or "Portage could not work out the updates"
        return updates, None

    def check(self, sync: bool = True) -> dict:
        lock = self._lock()
        try:
            running = self._running_snapshot()
            if running:
                # A restore point is the system as it was. Its list of pending
                # updates would be installed into the wrong subvolume.
                self.publish(phase="idle", message=RESTORE_POINT_NOTE, progress=None, error=None,
                             running_snapshot=running)
                return self.status
            self.publish(phase="checking", message="Looking for updates", progress=None, error=None,
                         notes=[], restart_required=self._restart_needed())
            synced = True
            if sync:
                code, _ = self.run(["emerge", "--sync", "--quiet"])
                synced = code == 0
            stale = self._snapshot_too_old() if sync and synced else None
            # Our own packages, apart from Gentoo's: when our server is away or
            # hands over something wrong, that is worth a line and no more.
            # Gentoo's security updates do not wait for it.
            own_notes = overlay.refresh(self.run, log_note) if sync and synced else []
            # Before the list is worked out: a hold put in place here changes it.
            try:
                driver_notes, _ = self._keep_driver_series(fetch=False)
            except OSError:
                driver_notes = ["The NVIDIA driver could not be checked against the graphics card "
                                "in this computer."]
            system, error = self._pending()
            if error:
                system = []
            if not error and (not synced or (sync and self.server_unreachable)):
                # Without the servers there is no telling what is new. Saying
                # "up to date" now would be a guess; the last result is kept.
                self.publish(phase="failed", progress=None, message="",
                             error="The update servers could not be reached. "
                                   "Is this computer online?")
                return self.status
            if not error and stale:
                # Saying "up to date" now would hide every security update
                # published since; the last result is kept.
                self.publish(phase="failed", progress=None, message="",
                             error=f"The package information could not be brought up to date: the newest "
                                   f"the update server handed over is from {stale}. Updates published since "
                                   "then cannot be seen. If this does not go away, the network may be "
                                   "keeping newer ones from this computer.")
                return self.status

            notes = own_notes + driver_notes
            code, output = self.run(flatpak.list_argv())
            if code == 0:
                apps = flatpak.parse_updates(output)
            else:
                # Not being able to look is not the same as there being nothing.
                apps = self.status["updates"].get("flatpak", [])
                notes.append("Flatpak applications could not be checked.")

            firmware = []
            code, output = self.run(["fwupdmgr", "get-updates", "--json", "--no-unreported-check"])
            if code == 0:
                try:
                    for device in json.loads(output).get("Devices", []):
                        for release in device.get("Releases", [])[:1]:
                            firmware.append({"name": device.get("Name", "Device"),
                                             "new": release.get("Version", "")})
                except ValueError:
                    pass

            updates = {"system": system, "flatpak": apps, "firmware": firmware}
            # Firmware is shown but not installed here, so it is not "ready".
            installable = len(system) + len(apps)
            self.publish(
                phase="failed" if error else ("ready" if installable else "idle"),
                message="", error=error, updates=updates, checked_at=state.now(),
                running_snapshot=None, kept_snapshot=self._kept_this_boot(),
                failed_packages=[], notes=notes, own_packages_from=overlay.date(),
            )
            state.write_json(state.LAST_CHECK_FILE, self.status)
            return self.status
        finally:
            lock.close()

    def refresh_own(self) -> list[str]:
        """Only our own packages' state, for whoever runs emerge by hand."""
        lock = self._lock()
        try:
            if self._running_snapshot():
                raise UpdateError(RESTORE_POINT_NOTE)
            return overlay.refresh(self.run, log_note)
        finally:
            lock.close()

    # --- installing -----------------------------------------------------------

    def apply(self, resume: bool = False) -> dict:
        lock = self._lock()
        try:
            saved = state.read_json(state.STATE_FILE) if resume else {}
            if resume and not saved:
                return self.status          # nothing was interrupted
            if self._running_snapshot():
                # A restore point is the state from before the update. It never
                # carries on with the update it exists to undo, and an update
                # started from it would land in the wrong subvolume.
                if resume:
                    state.STATE_FILE.unlink(missing_ok=True)
                    return self.status
                raise UpdateError(RESTORE_POINT_NOTE)
            if not resume and not state.pending_count(self.status):
                # Nothing was offered (firmware is only listed). Making a
                # restore point for that would push an older one out.
                self.publish(phase="idle", message="There is nothing to install.", progress=None,
                             error=None)
                return self.status
            work = saved or {"started_at": state.now(), "snapshot": None, "phase": None}
            start = state.PHASES.index(state.next_phase(work.get("phase")))
            self.publish(error=None, failed_packages=work.get("failed_packages", []), notes=[],
                         finished_at=None, snapshot=work.get("snapshot"))
            try:
                for phase in state.PHASES[start:]:
                    # Recorded first: after a power cut this is the phase to redo.
                    work["phase"] = phase
                    state.write_json(state.STATE_FILE, work, mode=0o600)
                    getattr(self, f"_phase_{phase}")(work, resume)
            except (UpdateError, OSError) as exc:
                # An OSError is a full or failing disk. Left uncaught it would end
                # the run with the status still on "downloading", and every
                # restart would resume that phase and fail the same way unseen.
                if not isinstance(exc, UpdateError):
                    exc = UpdateError(f"The update could not go on: {exc.strerror or exc}")
                try:
                    state.STATE_FILE.unlink(missing_ok=True)
                except OSError:
                    pass
                self.publish(phase="failed", error=str(exc), progress=None, message="")
                return self.status
            state.STATE_FILE.unlink(missing_ok=True)

            notes = list(work.get("notes", []))
            system, error = self._pending()
            if error and not system:
                notes.append("What is still pending could not be worked out.")
            self.status["updates"]["system"] = system
            if self.flatpak_updated:
                self.status["updates"]["flatpak"] = []
            self.publish(phase="done", progress=None, finished_at=state.now(),
                         restart_required=self._restart_needed(), message="", notes=notes)
            state.write_json(state.LAST_CHECK_FILE, self.status)
            return self.status
        finally:
            lock.close()

    def _phase_snapshot(self, work: dict, resume: bool) -> None:
        self.publish(phase="snapshot", message="Creating a restore point", progress=None)
        name = work.get("snapshot")
        if name and self.snapshots.exists(name):
            return                          # taken before the interruption
        name = snapshots.snapshot_name(time.localtime())
        try:
            created = self.snapshots.create(name)
        except snapshots.SnapshotError as exc:
            raise UpdateError(f"The restore point could not be created: {exc}") from exc
        work["snapshot"] = name if created else None
        state.write_json(state.STATE_FILE, work, mode=0o600)
        self.publish(snapshot=work["snapshot"])

    def _download(self, attempts: int) -> tuple[int, str]:
        for attempt in range(attempts):
            code, output = self.run(emerge.fetch_argv(), self._progress("Downloading updates"))
            if code == 0 or attempt + 1 == attempts:
                return code, output
            self.publish(message="Waiting for the network")
            self.sleep(DOWNLOAD_RETRY_SECONDS)
        return 1, ""

    def _phase_downloading(self, work: dict, resume: bool) -> None:
        self.publish(phase="downloading", message="Downloading updates", progress=None)
        # Right after a restart the network may not be up yet.
        code, output = self._download(DOWNLOAD_ATTEMPTS if resume else 1)
        if code == 0:
            # Once the network is known to work: the driver's new series may
            # have to be downloaded to be checked.
            notes, changed = self._keep_driver_series(fetch=True)
            if notes:
                work["notes"] = notes
                state.write_json(state.STATE_FILE, work, mode=0o600)
            if changed:
                # The hold changes what is installed; fetch what that needs.
                code, output = self._download(1)
        if code == 0:
            self._prune_restore_points()
            return
        # Nothing was installed. The restore point taken for this attempt
        # describes the system as it still is, so it is not worth keeping;
        # otherwise every failed attempt would push an older one out.
        self._discard_restore_point(work)
        if _OFFLINE.search(output):
            raise UpdateError("The updates could not be downloaded. Is this computer online?\n"
                              + tail(output))
        raise UpdateError("The updates could not be downloaded:\n" + tail(output))

    def _phase_installing(self, work: dict, resume: bool) -> None:
        self.publish(phase="installing", message="Installing updates", progress=None)
        code, output = self.run(emerge.install_argv(), self._progress("Installing updates"))
        failed = emerge.parse_failed(output)
        if code != 0 and not failed:
            if not emerge.merged_count(output):
                raise UpdateError("The updates could not be installed:\n" + tail(output))
            # Something was installed and the summary was not recognised.
            # Stopping here would skip the finishing steps for what was installed.
            failed = ["Some packages"]
        work["failed_packages"] = failed
        state.write_json(state.STATE_FILE, work, mode=0o600)
        self.publish(failed_packages=failed)

    def _phase_finishing(self, work: dict, resume: bool) -> None:
        self.publish(phase="finishing", message="Finishing", progress=None)
        self.run(["emerge", "--ask=n", "--getbinpkg", "--quiet-build=y", "--color=n",
                  "@preserved-rebuild"])
        failed = list(work.get("failed_packages", []))
        code, _ = self.run(flatpak.update_argv())
        self.flatpak_updated = code == 0
        if not self.flatpak_updated:
            failed.append("Flatpak applications")
            self.publish(failed_packages=failed)
        # With Secure Boot on, a kernel or GRUB that is not signed with this
        # computer's key does not start. Kernels are signed as they are
        # installed; this signs any that slipped through, and renews GRUB and
        # shim on the ESP when their packages changed.
        if SECUREBOOT_CONFIG.exists():
            code, output = self.run([SECUREBOOT_TOOL, "refresh"])
            if code != 0:
                failed.append("Secure Boot signatures")
                self.publish(failed_packages=failed)
        # A new kernel only starts once the boot menu knows about it. Made
        # inside the system and put on /boot as a new file: grub-mkconfig
        # itself would write through a link left on the unencrypted /boot.
        try:
            snapshots.make_boot_menu(self.run, existing_only=True)
        except snapshots.SnapshotError as exc:
            log_note(f"The boot menu was not made anew: {exc}")
            failed.append("Boot menu")
            self.publish(failed_packages=failed)

    def _snapshot_too_old(self) -> str | None:
        """The date of the package information, if it is older than it may be
        right after a refresh (or cannot be read); None when it is recent."""
        try:
            stamp = int(REPO_TIMESTAMP.read_text().split()[0])
        except (OSError, ValueError, IndexError):
            return "an unknown day"
        if time.time() - stamp > SNAPSHOT_MAX_AGE:
            return time.strftime("%Y-%m-%d", time.gmtime(stamp))
        return None

    # --- the NVIDIA driver's series -------------------------------------------

    def _portageq(self, args: list[str], pattern: str) -> str:
        """The line of portageq's answer that matches; empty if there is none."""
        code, output = self.run(["portageq", *args])
        found = [l.strip() for l in output.splitlines() if re.match(pattern, l.strip())]
        return found[-1] if code == 0 and found else ""

    def _driver_version(self, query: str) -> str:
        """'595.112.07-r2': installed (best_version) or what an update would
        install (best_visible); empty if none."""
        atom = self._portageq([query, "/", nvidia.PACKAGE], rf"^{re.escape(nvidia.PACKAGE)}-\d")
        return atom[len(nvidia.PACKAGE) + 1:]

    def _coming_list(self, version: str, fetch: bool) -> dict | None:
        """NVIDIA's list of supported cards for a driver version, or None."""
        distdir = self._portageq(["envvar", "DISTDIR"], r"^/\S*$")
        if not distdir:
            return None
        path = nvidia.run_file(Path(distdir), version)
        if path is None and fetch:
            # NVIDIA's own file, also when a ready-made package would be used:
            # the list is in it, and Portage checks it against the checksums
            # in Gentoo's signed repository.
            self.run(["emerge", "--fetchonly", "--oneshot", "--nodeps", "--usepkg=n",
                      "--getbinpkg=n", "--color=n", f"={nvidia.PACKAGE}-{version}"],
                     self._progress("Downloading updates"))
            path = nvidia.run_file(Path(distdir), version)
        return nvidia.parse_list(nvidia.list_from_run(path)) if path else None

    def _keep_driver_series(self, fetch: bool) -> tuple[list[str], bool]:
        """Keeps an update from moving the NVIDIA driver to a series that no
        longer supports the graphics card in this computer (see nvidia.py).

        ``fetch``: the new series' file may be downloaded to be checked.
        Returns what the user should be told, and whether the mask changed,
        which changes what an update installs.
        """
        cards = nvidia.display_cards()
        if not cards:
            return [], False
        # A hold made without a check is lifted: it is checked again now.
        changed = nvidia.lift_provisional()
        notes: list[str] = []
        # A card's legacy branch can be newer than the installed series; that
        # series is then checked in the next round. The ceiling falls each time.
        for _ in range(4):
            installed = self._driver_version("best_version")
            coming = self._driver_version("best_visible")
            if not installed or not coming:
                break
            have, new = nvidia.series(installed), nvidia.series(coming)
            if new <= have:
                break
            supported = self._coming_list(coming, fetch)
            if supported is None and not fetch:
                notes.append(f"Before the NVIDIA driver moves to its {new} series, the update "
                             "checks that NVIDIA still supports the graphics card in this computer.")
                break
            if supported is None:
                nvidia.write_hold(
                    f">={nvidia.PACKAGE}-{have + 1}",
                    [f"Whether NVIDIA's {new} driver series supports the graphics",
                     "card in this computer could not be checked. The updater checks again",
                     "the next time it looks for updates."],
                    provisional=True)
                notes.append(f"The NVIDIA driver stays on its {have} series for now: whether its "
                             f"{new} series still supports the graphics card in this computer "
                             "could not be checked. This is tried again at the next update.")
                changed = True
                break
            hold = nvidia.decide(supported, nvidia.installed_list(installed), cards, have, new)
            if hold is None:
                break                       # the new series supports the card: it may come
            if hold.last_series is None:
                why = (f"NVIDIA's list for its {new} series does not name the {hold.card} "
                       "in this computer")
                last = "NVIDIA's list does not name it."
            else:
                why = f"its {new} series no longer supports the {hold.card} in this computer"
                last = f"NVIDIA names {hold.last_series} as its last series."
            nvidia.write_hold(hold.atom, [f"NVIDIA's {new} driver series does not support the",
                                          f"{hold.card} (PCI id {hold.pci_id}) in this computer.",
                                          last])
            kept = hold.ceiling - 1
            notes.append(f"The NVIDIA driver stays on its {kept} series: {why}." if kept == have else
                         f"The NVIDIA driver goes no further than its {kept} series: {why}.")
            changed = True
        return notes, changed

    # --- restore points -------------------------------------------------------

    def _prune_restore_points(self) -> None:
        try:
            self.snapshots.prune()
        except snapshots.SnapshotError:
            pass                            # too many restore points are no reason to stop

    def _discard_restore_point(self, work: dict) -> None:
        name = work.get("snapshot")
        if not name:
            return
        try:
            self.snapshots.discard(name)
        except snapshots.SnapshotError:
            return                          # left behind; the next update prunes it
        work["snapshot"] = None
        self.publish(snapshot=None)

    def keep_snapshot(self, name: str | None = None) -> str:
        lock = self._lock()
        try:
            if self._kept_this_boot():
                raise UpdateError("A restore point was already kept since this start. "
                                  "Restart to finish.")
            # Recorded before the work: if the machine stops half-way, a second
            # try in this start must not set aside what the first one produced.
            state.write_json(state.KEPT_FILE, {"boot_id": state.boot_id(), "at": state.now(),
                                               "snapshot": name or self._running_snapshot()})
            try:
                kept = self.snapshots.keep(name)
            except Exception:
                state.KEPT_FILE.unlink(missing_ok=True)     # nothing changed; may be tried again
                raise
            self.publish(message=f"The restore point of {snapshots.label(kept)} is now the "
                                 "system. Restart to finish.", restart_required=True,
                         kept_snapshot=kept)
            return kept
        finally:
            lock.close()

    def boot(self) -> None:
        """Housekeeping at every start."""
        self.snapshots.clear_boot_once()
        kept = self._kept_this_boot()
        self.publish(running_snapshot=self._running_snapshot(), kept_snapshot=kept,
                     restart_required=bool(kept) or self._restart_needed())
