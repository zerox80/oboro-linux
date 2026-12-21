"""Oboro OS's own packages: the newest state of our Portage overlay.

Gentoo's package information comes with ``emerge --sync``. Ours, the overlay
``oboro`` with the package sets the system is made of, is published as a
signed snapshot: an index that names the archive, and the archive itself, on
a plain web server (scripts/make-repo.sh makes both).

What the overlay says is run as root by Portage, so nothing is taken over
that is not signed with one of the keys the system already has. They are part
of the overlay (``metadata/oboro/allowed_signers``), and so are the addresses
it comes from: a new state can bring new ones.

Every state has a number. Only a higher one than the one here is taken: a
signature says who made a state, not that it is the newest, and an old one
with a known hole stays genuinely signed for ever.

The new tree is made ready beside the old one and the two change places in one
step, so Portage always sees a whole one, also after a power cut.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import lzma
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path

REPO = Path("/var/db/repos/oboro")
WORLD_SETS = Path("/var/lib/portage/world_sets")
# Sets made by hand, and those of systems from before the overlay carried them.
USER_SETS = Path("/etc/portage/sets")

NAME = "oboro"
INDEX = "oboro-repo.index"
FORMAT = 1
IDENTITY = "oboro"                      # who signs, in allowed_signers
NAMESPACE = "oboro-repository"          # what for: no other signature of the key counts
SIGNATURE = b"-----BEGIN SSH SIGNATURE-----"
INDEX_LIMIT = 64 * 1024
ARCHIVE_LIMIT = 16 * 1024 * 1024

_ARCHIVE = re.compile(r"oboro-repo-\d+\.tar\.xz")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_DATE = re.compile(r"\d{4}-\d\d-\d\d")

UNREACHABLE = ("Oboro OS's own packages could not be checked: the server they come from "
               "could not be reached.")
NOT_REFRESHED = "Oboro OS's own packages were not brought up to date: "


class OverlayError(Exception):
    """This state is not taken. Says why, in words for the user."""


class Unreachable(OverlayError):
    pass


@dataclass(frozen=True)
class Index:
    serial: int
    date: str
    archive: str
    sha256: str
    size: int


# --- what a tree says about itself ---------------------------------------------

def _about(tree: Path, name: str) -> Path:
    return tree / "metadata/oboro" / name


def _lines(path: Path) -> list[str]:
    """The lines of a file that say something; none if it cannot be read."""
    try:
        lines = [line.strip() for line in path.read_text().splitlines()]
    except (OSError, UnicodeDecodeError):
        return []
    return [line for line in lines if line and not line.startswith("#")]


def serial(tree: Path) -> int:
    """The number of a tree's state; 0 for one from before there were any."""
    lines = _lines(_about(tree, "serial"))
    return int(lines[0]) if lines and lines[0].isascii() and lines[0].isdigit() else 0


def date(tree: Path | None = None) -> str | None:
    """The day a tree's state was published; None if it came with the ISO."""
    lines = _lines(_about(tree or REPO, "date"))
    return lines[0] if lines and _DATE.fullmatch(lines[0]) else None


def addresses(tree: Path) -> list[str]:
    return [line.rstrip("/") for line in _lines(_about(tree, "addresses"))
            if line.startswith("https://")]


def set_names(directory: Path) -> set[str]:
    try:
        return {p.name for p in directory.iterdir() if p.is_file() and not p.name.startswith(".")}
    except OSError:
        return set()


# --- the index -------------------------------------------------------------------

def verify(signed: bytes, signers: Path) -> bytes:
    """The index's text, if one of the signatures under it is by one of
    ``signers``. There can be several: a system that was off while the key
    changed still knows only the old one."""
    start = signed.find(SIGNATURE)
    if start < 0:
        raise OverlayError("what the server handed over is not signed.")
    text = signed[:start]
    for block in signed[start:].split(SIGNATURE)[1:9]:
        with tempfile.NamedTemporaryFile(prefix="oboro-repo-", suffix=".sig") as signature:
            signature.write(SIGNATURE + block)
            signature.flush()
            done = subprocess.run(
                ["ssh-keygen", "-Y", "verify", "-f", str(signers), "-I", IDENTITY,
                 "-n", NAMESPACE, "-s", signature.name],
                input=text, capture_output=True, timeout=60)
        if done.returncode == 0:
            return text
    raise OverlayError("what the server handed over is not signed by Oboro OS.")


