#!/bin/bash
# Puts our Portage repository together the way installed systems have it:
#   assemble-repo.sh <source tree> <destination>
# overlay/ with the package sets, and in metadata/oboro what the updater goes
# by: the number of this state, the keys it is signed with, and where the next
# one comes from (updater/oboro_updater/overlay.py). They are apart in the
# source tree because the image build copies overlay/ early: a new number would
# make it compile everything after that again.
# Used by the image build (install-sources.sh), by make-repo.sh for what is
# published, and by the script that brings installed systems to this.
set -euo pipefail

src=${1:?usage: assemble-repo.sh <source tree> <destination>}
dst=${2:?usage: assemble-repo.sh <source tree> <destination>}

mkdir -p "$dst/sets" "$dst/metadata/oboro"
cp -R "$src/overlay/." "$dst/"
for file in "$src"/build/portage/sets/distro-*; do
    # The tools that make the ISO are never on an installed system.
    [ "${file##*/}" = distro-isotools ] || cp "$file" "$dst/sets/"
done
cp "$src/build/repo/sets.conf" "$dst/sets.conf"
cp "$src/build/repo/serial" "$src/build/repo/allowed_signers" "$src/build/repo/addresses" "$dst/metadata/oboro/"
find "$dst" -type d -exec chmod 0755 {} +
find "$dst" -type f -exec chmod 0644 {} +
