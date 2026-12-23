#!/bin/bash
# Runs once inside the rootfs image, after all packages are installed.
# Files that depend on the distro name are written later by make-iso.sh.
set -euo pipefail

# --- locale and time -------------------------------------------------------
# English is the default. The installer generates the locale the user picks.
# Every UTF-8 locale glibc supports is listed as a comment in the two-column
# form ("de_DE.UTF-8 UTF-8"), and only en_US is switched on. The installer
# switches on the line of the language that was picked, and so can
# systemd-localed when a language is added later: a file holding just en_US
# leaves the user's language ungenerated, and the installed system comes up in
# the C locale. glibc's own file cannot be used for this since 2.43: it lists
# bare names ("# de_DE   # German"), which neither of them can switch on.
{
    echo "# Locales this system can generate. Switched on by the installer, or by"
    echo "# systemd-localed when a language is added; run locale-gen afterwards."
    echo "en_US.UTF-8 UTF-8"
    awk '$2 == "UTF-8" && $1 != "en_US.UTF-8" { print "# " $0 }' /usr/share/i18n/SUPPORTED
} > /etc/locale.gen
grep -q '^en_US\.UTF-8 UTF-8$' /etc/locale.gen &&
    grep -q '^# de_DE\.UTF-8 UTF-8$' /etc/locale.gen ||
    { echo "/etc/locale.gen does not list the locales the installer can enable" >&2; exit 1; }
locale-gen --quiet
echo 'LANG=en_US.UTF-8' > /etc/locale.conf
# /etc/env.d/02locale is a link to that file. Login shells, and with them the
# desktop session, take LANG from /etc/profile.env, which env-update builds
# from /etc/env.d; without this the session keeps the stage's C.UTF-8.
env-update
grep -q "LANG='en_US.UTF-8'" /etc/profile.env ||
    { echo "/etc/profile.env does not carry the system language" >&2; exit 1; }
ln -sf ../usr/share/zoneinfo/UTC /etc/localtime

# --- services --------------------------------------------------------------
# systemd-resolved answers name lookups; /etc/resolv.conf points at it (see
# make-iso.sh) and NetworkManager hands it the name servers of each network.
systemctl enable gdm.service NetworkManager.service systemd-resolved.service bluetooth.service \
    systemd-timesyncd.service power-profiles-daemon.service \
    distro-live-setup.service distro-selftest.service \
    distro-installtest.service distro-test-overlay.service distro-updatetest.service distro-pkgtest.service \
    oboro-updater-check.timer oboro-updater-resume.service oboro-updater-boot.service \
    oboro-tpm-seal.service sexy-oom.service
systemctl set-default graphical.target
# Started from a signed kernel image, systemd-boot-random-seed would write a
# token into the firmware's variables (LoaderSystemToken): on an external disk
# into whichever computer it is started on. systemd-stub keeps its random seed
# in /loader on the ESP without it.
systemctl mask systemd-boot-random-seed.service
# Late in a start from a signed kernel image, systemd-tpm2-setup.service seals
# the secret that anchors systemd's NvPCRs and writes it to /var and to the
# ESP, for systemd-stub to hand to the next start. Here it never arrives:
# GRUB starts the images from /boot, where the stub finds no credentials, and
# one from outside the image would change PCR 12, which the disk is bound to.
# The initramfs anchors the NvPCRs anew at every start, with or without this
# service; all it did was to find last time's secret to be another one. For
# that the TPM was asked three times to unseal it and refused each time (a PCR
# had changed meanwhile: the kernel measures the modules it loads just then),
# two seconds in which sysinit.target waited, and the ESP was written to at
# every start. The early service in the initramfs, which sets the NvPCRs up
# and reads the TPM's storage key, stays, and so does every measurement.
systemctl mask systemd-tpm2-setup.service
# For every user: keeps the programs in compatibility environments up to date.
systemctl --global enable oboro-pkg-update.timer
# For every user: the sound server. PipeWire, its PulseAudio side and
# WirePlumber, which finds the sound cards, are services of the user's own
# session, and Gentoo installs them switched off. Without them the kernel has
# a sound card and the desktop shows none: no output device in the settings,
# no volume slider, silence in every application.
systemctl --global enable pipewire.socket pipewire-pulse.socket wireplumber.service
for unit in sockets.target.wants/pipewire.socket sockets.target.wants/pipewire-pulse.socket \
    pipewire.service.wants/wireplumber.service; do
    [ -e "/etc/systemd/user/$unit" ] ||
        { echo "the sound server is not enabled for every user: $unit is missing" >&2; exit 1; }