def read_index(text: bytes) -> Index:
    """Only ever called with what ``verify`` returned."""
    try:
        data = json.loads(text)
        if data["format"] != FORMAT:
            raise OverlayError("they are published in a form this updater does not know.")
        index = Index(serial=data["serial"], date=data["date"], archive=data["archive"],
                      sha256=data["sha256"], size=data["size"])
        if not (type(index.serial) is int and index.serial > 0 and type(index.size) is int
                and _DATE.fullmatch(index.date) and _ARCHIVE.fullmatch(index.archive)
                and _SHA256.fullmatch(index.sha256)):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise OverlayError("the list of what is new cannot be read.") from None
    return index


# --- a new tree --------------------------------------------------------------------

def unpack(archive: Path, tree: Path) -> None:
    """Only files and directories, readable by everyone, as an overlay has them."""
    try:
        with tarfile.open(archive, "r:xz") as tar:
            for member in tar:
                if not (member.isfile() or member.isdir()):
                    raise OverlayError(f"{member.name} in the archive is neither file nor directory.")
                tar.extract(member, tree, filter="data")
    except (tarfile.TarError, lzma.LZMAError, EOFError) as exc:
        raise OverlayError(f"the archive cannot be unpacked ({exc}).") from exc
    for directory, _, files in os.walk(tree):
        os.chmod(directory, 0o755)
        for name in files:
            os.chmod(os.path.join(directory, name), 0o644)


def examine(tree: Path, index: Index, signed: bytes) -> None:
    """Refuses a tree that is not ours, or that no later state could follow."""
    if _lines(tree / "profiles/repo_name") != [NAME]:
        raise OverlayError("the archive does not hold Oboro OS's packages.")
    if serial(tree) != index.serial:
        raise OverlayError("the archive holds another state than the list says.")
    if not set_names(tree / "sets") or not (tree / "sets.conf").is_file():
        raise OverlayError("the archive holds no package sets.")
    if not addresses(tree):
        raise OverlayError("the archive does not say where the next state comes from.")
    try:
        verify(signed, _about(tree, "allowed_signers"))
    except OverlayError:
        raise OverlayError("the archive does not hold the key it is signed with.") from None


def _exchange(one: Path, other: Path) -> None:
    """Two directories change places, in one step."""
    at_fdcwd, rename_exchange = -100, 2
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.renameat2(at_fdcwd, os.fsencode(one), at_fdcwd, os.fsencode(other), rename_exchange) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(one))


def select_sets(add: set[str], drop: set[str]) -> None:
    """Changes which sets belong to the system (Portage's world_sets)."""
    try:
        lines = WORLD_SETS.read_text().splitlines()
    except FileNotFoundError:
        lines = []
    wanted = [line for line in lines if line.strip().removeprefix("@") not in drop]
    wanted += [f"@{name}" for name in sorted(add) if f"@{name}" not in wanted]
    if wanted == lines:
        return
    new = WORLD_SETS.with_name(WORLD_SETS.name + ".oboro-new")
    with open(new, "w") as handle:
        handle.write("".join(line + "\n" for line in wanted))
        handle.flush()
        os.fsync(handle.fileno())
    if WORLD_SETS.exists():
        shutil.copymode(WORLD_SETS, new)
        there = WORLD_SETS.stat()
        os.chown(new, there.st_uid, there.st_gid)
    os.replace(new, WORLD_SETS)


def _beside(what: str) -> Path:
    """A directory next to the overlay, hidden, on the same file system."""
    return REPO.with_name(f".{REPO.name}-{what}")


def new_tree() -> Path:
    """An empty directory to put a new tree together in."""
    tree = _beside("unpacking")
    if tree.exists():
        shutil.rmtree(tree)
    tree.mkdir(mode=0o755)
    return tree


def _finish_exchange() -> None:
    """What follows the exchange; the old tree is now under the new one's name.

    A set that is new becomes part of the system once, here. Whoever takes it
    out of world_sets later keeps it out: the next old tree has it already.
    """
    old = _beside("new")
    add = set_names(REPO / "sets") - set_names(old / "sets") - set_names(USER_SETS)
    select_sets(add, set())
    # Renamed first: from a half deleted tree this could not be worked out again.
    os.rename(old, _beside("old"))
    shutil.rmtree(_beside("old"))


