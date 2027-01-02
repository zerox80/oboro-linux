#!/usr/bin/env bash
# Builds the live ISO into ./out. Needs only podman; no root.
#
#   build/build.sh             build from the pinned snapshot in distro.conf
#   build/build.sh --latest    build from Gentoo's newest snapshot, and pin it:
#                              distro.conf is set to it, so that the next
#                              build without --latest gets the very same, and
#                              from the same cache
#   build/build.sh --image     stop after the rootfs image (no ISO)
#
# Environment: JOBS (parallel build jobs), OUT (output directory),
#              MEMORY_PERCENT (how much of the computer's memory the whole
#              build may use, 30 to 100, default 70; "off" for no limit),
#              SQUASHFS_LEVEL (zstd level 1-22, lower is faster; default 6,
#              use 15 for a release),
#              SECUREBOOT_DIR (the key the ISO's boot chain is signed with,
#              default ~/.local/share/<distro id>-secureboot; made on the
#              first build),
#              IMAGE_TAG (tag of the images built, default "latest"; another
#              one lets a second checkout build at the same time without
#              taking the first one's images).
set -euo pipefail

cd "$(dirname "$0")/.."
. ./distro.conf

latest=0 image_only=0
for arg in "$@"; do
    case "$arg" in
        --latest) latest=1 ;;
        --image) image_only=1 ;;
        *) echo "unknown option: $arg" >&2; exit 2 ;;
    esac
done
# The newest tag of an image on Docker Hub that matches a pattern.
newest_tag() { # <image> <extended regex>
    local tags
    if command -v skopeo >/dev/null; then
        tags=$(skopeo list-tags "docker://$1" |
            python3 -c 'import json, sys; print("\n".join(json.load(sys.stdin)["Tags"]))')
    else
        tags=$(podman search --list-tags --limit 10000 --format '{{.Tag}}' "$1")
    fi
    printf '%s\n' "$tags" | grep -E "$2" | sort | tail -n1
}

if [ "$latest" = 1 ]; then
    # Gentoo's newest dated snapshot, not the moving "latest": a dated tag
    # does not change during the hour the rootfs takes, so the rootfs, the
    # extras and the ISO tools are all built from the same one. It is written
    # into distro.conf: the next build without --latest is then made from
    # exactly this snapshot, and from what this build left in the cache.
    STAGE3_TAG=$(newest_tag docker.io/gentoo/stage3 '^amd64-desktop-systemd-[0-9]{8}$')
    PORTAGE_TAG=$(newest_tag docker.io/gentoo/portage '^[0-9]{8}$')
    [ -n "$STAGE3_TAG" ] && [ -n "$PORTAGE_TAG" ] ||
        { echo "Gentoo's newest snapshot could not be found" >&2; exit 1; }
    sed -i -e "s/^STAGE3_TAG=.*/STAGE3_TAG=\"$STAGE3_TAG\"/" \
           -e "s/^PORTAGE_TAG=.*/PORTAGE_TAG=\"$PORTAGE_TAG\"/" distro.conf
    echo ">>> newest Gentoo snapshot: stage3 $STAGE3_TAG, portage $PORTAGE_TAG (pinned in distro.conf)"
fi
pull="--pull=missing"

KERNEL=${KERNEL:-stable}
case "$KERNEL" in
    latest|stable) ;;
    *[!0-9.]*|.*|*.|*..*|*.*.*|"") echo "KERNEL in distro.conf must be latest, stable or a series like 6.18, not '$KERNEL'" >&2; exit 2 ;;
    *.*) ;;
    *) echo "KERNEL in distro.conf must be latest, stable or a series like 6.18, not '$KERNEL'" >&2; exit 2 ;;
esac

JOBS=${JOBS:-$(nproc)}
OUT=${OUT:-$PWD/out}
IMAGE_TAG=${IMAGE_TAG:-latest}
rootfs_image="localhost/${DISTRO_ID}-rootfs:$IMAGE_TAG"
extras_image="localhost/${DISTRO_ID}-extras:$IMAGE_TAG"
tools_image="localhost/${DISTRO_ID}-isotools:$IMAGE_TAG"
SECUREBOOT_DIR=${SECUREBOOT_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/${DISTRO_ID}-secureboot}

# --- memory ------------------------------------------------------------------
# Everything podman starts for the build, and podman itself, runs in one
# cgroup (v2), a slice of the user's systemd. The kernel holds all of it
# together to MEMORY_PERCENT of the RAM; the rest is for everything else on
# the computer. Swap is not allowed on top: with zram it would be RAM again.
# Two builds at the same time share the slice.
#
# At the limit the kernel ends the largest process of the build, usually a
# compiler. build/emerge-in-memory.sh then goes on with fewer jobs inside the
# same step. JOBS stays what it was, it is part of the cache key.
MEMORY_PERCENT=${MEMORY_PERCENT:-70}
in_slice=() slice_parent=() slice_events=/dev/null
if [ "$MEMORY_PERCENT" != off ]; then
    # Not less than 30: mksquashfs takes a quarter of the RAM for itself.
    [[ $MEMORY_PERCENT =~ ^[0-9]{2,3}$ ]] && [ "$MEMORY_PERCENT" -ge 30 ] && [ "$MEMORY_PERCENT" -le 100 ] ||
        { echo "MEMORY_PERCENT must be 30 to 100 or off, not '$MEMORY_PERCENT'" >&2; exit 2; }
    slice="${DISTRO_ID}build.slice"
    cgroup=
    if [ "$(podman info --format '{{.Host.CgroupsVersion}} {{.Host.CgroupManager}}')" = "v2 systemd" ] &&
        systemctl --user set-property --runtime "$slice" "MemoryMax=$MEMORY_PERCENT%" MemorySwapMax=0 &&
        systemctl --user start "$slice"; then
        cgroup=/sys/fs/cgroup$(systemctl --user show --property ControlGroup --value "$slice")
    fi
    # What the kernel says counts, not what was asked for.
    limit=$(cat "$cgroup/memory.max" 2>/dev/null || true)
    [[ $limit =~ ^[0-9]+$ ]] ||
        { echo "The memory limit cannot be set: it needs cgroup v2 with the memory controller and a systemd" \
               "user session. MEMORY_PERCENT=off builds without a limit." >&2; exit 1; }
    echo ">>> memory: at most $((limit / 1048576)) MiB ($MEMORY_PERCENT %) for the whole build"
    in_slice=(systemd-run --user --scope --quiet --slice="$slice" --)
    slice_parent=(--cgroup-parent "$slice")
    slice_events=$cgroup/memory.events