done
# For every user: the part of sexy-oom that slows the user's own programs down
# when memory gets short and shows what the system service has ended. Neither
# part runs in the live session (their units say so).
systemctl --global enable sexy-oom.service
for unit in system/multi-user.target.wants user/default.target.wants; do
    [ -e "/etc/systemd/$unit/sexy-oom.service" ] ||
        { echo "nothing guards the memory: /etc/systemd/$unit/sexy-oom.service is missing" >&2; exit 1; }
done
# It has to be the only one: systemd-oomd would end programs by rules of its own.
! systemctl is-enabled --quiet systemd-oomd.service 2>/dev/null ||
    { echo "systemd-oomd is switched on next to sexy-oom" >&2; exit 1; }

# --- administration ----------------------------------------------------------
# The installer grants the first user sudo rights through a file in here.
install -d -m 0750 /etc/sudoers.d

# --- boot menu ----------------------------------------------------------------
# GRUB's menu is on our picture. Its theme goes where GRUB reads it,
# /boot/grub/themes (which an installed system's /boot gets with the rest of
# the image): our files and the two fonts of GRUB's own that the theme names.
menu_theme=/boot/grub/themes/oboro
install -d "$menu_theme"
install -m 0644 /usr/share/grub/themes/oboro/* /usr/share/grub/unicode.pf2 \
    /usr/share/grub/themes/starfield/dejavu_16.pf2 "$menu_theme/"
sed -i 's|^GRUB_THEME=.*|GRUB_THEME="/boot/grub/themes/oboro/theme.txt"|' /etc/default/grub
grep -qx 'GRUB_THEME="/boot/grub/themes/oboro/theme.txt"' /etc/default/grub ||
    { echo "/etc/default/grub does not name the boot menu's theme" >&2; exit 1; }

# --- desktop defaults --------------------------------------------------------
# Enabled for every user by default; anyone can still turn it off in Extensions.
eselect gnome-shell-extensions enable gdx-dock@zerox80.github.io
# Picks up the overrides under /usr/share/glib-2.0/schemas (pinned apps).
glib-compile-schemas /usr/share/glib-2.0/schemas
# Our own application icons are copied in after the packages made the
# cache, which GTK then takes as outdated and passes over.
gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor

# The dock opens GNOME Console. Portage must have left out VTE's test
# terminal, including the xdg-terminal-exec symlink even if it is dangling.
test -x /usr/bin/kgx && test -f /usr/share/applications/org.gnome.Console.desktop ||
    { echo "GNOME Console is missing" >&2; exit 1; }
for path in /usr/bin/vte-2.91-gtk4 /usr/share/{applications,xdg-terminals}/org.gnome.Vte.App.Gtk4.desktop; do
    [ ! -e "$path" ] && [ ! -L "$path" ] ||
        { echo "unexpected VTE test terminal file: $path" >&2; exit 1; }
done

# --- installer ---------------------------------------------------------------
# The installer's window, built from installer/app (stage installer-app).
test -x /usr/lib/oboro-installer/app/oboro-installer ||
    { echo "the installer's window is missing" >&2; exit 1; }
python3 -m compileall -q /usr/lib/oboro-installer
# The installer makes a password for the disk on request (passphrase.py): its
# word list and the QR encoder are packages of @distro-installer.
PYTHONPATH=/usr/lib/oboro-installer python3 -c \
    'import sys; from oboro_installer import passphrase; sys.exit(0 if passphrase.available() else 1)' ||
    { echo "the installer cannot make a password: the word list or the QR encoder is missing" >&2; exit 1; }
# The window's lists sort the way its language does (catalog.py, "sorting"):
# glibc's collation for each of its languages, compiled here only for this,
# puts every name in order once; the installer keeps only the order.
collation=$(mktemp -d)
for name in $(PYTHONPATH=/usr/lib/oboro-installer python3 -c \
        'from oboro_installer.catalog import COLLATIONS; print(*COLLATIONS.values())'); do
    # localedef warns about parts of some locales and then exits with 1; the
    # collation is what counts.
    localedef --no-archive --inputfile="${name%.UTF-8}" --charmap=UTF-8 "$collation/$name" >/dev/null 2>&1 || true
    test -s "$collation/$name/LC_COLLATE" || { echo "cannot compile the collation of $name" >&2; exit 1; }
done
LOCPATH=$collation PYTHONPATH=/usr/lib/oboro-installer \
    python3 -m oboro_installer.catalog --write-collation /usr/lib/oboro-installer/collation.json
rm -rf "$collation"
PYTHONPATH=/usr/lib/oboro-installer python3 - <<'PY'
from oboro_installer import catalog

def check(ui, *names):
    countries = [entry["country_name"] for entry in catalog.timezones(ui)]
    places = [countries.index(name) for name in names]
    if places != sorted(places):
        raise SystemExit(f"the installer sorts {ui} wrongly: {names} come out as {places}")

check("de", "Dänemark", "Deutschland", "Dominica")
check("pl", "Luksemburg", "Łotwa", "Madagaskar")
check("tr", "Cezayir", "Çin", "Danimarka")
check("uk", "Зімбабве", "Ізраїль", "Йорданія")
PY
python3 -m compileall -q /usr/lib/oboro-updater
python3 -m compileall -q /usr/lib/oboro-pkg
python3 -m compileall -q /usr/lib/oboro-scroll
python3 -m compileall -q /usr/lib/oboro-bgapps

# --- package information over HTTPS ------------------------------------------
# Portage's default mirror is plain HTTP. The snapshots are signed, but
# someone on the way could still hold the newest ones back unseen; the updater
# also refuses one that is days old (oboro_updater.service).
grep -q '^GENTOO_MIRRORS=' /etc/portage/make.conf ||
    printf '\n# Package information and sources over HTTPS only.\nGENTOO_MIRRORS="https://distfiles.gentoo.org"\n' \
        >> /etc/portage/make.conf
[ "$(portageq envvar GENTOO_MIRRORS)" = https://distfiles.gentoo.org ] ||
    { echo "GENTOO_MIRRORS is not the HTTPS mirror: $(portageq envvar GENTOO_MIRRORS)" >&2; exit 1; }

# --- our own packages ----------------------------------------------------------
# The package sets come with our repository (build/repo/sets.conf). Portage
# does nothing at all when the system asks for a set it does not know.
sets=$(emerge --list-sets --color=n 2>&1)
! grep -q 'Error during set creation' <<<"$sets" ||
    { echo "Portage cannot read the package sets: $sets" >&2; exit 1; }
while read -r wanted; do
    grep -qx "${wanted#@}" <<<"$sets" ||
        { echo "the system asks for $wanted, which our repository does not have" >&2; exit 1; }
done < /var/lib/portage/world_sets
grep -q -v -E '^(#|$)' /var/db/repos/oboro/metadata/oboro/allowed_signers ||
    echo ">>> WARNING: no key in build/repo/allowed_signers: systems installed from this" \
         "image never get updates of our own packages" >&2

# --- the name the start shows ---------------------------------------------------
# The start prints what it does, beginning with "Booting initrd of ...": the
# initramfs takes that name from /etc/os-release when it is made, which is
# Gentoo's until the ISO is put together (make-iso.sh writes the one with the
# version). Ours goes there first, so that both initramfs made below carry it.
. /ctx/distro.conf
rm -f /etc/os-release
printf 'NAME="%s"\nID=%s\nID_LIKE=gentoo\nPRETTY_NAME="%s"\n' "$DISTRO_NAME" "$DISTRO_ID" "$DISTRO_NAME" > /etc/os-release

# --- the installed system's initramfs ---------------------------------------
# The kernel package made it before systemd could open an encrypted volume:
# made again from what is installed now. Generic, like the first one; with
# every console keymap, so that the password is asked for with the layout the
# system was installed with (rd.vconsole.keymap).
kver=$(basename "$(find /lib/modules -mindepth 1 -maxdepth 1 -type d | sort -V | tail -n1)")
initramfs=/boot/initramfs-$kver.img
dracut --force --kver "$kver" "$initramfs"
# Read whole first: "lsinitrd | grep -q" stops lsinitrd with SIGPIPE at the
# first match, and pipefail takes that for a failure.
contents=$(lsinitrd "$initramfs")
grep -q 'systemd-cryptsetup' <<<"$contents" ||
    { echo "$initramfs cannot open an encrypted system" >&2; exit 1; }
grep -q 'keymaps/i386/qwertz/de' <<<"$contents" ||
    { echo "$initramfs has no console keymaps" >&2; exit 1; }
grep -q 'libtss2-esys' <<<"$contents" ||
    { echo "$initramfs cannot ask a TPM for the key" >&2; exit 1; }
# Started from a unified kernel image, the initramfs extends PCR 11 with
# "enter-initrd" before it opens the disk; that is the value the TPM checks.
grep -q 'systemd-pcrphase-initrd.service' <<<"$contents" ||
    { echo "$initramfs does not mark its phase in PCR 11" >&2; exit 1; }
# Nothing in it may resume from hibernation (usr/lib/dracut/dracut.conf.d).
! grep -q 'systemd-hibernate-resume' <<<"$contents" ||
    { echo "$initramfs can resume from hibernation" >&2; exit 1; }
# The start shows what it starts (systemd's lines): the initramfs says whose
# it is, not the name of the distribution the packages come from.
grep -q "$DISTRO_NAME" <<<"$(lsinitrd -f usr/lib/initrd-release "$initramfs")" ||
    { echo "$initramfs does not call itself $DISTRO_NAME" >&2; exit 1; }
# Nor the network (the same directory): a quarter of its size, for nothing.
# (A few network cards' drivers stay: storage controllers that reach their
# disks over them are built on those drivers.)
! grep -q -E 'NetworkManager|dbus-daemon' <<<"$contents" ||
    { echo "$initramfs carries the network" >&2; exit 1; }
# What sets the TPM up for the measurements of the start is still there.
grep -q 'systemd-tpm2-setup-early.service' <<<"$contents" ||
    { echo "$initramfs does not set the TPM up" >&2; exit 1; }

# --- live initramfs --------------------------------------------------------
# A second initramfs that can find and mount the squashfs on the ISO. The
# regular one, built by the kernel package, stays for the installed system.
kver=$(basename "$(find /lib/modules -mindepth 1 -maxdepth 1 -type d | sort -V | tail -n1)")
[ -n "$kver" ] || { echo "no kernel modules found under /lib/modules" >&2; exit 1; }
dracut --force --no-hostonly --add "dmsquash-live" --kver "$kver" /boot/initramfs-live.img
contents=$(lsinitrd /boot/initramfs-live.img)
! grep -q 'NetworkManager' <<<"$contents" ||
    { echo "/boot/initramfs-live.img carries the network" >&2; exit 1; }
grep -q 'dmsquash-live' <<<"$contents" ||
    { echo "/boot/initramfs-live.img cannot start from the medium" >&2; exit 1; }

echo "configured rootfs for kernel $kver"
