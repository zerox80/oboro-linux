# Shared by the test scripts; source it, do not run it.
#
# Starts QEMU virtual machines for testing. A VM only ever sees image files
# under ./out; nothing here opens a physical disk.

VM_MEMORY=${MEMORY:-4096}
VM_CPUS=${CPUS:-4}
VM_PID=""

vm_find_firmware() { # [secure]; sets VM_OVMF_CODE, VM_OVMF_VARS and VM_OVMF_FORMAT
    # With "secure": a build that enforces Secure Boot, and a variable store
    # that has it switched on with Microsoft's keys enrolled, as a PC is sold.
    # Fedora's 4 MiB builds come first: its 2 MiB ones have no TPM support,
    # and without the firmware's part Windows sees no TPM.
    local dir pair format pairs="raw:OVMF_CODE.fd:OVMF_VARS.fd raw:OVMF_CODE_4M.fd:OVMF_VARS_4M.fd"
    [ "${1:-}" != secure ] ||
        pairs="qcow2:OVMF_CODE_4M.secboot.qcow2:OVMF_VARS_4M.secboot.qcow2 raw:OVMF_CODE_4M.ms.fd:OVMF_VARS_4M.ms.fd raw:OVMF_CODE.secboot.fd:OVMF_VARS.secboot.fd"
    for dir in /usr/share/edk2/ovmf /usr/share/OVMF /usr/share/edk2-ovmf/x64 /usr/share/qemu; do
        for pair in $pairs; do
            format=${pair%%:*}
            pair=${pair#*:}
            if [ -f "$dir/${pair%%:*}" ] && [ -f "$dir/${pair##*:}" ]; then
                VM_OVMF_CODE=$dir/${pair%%:*}
                VM_OVMF_VARS=$dir/${pair##*:}
                VM_OVMF_FORMAT=$format
                return 0
            fi
        done
    done
    echo "UEFI firmware (OVMF${1:+ with Secure Boot}) not found" >&2
    return 1
}

# vm_args <workdir> <uefi|bios|secure-boot>: fills the array VM_ARGS with
# everything but the disks. For UEFI the variable store is
# $workdir/OVMF_VARS.fd; an existing one is kept, which is how a firmware boot
# entry, and with secure-boot an enrolled key, survives into the next boot.
# secure-boot is UEFI with Secure Boot switched on and Microsoft's keys
# enrolled, the way PCs are sold. That firmware needs SMM: it keeps the
# variable store out of the operating system's reach.
vm_args() {
    local work=$1 firmware=$2 machine=q35
    [ "$firmware" != secure-boot ] || machine=q35,smm=on
    VM_ARGS=(
        -machine "$machine" -smp "$VM_CPUS" -m "$VM_MEMORY"
        -device virtio-vga
        -device qemu-xhci,id=xhci -device usb-tablet
        -netdev user,id=net0 -device virtio-net-pci,netdev=net0
        # A sound card, so the self-test can tell whether the desktop finds
        # one. What the guest plays is thrown away, the host stays silent.
        -audiodev none,id=snd0
        -device ich9-intel-hda -device hda-duplex,audiodev=snd0
        -serial "file:$work/serial.log"
        -qmp "unix:$work/qmp.sock,server=on,wait=off"
    )
    # The number the firmware gives the mainboard (DMI). QEMU's own is all
    # zeros, which is no number; a test that needs to tell one computer from
    # another sets one.
    [ -z "${VM_UUID:-}" ] || VM_ARGS+=(-uuid "$VM_UUID")
    if [ -w /dev/kvm ]; then
        VM_ARGS+=(-accel kvm -cpu host)
    else
        echo "warning: /dev/kvm is not usable, falling back to slow emulation" >&2
        VM_ARGS+=(-accel tcg -cpu max)
    fi
    if [ "$firmware" = uefi ] || [ "$firmware" = secure-boot ]; then
        if [ "$firmware" = secure-boot ]; then
            vm_find_firmware secure || return 1
            VM_ARGS+=(-global driver=cfi.pflash01,property=secure,value=on)
        else
            vm_find_firmware || return 1
        fi
        # The variable store lives in the work directory under one name,
        # whatever its format.
        [ -f "$work/OVMF_VARS.fd" ] || cp "$VM_OVMF_VARS" "$work/OVMF_VARS.fd"
        VM_ARGS+=(-drive "if=pflash,format=$VM_OVMF_FORMAT,unit=0,readonly=on,file=$VM_OVMF_CODE"
                  -drive "if=pflash,format=$VM_OVMF_FORMAT,unit=1,file=$work/OVMF_VARS.fd")
    fi
}

# A systemd credential, readable in the guest under /run/credentials/@system.
# QEMU separates its options with commas, so a comma in the value is doubled.
vm_credential() { # <name> <value>
    VM_ARGS+=(-smbios "type=11,value=io.systemd.credential:$1=${2//,/,,}")
}

# vm_overlay <workdir>: hand the working tree's installer files and system
# files to the live system, which lays them over its own at boot. For trying a
# change without rebuilding the ISO; such a run does not test the ISO as built.
# The installer's window comes along when it has been built
# (scripts/flutter.sh build linux --release).
vm_overlay() {
    local app=installer/app/build/linux/x64/release/bundle app_args=()
    [ -x "$app/oboro-installer" ] &&
        app_args=(--transform "s,^$app,usr/lib/oboro-installer/app," "$app")
    tar -cf "$1/overlay.tar" --owner=0 --group=0 --exclude=__pycache__ \
        --transform 's,^installer/diskguard,usr/lib/oboro-installer/diskguard,' \
        --transform 's,^installer/oboro_installer,usr/lib/oboro-installer/oboro_installer,' \
        --transform 's,^updater/oboro_updater,usr/lib/oboro-updater/oboro_updater,' \
        --transform 's,^updater/gui,usr/lib/oboro-updater/gui,' \
        --transform 's,^pkgtool/oboro_pkg,usr/lib/oboro-pkg/oboro_pkg,' \
        --transform 's,^pkgtool/gui,usr/lib/oboro-pkg/gui,' \
        --transform 's,^scroll/oboro_scroll,usr/lib/oboro-scroll/oboro_scroll,' \
        --transform 's,^scroll/gui,usr/lib/oboro-scroll/gui,' \
        --transform 's,^bgapps/oboro_bgapps,usr/lib/oboro-bgapps/oboro_bgapps,' \
        --transform 's,^bgapps/gui,usr/lib/oboro-bgapps/gui,' \
        installer/diskguard installer/oboro_installer \
        updater/oboro_updater updater/gui pkgtool/oboro_pkg pkgtool/gui \
        scroll/oboro_scroll scroll/gui bgapps/oboro_bgapps bgapps/gui "${app_args[@]}" \
        -C build/rootfs-overlay .
    # fw_cfg hands the file to the guest a few bytes at a time, and with the
    # installer's window the archive is tens of megabytes: compressed it
    # arrives in half the time. tar in the guest recognises the compression.
    gzip -f -6 "$1/overlay.tar"
    mv -f "$1/overlay.tar.gz" "$1/overlay.tar"
    VM_ARGS+=(-fw_cfg "name=opt/oboro/overlay.tar,file=$1/overlay.tar")
    vm_credential distro.overlay 1
}

# vm_tpm <workdir>: a TPM 2.0 for the VM, as BitLocker uses it. Its state is
# kept in $workdir/tpm, so that what Windows sealed in it survives a reboot.
# Call after vm_args; the emulator ends when the VM does.
vm_tpm() {
    local work pid
    mkdir -p "$1/tpm"
    # By its full path: other checkouts run the same tests with the same
    # relative work directory, and their emulators are not ours to end.
    work=$(realpath "$1")
    # An emulator of the last start may still hold the state (it ends only
    # when it sees QEMU go): a second one could not lock it and would leave
    # no socket for QEMU.
    for pid in $(pgrep -f -- "--tpmstate dir=$work/tpm " || true); do kill "$pid" 2>/dev/null || true; done
    for _ in $(seq 1 50); do pgrep -f -- "--tpmstate dir=$work/tpm " >/dev/null || break; sleep 0.1; done
    rm -f "$work/swtpm.sock"
    swtpm socket --tpm2 --tpmstate "dir=$work/tpm" --ctrl "type=unixio,path=$work/swtpm.sock" \
        --terminate --daemon --log "file=$work/swtpm.log"
    for _ in $(seq 1 50); do [ -S "$work/swtpm.sock" ] && break; sleep 0.1; done
    [ -S "$work/swtpm.sock" ] || { echo "swtpm did not start (see $work/swtpm.log)" >&2; return 1; }
    VM_ARGS+=(-chardev "socket,id=chrtpm,path=$work/swtpm.sock"
              -tpmdev emulator,id=tpm0,chardev=chrtpm -device tpm-tis,tpmdev=tpm0)
}

vm_start() { # <workdir>; uses VM_ARGS
    local work=$1
    rm -f "$work/serial.log" "$work/qmp.sock" "$work/qemu.pid"
    qemu-system-x86_64 "${VM_ARGS[@]}" -display none -daemonize -pidfile "$work/qemu.pid"
    VM_PID=$(cat "$work/qemu.pid")
}

vm_running() { [ -n "$VM_PID" ] && kill -0 "$VM_PID" 2>/dev/null; }

vm_stop() {
    vm_running && kill "$VM_PID" 2>/dev/null
    VM_PID=""
}

vm_screenshot() { # <workdir> <name>; PNG where QEMU supports it, PPM otherwise
    scripts/qmp.py "$1/qmp.sock" screendump \
        "{\"filename\": \"$PWD/$1/$2.png\", \"format\": \"png\"}" >/dev/null 2>&1 ||
    scripts/qmp.py "$1/qmp.sock" screendump \
        "{\"filename\": \"$PWD/$1/$2.ppm\"}" >/dev/null 2>&1 || true
}

# vm_wait <workdir> <seconds> <tag>: waits for "<tag>: PASS" or "<tag>: FAIL"
# on the serial port. Sets VM_RESULT to pass, fail, timeout or "qemu exited",
# and VM_ELAPSED. Sends a mouse wheel notch whenever the guest asks for one.
vm_wait() {
    local work=$1 timeout=$2 tag=$3
    local wheel='{"events": [{"type": "btn", "data": {"down": true, "button": "wheel-down"}},
                             {"type": "btn", "data": {"down": false, "button": "wheel-down"}}]}'
    VM_RESULT=timeout
    SECONDS=0
    while [ "$SECONDS" -lt "$timeout" ]; do
        sleep 2
        if grep -q -a "$tag: PASS" "$work/serial.log" 2>/dev/null; then VM_RESULT=pass; break; fi
        if grep -q -a "$tag: FAIL" "$work/serial.log" 2>/dev/null; then VM_RESULT=fail; break; fi
        vm_running || { VM_RESULT="qemu exited"; break; }
        [ $((SECONDS % 30)) -ge 2 ] || vm_screenshot "$work" progress
        if grep -q -a "$tag: REQUEST scroll" "$work/serial.log" 2>/dev/null; then
            scripts/qmp.py "$work/qmp.sock" input-send-event "$wheel" >/dev/null 2>&1 || true
        fi
    done
    VM_ELAPSED=$SECONDS
}

# vm_wait_for <workdir> <seconds> <text>: waits until the text appears on the
# serial port. Returns 1 on timeout or if the VM is gone.
vm_wait_for() {
    local work=$1 timeout=$2 text=$3
    SECONDS=0
    while [ "$SECONDS" -lt "$timeout" ]; do
        grep -q -a -F "$text" "$work/serial.log" 2>/dev/null && return 0
        vm_running || return 1
        sleep 2
    done
    return 1
}

vm_report() { # <workdir> <tag>: print what the guest reported
    grep -a "$2" "$1/serial.log" 2>/dev/null | tr -d '\r' | grep -v 'REQUEST' || true
}
