#!/usr/bin/env bash
# Tests how installed systems get our own packages, with the real Portage, in
# a container of the rootfs image (build/build.sh --image makes it).
#
#   scripts/test-repo.sh            everything but compiling; needs no network
#   scripts/test-repo.sh --build    also installs sexy-oom from the overlay, as
#                                   a system does that gets it with an update:
#                                   fetches its source, takes a few minutes
#
# The container starts as an installed 0.8.8. scripts/upgrade-own-packages.sh
# is run in it, then new states are published on a server in the container and
# fetched. The keys are made for this run and gone after it. What is tested is
# the working tree. Environment: IMAGE_TAG.
set -euo pipefail

cd "$(dirname "$0")/.."
. ./distro.conf

build=0
case "${1:-}" in
    "") ;;
    --build) build=1 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
esac
image=localhost/${DISTRO_ID}-rootfs:${IMAGE_TAG:-latest}
podman image exists "$image" || { echo "$image is missing: run build/build.sh --image" >&2; exit 1; }

work=$PWD/out/test-repo
rm -rf "$work"
mkdir -p "$work/keys" "$work/states"
trap 'rm -rf "$work"' EXIT
for name in daily stranger; do ssh-keygen -q -t ed25519 -N '' -C "$name" -f "$work/keys/$name"; done

# The working tree in a git repository of its own: make-repo.sh publishes
# commits. The test's key and the address in the container go into it.
src=$work/source
mkdir "$src"
git ls-files -z --cached --others --exclude-standard -- build overlay updater scripts pkgtool distro.conf |
    while IFS= read -r -d '' file; do [ ! -e "$file" ] || printf '%s\0' "$file"; done |
    tar --null -T - -cf - | tar -C "$src" -xf -
echo "oboro namespaces=\"oboro-repository\" $(cat "$work/keys/daily.pub")" >> "$src/build/repo/allowed_signers"
echo https://localhost:8443 > "$src/build/repo/addresses"
commit() { # <number>
    echo "$1" > "$src/build/repo/serial"
    git -C "$src" add -A
    git -C "$src" -c user.name=test -c user.email=test@example.invalid -c commit.gpgsign=false commit -q -m "state $1"
}
state() { # <number> <key> <name>
    (cd "$src" && bash scripts/make-repo.sh --key "$work/keys/$2") > "$work/log" 2>&1 || { cat "$work/log" >&2; exit 1; }
    mv "$src/out/repo" "$work/states/$3"
}
git -C "$src" init -q
commit 1
state 1 daily one
cp -R "$src" "$work/installed"          # what the system is brought to: number 1
# Number 2 has a package and a set that number 1 did not have.
mkdir -p "$src/overlay/sys-apps/oboro-test"
printf 'EAPI=8\nDESCRIPTION="Test"\nHOMEPAGE="https://example.org/"\nS="${WORKDIR}"\nLICENSE="MIT"\nSLOT="0"\nKEYWORDS="amd64"\n' \
    > "$src/overlay/sys-apps/oboro-test/oboro-test-1.ebuild"
echo sys-apps/oboro-test > "$src/build/portage/sets/distro-test"
commit 2
state 2 daily two
# Number 3 is signed by somebody else, whose key stands in it as well.
echo "oboro namespaces=\"oboro-repository\" $(cat "$work/keys/stranger.pub")" >> "$src/build/repo/allowed_signers"
commit 3
state 3 stranger three

cat > "$work/inside.sh" <<'INSIDE'
set -uo pipefail
failed=0
check() { if [ "$2" = 0 ]; then echo "    ok    $1"; else echo "    FAIL  $1: ${3:-}"; failed=1; fi; }
repo=/var/db/repos/oboro
updater() { PYTHONPATH=/usr/lib/oboro-updater python3 -m oboro_updater "$@" 2>&1; }
number() { grep -v -E '^(#|$)' $repo/metadata/oboro/serial 2>/dev/null; }