fi

# The jobs allowed at the moment, for the steps in the containers. Not in /tmp,
# from which some systems run no programs.
build_jobs=$(mktemp -d -p "${TMPDIR:-/var/tmp}")
trap 'rm -rf "$build_jobs"' EXIT
echo "$JOBS" > "$build_jobs/jobs"
install -m 0755 build/emerge-in-memory.sh "$build_jobs/emerge"

oom_kills() { awk '$1 == "oom_kill" { n = $2 } END { print n + 0 }' "$slice_events"; }

# Runs a podman build in the slice. If memory ends something other than what
# emerge started (podman itself, another step), the build is started again
# with fewer jobs; podman goes on after the last finished layer.
in_memory() { # <command...>
    local before status jobs
    while :; do
        before=$(oom_kills) status=0
        "${in_slice[@]}" "$@" || status=$?
        [ "$status" != 0 ] || return 0
        [ "$(oom_kills)" -gt "$before" ] || [ "$status" = 137 ] || return "$status"
        jobs=$(cat "$build_jobs/jobs")
        [ "$jobs" -gt 1 ] || { echo ">>> memory ran out with a single job" >&2; return "$status"; }
        jobs=$((jobs * 3 / 4))
        echo "$jobs" > "$build_jobs/jobs"
        echo ">>> memory ran out: starting this stage again with $jobs jobs" >&2
    done
}

build_stage() { # <stage> <tag>
    in_memory podman build "$pull" --target "$1" --tag "$2" "${slice_parent[@]}" \
        --volume "$build_jobs:/run/build-jobs:z" \
        --volume "$build_jobs/emerge:/usr/local/sbin/emerge:ro" \
        --build-arg STAGE3_TAG="$STAGE3_TAG" \
        --build-arg PORTAGE_TAG="$PORTAGE_TAG" \
        --build-arg JOBS="$JOBS" \
        --build-arg KERNEL="$KERNEL" \
        --build-arg FLUTTER_VERSION="$FLUTTER_VERSION" \
        --build-arg FLUTTER_SHA256="$FLUTTER_SHA256" \
        --file build/Containerfile .
}

echo ">>> rootfs image (stage3 $STAGE3_TAG, portage $PORTAGE_TAG)"
build_stage rootfs "$rootfs_image"
[ "$image_only" = 0 ] || exit 0

echo ">>> optional software as binary packages"
build_stage extras "$extras_image"

echo ">>> ISO tools image"
build_stage isotools "$tools_image"

# The key the ISO's boot chain is signed with. Every computer that starts the
# ISO with Secure Boot on enrols its certificate once (see make-iso.sh), so it
# is made once and kept: an ISO signed with a new key asks again.
if [ ! -f "$SECUREBOOT_DIR/db.key" ] || [ ! -f "$SECUREBOOT_DIR/db.crt" ]; then
    echo ">>> Secure Boot signing key"
    mkdir -p "$SECUREBOOT_DIR"
    chmod 0700 "$SECUREBOOT_DIR"
    podman run --rm --network=none --security-opt label=disable \
        --volume "$SECUREBOOT_DIR:/sb" "$tools_image" \
        openssl req -new -x509 -newkey rsa:2048 -nodes -sha256 -days 36500 \
            -subj "/CN=$DISTRO_NAME Secure Boot signing key/" \
            -addext "basicConstraints=critical,CA:FALSE" \
            -addext "keyUsage=digitalSignature" \
            -addext "extendedKeyUsage=codeSigning" \
            -keyout /sb/db.key -out /sb/db.crt 2>/dev/null
    chmod 0600 "$SECUREBOOT_DIR/db.key"
    echo "    made in $SECUREBOOT_DIR; keep it, and keep it secret"
fi

echo ">>> ISO"
mkdir -p "$OUT"
# The rootfs image is mounted with a throwaway writable layer, so the image
# itself stays untouched. No network is needed to assemble the ISO.
"${in_slice[@]}" podman run --rm --network=none --security-opt label=disable "${slice_parent[@]}" \
    --mount "type=image,source=${rootfs_image},destination=/rootfs,rw=true" \
    --mount "type=image,source=${extras_image},destination=/extras" \
    --volume "$OUT:/out" \
    --volume "$PWD/distro.conf:/distro.conf:ro" \
    --volume "$SECUREBOOT_DIR:/secureboot:ro" \
    --volume "$PWD/build/make-iso.sh:/make-iso.sh:ro" \
    --env SQUASHFS_LEVEL="${SQUASHFS_LEVEL:-6}" \
    "$tools_image" bash /make-iso.sh

echo ">>> done: $(ls "$OUT"/*.iso)"
