#!/bin/bash
# Stands in for emerge while the images are built: build.sh mounts it over
# /usr/local/sbin/emerge, which comes first in PATH. When a process of the
# build is ended because memory ran out, it starts emerge again with fewer
# jobs. What is installed by then stays installed, only the packages that were
# being compiled start over. The number is kept for the steps that follow.
#
# It is mounted and not part of build/Containerfile because a mount is not in
# the cache key: fewer jobs, or a change to this file, rebuild no layer. It
# leaves nothing in the image.
set -uo pipefail

emerge=/usr/bin/emerge
# The jobs build.sh allows at the moment, one number.
state=/run/build-jobs/jobs

# Queries and removals compile nothing; they are not ours to change.
[[ ${MAKEOPTS:-} =~ ^-j([0-9]+)$ ]] || exec "$emerge" "$@"
jobs=${BASH_REMATCH[1]}
# Packages at the same time, as asked for: the last --jobs counts.
packages=1
for arg in "$@"; do
    [[ $arg =~ ^--jobs=([0-9]+)$ ]] && packages=${BASH_REMATCH[1]}
done

fewer=()
# With fewer jobs also fewer packages at a time, one for every three: each of
# them may use all jobs, so together they are what fills the memory.
use_jobs() { # <jobs>
    jobs=$1
    local most=$((jobs / 3))
    [ "$most" -ge 1 ] || most=1
    [ "$packages" -le "$most" ] || packages=$most
    fewer=("--jobs=$packages" "--load-average=$jobs")
}

oom_kills() {
    local kills
    kills=$(awk '$1 == "oom_kill" { print $2 }' /sys/fs/cgroup/memory.events 2>/dev/null)
    echo "${kills:-0}"
}

# Whether a process was ended for its memory: by the kernel at the limit, which
# the cgroup counts, or by a service on the host such as sexy-oom (SIGTERM,
# then SIGKILL), which only shows in what GCC, make or Cargo said about it.
logs=/var/tmp/portage/*/*/temp/build.log
memory_ran_out() { # <oom kills before> <exit status>
    [ "$(oom_kills)" -gt "$1" ] || [ "$2" = 137 ] || [ "$2" = 143 ] ||
        # shellcheck disable=SC2086
        grep -qsE '(Killed|Terminated) signal terminated program|\] Killed$|Error 137$|\(signal: (9|15), SIG' $logs
}

# If emerge itself was the one that was ended, its compilers still run. Ends
# every process but this one and those it was started by.
end_leftovers() {
    local pid=$$ keep=" $$ " dir
    while [ "$pid" -gt 1 ]; do
        pid=$(awk '$1 == "PPid:" { print $2 }' "/proc/$pid/status")
        keep+="$pid "
    done
    for dir in /proc/[0-9]*; do
        pid=${dir#/proc/}
        [[ $keep == *" $pid "* ]] || kill -KILL "$pid" 2>/dev/null
    done
    return 0
}

allowed=$(cat "$state" 2>/dev/null)
if [[ $allowed =~ ^[0-9]+$ ]] && [ "$allowed" -ge 1 ] && [ "$allowed" -lt "$jobs" ]; then
    use_jobs "$allowed"
fi

while :; do
    before=$(oom_kills) status=0
    MAKEOPTS="-j$jobs" "$emerge" "$@" "${fewer[@]}" || status=$?
    [ "$status" != 0 ] || exit 0
    memory_ran_out "$before" "$status" || exit "$status"
    if [ "$jobs" = 1 ]; then
        echo ">>> memory ran out with a single job: this package needs more than the build may use" >&2
        exit "$status"
    fi
    end_leftovers
    # What these say has been dealt with.
    # shellcheck disable=SC2086
    rm -f $logs
    use_jobs $((jobs * 3 / 4))
    [ ! -d "${state%/*}" ] || echo "$jobs" > "$state"
    echo ">>> memory ran out: going on with $jobs jobs, $packages package(s) at a time" >&2
done