# As installed: the image has no version yet, and a directory of a lower
# layer cannot be renamed in a container, unlike on a disk.
sed -i '/^VERSION_ID=/d' /etc/os-release; echo VERSION_ID=0.8.8 >> /etc/os-release
cp -a $repo /var/db/repos/copy && rm -rf $repo && mv /var/db/repos/copy $repo
if [ ! -d /etc/portage/sets ] || ! ls /etc/portage/sets/distro-* >/dev/null 2>&1; then
    # An image that has them in the repository already: back to how it was.
    mkdir -p /etc/portage/sets
    mv $repo/sets/* /etc/portage/sets/
    rm -rf $repo/sets $repo/sets.conf $repo/metadata/oboro
fi
echo app-misc/mine >> /etc/portage/sets/distro-apps
sed -i '/sexy-oom/d' /etc/portage/sets/distro-oboro
asked=$(sort /var/lib/portage/world_sets)

echo ">>> bringing an installed 0.8.8 to it"
output=$(bash /test/installed/scripts/upgrade-own-packages.sh 2>&1); check "the upgrade ran" $? "$output"
sed 's/^/          /' <<<"$output"
[ "$(number)" = 1 ]; check "our repository is at number 1" $? "$(number)"
[ -z "$(ls /etc/portage/sets)" ]; check "the sets are out of /etc/portage/sets" $? "$(ls /etc/portage/sets)"
[ "$(sort /var/lib/portage/world_sets)" = "$asked" ]; check "the system asks for the same sets" $? "$(cat /var/lib/portage/world_sets)"
grep -q "no longer has: app-misc/mine" <<<"$output"; check "a package added by hand is named" $? ""
grep -q "@distro-oboro now has: sys-apps/sexy-oom" <<<"$output"; check "a package that is new is named" $? ""
sets=$(emerge --list-sets --color=n 2>&1)
! grep -q "Error during set creation" <<<"$sets"; check "Portage reads the sets without a complaint" $? "$sets"
pretend=$(emerge --pretend --color=n --usepkg=n --getbinpkg=n @distro-oboro 2>&1)
grep -q "sys-apps/sexy-oom" <<<"$pretend"; check "sexy-oom would be installed" $? "$pretend"
again=$(bash /test/installed/scripts/upgrade-own-packages.sh 2>&1); check "running it twice does no harm" $? "$again"

echo ">>> fetching new states"
mkdir /run/server && cd /run/server
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=localhost -addext subjectAltName=DNS:localhost \
    -keyout key.pem -out cert.pem 2>/dev/null
export CURL_CA_BUNDLE=/run/server/cert.pem
mkdir www
python3 - <<'PY' &
import http.server, ssl
class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args):
        super().__init__(*args, directory="/run/server/www")
    def log_message(self, *args):
        pass
server = http.server.ThreadingHTTPServer(("localhost", 8443), Handler)
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain("cert.pem", "key.pem")
server.socket = context.wrap_socket(server.socket, server_side=True)
server.serve_forever()
PY
server=$!
trap 'kill $server' EXIT
for _ in $(seq 1 50); do curl -s -o /dev/null https://localhost:8443/ && break; sleep 0.1; done
serve() { rm -rf www/*; cp /test/states/"$1"/* www/; }

output=$(updater refresh-own); check "a server without anything is a note" $(( $? != 1 )) "$output"
grep -q "could not be reached" <<<"$output"; check "which says so" $? "$output"
serve one; output=$(updater refresh-own); check "the number already here" $? "$output"
serve three; output=$(updater refresh-own); check "a state signed by a stranger is refused" $(( $? != 1 )) "$output"
grep -q "not signed by Oboro OS" <<<"$output"; check "for that reason" $? "$output"
[ "$(number)" = 1 ]; check "nothing changed so far" $? "$(number)"
serve two; output=$(updater refresh-own); check "a newer state is taken" $? "$output"
[ "$(number)" = 2 ]; check "it is number 2" $? "$(number)"
grep -qx @distro-test /var/lib/portage/world_sets; check "its new set is part of the system" $? "$(cat /var/lib/portage/world_sets)"
pretend=$(emerge --pretend --color=n --usepkg=n --getbinpkg=n @distro-test 2>&1)
grep -q "sys-apps/oboro-test-1" <<<"$pretend"; check "Portage would install its new package" $? "$pretend"
serve one; output=$(updater refresh-own); check "going back to number 1 is refused" $(( $? != 1 )) "$output"
grep -q "older state (number 1" <<<"$output"; check "for that reason" $? "$output"
[ "$(ls -A /var/db/repos | grep -c '^\.oboro')" = 0 ]; check "nothing is left lying about" $? "$(ls -A /var/db/repos)"

if [ "$1" = 1 ]; then
    echo ">>> installing sexy-oom from the overlay"
    # Portage's namespaces need rights a rootless container does not have.
    export FEATURES="-ipc-sandbox -network-sandbox -pid-sandbox -mount-sandbox" MAKEOPTS=-j2
    unset CURL_CA_BUNDLE
    systemctl disable sexy-oom.service >/dev/null 2>&1; systemctl --global disable sexy-oom.service >/dev/null 2>&1
    ! compgen -G "/var/db/pkg/sys-apps/sexy-oom-*" >/dev/null || emerge --unmerge --quiet sys-apps/sexy-oom >/dev/null 2>&1
    system=/etc/systemd/system/multi-user.target.wants/sexy-oom.service
    user=/etc/systemd/user/default.target.wants/sexy-oom.service
    mkdir -p /run/systemd/system        # as on a system that runs
    output=$(emerge --color=n --quiet-build=y --oneshot sys-apps/sexy-oom 2>&1); check "it is installed" $? "$(tail -n 30 <<<"$output")"
    [ -L $system ] && [ -L $user ]; check "and switched on, for the system and for every user" $? "$(ls -l $system $user 2>&1)"
    [ -e /run/oboro-updater/restart-required ]; check "a restart is asked for" $? ""
    rm -f $system
    output=$(emerge --color=n --quiet-build=y --oneshot sys-apps/sexy-oom 2>&1); check "installed again" $? "$(tail -n 30 <<<"$output")"
    [ ! -e $system ]; check "it stays switched off once the user has done that" $? ""
    emerge --unmerge --quiet sys-apps/sexy-oom >/dev/null 2>&1
    rm -f $system $user; touch /etc/systemd/system/sexy-oom.service
    output=$(emerge --color=n --quiet-build=y --oneshot sys-apps/sexy-oom 2>&1); check "installed next to one put there by hand" $? "$(tail -n 30 <<<"$output")"
    [ ! -e $system ] && grep -q "installed by hand" <<<"$output"; check "which is left as it is" $? "$(tail -n 20 <<<"$output")"
fi
exit $failed
INSIDE

network=none
[ "$build" = 0 ] || network=private
podman run --rm --network="$network" --security-opt label=disable --tmpfs /run --volume "$work:/test:ro" \
    "$image" bash /test/inside.sh "$build"
echo ">>> passed"