def tidy() -> None:
    """After a power cut: finishes an exchange, or clears away what is left of
    one that did not happen."""
    for what in ("unpacking", "old"):
        if _beside(what).exists():
            shutil.rmtree(_beside(what))
    if _beside("new").exists():
        if serial(_beside("new")) < serial(REPO):
            _finish_exchange()
        else:
            shutil.rmtree(_beside("new"))


def put_in_place() -> None:
    """The tree put together in ``new_tree()`` becomes the one Portage uses."""
    os.sync()                           # its files are on the disk before its name is
    new = _beside("new")
    os.rename(_beside("unpacking"), new)
    # A set that is gone must not be asked for: Portage then does nothing at all.
    gone = set_names(REPO / "sets") - set_names(new / "sets") - set_names(USER_SETS)
    select_sets(set(), gone)
    _exchange(new, REPO)
    _finish_exchange()


# --- fetching -----------------------------------------------------------------------

def _download(run, url: str, target: Path, limit: int) -> None:
    code, _ = run(["curl", "--fail", "--silent", "--show-error", "--location",
                   "--proto", "=https", "--proto-redir", "=https",
                   "--connect-timeout", "20", "--max-time", "300",
                   "--max-filesize", str(limit), "--output", str(target), url])
    if code != 0 or not target.is_file():
        raise Unreachable(UNREACHABLE)
    if target.stat().st_size > limit:
        raise OverlayError("what the server handed over is too large.")


def _refresh_from(run, address: str, scratch: Path) -> int | None:
    """Takes over the state at one address; its number, or None if the one
    here is already that one."""
    listed = scratch / "index"
    listed.unlink(missing_ok=True)
    _download(run, f"{address}/{INDEX}", listed, INDEX_LIMIT)
    signed = listed.read_bytes()
    index = read_index(verify(signed, _about(REPO, "allowed_signers")))
    here = serial(REPO)
    if index.serial == here:
        return None
    if index.serial < here:
        raise OverlayError(f"the server handed over an older state (number {index.serial} from "
                           f"{index.date}) than the one here (number {here}).")
    archive = scratch / "archive"
    archive.unlink(missing_ok=True)
    _download(run, f"{address}/{index.archive}", archive, ARCHIVE_LIMIT)
    data = archive.read_bytes()
    if len(data) != index.size or hashlib.sha256(data).hexdigest() != index.sha256:
        raise OverlayError("the archive is not the one the list names.")
    tree = new_tree()
    try:
        unpack(archive, tree)
        examine(tree, index, signed)
    except OverlayError:
        shutil.rmtree(tree)
        raise
    put_in_place()
    return index.serial


def refresh(run, log=lambda text: None) -> list[str]:
    """Brings the overlay up to date. Returns what the user should be told:
    nothing when it worked, or when there was nothing new.

    A failure here never stops anything: the packages stay as they are, and
    Gentoo's updates have to come through whatever happens to our server.
    """
    try:
        tidy()
        if not _lines(_about(REPO, "allowed_signers")) or not addresses(REPO):
            log("Oboro OS's own packages: no key or no address here, so none are looked for")
            return []
        problem: OverlayError | None = None
        with tempfile.TemporaryDirectory(prefix="oboro-repo-") as scratch:
            for address in addresses(REPO):
                try:
                    taken = _refresh_from(run, address, Path(scratch))
                except OverlayError as exc:
                    log(f"Oboro OS's own packages from {address}: {exc}")
                    # What a server did wrong says more than that one was away.
                    if problem is None or isinstance(problem, Unreachable):
                        problem = exc
                    continue
                if taken:
                    log(f"Oboro OS's own packages: now at number {taken}")
                return []
    except (OSError, subprocess.SubprocessError) as exc:
        log(f"Oboro OS's own packages: {exc}")
        return [NOT_REFRESHED + f"{getattr(exc, 'strerror', None) or exc}."]
    if isinstance(problem, Unreachable):
        return [UNREACHABLE]
    return [NOT_REFRESHED + str(problem)]
