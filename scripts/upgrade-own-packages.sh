#!/bin/bash
# Brings an installed Oboro OS 0.8.8 to where it gets new and newer packages
# of our own (the dock, the scroll shim, sexy-oom) with its updates.
#
#   sudo bash scripts/upgrade-own-packages.sh
#
# Run it from a copy of this repository: everything it installs is taken from
# there, nothing is downloaded. It is needed once. Until then nothing of ours
# reaches a system after it was installed: the overlay and the package sets
# were copied then, and the updater asks only Gentoo. What it does:
#
#   1. keeps a copy of every file it changes (/var/lib/oboro/upgrade-own-packages)
#   2. the updater that fetches our packages, and the units it runs from
#   3. our Portage repository in its present state, with the keys the next ones
#      are signed with. The package sets now come with it: those in
#      /etc/portage/sets/distro-* go. What was changed in them by hand is named.
#
# It installs no package. What is new shows up in "Updates" and comes from
# there, with a restore point like any other update.
set -euo pipefail

keep=/var/lib/oboro/upgrade-own-packages
repo=/var/db/repos/oboro

say() { echo ">>> $*"; }
die() { echo "upgrade-own-packages: $*" >&2; exit 1; }

[ $# -eq 0 ] || die "usage: upgrade-own-packages.sh"
src=$(cd "$(dirname "$0")/.." && pwd)
for file in build/assemble-repo.sh build/repo/allowed_signers updater/oboro_updater/overlay.py overlay/profiles/repo_name; do
    [ -f "$src/$file" ] || die "$file is missing: run this from a whole copy of the repository"
done
grep -q -v -E '^(#|$)' "$src/build/repo/allowed_signers" ||
    die "this copy names no key in build/repo/allowed_signers: the system could never check an update of our packages"

[ "$(id -u)" = 0 ] || die "this changes the system: run it with sudo"
! grep -qw 'rd.live.image' /proc/cmdline || die "this is the live system; it is for an installed one"
[ "$(sed -n 's/^ID=//p' /etc/os-release | tr -d '"')" = oboro ] || die "this is not Oboro OS"
version=$(sed -n 's/^VERSION_ID=//p' /etc/os-release | tr -d '"')
case "$version" in
    0.8.[67]) die "this is Oboro OS $version: run scripts/upgrade-to-0.8.8.sh first" ;;
    0.8.8|0.9*) ;;
    *) die "this system is Oboro OS ${version:-of an unknown version}; this is for 0.8.8" ;;
esac
case "$(findmnt -n -o FSROOT / 2>/dev/null)" in
    /@snapshots/*) die "started from a restore point; start the system itself and run this there" ;;
esac
[ -d "$repo" ] || die "$repo is missing"

# The lock the updater itself takes: not in the middle of an update.
mkdir -p /run/oboro-updater
exec 9> /run/oboro-updater/lock
flock -n 9 || die "the updater is running; try again when it is done"
[ ! -e /var/lib/oboro-updater/state.json ] || die "an update is not finished yet; let the updater finish it first"

# --- 1. copies --------------------------------------------------------------------
install -d -m 0700 "$keep"
if [ ! -e "$keep/before.tar" ]; then
    tar -C / -cf "$keep/before.tar.new" --exclude=__pycache__ \
        usr/lib/oboro-updater usr/libexec/oboro-pkg/helper var/db/repos/oboro var/lib/portage/world_sets \
        etc/portage/repos.conf/oboro.conf etc/portage/sets \
        etc/systemd/system/oboro-updater-apply.service etc/systemd/system/oboro-updater-resume.service
    mv "$keep/before.tar.new" "$keep/before.tar"
fi
say "copies of what is changed are in $keep/before.tar"

# --- 2. the updater -----------------------------------------------------------------
install -m 0644 "$src"/updater/oboro_updater/*.py /usr/lib/oboro-updater/oboro_updater/
install -m 0644 "$src"/updater/gui/*.py /usr/lib/oboro-updater/gui/
python3 -m compileall -q /usr/lib/oboro-updater
install -m 0644 "$src/build/portage/repos.conf/oboro.conf" /etc/portage/repos.conf/oboro.conf
# With these an update is not what sexy-oom ends when memory runs out.
install -m 0644 "$src"/build/rootfs-overlay/etc/systemd/system/oboro-updater-{apply,resume}.service /etc/systemd/system/
install -m 0755 "$src/build/rootfs-overlay/usr/libexec/oboro-pkg/helper" /usr/libexec/oboro-pkg/helper
systemctl daemon-reload || say "systemd takes the new units with the next start"
say "the updater looks for our packages from now on"

# --- 3. our repository, and the sets with it ------------------------------------------
number() { grep -s -v -E '^(#|$)' "$1" | head -n 1; }
here=$(number "$repo/metadata/oboro/serial" || true)
ours=$(number "$src/build/repo/serial")
if [ "${here:-0}" -ge "$ours" ]; then
    say "our packages are at number $here already, which is not older than this copy ($ours)"
else
    asked=$(sort -u /var/lib/portage/world_sets)
    PYTHONPATH=/usr/lib/oboro-updater python3 - "$src" << 'REPOSITORY'
import subprocess
import sys

from oboro_updater import overlay

source = sys.argv[1]
overlay.tidy()
tree = overlay.new_tree()
subprocess.run(["bash", f"{source}/build/assemble-repo.sh", source, str(tree)], check=True)
overlay.put_in_place()
REPOSITORY
    say "our packages are at number $ours"
    came=$(comm -13 <(echo "$asked") <(sort -u /var/lib/portage/world_sets) | tr '\n' ' ')
    [ -z "$came" ] || say "sets this system did not have, now part of it: $came"
fi

atoms() { grep -v -E '^[[:space:]]*(#|$)' "$1" | sort -u; }
for old in /etc/portage/sets/distro-*; do
    [ -f "$old" ] || continue
    name=${old##*/}
    if [ ! -f "$repo/sets/$name" ]; then
        say "@$name is not one of ours any more and stays as it is"
        continue
    fi
    came=$(comm -13 <(atoms "$old") <(atoms "$repo/sets/$name") | tr '\n' ' ')
    went=$(comm -23 <(atoms "$old") <(atoms "$repo/sets/$name") | tr '\n' ' ')
    [ -z "$came" ] || say "@$name now has: $came"
    [ -z "$went" ] || say "@$name no longer has: $went(to keep: sudo emerge --noreplace ${went% })"
    rm -f "$old"
done

sets=$(emerge --list-sets --color=n 2>&1) || true
while read -r wanted; do
    grep -qx "${wanted#@}" <<<"$sets" || die "Portage does not know $wanted; what was changed is in $keep/before.tar"
done < /var/lib/portage/world_sets
say "done. Open \"Updates\" and look for updates; what is new is listed there."
