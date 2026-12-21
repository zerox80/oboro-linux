#!/usr/bin/env bash
# Makes what installed systems fetch to get new versions of our own packages:
# the overlay with the package sets, as an archive, and a signed index of it.
#
#   scripts/make-repo.sh --key FILE [--key FILE ...]
#
#   --key FILE   the private SSH key to sign with (ssh-keygen asks for its
#                passphrase). Twice while the key changes: a system that was
#                off for a while still knows only the old one.
#
# It is made from the last commit, never from files that are not committed, and
# ends up in out/repo. Nothing is uploaded: the commands for that are printed.
# Before each new state, raise the number in build/repo/serial and commit it.
set -euo pipefail

cd "$(dirname "$0")/.."

die() { echo "make-repo: $*" >&2; exit 1; }

keys=()
while [ $# -gt 0 ]; do
    case "$1" in
        --key) [ -f "${2:-}" ] || die "there is no key at '${2:-}'"; keys+=("$2"); shift 2 ;;
        *) die "usage: make-repo.sh --key FILE [--key FILE ...]" ;;
    esac
done
[ ${#keys[@]} -gt 0 ] || die "usage: make-repo.sh --key FILE [--key FILE ...]"

parts=(overlay build/portage/sets build/repo build/assemble-repo.sh)
[ -z "$(git status --porcelain -- "${parts[@]}")" ] ||
    die "there are changes to ${parts[*]} that are not committed"

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/source" "$tmp/tree"
git archive HEAD "${parts[@]}" | tar -x -C "$tmp/source"
bash "$tmp/source/build/assemble-repo.sh" "$tmp/source" "$tmp/tree"
day=$(date -u +%Y-%m-%d)
echo "$day" > "$tmp/tree/metadata/oboro/date"
chmod 0644 "$tmp/tree/metadata/oboro/date"

value() { grep -v -E '^(#|$)' "$tmp/tree/metadata/oboro/$1" | head -n 1; }
serial=$(value serial)
address=$(value addresses)
case "$serial" in ''|0*|*[!0-9]*) die "build/repo/serial does not hold a number" ;; esac

# The number has to be higher than the published one, or nobody takes the new
# state. Not being able to look is no reason to stop: the first time there is
# nothing to be found.
if curl -fsSL --proto '=https' --max-time 30 -o "$tmp/published" "$address/oboro-repo.index" 2>/dev/null; then
    published=$(sed -n 's/^.*"serial": *\([0-9]*\).*$/\1/p' "$tmp/published" | head -n 1)
    [ "$serial" -gt "${published:-0}" ] ||
        die "number $published is published already: raise build/repo/serial (now $serial) and commit it"
    echo ">>> published is number $published, this is number $serial"
else
    echo ">>> nothing found at $address (is this the first time?); this is number $serial"
fi

out=out/repo
rm -rf "$out"
mkdir -p "$out"
archive=oboro-repo-$serial.tar.xz
tar -C "$tmp/tree" --sort=name --owner=0 --group=0 --numeric-owner \
    --mtime="@$(git log -1 --format=%ct)" -cf - . | xz -9 > "$out/$archive"
printf '{"format": 1, "serial": %s, "date": "%s", "archive": "%s", "sha256": "%s", "size": %s}\n' \
    "$serial" "$day" "$archive" "$(sha256sum "$out/$archive" | cut -d' ' -f1)" "$(stat -c %s "$out/$archive")" \
    > "$tmp/index"
cp "$tmp/index" "$out/oboro-repo.index"
for key in "${keys[@]}"; do
    ssh-keygen -q -Y sign -f "$key" -n oboro-repository < "$tmp/index" > "$tmp/signature" ||
        die "signing with $key did not work"
    cat "$tmp/signature" >> "$out/oboro-repo.index"
done

# What an installed system will do with it, with the same code. Every list of
# keys there ever was is still on some system that has been off since.
git log --format=%H -- build/repo/allowed_signers | while read -r commit; do
    git show "$commit:build/repo/allowed_signers" > "$tmp/signers.$commit" 2>/dev/null || continue
    grep -q -v -E '^(#|$)' "$tmp/signers.$commit" || rm -f "$tmp/signers.$commit"
done
PYTHONPATH=updater python3 - "$out" "$archive" "$tmp" <<'PY' || { rm -rf "$out"; die "installed systems would not take this"; }
import sys
from pathlib import Path
from oboro_updater import overlay

out, archive, tmp = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
signed = (out / overlay.INDEX).read_bytes()
tree = tmp / "check"
tree.mkdir()
try:
    overlay.unpack(out / archive, tree)
    index = overlay.read_index(overlay.verify(signed, tree / "metadata/oboro/allowed_signers"))
    overlay.examine(tree, index, signed)
except overlay.OverlayError as problem:
    sys.exit(f"make-repo: {problem}")
for signers in tmp.glob("signers.*"):
    try:
        overlay.verify(signed, signers)
    except overlay.OverlayError:
        print(f">>> WARNING: systems that still have the keys of commit {signers.suffix[1:9]} will not "
              "take this: sign with a key they know as well (another --key)", file=sys.stderr)
PY

echo ">>> $out: number $serial of $day, $(stat -c %s "$out/$archive") bytes"
case "$address" in
    https://github.com/*/releases/download/*)
        rest=${address#https://github.com/}
        repo=${rest%%/releases/*} tag=${rest##*/}
        echo ">>> to publish it, the archive first and the index that names it last:"
        echo "    gh release view $tag -R $repo >/dev/null 2>&1 || gh release create $tag -R $repo --latest=false --title 'Package repository' --notes 'Installed systems fetch their updates of our own packages here.'"
        echo "    gh release upload $tag $out/$archive -R $repo"
        echo "    gh release upload $tag $out/oboro-repo.index -R $repo --clobber" ;;
    *)
        echo ">>> to publish it, put the archive at $address first and oboro-repo.index last" ;;
esac
