import shutil
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from oboro_updater import nvidia, overlay, service, snapshots, state  # noqa: E402

UUID = "99038f15-f694-4156-b8ea-bfe17924531d"
KERNEL = "6.18.9-gentoo-dist-bin"
# What the stand-in for grub-mkconfig writes.
MENU = "menuentry 'Oboro OS' {\n\tchainloader /oboro-uki/oboro-6.18.9-gentoo-dist-bin.efi\n}\n"


@pytest.fixture
def paths(tmp_path, monkeypatch):
    """Point every file the updater writes at a temporary directory."""
    monkeypatch.setattr(state, "STATUS_FILE", tmp_path / "run/status.json")
    monkeypatch.setattr(state, "STATE_FILE", tmp_path / "var/state.json")
    monkeypatch.setattr(state, "LAST_CHECK_FILE", tmp_path / "var/last-check.json")
    monkeypatch.setattr(state, "KEPT_FILE", tmp_path / "var/kept.json")
    monkeypatch.setattr(state, "LOG_FILE", tmp_path / "log/updater.log")
    monkeypatch.setattr(service, "LOCK_FILE", tmp_path / "run/lock")
    monkeypatch.setattr(service, "SECUREBOOT_CONFIG", tmp_path / "etc/secureboot/config")
    # Package information as fresh as a refresh leaves it.
    timestamp = tmp_path / "repo/metadata/timestamp.x"
    timestamp.parent.mkdir(parents=True)
    timestamp.write_text(f"{int(time.time()) - 3600} (an hour ago)\n")
    monkeypatch.setattr(service, "REPO_TIMESTAMP", timestamp)
    # No packages of our own unless a test puts them there.
    monkeypatch.setattr(overlay, "REPO", tmp_path / "db/repos/oboro")
    monkeypatch.setattr(overlay, "WORLD_SETS", tmp_path / "var/world_sets")
    monkeypatch.setattr(overlay, "USER_SETS", tmp_path / "etc/portage/sets")
    monkeypatch.setattr(service, "RESTART_FILE", tmp_path / "run/restart-required")
    # The machine the tests run on must not decide what they see.
    boot_id = tmp_path / "boot_id"
    boot_id.write_text("a1b2c3d4-0000-4000-8000-000000000001\n")
    monkeypatch.setattr(state, "BOOT_ID_FILE", boot_id)
    monkeypatch.setattr(service, "newest_kernel", lambda: KERNEL)
    monkeypatch.setattr(service, "running_kernel", lambda: KERNEL)
    # No graphics card unless a test puts one in; the real /sys could have one.
    monkeypatch.setattr(nvidia, "SYSFS", tmp_path / "sys")
    monkeypatch.setattr(nvidia, "DOC_DIR", tmp_path / "usr/share/doc")
    monkeypatch.setattr(nvidia, "MASK_FILE", tmp_path / "etc/portage/package.mask/oboro-nvidia-series")
    # Never the /boot of the machine the tests run on, nor its /run.
    monkeypatch.setattr(snapshots, "BOOT", tmp_path / "boot")
    monkeypatch.setattr(snapshots, "MENU_WORK", tmp_path / "run/menu")
    return tmp_path


