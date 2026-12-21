"""Our own packages: what is taken over from the server, and what is not.

The signatures are real ones, made and checked by ssh-keygen with keys that
exist only while the tests run. Only curl is played.
"""
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

from oboro_updater import overlay, service, state

SOURCE = Path(__file__).resolve().parent.parent.parent
FIRST, SECOND = "https://one.example/repository", "https://two.example/oboro"


@pytest.fixture(scope="session")
def keys(tmp_path_factory):
    """Three key pairs: the one in use, the spare one, and a stranger's."""
    directory = tmp_path_factory.mktemp("keys")
    for name in ("daily", "spare", "stranger"):
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name,
                        "-f", str(directory / name)], check=True)
    return directory


def signers(keys, *names):
    return "# keys\n" + "".join(
        f'oboro namespaces="oboro-repository" {(keys / (name + ".pub")).read_text()}' for name in names)


def tree(path, serial, sets, signed_by, addresses=(FIRST,), day="2026-12-21", repo_name="oboro"):
    """A repository as build/assemble-repo.sh puts it together."""
    about = path / "metadata/oboro"
    for directory in (about, path / "profiles", path / "sets", path / "sys-apps/guard"):
        directory.mkdir(parents=True)
    (path / "profiles/repo_name").write_text(repo_name + "\n")
    (path / "sets.conf").write_text("[oboro sets]\n")
    (path / f"sys-apps/guard/guard-{serial}.ebuild").write_text("EAPI=8\n")
    for name in sets:
        (path / "sets" / name).write_text("sys-apps/guard\n")
    (about / "serial").write_text(f"# number\n{serial}\n")
    (about / "allowed_signers").write_text(signed_by)
    (about / "addresses").write_text("# where\n" + "".join(a + "\n" for a in addresses))
    if day:
        (about / "date").write_text(day + "\n")
    return path


def sign(text, key, namespace="oboro-repository"):
    return subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(key), "-n", namespace],
                          input=text, capture_output=True, check=True).stdout


