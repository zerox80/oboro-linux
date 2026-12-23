#!/bin/bash
# Puts the distro's own files into the rootfs image. Usage:
#   install-sources.sh <build context> <root of the image>
# The Containerfile runs it with the build context copied to /ctx and / as the
# root. It replaces what used to be eleven COPY lines: every build step costs
# about two minutes on an image this big, whatever the step does, and a change
# to any of our files redid all of them.
set -euo pipefail

ctx=${1:?usage: install-sources.sh <build context> <root>}
root=${2:?usage: install-sources.sh <build context> <root>}

put() { # <file or directory in the context> <destination in the image>
    local src=$ctx/$1 dst=$root/$2
    if [ -d "$src" ]; then
        mkdir -p "$dst"
        # What .containerignore keeps out of a COPY: bytecode and test caches.
        tar -C "$src" --exclude='__pycache__' --exclude='.pytest_cache' -cf - . |
            tar -C "$dst" --no-same-owner -xpf -
    elif [ -f "$src" ]; then
        install -D -m "$(stat -c %a "$src")" "$src" "$dst"
    else
        echo "install-sources: $1 is not in the build context" >&2
        exit 1
    fi
}

put build/portage/package.use/40-extras etc/portage/package.use/40-extras
put installer/diskguard usr/lib/oboro-installer/diskguard
put installer/oboro_installer usr/lib/oboro-installer/oboro_installer
put updater/oboro_updater usr/lib/oboro-updater/oboro_updater
put updater/gui usr/lib/oboro-updater/gui
put pkgtool/oboro_pkg usr/lib/oboro-pkg/oboro_pkg
put pkgtool/gui usr/lib/oboro-pkg/gui
put scroll/oboro_scroll usr/lib/oboro-scroll/oboro_scroll
put scroll/gui usr/lib/oboro-scroll/gui
put bgapps/oboro_bgapps usr/lib/oboro-bgapps/oboro_bgapps
put bgapps/gui usr/lib/oboro-bgapps/gui
put build/portage/repos.conf/gentoo.conf etc/portage/repos.conf/gentoo.conf
# Our repository as installed systems have it: overlay/ is there already, now
# the package sets come with it. They were in /etc/portage/sets only so that
# each package group could be a layer of its own; Portage takes a set that is
# in both places for a mistake.
bash "$ctx/build/assemble-repo.sh" "$ctx" "$root/var/db/repos/oboro"
rm -f "$root"/etc/portage/sets/distro-*
# Last, so that it can override anything above, as the COPY into / did.
put build/rootfs-overlay .