class FakeBtrfs:
    """A btrfs volume in a temporary directory and the commands the updater
    runs against it: findmnt, mount, ``btrfs subvolume ...``. Subvolumes are
    plain directories; a snapshot is a copy."""

    MENU = MENU                             # what its grub-mkconfig writes

    def __init__(self, top: Path):
        self.top = top
        self.running = "@"                  # the subvolume mounted as /
        self.boot_uuid = None               # set: /boot is a partition of its own
        self.calls: list[str] = []
        self.fail: dict[str, str] = {}      # part of a command -> its error output
        for subvolume in ("@", "@home", "@snapshots"):
            (top / subvolume).mkdir(parents=True)
        self.write("@/etc/fstab", f"UUID={UUID}  /      btrfs  subvol=@,noatime,compress=zstd:1      0 0\n"
                                  f"UUID={UUID}  /home  btrfs  subvol=@home,noatime,compress=zstd:1  0 0\n")
        self.write(f"@/boot/kernel-{KERNEL}", "kernel")
        self.write(f"@/boot/initramfs-{KERNEL}.img", "initramfs")
        (top / "@/boot/grub").mkdir()
        self.write("@/usr/share/system-version", "before")

    def write(self, relative: str, text: str) -> None:
        path = self.top / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def read(self, relative: str) -> str | None:
        path = self.top / relative
        return path.read_text() if path.exists() else None

    def names(self, directory: str = "@snapshots") -> list[str]:
        return sorted(p.name for p in (self.top / directory).iterdir())

    def top_level(self) -> list[str]:
        return sorted(p.name for p in self.top.iterdir())

    def restore_point(self, name: str, version: str = "before") -> None:
        """A restore point as the updater makes it: a snapshot of ``@`` whose
        fstab names the snapshot."""
        shutil.copytree(self.top / "@", self.top / "@snapshots" / name, symlinks=True)
        self.write(f"@snapshots/{name}/usr/share/system-version", version)
        fstab = self.top / "@snapshots" / name / "etc/fstab"
        fstab.write_text(snapshots.fstab_for(fstab.read_text(), f"@snapshots/{name}"))

    def ran(self, text: str) -> list[str]:
        return [c for c in self.calls if text in c]

    def __call__(self, argv, on_line=None):
        line = " ".join(str(a) for a in argv)
        self.calls.append(line)
        for part, output in self.fail.items():
            if part in line:
                return 1, output
        command = argv[0]
        if command == "findmnt" and "--mountpoint" in argv:
            # An encrypted system's /boot is a partition of its own; otherwise
            # /boot is no mount point at all.
            return (0, f"/dev/vda1 ext4 {self.boot_uuid}\n") if self.boot_uuid else (1, "")
        if command == "findmnt":
            return 0, f"/dev/vda2[/{self.running}] btrfs {UUID}\n"
        if argv[:3] == ["btrfs", "subvolume", "create"]:
            Path(argv[3]).mkdir()
        elif argv[:3] == ["btrfs", "subvolume", "snapshot"]:
            source, target = Path(argv[3]), Path(argv[4])
            if target.exists():
                return 1, f"ERROR: cannot snapshot '{source}': File exists\n"
            shutil.copytree(source, target, symlinks=True)
        elif argv[:3] == ["btrfs", "subvolume", "delete"]:
            shutil.rmtree(argv[-1], ignore_errors=True)
        elif command == "grub-mkconfig":
            # Into the file it is told, as the real one does.
            Path(argv[2]).write_text(MENU)
        elif command == snapshots.SECUREBOOT_TOOL and argv[1] == "restore-uki":
            # The newest kernel, as an image of its own for the restore point.
            image = snapshots.BOOT / snapshots.RESTORE_DIR / argv[2] / f"oboro-{KERNEL}.efi"
            image.parent.mkdir(parents=True, exist_ok=True)
            image.write_text(f"image of {KERNEL} for {argv[3]}")
            return 0, f"{image}\n"
        elif command == snapshots.SECUREBOOT_TOOL and argv[1] == "unpack-uki":
            version = Path(argv[2]).name[len("oboro-"):-len(".efi")]
            (snapshots.BOOT / f"kernel-{version}").write_text("kernel from the image")
            (snapshots.BOOT / f"initramfs-{version}.img").write_text("initramfs from the image")
            return 0, f"{version}\n"
        return 0, ""                        # mount, umount, sync, grub-editenv, secureboot refresh


@pytest.fixture
def btrfs(paths, monkeypatch):
    cmdline = paths / "cmdline"
    cmdline.write_text(f"BOOT_IMAGE=/@/boot/kernel-{KERNEL} root=UUID={UUID} ro rootflags=subvol=@ quiet")
    monkeypatch.setattr(snapshots, "TOP", paths / "top")
    monkeypatch.setattr(snapshots, "CMDLINE_FILE", cmdline)
    return FakeBtrfs(paths / "top")