class Server:
    """What lies behind the addresses, and curl."""

    def __init__(self, scratch, keys):
        self.scratch, self.keys, self.files, self.asked = scratch, keys, {}, []

    def publish(self, serial, sets, key="daily", signed_by=("daily", "spare"), address=FIRST,
                also_signed_with=(), namespace="oboro-repository", change=lambda index: None, **about):
        source = tree(self.scratch / f"source-{len(self.files)}", serial, sets,
                      signers(self.keys, *signed_by), **about)
        archive = self.scratch / "archive.tar.xz"
        with tarfile.open(archive, "w:xz") as tar:
            tar.add(source, ".")
        self.put(serial, archive.read_bytes(), [key, *also_signed_with], address, namespace, change)

    def put(self, serial, data, keys, address=FIRST, namespace="oboro-repository",
            change=lambda index: None):
        name = f"oboro-repo-{serial}.tar.xz"
        index = {"format": 1, "serial": serial, "date": "2026-12-21", "archive": name,
                 "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
        change(index)
        text = json.dumps(index).encode() + b"\n"
        self.files[f"{address}/{name}"] = data
        self.files[f"{address}/oboro-repo.index"] = text + b"".join(
            sign(text, self.keys / key, namespace) for key in keys)

    def __call__(self, argv, on_line=None):
        assert argv[0] == "curl" and "=https" in argv
        url, target = argv[-1], Path(argv[argv.index("--output") + 1])
        self.asked.append(url)
        if url not in self.files:
            return 22, "curl: (22) The requested URL returned error: 404\n"
        target.write_bytes(self.files[url])
        return 0, ""


@pytest.fixture
def server(tmp_path, keys):
    (tmp_path / "server").mkdir()
    return Server(tmp_path / "server", keys)


@pytest.fixture
def system(paths, keys):
    """An installed system at number 3."""
    overlay.REPO.parent.mkdir(parents=True)
    tree(overlay.REPO, 3, ["distro-base", "distro-oboro"], signers(keys, "daily", "spare"),
         addresses=(FIRST, SECOND), day=None)
    overlay.WORLD_SETS.parent.mkdir(parents=True, exist_ok=True)
    overlay.WORLD_SETS.write_text("@distro-base\n@distro-oboro\n@my-own\n")
    return paths


def world_sets():
    return overlay.WORLD_SETS.read_text().split()


def untouched():
    """Still number 3, and nothing left lying about."""
    return (overlay.serial(overlay.REPO) == 3
            and [p.name for p in overlay.REPO.parent.iterdir()] == ["oboro"]
            and world_sets() == ["@distro-base", "@distro-oboro", "@my-own"])


# --- the way it should go ----------------------------------------------------------

def test_a_newer_state_takes_the_place_of_the_old_one(system, server):
    server.publish(4, ["distro-base", "distro-oboro"])
    assert overlay.refresh(server) == []
    assert overlay.serial(overlay.REPO) == 4 and overlay.date() == "2026-12-21"
    assert (overlay.REPO / "sys-apps/guard/guard-4.ebuild").exists()
    assert not (overlay.REPO / "sys-apps/guard/guard-3.ebuild").exists()
    assert [p.name for p in overlay.REPO.parent.iterdir()] == ["oboro"]
    assert world_sets() == ["@distro-base", "@distro-oboro", "@my-own"]


def test_everyone_can_read_what_was_unpacked(system, server):
    old = os.umask(0o077)
    try:
        server.publish(4, ["distro-base"])
        assert overlay.refresh(server) == []
    finally:
        os.umask(old)
    assert overlay.REPO.stat().st_mode & 0o777 == 0o755
    assert (overlay.REPO / "sys-apps/guard").stat().st_mode & 0o777 == 0o755
    assert (overlay.REPO / "sets/distro-base").stat().st_mode & 0o777 == 0o644


def test_the_state_already_here_is_not_fetched_again(system, server):
    server.publish(3, ["distro-base", "distro-oboro"])
    assert overlay.refresh(server) == [] and untouched()
    assert server.asked == [f"{FIRST}/oboro-repo.index"]


def test_without_a_key_nobody_is_asked(system, server):
    (overlay.REPO / "metadata/oboro/allowed_signers").write_text("# none yet\n")
    assert overlay.refresh(server) == [] and server.asked == []


def test_a_system_without_our_repository_is_left_alone(paths, server):
    assert overlay.refresh(server) == [] and server.asked == []


# --- package sets ----------------------------------------------------------------------

def test_a_new_set_becomes_part_of_the_system_once(system, server):
    server.publish(4, ["distro-base", "distro-oboro", "distro-games"])
    assert overlay.refresh(server) == []
    assert world_sets() == ["@distro-base", "@distro-oboro", "@my-own", "@distro-games"]
    # Taken out by the user: the next state does not bring it back.
    overlay.WORLD_SETS.write_text("@distro-base\n@distro-oboro\n@my-own\n")
    server.publish(5, ["distro-base", "distro-oboro", "distro-games"])
    assert overlay.refresh(server) == []
    assert overlay.serial(overlay.REPO) == 5 and "@distro-games" not in world_sets()


def test_a_set_that_is_gone_is_not_asked_for_any_more(system, server):
    """Portage does nothing at all when world_sets names a set it does not know."""
    server.publish(4, ["distro-oboro"])
    assert overlay.refresh(server) == []
    assert world_sets() == ["@distro-oboro", "@my-own"]


def test_the_users_own_sets_are_not_ours_to_change(system, server):
    overlay.USER_SETS.mkdir(parents=True)
    (overlay.USER_SETS / "distro-base").write_text("app-misc/mine\n")
    (overlay.USER_SETS / "distro-games").write_text("games-misc/mine\n")
    server.publish(4, ["distro-oboro", "distro-games"])
    assert overlay.refresh(server) == []
    assert world_sets() == ["@distro-base", "@distro-oboro", "@my-own"]


def test_world_sets_keeps_its_rights(system, server):
    overlay.WORLD_SETS.chmod(0o664)
    server.publish(4, ["distro-base", "distro-oboro", "distro-games"])
    overlay.refresh(server)
    assert overlay.WORLD_SETS.stat().st_mode & 0o777 == 0o664


# --- signatures ---------------------------------------------------------------------------

def test_the_spare_key_is_as_good_and_can_bring_new_ones(system, server):
    server.publish(4, ["distro-base", "distro-oboro"], key="spare", signed_by=("spare", "stranger"))
    assert overlay.refresh(server) == []
    # The key in use before is not known any more, the new one is.
    server.publish(5, ["distro-base", "distro-oboro"], key="daily", signed_by=("daily",))
    assert "not signed by Oboro OS" in overlay.refresh(server)[0]
    assert overlay.serial(overlay.REPO) == 4
    server.publish(5, ["distro-base", "distro-oboro"], key="stranger", signed_by=("stranger",))
    assert overlay.refresh(server) == [] and overlay.serial(overlay.REPO) == 5


def test_one_known_signature_among_several_is_enough(system, server):
    """For a system that was off while the key changed."""
    server.publish(9, ["distro-base", "distro-oboro"], key="stranger", also_signed_with=["daily"],
                   signed_by=("stranger", "spare"))
    assert overlay.refresh(server) == [] and overlay.serial(overlay.REPO) == 9


def test_a_strangers_signature_does_not_count(system, server):
    server.publish(4, ["distro-base"], key="stranger", signed_by=("stranger",))
    notes = overlay.refresh(server)
    assert len(notes) == 1 and "not signed by Oboro OS" in notes[0] and untouched()
    assert not any("tar.xz" in url for url in server.asked)


def test_a_signature_for_something_else_does_not_count(system, server):
    """The same key may sign other things, a commit for example."""
    server.publish(4, ["distro-base"], namespace="git")
    assert "not signed by Oboro OS" in overlay.refresh(server)[0] and untouched()


def test_an_index_that_was_changed_or_not_signed_is_refused(system, server):
    server.publish(4, ["distro-base"])
    url = f"{FIRST}/oboro-repo.index"
    signed = server.files[url]
    server.files[url] = signed.replace(b'"serial": 4', b'"serial": 7')
    assert "not signed by Oboro OS" in overlay.refresh(server)[0] and untouched()
    server.files[url] = signed[:signed.index(overlay.SIGNATURE)]
    assert "is not signed" in overlay.refresh(server)[0] and untouched()


def test_an_archive_other_than_the_signed_one_is_refused(system, server):
    server.publish(4, ["distro-base"])
    server.files[f"{FIRST}/oboro-repo-4.tar.xz"] += b"\0"
    assert "not the one the list names" in overlay.refresh(server)[0] and untouched()


# --- going back ------------------------------------------------------------------------------

def test_an_older_state_is_refused_however_genuine(system, server):
    server.publish(2, ["distro-base", "distro-oboro"])
    notes = overlay.refresh(server)
    assert "older state (number 2 from 2026-12-21)" in notes[0] and "number 3" in notes[0]
    assert untouched()


# --- states nothing could follow, or that are not ours ----------------------------------------

@pytest.mark.parametrize("about, why", [
    ({"signed_by": ("spare",)}, "does not hold the key"),
    ({"addresses": ()}, "where the next state comes from"),
    ({"addresses": ("http://one.example",)}, "where the next state comes from"),
    ({"repo_name": "gentoo"}, "does not hold Oboro OS's packages"),
    ({"change": lambda index: index.update(serial=5)}, "another state than the list says"),
])
def test_a_state_that_would_strand_the_system_is_refused(system, server, about, why):
    server.publish(4, ["distro-base", "distro-oboro"], **about)
    assert why in overlay.refresh(server)[0] and untouched()


def test_a_state_without_sets_is_refused(system, server):
    server.publish(4, [])
    assert "no package sets" in overlay.refresh(server)[0] and untouched()


@pytest.mark.parametrize("change", [
    {"archive": "../../etc/passwd"}, {"serial": "4"}, {"serial": True}, {"sha256": None}, {"date": 5}])
def test_an_index_that_makes_no_sense_is_refused(system, server, change):
    server.publish(4, ["distro-base"], change=lambda index: index.update(change))
    assert "cannot be read" in overlay.refresh(server)[0] and untouched()


def test_an_index_in_a_later_form_says_so(system, server):
    server.publish(4, ["distro-base"], change=lambda index: index.update(format=2))
    assert "a form this updater does not know" in overlay.refresh(server)[0] and untouched()


@pytest.mark.parametrize("name, kind, link", [
    ("profiles/link", tarfile.SYMTYPE, "/etc/passwd"),
    ("profiles/device", tarfile.CHRTYPE, ""),
    ("../outside", tarfile.REGTYPE, ""),
])
def test_an_archive_holds_files_and_directories_in_its_own_place(system, server, tmp_path, name, kind, link):
    archive = tmp_path / "odd.tar.xz"
    with tarfile.open(archive, "w:xz") as tar:
        member = tarfile.TarInfo(name)
        member.type, member.linkname = kind, link
        tar.addfile(member)
    server.put(4, archive.read_bytes(), ["daily"])
    assert len(overlay.refresh(server)) == 1 and untouched()
    assert not (overlay.REPO.parent.parent / "outside").exists()


def test_a_broken_archive_is_refused(system, server):
    server.put(4, b"not an archive", ["daily"])
    assert "cannot be unpacked" in overlay.refresh(server)[0] and untouched()


# --- several addresses -------------------------------------------------------------------------

def test_the_second_address_serves_when_the_first_does_not(system, server):
    server.publish(4, ["distro-base", "distro-oboro"], address=SECOND)
    assert overlay.refresh(server) == [] and overlay.serial(overlay.REPO) == 4


def test_what_a_server_did_wrong_is_told_before_one_that_was_away(system, server):
    assert overlay.refresh(server) == [overlay.UNREACHABLE] and untouched()
    server.publish(4, ["distro-base"], key="stranger", signed_by=("stranger",), address=SECOND)
    assert "not signed by Oboro OS" in overlay.refresh(server)[0]


# --- power cuts ----------------------------------------------------------------------------------

def test_a_power_cut_before_the_exchange_leaves_the_old_state(system, server, monkeypatch):
    server.publish(4, ["distro-base", "distro-oboro", "distro-games"])
    def cut(one, other):
        raise KeyboardInterrupt("power cut")
    with monkeypatch.context() as patch:
        patch.setattr(overlay, "_exchange", cut)
        with pytest.raises(KeyboardInterrupt):
            overlay.refresh(server)
    assert overlay.serial(overlay.REPO) == 3
    assert overlay.refresh(server) == [] and overlay.serial(overlay.REPO) == 4
    assert [p.name for p in overlay.REPO.parent.iterdir()] == ["oboro"]


def test_a_power_cut_after_the_exchange_still_brings_the_new_set(system, server, monkeypatch):
    server.publish(4, ["distro-base", "distro-oboro", "distro-games"])
    def cut():
        raise KeyboardInterrupt("power cut")
    with monkeypatch.context() as patch:
        patch.setattr(overlay, "_finish_exchange", cut)
        with pytest.raises(KeyboardInterrupt):
            overlay.refresh(server)
    assert overlay.serial(overlay.REPO) == 4 and "@distro-games" not in world_sets()
    assert overlay.refresh(server) == [] and "@distro-games" in world_sets()
    assert [p.name for p in overlay.REPO.parent.iterdir()] == ["oboro"]


def test_a_power_cut_while_the_old_tree_is_deleted_brings_no_set_back(system, server):
    """Half of an old tree does not say which sets it had."""
    server.publish(4, ["distro-base", "distro-oboro"])
    overlay.refresh(server)
    overlay.WORLD_SETS.write_text("@distro-oboro\n")
    half = overlay.REPO.with_name(".oboro-old")
    (half / "profiles").mkdir(parents=True)
    unpacked = overlay.REPO.with_name(".oboro-unpacking")
    (unpacked / "profiles").mkdir(parents=True)
    (unpacked / "profiles/repo_name").write_text("oboro\n")
    assert overlay.refresh(server) == [] and world_sets() == ["@distro-oboro"]
    assert [p.name for p in overlay.REPO.parent.iterdir()] == ["oboro"]


# --- a system from before the sets came with the repository -----------------------------------------

def test_the_first_state_does_not_ask_for_the_sets_again(paths, keys):
    """What scripts/upgrade-own-packages.sh does on an installed 0.8.8."""
    repo = overlay.REPO
    (repo / "profiles").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("oboro\n")
    overlay.USER_SETS.mkdir(parents=True)
    for name in ("distro-base", "distro-oboro"):
        (overlay.USER_SETS / name).write_text("x/y\n")
    overlay.WORLD_SETS.parent.mkdir(parents=True, exist_ok=True)
    overlay.WORLD_SETS.write_text("@distro-oboro\n")        # base was taken out by the user
    new = overlay.new_tree()
    new.rmdir()
    tree(new, 1, ["distro-base", "distro-oboro", "distro-fonts"], signers(keys, "daily"))
    overlay.put_in_place()
    assert overlay.serial(repo) == 1 and world_sets() == ["@distro-oboro", "@distro-fonts"]


def test_our_repository_is_put_together_so_that_a_system_would_take_it(tmp_path, keys):
    """The real files, with a key put in: build/assemble-repo.sh."""
    source = tmp_path / "source"
    for part in ("overlay", "build/portage/sets", "build/repo"):
        shutil.copytree(SOURCE / part, source / part)
    allowed = source / "build/repo/allowed_signers"
    allowed.write_text(allowed.read_text() + signers(keys, "daily"))
    made = tmp_path / "made"
    subprocess.run(["bash", str(SOURCE / "build/assemble-repo.sh"), str(source), str(made)], check=True)
    text = b"{}\n"
    number = overlay.serial(made)
    assert number > 0
    overlay.examine(made, overlay.Index(number, "2026-12-21", "", "", 0), text + sign(text, keys / "daily"))
    names = overlay.set_names(made / "sets")
    assert "distro-oboro" in names and "distro-isotools" not in names
    for atom in overlay._lines(made / "sets/distro-oboro"):
        assert list((made / atom).glob("*.ebuild")), f"{atom} is in @distro-oboro and not in overlay/"


# --- within the updater ------------------------------------------------------------------------------

class Machine:
    """Portage with nothing to do, and the server."""

    def __init__(self, server):
        self.server, self.calls = server, []

    def __call__(self, argv, on_line=None):
        self.calls.append(" ".join(argv))
        if argv[0] == "curl":
            return self.server(argv)
        return (0, "/dev/sda2 ext4 0000\n") if argv[0] == "findmnt" else (0, "")


def test_a_check_fetches_our_packages_after_gentoos_and_before_the_list(system, server):
    server.publish(4, ["distro-base", "distro-oboro"])
    machine = Machine(server)
    status = service.Updater(run=machine, sleep=lambda s: None).check()
    order = [next(i for i, call in enumerate(machine.calls) if word in call)
             for word in ("emerge --sync", "curl", "--pretend")]
    assert order == sorted(order)
    assert status["phase"] == "idle" and status["notes"] == []
    assert status["own_packages_from"] == "2026-12-21"


def test_our_server_being_away_does_not_hold_gentoos_updates_back(system, server):
    status = service.Updater(run=Machine(server), sleep=lambda s: None).check()
    assert status["phase"] == "idle" and status["error"] is None
    assert status["notes"] == [overlay.UNREACHABLE]


def test_a_check_without_refreshing_does_not_ask_our_server(system, server):
    service.Updater(run=Machine(server), sleep=lambda s: None).check(sync=False)
    assert server.asked == []


def test_a_full_disk_is_a_note_and_not_the_end_of_the_check(system, server, monkeypatch):
    server.publish(4, ["distro-base"])
    def full(archive, target):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(overlay, "unpack", full)
    status = service.Updater(run=Machine(server), sleep=lambda s: None).check()
    assert status["phase"] == "idle" and "No space left" in status["notes"][0]


def test_a_service_that_waits_for_the_restart_asks_for_one(system, server):
    updater = service.Updater(run=Machine(server), sleep=lambda s: None)
    assert updater.check()["restart_required"] is False
    service.RESTART_FILE.touch()
    assert updater.check()["restart_required"] is True
    service.RESTART_FILE.unlink()               # /run is empty after the restart
    updater.boot()
    assert state.load_status()["restart_required"] is False


def test_fetching_only_ours_by_hand(system, server):
    server.publish(4, ["distro-base", "distro-oboro"])
    machine = Machine(server)
    assert service.Updater(run=machine, sleep=lambda s: None).refresh_own() == []
    assert overlay.serial(overlay.REPO) == 4 and not any("emerge" in call for call in machine.calls)
