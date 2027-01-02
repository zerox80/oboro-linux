# Oboro OS

<img width="1305" height="595" alt="image" src="https://github.com/user-attachments/assets/8b78cf9b-cdd7-40cf-8aa1-592ed631e2b8" />


A desktop distribution built on Gentoo: GNOME on Wayland, a graphical
installer, binary packages by default, and an installer that is not allowed to
harm a system that is already on the machine.

The name and version are set in [`distro.conf`](distro.conf) and nowhere else.

## Status

Early. The table says what exists and how far it has been verified.

| Part | State |
| --- | --- |
| Live ISO build (`build/`) | Works: GNOME 50 on Wayland, Flatpak with Flathub, Chromium |
| Boot test (`scripts/test-qemu.sh`) | Passes on UEFI and legacy BIOS, as DVD and as USB stick; checks session, sound, dock, pinned apps, Chromium and the applied scroll scale |
| GDX Dock and scroll shim (`overlay/`) | Preinstalled and checked by the boot test. The shim is loaded through GNOME Shell's `LD_PRELOAD`, which programs started from the desktop inherit, so it is loaded into those too |
| Scroll settings (`scroll/`) | Works in a VM with a mouse wheel: a slider moved in the window changes the scale the shim applies to the next wheel step. The touchpad and pointing stick sliders have never been tried with such a device. See below |
| Background Apps (`bgapps/`) | Tried on an installed 0.8.8: lists the session's programs, also those without a window, and quits one with every process it started. Not yet in an ISO or a VM. See below |
| Installer (`installer/`) | Our own, written in Flutter, in 17 languages. Unit, widget and translation tests pass. The VM tests install with it unattended, talking to its helper the way the window does; the window itself is tested without a display. See below |
| Installer on legacy BIOS | Layout and rules are written and unit-tested, never run |
| Installer for `.deb` and `.rpm` files (`pkgtool/`) | Directly on the system: works in a VM for packages that fit; others are refused with the reason. See below |
| The same in a compatibility environment (Ubuntu or Fedora container) | Written and unit-tested against a stand-in for podman; **not yet run in a VM** |
| CI workflow (`.github/workflows/build-iso.yml`) | Written, never run |
| Memory guard (sexy-oom, `overlay/`) | Preinstalled and switched on, off in the live session. Tried in VMs with version 1.0.1 of the package laid over the 0.9.0 ISO: a program that fills the memory is ended at 90 % and the desktop goes on, and a process with the updater's protection is passed over. The self-test checks that it runs on an installed system and not on the medium. An ISO with it has not been built yet, and `emerge` itself has not been run into full memory |
| Updater (`updater/`) | Works in a VM: finds and installs updates, resumes after a power cut, restore points can be started and kept. See below |
| NVIDIA driver and media formats from the medium | Install and are checked in a VM; the driver has never driven a real card |
| Secure Boot | Stays on: the ISO and installed systems start through shim, signed by Microsoft. In VMs with Secure Boot on and Microsoft's keys: the live system and an installation in each of the three ways start, and the firmware's keys stay unchanged. See below |
| Boot menu and start | Since 0.8.6 the boot menu is on our picture; since 0.8.8 the screen shows what is being done from the choice in the menu on: a line from GRUB, then systemd's lines for every service until the login screen (before, it was black). Recorded in VMs for the live system and for installed ones (TPM, password, unencrypted), never seen on real hardware. See below |
| Encryption and the TPM | LUKS2, its password asked for by the initramfs. On UEFI an encrypted system starts from its own signed kernel images. With Secure Boot and a TPM 2.0 the disk opens without the password, since 0.21 only for those images. 0.2 bound the key to PCR 7 alone, and an edited `/boot` got a shell on the opened disk; 0.21 built and signed its images from what lay on the unencrypted `/boot` at the next update. VM tests show the edited `/boot` and the planted kernel failing. See below |

Everything has only been run in virtual machines, never on real hardware.

## Building and testing

Requirements: `podman`, and for the boot test `qemu-system-x86_64` with OVMF.
Nothing needs root.

```sh
build/build.sh            # ISO from the pinned Gentoo snapshot, into ./out
build/build.sh --latest   # ISO from Gentoo's newest snapshot, which is then pinned in distro.conf
scripts/test-qemu.sh         # boot the ISO headless, pass or fail
scripts/test-qemu.sh --gui   # boot the ISO in a window
scripts/test-qemu.sh --bios --usb   # legacy BIOS, ISO presented as a USB stick
scripts/test-install.sh isolated     # install unattended and verify (also: whole-disk, alongside)
scripts/test-qemu.sh --secure-boot   # Secure Boot on, Microsoft's keys: the ISO's key is enrolled first
scripts/test-qemu.sh --foreign-menu  # another disk with the ISO's id file and a menu of its own: not taken
scripts/test-qemu.sh --tampered-initramfs   # one byte of the ISO's initramfs changed: GRUB refuses it
scripts/test-install.sh isolated --secure-boot   # the same for each way of installing
scripts/test-install.sh whole-disk --secure-boot --encrypt <password> --tpm   # opened by the TPM, and an edited /boot
scripts/test-install.sh whole-disk --secure-boot --encrypt <password> --tpm --size 24   # also: another loader, a planted swap
scripts/make-windows-vm.sh ~/Downloads/<Windows 11 ISO>   # a real Windows with BitLocker, once
scripts/test-dualboot.sh             # Oboro OS next to it, Secure Boot on; Windows must start unasked
scripts/try-installer.sh     # try the installer by hand against simulated disks
scripts/test-update.sh       # updater: power cut in mid-update, resume, restore point
scripts/test-pkg.sh          # .deb/.rpm installer: real packages from Debian and Fedora
scripts/test-pkg.sh --env    # the same in compatibility environments (Ubuntu, Fedora)
python3 -m pytest installer/tests updater/tests pkgtool/tests scroll/tests bgapps/tests
scripts/image-data.sh        # the live system's locale, keyboard and zone data, for:
OBORO_TEST_ROOT=out/image-data python3 -m pytest installer/tests
scripts/flutter.sh test      # the installer window's unit, widget and translation tests
scripts/flutter.sh test --update-goldens test_screens   # pictures of every page
```

The installer's window is a Flutter application. `scripts/flutter.sh` runs
Flutter in the same container the ISO build uses (stage `flutter-sdk`, the SDK
pinned with its checksum in `distro.conf`), so nothing is installed on the
host. After `scripts/flutter.sh build linux --release` the window can be tried
on the desktop against a made-up machine, without root and without touching
any disk:

```sh
installer/app/build/linux/x64/release/bundle/oboro-installer --demo installer/app/test/fixtures
```

The ISO's boot chain is signed with a key of the builder's (see Secure Boot
below). The first build makes it in `~/.local/share/oboro-secureboot`
(`SECUREBOOT_DIR` to keep it elsewhere); keep it, and keep it secret: every
computer that has started an ISO signed with it trusts it. Images are tagged
`latest`; `IMAGE_TAG=x build/build.sh` builds a second checkout next to the
first without taking its images.

Almost every package comes as a signed binary from the official Gentoo binary
package host; a few dozen are compiled (48 of 523 in the 0.8 build). What is
compiled, for the live system and for the optional software on the medium, is
kept as binary packages in podman's build cache (rootless: under
`/var/tmp/buildah-cache-$UID`), next to the downloads from Gentoo. When a later
build redoes a layer, it installs them again instead of compiling, as long as
version, USE flags and dependencies still match; packages from our own overlay
are always compiled. The cache is not part of any image, and whenever the
package layers are rebuilt, `build/prune-binpkgs.py` removes what the current
Gentoo snapshot can no longer use. A first build takes roughly an hour
on a 14-core machine, mostly installing packages. Later builds reuse the cached
layers and only redo what changed: a rebuild after a change to our own files
takes roughly 15 to 20 minutes. The image is compressed with zstd level 6;
`SQUASHFS_LEVEL=15 build/build.sh` makes a release image a few percent smaller.
Do not set `JOBS` to anything but the default: it is part of the cache key, and
another value rebuilds every package.

The whole build, podman included, uses at most 70 % of the computer's memory;
the rest stays for everything else that runs on it. The limit is a cgroup (v2)
that `build/build.sh` sets up through the user's systemd, and the kernel
enforces it. Swap is not allowed on top, because with zram that would be memory
again. When the build reaches the limit, the kernel ends its largest process,
usually a compiler, and the build goes on by itself with a quarter fewer jobs
(12, 9, 6, 4, 3, 2, 1) and fewer packages at a time. Packages that are finished
stay installed, only those that were being compiled start over. The lower
number holds until the end of that build, and it is not part of the cache key.
The same happens when sexy-oom on the host ends a compiler. Only if a package
does not fit with a single job does the build stop. `MEMORY_PERCENT=50
build/build.sh` sets another limit (30 to 100), `MEMORY_PERCENT=off` none.

The test VM only ever sees a disk image file under `out/test`. No script in
this repository writes to a physical disk.

The tests are driven by systemd units that are in every image
(`distro-selftest`, `-installtest`, `-updatetest`, `-pkgtest`,
`-test-overlay`). Each starts only for a credential in
`/run/credentials/@system`, which QEMU's SMBIOS gives a VM; a physical
computer gets none there (its kernel command line, the other way in, is
signed into the kernel images of an encrypted system). Up to 0.7 a credential
file on the ESP, which systemd-stub hands over too, started them.

## What is on the ISO

- **Kernel:** Gentoo's ready-built distribution kernel (`gentoo-kernel-bin`).
  `KERNEL` in [`distro.conf`](distro.conf) picks the series: `latest` for the
  newest one, from Gentoo's testing branch (the default), `stable` for what
  Gentoo has marked stable, or a series like `6.18` to stay on it. The choice
  is written to `/etc/portage`, so an installed system's updates keep to it.
- **Desktop:** GNOME on Wayland with [GDX Dock](https://github.com/zerox80/gdx-dock)
  enabled for every user by default. It stays out of the way of a window in
  full screen (its settings can show it there) and, in the live session, of
  the installer's window, and it can be turned off in Extensions. The
  power mode (balanced, performance, power saver) is in the quick settings:
  power-profiles-daemon runs, which GNOME needs for it and Gentoo's GNOME
  does not bring along.
- **Full memory** does not freeze the desktop:
  [sexy-oom](https://github.com/zerox80/sexy-oom) runs on every installed
  system. See [below](#when-memory-runs-out).
- **The start shows what it starts** (since 0.8.8). Up to 0.8.5 the screen
  went black when the boot menu's countdown ended and stayed so until the
  login screen: with a disk the TPM opens that is the whole start, and
  nothing said that it was going on. Now the screen says what is being done
  from the choice in the menu on:
  - **The boot menu** is on our picture (GRUB's theme `oboro`, in place of
    Gentoo's, since 0.8.6), with the countdown as a thin line under the name.
  - **When an entry starts**, the menu and the picture go and one line
    stands there, "Loading Oboro OS ...", while GRUB reads the kernel and
    shim and the firmware check it. Nothing can move in those seconds: no
    operating system runs yet.
  - **From the kernel's start** systemd's lines run down the screen, one for
    every service and every device it waits for, until the login screen
    (`systemd.show_status=true`). The kernel's own messages stay out of them
    (`quiet loglevel=3`; all of it is in the journal), and the console has
    the screen from the kernel's first moment (`fbcon=nodefer`). The password
    of an encrypted system is asked for among them, as before. Showing them
    costs no time that could be measured: started one after the other on the
    same host, 0.8.7 and 0.8.8 took the same from the countdown's end to the
    login screen.
  - **No start screen.** 0.8.6 and 0.8.7 had one (Plymouth: the picture with
    a light running along its line). It could only draw once a graphics
    driver was loaded, which is late in the start: this kernel has no simple
    driver for the firmware's screen, so the picture stood still for seconds
    and looked as if the start had stopped. Text needs no graphics driver and
    runs on every card. Plymouth is gone from the image.
  - **An installed 0.8.6 or 0.8.7** gets this with
    `sudo bash scripts/upgrade-to-0.8.8.sh` (updates of the packages do not
    bring it: the files are the system's own). It changes the kernel's
    command line, switches Plymouth off, makes the initramfs and the signed
    kernel images anew and writes the boot menu again; a disk the TPM opens
    stays bound. Copies of what it changes are kept.
  - **One drawing.** `scripts/make-boot-art.py` makes the menu's pictures
    from `build/artwork/start-screen.webp` (16:9). GRUB can only stretch a
    picture to the screen: on 4:3 or 21:9 it looks stretched.
  - **Not covered.** An installation made before 0.8.6 keeps its start as it
    was. On legacy BIOS the menu needs a graphics mode from the firmware; the
    test VM offers none, and GRUB keeps its text menu there. All of this has
    only been looked at in VMs (QEMU's screen, recorded five times a second),
    never on a real screen.
- **A shorter start** (since 0.8.7). Measured in a VM, on a disk the TPM
  opens, from the end of the boot menu's countdown to the login screen: 13.9
  seconds with 0.8.5 (nine starts, 12.4 to 14.5), 12.2 now (eight starts,
  11.6 to 12.8). Half of that time passes before the kernel runs, and that
  half is by the megabyte:
  - **A smaller initramfs.** GRUB reads the kernel image, and for a system
    the TPM opens the firmware then hashes it three times (for shim, for
    systemd-stub, and the initramfs once more for the kernel), in every hash
    the TPM keeps: with 0.8.5 that took 6.8 seconds in the VM, and 2.6 in one
    without a TPM. The initramfs
    in it was 119 MB, and a quarter of that was the network: NetworkManager
    and D-Bus, every network card's driver and firmware, CIFS. A system on a
    disk of its own computer needs none of it there. Without it, and packed
    with `zstd -19`, it is 85 MB, and the kernel image 110 MB in place of
    144 (`/usr/lib/dracut/dracut.conf.d/40-oboro-local-root.conf`; the live
    medium's shrinks the same way). What stays: every storage driver, so that
    a disk can be moved to another computer, every keymap, and the microcode
    of every processor (38 MB of it Intel's, which cannot be packed).
  - **No wait for a service that had nothing to do.** Late in the start
    `systemd-tpm2-setup.service` seals the secret that anchors systemd's
    NvPCRs and writes it to `/var` and to the ESP, for systemd-stub to hand
    to the next start. In this boot chain it never arrives: GRUB starts the
    image from `/boot`, where the stub finds no credentials, and one from
    outside the image would change PCR 12, which the disk is bound to. So
    the initramfs made a new anchor at every start, and the service found
    last time's to be another: three unseals the TPM refused (a PCR had
    changed meanwhile; the kernel measures the modules it loads just then),
    two seconds for which the rest of the start waited, and a write to the
    ESP at every start. It is masked. The early service in the initramfs,
    which sets the NvPCRs up and reads the TPM's storage key, runs as
    before; no measurement is lost, and nothing the disk is bound to (PCR 7,
    11, 12, 13, 15) is touched.
  - **What it does not change.** The countdown is still five seconds. The
    numbers are a VM's, whose TPM is a program: a real firmware may hash
    faster or much slower, and a real TPM answers more slowly. The self-test
    of every VM run prints where systemd says the time went.
- **Scrolling:** the [libinput scroll shim](https://github.com/zerox80/LD_PRELOAD-shim)
  is loaded into GNOME Shell with a vertical scale of 0.4. "Scrolling" in the
  application menu changes that for one user: sliders for the vertical and the
  horizontal speed and for touchpad, mouse wheel and pointing stick, a switch
  that turns the adjustment off, and an area to try it in. A change applies
  while scrolling, without logging out; see below.
- **Sound:** PipeWire with WirePlumber, switched on for every user; programs
  written for PulseAudio talk to it too. The firmware that the sound chips of
  current Intel laptops need (SOF) is on the ISO, and so are ALSA's tools
  (`alsamixer`, `aplay -l`). The boot test gives its VM an Intel HD Audio card
  and checks that the desktop offers it as an output. A laptop's sound chip
  cannot be put into a VM: for one Meteor Lake machine the driver, firmware and
  profile it uses were compared file by file with the ISO, nothing more.
- **Applications:** Flatpak with Flathub and GNOME Software as the app store.
  Chromium is installed as a Flatpak, pinned to the dock and set as the default
  browser. Flatpak applications are whatever Flathub serves on the day of the
  build and update themselves afterwards.
- **Optional software on the medium.** The ISO carries a small repository of
  binary packages beside the live system, built by `build/build-extras.sh`
  from the list in [`installer/extras.json`](installer/extras.json). The
  installer adds them on request, without a network connection:
  - *Additional media formats*: H.264, H.265 and other patent-encumbered
    video formats for the built-in video player, and RAR archives. A checkbox,
    off by default.
  - *NVIDIA graphics driver*: offered, preselected, when an NVIDIA card is
    found. The series is chosen from the list of supported cards that NVIDIA
    ships with its driver: the newest series Gentoo has released when the ISO
    is built, or the 580 series for cards the newest one has dropped (GeForce
    GTX 700 to 1000). The current series is not pinned, so a card newer than
    the ISO's driver only needs an ISO built with `--latest`; the legacy series
    is pinned so an update cannot replace it. Cards older than that stay on
    the open-source driver.
- **Software from other distributions.** "Package Installer" opens `.deb` and
  `.rpm` files. podman and Distrobox are installed for the packages that only
  work in the system they were made for; see below.
- **Administration.** The user created by the installer is an administrator
  and confirms administrative actions with their own password. The root
  account is locked.
- **Packages of our own** live in [`overlay/`](overlay), a Portage repository
  named `oboro`. Each ebuild pins an upstream commit or release and its
  checksum.

The dock declares which GNOME Shell releases it supports. Its package carries
the same bound, so a GNOME upgrade is held back until the dock supports it.

## The installer

"Install Oboro OS" in the live session's dock opens the installer: one
window, always filling the screen below the top bar, with the dock out of
the way while it is shown, from the
language to the restart, in English, German, French,
Spanish, Italian, Portuguese (Portugal and Brazil), Dutch, Polish, Turkish,
Russian, Ukrainian, Japanese, Chinese (simplified and traditional), Korean
and Arabic, which is laid out from right to left. Any other language glibc
supports can be installed; the window is then shown in English.

Its pages: language, keyboard layout (applied to the live session at once,
with a field to try it, so that the password is typed with the keys the
installed system will use), time zone (the live clock follows), disk and how
to use it, encryption (none, a password at every start, or this computer's
TPM; a page of its own, so that nothing of it is below the disks), optional
software, the account, and a summary with the confirmations the choice needs. Nothing is written before the last page. The
disk page shows each disk as it is and as it will be after the installation;
every partition that stays has a lock on it.

Three ways of installing exist:

- **External disk.** The system and its boot loader go on that disk only. It
  also starts on other computers. Either the whole disk is erased, or what is
  on it is kept: the system goes into its unallocated space, or in place of a
  partition the user picks (one left without a file system for it is marked
  "Recommended"), and an exFAT partition for data beside it stays as it is.
  Such a disk needs GPT and UEFI; it gets an EFI system partition of its own
  where it has none. An EFI system partition that already starts another
  system from `EFI/BOOT/BOOTX64.EFI` is never overwritten: the installation
  stops before anything is written.
- **Whole internal disk.**

Erasing a disk, or using unallocated space, the system need not take all of
it: a slider under the picture of the disk sets its size in whole GB (at
least what an encrypted system needs), and the rest stays unallocated, for a
partition of one's own later.
- **Next to what is there**, in unallocated space of a disk, in place of a
  partition the user picks, or **by making room**: a Windows without
  BitLocker, or a Linux on ext2/3/4 or btrfs, that fills its disk is made
  smaller and keeps every file. The disk page proposes how to share the space
  and marks that choice "Recommended": half each, as long as the system that
  is there keeps what it uses plus a fifth, or at least 10 GiB, to grow (a
  400 GB Windows using 120 GB: 200 GB each). A slider moves the line between
  the two, and the picture of the disk follows it. A Windows with BitLocker
  is shrunk from inside Windows (Disk Management) first; the page says so.

The installed system is a copy of the live system on btrfs (subvolumes `@`
and `@home`, zstd compression) with GRUB as boot loader.

### How it is built

- **The window** ([`installer/app`](installer/app)) runs as the live
  session's user, always maximised: it goes back to that whenever something
  takes it out of it. Not full screen, so that the top bar's network, sound
  and power menus stay at hand. While it is shown, the window switches GDX
  Dock off through GNOME Shell's extension interface, and GNOME's own top bar
  takes its place; other windows keep the dock. Flutter draws all
  of it, the close button in the top corner too: next to Flutter's view
  nothing GTK draws reaches the screen, so the window has no title bar.
  "Try the live system", at the bottom of the list of steps and also while it
  installs, gets it out of the way without losing anything and gives the
  dock back; the installer's launcher in the dock brings it back, and the dock
  goes again. When the window closes, or is ended from outside, it switches
  the dock on again, and `oboro-install` does so should the window crash. It
  starts its privileged half through
  `sudo` and talks to it in JSON lines. A second start raises the window that
  is open; while it installs, the window cannot be closed.
- **The helper** ([`oboro_installer/helper.py`](installer/oboro_installer/helper.py))
  runs as root. It describes the disks, judges every request again with
  diskguard, and installs ([`install.py`](installer/oboro_installer/install.py)):
  prepare the disk, copy the system (`unsquashfs`, with its progress),
  configure it, add the optional software, install the boot loader, check the
  settings, check that nothing else changed. It answers with codes, which the
  window words in the user's language. Only one helper runs at a time; one
  whose window goes away finishes a running installation and otherwise
  unmounts and lifts the write protection.
- **Languages, layouts and zones** ([`catalog.py`](installer/oboro_installer/catalog.py))
  come from the live system's own data: glibc's list of locales, each named in
  its own language and script by glibc itself, xkeyboard-config's layouts and
  tzdata's zones, all translated into the window's language through iso-codes,
  xkeyboard-config and GNOME's catalogs. Each locale preselects the layout and
  zone most of its speakers use. The lists sort the way the window's language
  does ("Dänemark" before "Deutschland", "Łotwa" after "Luksemburg"): the ISO
  build sorts every name once with glibc's collation for each language of the
  window and ships only the order, not 2.5 MB of collation per language.
- **The settings** ([`system.py`](installer/oboro_installer/system.py)) are
  written the way their readers expect them, and read back the same way before
  the installation is reported as done:
  - the language is switched on in `/etc/locale.gen`, generated, written to
    `/etc/locale.conf`, and carried into `/etc/profile.env`, where the login
    shell that starts the desktop takes it from;
  - the keyboard file is written exactly as systemd-localed writes it itself
    (an option without a value makes localed reject the whole file, and the
    login screen and every new user's desktop take their layout from
    localed). A layout that does not type Latin letters gets US English
    beside it, switched with Super+Space. The text console gets the keymap
    systemd itself would pick, and only one that exists;
  - the user joins `wheel`, `users`, `audio`, `video` and `lp`, gets a private
    home folder, and administers with their own password (`sudo`, polkit).
    The password is hashed with yescrypt by the system's libcrypt and handed
    to `chpasswd` on its standard input: it is in no file, no log and no
    command line;
  - the time zone, the computer name, automatic login if chosen, a machine ID
    of its own, and the networks the live session saved.
- **Fonts.** The ISO carries Noto for every script, so that every language in
  the list, and every installed system set to one, shows its letters rather
  than empty boxes.
- **Input methods.** Japanese, Chinese and Korean characters cannot be typed
  key by key. The ISO carries the IBus engines for them (Anthy for Japanese,
  pinyin and zhuyin from ibus-libpinyin for simplified and traditional
  Chinese, Hangul for Korean), and for these languages the installer puts the
  engine into the first user's input sources beside the keyboard layout,
  compiled into the user's settings database before the first login. GNOME
  Shell starts IBus with it; Super+Space switches. The keyboard page and the
  summary say which one is set up.

### Encryption

"With a password at every start" on the encryption page puts the system and the user's files
into a LUKS2 volume (cryptsetup's own choice of cipher and key derivation,
measured on the computer). Its password is asked for at every start, before
anything else.

- **Asked once, with the right keyboard.** GRUB reads the keyboard through the
  firmware, which knows only the US layout, so GRUB never asks: the kernel
  and initramfs are on a small `/boot` partition of their own (2 GiB, ext4)
  beside the encrypted one, and the initramfs asks, with the console keymap of
  the layout the system was installed with (`rd.vconsole.keymap`; the
  initramfs carries them all). The password is typed on the encryption page
  with that same layout. A layout that does not type Latin letters starts the
  console in its Latin half, so there the password is plain ASCII.
- **What it needs.** Room for `/boot` as well: 2 GiB more than an unencrypted
  installation. In place of a partition, the partition is replaced by the two
  (on GPT). The encryption page says where there is no room.
- **The password** goes to `cryptsetup` on its standard input, and is in no
  file, no log and no command line. Without it the files cannot be read
  again; the page says so.
- **A password can be made** (since 0.8.5), for whoever has none in mind:
  "Make a password of five random words" under the two fields. The helper
  picks five words, each on its own, with the kernel's random numbers from
  the EFF's long word list: 7772 plain words of its 7776 (the four with a
  hyphen are left out), 64 bits, more than anyone tries through against
  LUKS2's Argon2id. They are written the way password managers write such a
  password, `Fanning-Reassign-Singular-Handed0-Headphone`: each word with a
  capital first letter, a hyphen between them, and one digit after one of
  the words (which digit and which word add five bits; the capitals add
  none). It is plain ASCII, which every layout the installer offers can
  type; where the hyphen and the digits are differs between layouts, and the
  prompt before the system starts asks with the layout chosen in the
  installer, as for a password typed by hand.
  They are put into both fields and shown in the clear, since they have to
  be read to be kept, together with their QR code, for a phone to carry them
  into a password manager. The page says what to watch for: a scanner that
  offers to search the web for what it reads would hand the password to a
  search engine, so the words are to be copied instead. It names one scanner
  that is open source and has no right to use the internet, Binary Eye for
  Android; for an iPhone no such application is established, and its own
  Camera reads the code. Typing over the words takes their code off the
  page. The list comes with the package `xkcdpass`, the code is made by
  `segno`; both are in the live system, and where one is missing the button
  is not there. The words go to the window in the helper's answer and
  nowhere else, like the password typed by hand.
- **Checked before success is reported:** the volume is LUKS, `/etc/crypttab`
  and the boot menu open it, and the initramfs can (systemd-cryptsetup, which
  Gentoo's binary systemd does not have, so the ISO build compiles systemd).
- **Restore points** keep working: on an encrypted system each one keeps a
  copy of its kernel on `/boot` (with the TPM: a kernel image of its own),
  and keeping one puts that kernel back. The updater runs as root and
  `/boot` is not encrypted, so since 0.7 nothing there is followed through a
  symbolic link: files are written as new ones and renamed into place, only
  regular files are read or copied, and only file names of kernels,
  initramfs and kernel images, of safe characters, are used. Up to 0.6 a
  link left as `/boot/grub/custom.cfg` made the updater write the boot menu
  into the secureboot tool's configuration, which the tool then ran as
  shell, file names from `/boot` included. The tool now reads that
  configuration as `key=value` lines. One file was left out until 0.8.1:
  GRUB's own menu. After every update the updater had `grub-mkconfig` write
  `/boot/grub/grub.cfg`, and `grub-mkconfig` writes through a link. With a
  link left there to a script in `/etc/grub.d`, and a pipe in
  `/boot/oboro-uki` whose name was a shell command, the first update wrote
  the menu into that script and the second ran the name as root, on the
  opened system. Since 0.8.2 `grub-mkconfig` writes inside the system and
  the menu is put on `/boot` as a new file like the others; the menu's
  entries are made only from regular files with the names the tool gives its
  images, and the tool removes whatever else carries such a name.
- **Nothing on `/boot` gives rights.** The partition is mounted `nosuid`,
  `nodev` and `noexec` (since 0.8.2, checked before success is reported).
  Until then a program that is setuid root, or a device node for the opened
  volume, written there by someone with the switched-off computer, made any
  account of the started system root. A system installed before keeps its
  line in `/etc/fstab` until its options are set there by hand.
- **Started from signed kernel images.** On UEFI an encrypted system starts
  from unified kernel images (kernel, initramfs and command line in one file,
  signed with the computer's key; see below), with the password as with the
  TPM. Someone who changes the initramfs on the unencrypted `/boot` to catch
  the password as it is typed gets an image that shim refuses. On a computer
  started with legacy BIOS there is no Secure Boot, and `/boot` is not
  protected: whoever has the switched-off computer can change what it starts.
- **Nothing of it goes elsewhere in the clear.** The only swap is zram, which
  is compressed memory and never reaches a disk. The system has no swap
  partition, and none is taken because of its type: systemd's
  `gpt-auto` generator would switch on any Linux swap partition on the disk
  that fstab does not name (another system's, or one put into the free space
  by someone with the computer) and write the opened system's memory there.
  The command line says `systemd.gpt_auto=0 rd.systemd.gpt_auto=0` (since
  0.6). The kernel never resumes from hibernation either (`noresume`, and
  dracut's resume module is left out): a hibernation image is memory from a
  disk, and from whose is not checked.
- **The root is the opened volume.** The command line and `/etc/fstab` name
  `/dev/mapper/oboro-root`, not the UUID of the file system inside it. That
  UUID can be read on `/boot`; up to 0.21 a stick with a file system of that
  UUID could be taken for the root once the volume was open.
- **Opened by the TPM, if wanted.** On a computer with a TPM 2.0 and Secure
  Boot on, the encryption page offers a third way beside none and the
  password, "Open with this computer's TPM": the system starts without the
  password, the way BitLocker does.
  The TPM gives the key out only to the system's own signed kernel images,
  while their initramfs runs, and to nothing else: another system started from
  a stick, Secure Boot off, the disk in another computer, an edited boot menu
  or initramfs on `/boot`, a shell after the start. Then the password is asked
  for as before; it stays the way back in. A kernel update changes nothing.
  - **Why kernel images.** `/boot` cannot be encrypted (GRUB reads it first),
    so whoever has the switched-off computer can change what is on it. Up to
    0.2 the key was bound to PCR 7 alone, the Secure Boot state and the
    certificates that let shim, GRUB and the kernel start; `init=/bin/sh`
    added in `grub.cfg`, or a changed initramfs, left PCR 7 as it was, and the
    TPM opened the disk to a shell. Now the kernel, its initramfs and its
    command line are one file, a unified kernel image (UKI, made with `ukify`
    and systemd-stub), signed as a whole with the computer's key; under Secure
    Boot systemd-stub takes no command line from outside.
  - **What the TPM checks** (sha256 PCRs; `systemd-cryptenroll`):
    PCR 11 by signature: the value systemd-stub measures for one of the
    computer's own images, while its initramfs runs (`--phases=enter-initrd`).
    Every image carries that signature, made with a key of the computer's own
    (`/etc/oboro/secureboot/tpm2-pcr-private.pem`), so kernel updates need no
    new binding; once the initramfs hands over, PCR 11 moves on and the TPM
    refuses the running system. A second key (`tpm2-pcr-system-*.pem`) signs
    every phase of the start; the images name it as the key systemd seals its
    own secrets to (its NvPCR anchor), which it opens later in the start. The
    disk is never bound to it. PCR 7 by value: Secure Boot on, the firmware's
    keys, the certificates of shim, GRUB and the image. PCR 12 and 13 by value:
    what systemd-stub would measure from outside the image (a command line
    from SMBIOS, credentials, add-ons, system extensions); a clean start has
    only systemd's separator there. PCR 15 = 0: systemd-cryptsetup measures
    the key of every volume it opens (`tpm2-measure-pcr=yes`), so a disk put
    in place of this one and opened with someone else's password leaves the
    TPM refusing this one.
  - **Nothing else starts with the computer's key.** GRUB is built without its
    `linux` command (it could hand a signed image an initramfs of anyone's,
    which systemd-stub would take in) and starts the images with
    `chainloader` ([`09_oboro_uki`](build/rootfs-overlay/etc/grub.d/09_oboro_uki));
    GRUB's `10_linux` is removed and kept out (`INSTALL_MASK`). No bare
    kernel is signed, not even the one inside an image: shim 16 lets a signed
    image start its unsigned kernel, and a signed bare kernel could be started
    with any command line. The initramfs never opens a shell (`rd.shell=0
    rd.emergency=reboot`): one would run while the TPM still gives out the key.
    Nor does it resume a hibernation image (`noresume`): the real, signed
    image would otherwise run whatever memory image the firmware variable
    `HibernateLocation` points at, from any disk, while PCR 11 still has the
    value the TPM gives the key out for. With Secure Boot on, the kernel
    locks itself down (`lockdown=integrity module.sig_enforce=1`): no
    hibernation, no unsigned module (the NVIDIA driver's are signed with the
    computer's key, which the kernel trusts through shim's list), no
    `/dev/mem`. Both since 0.6; the secureboot tool signs no image without
    `noresume`.
  - **How.** The installer writes the command line (`/etc/kernel/cmdline`) and
    has [`secureboot install --uki`](build/rootfs-overlay/usr/libexec/distro/secureboot)
    make the images, under `/boot/oboro-uki`; a `kernel-install` plugin and
    the updater make them anew for every kernel or initramfs. An image is
    made only from what is inside the encrypted system: the kernel its
    package installed (`/lib/modules/VERSION/vmlinuz`) and an initramfs kept
    in `/var/lib/oboro-uki` (readable by root only), which `kernel-install`
    hands over as dracut makes it, or which dracut makes there. Never from
    `/boot`: up to 0.21 the images were made from the kernel and initramfs
    there, so that a kernel put on `/boot` by someone else was signed, with
    the signature the TPM gives the key for, at the next update. It adds a
    second, random key to the volume and keeps it inside the encrypted
    system, readable by root only (`/etc/oboro/luks/tpm-enrol.key`). The first
    start asks for the password once; then `oboro-tpm-seal.service` binds the
    volume to the TPM with that key. At later starts it binds anew only when
    PCR 7 changed (the firmware's keys, an update of the revocation list),
    only from a start through one of the images, and only when what changed
    PCR 7 passes the look described below; a binding of the old kind is
    removed. A start from a restore point binds nothing.
  - **The boot menu is locked** as well: GRUB gets a superuser whose password
    nobody knows (`GRUB_USERS`). Every entry still starts without it
    (`GRUB_UNRESTRICTED_ACCESS_LEVEL=0`; the restore points are
    `--unrestricted`), only editing them and GRUB's command line are closed.
    GRUB's own BootNext entries know no access levels, so Windows next to
    BitLocker is offered by `/etc/grub.d/32_oboro_bootnext` instead.
  - **Restore points** get an image of their own, made for their subvolume
    when they are taken; keeping one unpacks its kernel and initramfs again
    and has the system's images made anew. Since 0.7 a restore point's image
    signs its initramfs phase for PCR 11 with a key of its own
    (`tpm2-pcr-restore-private.pem`), which the disk is not bound to: a
    restore point always asks for the disk's password. Up to 0.6 the TPM
    opened it, and it started with the passwords, groups and sudo rules of
    the day it was taken; a password changed since, or an administrator
    removed since, worked again there.
  - **The firmware's revocation list.** dbx only ever grows. When it has
    lost entries since the last binding, someone may have put an older one
    there so that a revoked boot loader starts again: `oboro-tpm-seal` then
    does not bind the disk to that state, the password stays needed, and the
    journal says so. After a firmware update that did it on purpose,
    `/usr/libexec/distro/tpm-seal --accept-firmware-change` binds it. The
    list is compared with the same computer's only (see below): up to 0.8 an
    external disk bound on one computer was refused on every other one whose
    firmware knew fewer revocations.
  - **What made PCR 7** is read before the disk is bound to it (since 0.6,
    [`tpm-pcr7`](build/rootfs-overlay/usr/libexec/distro/tpm-pcr7)). Up to
    0.5 any new PCR 7 was bound after a start that needed the password, and
    someone with the computer could arrange that start: switch shim's
    checks off (`mokutil --disable-validation`, confirmed in MokManager),
    put a GRUB signed by the distribution whose shim this is in place of
    ours, or set the firmware up with keys of their own, and wait for the
    owner to type the password once. Their own code would then start with
    the bound PCR 7, replay PCR 11 and get the key. Now the firmware's event
    log and systemd's own measurements (its OS separator goes into PCR 0 to
    7 in the initramfs) must add up to the TPM's PCR 7, and then:
    - never bound: Secure Boot off; the firmware in debug mode or reporting
      an error; shim told to check nothing (MokSBState, also when
      `mokutil --sb-state` says so on its second line); GRUB not checked
      with this computer's key; any other key of shim's that let something
      start, one built into shim (the distribution's) or another one in its
      list (the ISO's, for example);
    - compared with the record of the last binding
      (`/etc/oboro/luks/tpm-pcr7.json`): a new platform key; KEK, db or dbx
      that lost entries; shim's revocation levels (SbatLevel) lower; a key
      in db that lets something start that did not before (Microsoft's
      third-party CAs of 2011 and 2023 always may: they sign shim); any other
      new event in PCR 7. These need `tpm-seal --accept-firmware-change`.
    Then the password stays needed, and the journal says why. Firmware
    updates that only add (to db, dbx, KEK, SbatLevel) bind by themselves.
    The computer a binding was made on is recorded too: its TPM
    (`/etc/oboro/luks/tpm-srk`, from systemd's
    `/run/systemd/tpm2-srk-public-key.pem`) and, since 0.8.1, its mainboard
    as the firmware names it (`/etc/oboro/luks/tpm-board`, from DMI). An
    external disk opened with the password on another computer is bound
    there anew, and that computer's firmware keys, its dbx and shim's
    revocation levels are its own, not a change: there is nothing of that
    computer's to compare them with. There, as at a first binding, only
    Microsoft's third-party CAs may have let something start unless that is
    accepted, and what is never bound is not bound there either. Another TPM
    on the same mainboard (a cleared one) is the same computer, and is
    compared. Another computer is only one whose mainboard has a number of
    its own that differs from the recorded one. Some firmware gives none
    (all zeros, all F, or the same default for every board); there, and for
    a binding made before the mainboard was recorded, another TPM is taken
    for this computer's own after it was cleared, and the lists are compared
    (since 0.8.4). Up to 0.8.3 another TPM alone made such a computer another
    one: whoever cleared the TPM in the firmware's setup and put the factory
    keys back got the disk bound to the older dbx without a word, once the
    owner had typed the password. A disk that really was carried to such a
    computer and finds a shorter list there is bound with
    `tpm-seal --accept-firmware-change`; the journal says so. A disk carried
    between two computers asks for the password once at every change: it is
    bound to one TPM at a time. The mainboard's number is what the firmware
    says it is: someone who can rewrite it with the maker's tools and clear
    the TPM is taken for another computer.
  - **What it means.** Whoever has the computer gets as far as the login
    screen, so the account's password matters: with the TPM the installer
    wants at least 8 characters for it, and three wrong passwords lock the
    account for ten minutes. That count is kept on the disk
    (`/var/lib/faillock`), so a restart does not clear it. Not offered
    without Secure Boot. Offered for an external disk since 0.5: the key
    stays in the computer's TPM, so the disk alone, or in another computer,
    asks for the password; where it was typed with Secure Boot on (and the
    disk's key enrolled there), `oboro-tpm-seal` binds the disk to that
    computer instead, and the first one asks once again. Not covered: whoever
    becomes root on the running system can read the computer's signing keys
    and the enrolment key, and so open the disk later; attacks on the
    hardware itself (the TPM's bus, the memory, the firmware); a TPM PIN is not
    offered yet. Every image ever signed keeps its PCR 11 signature: someone
    who copied an older one from `/boot` can start it later, with the kernel
    of that time and its flaws (a binding that can be revoked, with
    `systemd-pcrlock`, is not done yet).
  - **Installed with 0.21 or earlier?** The tools that make the images are
    part of the installed system, not of a package, so updates do not bring
    these changes. An installation that the TPM opens should be made anew
    with 0.3.

### Secure Boot

Secure Boot stays on. Switching it off is what most Linux installers ask for,
and on a computer with BitLocker it makes Windows ask for its recovery key at
its next start; without the key, Windows' files are lost to the user. So
neither the live system nor an installed one needs it off, and the installer
never changes a firmware setting or the firmware's own keys.

- **The chain.** The firmware starts shim, which Microsoft signed (Fedora's
  build, `sys-boot/shim`; it carries Microsoft's 2011 and 2023 signatures).
  shim starts GRUB only if it is signed by a key in its own list, the Machine
  Owner Keys (MOK), and GRUB has shim check the kernel the same way (on a
  system the TPM opens: the signed kernel image, see Encryption). GRUB is
  built with every module it needs, since with Secure Boot on it may load none
  from disk, and with SBAT data that says which generation of GRUB's security
  fixes it carries ([`usr/share/oboro-secureboot`](build/rootfs-overlay/usr/share/oboro-secureboot)).
- **The live system** is signed with the builder's key. A computer meets it
  once: shim says "Verification failed", MokManager opens, and "Enroll key
  from disk" finds `ENROLL_THIS_KEY_IN_MOKMANAGER.cer` at the top of the boot
  image. Then the ISO starts on that computer from then on. Its GRUB finds
  the medium by a file of that build (`boot/grub/oboro-<time>-<random>.id`):
  on the disk it was started from (`$cmdpath`) first, else on the first disk
  that has it. Since 0.6 its menu is inside the signed GRUB (a memdisk), with
  the SHA-256 of the kernel and the initramfs, and it starts only those. Up
  to 0.5 it read the menu from the medium it found; the file's name is in
  every copy of the ISO, so another disk of the computer with that file and
  a menu of its own was taken first, and a later start of the ISO ran
  someone else's initramfs with the signed kernel
  ([`test-qemu.sh --foreign-menu`, `--tampered-initramfs`](scripts/test-qemu.sh)).
  The live system's root (the squashfs) is still found by the medium's
  label and is not checked: a file system of that label on another disk
  could be taken for it. Starting the live system as a signed image with a
  dm-verity hash of the squashfs is not done yet.
- **An installed system** signs with a key of its own, made during the
  installation ([`secureboot`](build/rootfs-overlay/usr/libexec/distro/secureboot)):
  its GRUB, and its kernels, now and whenever one is installed or updated (a
  `kernel-install` plugin, and the updater renews GRUB and shim on the ESP
  when their packages change). With Secure Boot on, the installer asks shim
  to enrol that key at the next start (`mokutil --import`) and shows an
  eight-digit code; at the first start MokManager asks for it, once. Digits,
  because MokManager reads the keyboard as a US keyboard. The code is in no
  file and no log.
- **An external disk** (since 0.5): the computer that installs it is asked
  to enrol its key in the same way, with a code, so that nobody has to look
  for a file at the first start. shim's request is the one firmware variable
  written: the firmware's variables are writable for that call only, and the
  boot entries are checked afterwards. Any other computer with Secure Boot
  enrols the key from the disk: it lies at the top of its ESP, whose label is
  `OBORO_EXT` (an internal installation's is `OBORO_EFI`), so that MokManager's
  list tells the two apart where a computer has both.
- **What Windows sees.** The firmware's keys (PK, KEK, db, dbx) are not
  touched: shim's list is a variable of shim's own, which the firmware does
  not measure into what BitLocker seals its key to (PCR 7 and 11). Windows is
  still started by the firmware, from its own boot entry, as before.

### Safety rules

In none of these may a system that is already installed break unless the user
explicitly chose to erase it. The rules live in
[`installer/diskguard`](installer/diskguard) as pure functions, each with a
test, and [`installer/oboro_installer`](installer/oboro_installer) carries
them out.

1. **Nothing is erased by default.** Erasing a disk that holds data needs a
   confirmation naming that exact disk. Erasing a disk that holds Windows needs
   a second, separate confirmation, and so does erasing a disk whose EFI system
   partition may start a Windows on another disk. The confirmation is for the
   drive and not only for its name: if another drive has taken the name in the
   meantime (one unplugged, another plugged in), the installation is refused.
   The drive is recognised by its serial number, WWN, model and size; a drive
   that states neither a serial number nor a WWN is told apart by model and
   size only.
2. **Only the target disk is written.** Every other disk is switched to
   read-only at the block layer for the duration of the installation, so the
   kernel refuses the write whichever tool attempts it. The installer checks
   that the kernel reports the block before it partitions anything. A disk
   that the desktop has mounted is unmounted first; a disk in use by the
   system or by the live medium is never offered.
3. **An external disk is installed in isolated mode.** Its boot loader goes to
   its own EFI system partition, in the removable-media path, and no boot entry
   is written to the computer's firmware. The firmware variables are mounted
   read-only while installing, except for shim's request to enrol the disk's
   key with Secure Boot on (see Secure Boot); the boot entries are compared
   afterwards. Unplug the disk and the computer starts as it did. Installed
   next to what is on it, the partitions it keeps are write-blocked like
   those of an internal disk, and checked afterwards.
4. **The boot loader never goes to an EFI system partition on another disk.**
5. **A shared EFI system partition is never formatted, resized or deleted.**
   The installer adds its own directory. It does not touch `EFI/Microsoft` or
   the fallback loader `EFI/BOOT/BOOTX64.EFI`. The one other file there is
   systemd-stub's: an encrypted system's signed kernel images keep a 32-byte
   random seed in `/loader/random-seed` on the ESP of their disk, as systemd
   does everywhere (no switch turns it off); Windows does not read it. The
   partition's files and the
   partition tables of the disks (the target's must be readable) are backed up
   before the first write, each run into a directory of its own, and kept in
   `/var/lib/oboro-installer/backup` of the installed system. After a failed
   installation they exist only in memory, in `/run/oboro-installer/backup`,
   and are gone at the next start.
6. **BitLocker volumes are never resized, formatted or replaced** in an
   installation next to Windows.
7. **With BitLocker present, the user confirms they have the recovery key**
   before anything that Windows could notice is changed.
8. **A BitLocker Windows is not chain-loaded from the boot menu.** Starting it
   through another boot loader changes the measured boot path and makes
   Windows ask for the recovery key. It is started from the firmware boot menu.
9. **Installing next to Windows on legacy BIOS is refused**, because it would
   overwrite the Windows boot code in the MBR.
10. **The result is checked before the installer reports success.** Every
    partition that was to be kept must have the same position, size, type and
    identifier as before, and after an isolated installation the firmware's
    boot entries must be unchanged. On UEFI the boot chain is read back too:
    shim is the one Microsoft signed, GRUB and every kernel verify against the
    installed system's key, there is no fallback loader (it would write boot
    entries), and with Secure Boot on the key waits for its enrolment. For a
    system the TPM opens: every kernel has a signed kernel image, no bare
    kernel carries a signature, GRUB has no `linux` command, the boot menu
    starts images only, and the command line keeps the initramfs from opening
    a shell.
11. **Secure Boot is never switched off, and the firmware's keys are never
    changed.** Only shim's own list gains a key, and only at the next start,
    by the person at the computer.
12. **A partition is only made smaller when it can be done safely.** One at a
    time, after the user has confirmed a backup of what is on it. Only NTFS
    without BitLocker, ext2/3/4 and btrfs (XFS cannot shrink), never the ESP
    or Windows' reserved and recovery partitions, never one that is mounted.
    A Windows that was not shut down completely (hibernation, "Fast startup")
    or that wants its disk checked is refused with the reason: `ntfsresize`
    is asked without `--force`. The file system's own tool shrinks it, after a
    trial run (`ntfsresize --no-action`) or a check (`e2fsck`), and checks it
    again afterwards; only then is the partition shortened. It keeps its
    start, number, type and identifier, and its new size is checked before
    success is reported. How small it may get is read anew right before, by
    the same rule as the proposal.

### How this is tested

`scripts/test-install.sh` runs a real installation in a VM for each of the
three ways. The VM's internal disk is an image built by
`scripts/make-windows-disk.py`: an EFI system partition with Microsoft's boot
files, a Microsoft reserved partition, a volume that `blkid` identifies as
BitLocker, unallocated space and a recovery partition. After installing, and
again after booting the installed system next to it, the image is compared
with a snapshot taken before:

| Installation | Windows disk afterwards | Installed system |
| --- | --- | --- |
| External disk, with media formats and the current NVIDIA driver | every byte identical | boots on a VM with fresh firmware and no other disk |
| Whole second disk, with the 580 series NVIDIA driver | every byte identical | boots through its firmware entry |
| Next to Windows | partitions byte-identical, every existing ESP file identical, one new partition (two when encrypted), new files only under `EFI/oboro`, and when encrypted systemd-stub's random seed `/loader/random-seed` | boots through its firmware entry |
| External disk keeping an exFAT partition (`external-free`: into part of its free space, `--size`; `external-replace`: in place of a partition without a file system) | every byte identical | the exFAT partition byte-identical and in place, only `oboro-` partitions added, the space not picked still free ([`verify-external-disk.py`](scripts/verify-external-disk.py)); boots on a VM with fresh firmware and no other disk |

With `--secure-boot` the same tests run on firmware with Secure Boot on and
Microsoft's keys enrolled, as PCs are sold, and with the steps a person takes
at the screen: the ISO's key is enrolled in MokManager ("Enroll key from
disk", [`vm-mokmanager.py`](scripts/vm-mokmanager.py) reads the firmware's
screen from the serial port and presses the keys), the installation runs,
and at the next start the installed system's key is enrolled with the code
the installer showed. An isolated installation is then started on fresh
firmware, which enrols the key from the disk (`OBORO_EXT`); `external-free`
and `external-replace` start on the computer that installed them, with the
code. The installed system's
self-test checks that Secure Boot is still on, that PK, KEK, db and dbx are
byte for byte what they were before, that its key is in shim's list, that
the kernel that runs is signed with it, and that the NVIDIA module is
accepted. All three ways pass, as does the live system.

With `--secure-boot --encrypt <password> --tpm` the VM also gets a TPM 2.0
(swtpm) and the system is installed to be opened with it, without automatic
login (the installer refuses that with the TPM). The first start is given the
password and must bind the disk; the second gets no password and must reach
the login screen, opened by the TPM, with nobody logged in; its self-test
leaves the checks of a user's session to the other tests and checks that it
started from one of its signed kernel images with the command line signed
into it, that the binding is PCR 7+12+13+15 by value and PCR 11 by signature,
that the opened volume's key went into PCR 15, that GRUB has no `linux`
command and no bare kernel is signed, and that the TPM refuses the running
system even with the image's own PCR signature at hand. A third start comes
after [`tamper-boot-menu.py`](scripts/tamper-boot-menu.py) has added
`init=/bin/sh` to every entry of `grub.cfg` on the unencrypted `/boot`, as
anyone with the switched-off computer could: it must be the ordinary start,
with nothing of that in the kernel's command line. On the whole second disk
all of it passes with 0.21; with 0.2 (the key bound to PCR 7 alone) the third
start ends in a root shell on the opened disk, without the password. Since
0.8.2 a start follows for which `tamper-boot-menu.py --link` has made
`grub.cfg` a link to a script of the system's that `grub-mkconfig` runs, and
has left a pipe whose name is a shell command where the kernel images are.
GRUB follows the link on `/boot` to a copy of the menu, so the TPM opens the
disk as before; the self-test then does twice what the updater does to
`/boot` at the end of an update, and the menu must be a file of its own
again, the script untouched, the pipe gone and nothing run. Every start of an
encrypted system also plants a setuid program and a device node on `/boot`
and finds that neither works for the test's account. Since
0.6 two more starts follow, unless the installation is isolated: a GRUB
signed with the ISO's key (the other one in shim's list), which starts the
system's signed image, is put in place of the system's own on the ESP.
PCR 7 changes, the TPM refuses, and the start is given the
password; `oboro-tpm-seal` must refuse to bind the disk to that state and say
why. Then the system's own GRUB is put back and, with `--size`, a swap
partition into the free space; the last start must be opened by the TPM
again (the binding was left as it was) and must not use that swap. Every
start's self-test also checks `noresume`, `systemd.gpt_auto=0`, the lockdown,
that the initramfs cannot resume, and that PCR 7 was recorded. The checks of
[`tpm-pcr7`](build/rootfs-overlay/usr/libexec/distro/tpm-pcr7) are unit
tested (`installer/tests/test_tpm_pcr7.py`) with the logs of a real start in
that VM and with each of the attacks above made into them. Next to
Windows (`alongside`) an encrypted installation adds two partitions, `/boot`
and the encrypted one; the comparison of the Windows disk expects both there
and checks that neither overlaps anything.

`scripts/test-dualboot.sh` goes one step further, against a real Windows 11
that `scripts/make-windows-vm.sh` installs from Microsoft's evaluation ISO:
Secure Boot, a TPM, BitLocker sealed to it, C: shrunk to make room. It
installs Oboro OS next to it, starts both in turn, and fails if Windows does
not come up by itself. It has not passed yet: Windows 11 24H2 encrypts C: on
its own during setup ("device encryption", protection off until the key is
backed up), and the setup script cannot yet turn that into BitLocker sealed
to the TPM. Until it does, Windows' side is checked with the simulated disk
above only.

`scripts/test-install.sh shrink-ntfs` and `shrink-ext4` make room next to a
system that fills its disk (`scripts/make-shrink-disk.py`: a Windows without
BitLocker on NTFS, or a Linux on ext4, with 2 GiB of files on it). The
installer takes the proposal, as a user who leaves the slider alone; then
`scripts/verify-shrink-disk.py` checks that the partition starts where it did,
is smaller, holds a file system that its own tool finds consistent and that
fits into it, and that every file is byte for byte what it was.

The unattended test talks to the installer's helper exactly the way the
window does, with the same requests and the same checks; only the clicks are
left out. Each scenario installs with a language, layout and time zone of its
own (`--system` to pick others): German with the "no dead keys" variant,
French, and Russian, which gets US English beside it. The installed system's
self-test then checks that each of them is what the system uses: the language
of `/etc/locale.conf` and of the running desktop, that it was generated and
that the desktop is translated into it; the layout systemd-localed reports,
the input sources the desktop started with, and a console keymap that exists;
the time zone, the computer name, that the password given to the installer
opens the account, that the account administers, and that every script has a
font. A Japanese, Chinese or Korean installation (`--system
ja_JP.UTF-8,jp,,Asia/Tokyo`) also has its input method checked: installed, in
the user's input sources, and IBus running in the session.

The window itself is tested without a display: its state and page logic, its
buttons, the account rules (the same as the helper's), the picture of the
disk after the installation, that each of the 17 translations has every
message with the same placeholders, and that every page fits, in every
language, on a 1024×768 and a 1920×1080 screen (`scripts/flutter.sh test`). These tests also run in the ISO
build, which stops if one fails. Pictures of every page in English, German,
Japanese and Arabic, light and dark, are made with
`scripts/flutter.sh test --update-goldens test_screens`.

### Accessibility

- **Screen readers** (Orca, through GTK's accessibility bridge) hear every page
  as it is drawn: page titles are headings, the steps on the side say "Step 4
  of 9: Disk, done", each picture of a disk is read from its start to its end
  with what stays and what is new, choices say which one is recommended, and
  the progress of an installation is announced as it changes.
- **The keyboard alone** does everything: Tab and Shift+Tab move between the
  fields and choices, Space or Enter picks, Alt+Left and Alt+Right go back and
  on. A choice that has the focus has a ring around it that does not depend
  on its colour.
- **Large text**: the window follows GNOME's text size; every page fits at
  1.5 times the text size in English, German, Japanese and Arabic on a
  1920×1080 screen (tested).
- **Less motion**: with animations switched off in GNOME the pages do not
  slide and the slides during the installation do not turn by themselves;
  they have a pause button either way.
- **Contrast**: text meets WCAG AA (4.5:1) against its background in the light
  and the dark theme, and warnings and errors stand out (3:1); a test checks
  the colours.

`scripts/l10n-review.py` makes one page per language for native speakers to
read the translations against the English messages, with room for remarks.

Known limits:

- Whole-disk and external installations need a disk of at least 20 GiB.
  Installing next to what is there needs a GPT disk, on an external disk UEFI
  as well. An exFAT or FAT partition is not made smaller to make room; the
  installer does not make a data partition from the space left free either.
- With Secure Boot on, the first start asks once to enrol a key in
  MokManager, for the ISO and again for an installed system. That is what
  starting a system not signed by Microsoft takes without switching Secure
  Boot off.
- Some PCs sold as "Secured-core" do not trust Microsoft's third-party CA,
  which signs shim, until it is allowed in the firmware's settings. There the
  ISO does not start with Secure Boot on.
- The ISO's key belongs to whoever built it: an ISO built elsewhere is
  enrolled again.
- The installed system keeps the time in the computer's hardware clock as UTC,
  as Linux expects. Windows expects local time there. After installing next to
  Windows, Windows can show the wrong time until it synchronises its clock. It
  is fixed for good by setting the `RealTimeIsUniversal` value in Windows'
  registry, or by telling Linux to use local time (`timedatectl set-local-rtc 1`).
  The installer does not decide this for the user.
- No free-form partitioning: one new system, next to what is there, with the
  layout the installer chooses (btrfs for the system, `/boot` of its own when
  encrypted). Partitions are made smaller, never moved or made larger.
- An encrypted system is unlocked with its password or, with Secure Boot on,
  by the TPM: not with a security key, and not with a TPM PIN.
- The translations other than English and German have not been read by native
  speakers yet (`scripts/l10n-review.py` makes the sheets for it).
- The window's accessibility is tested through its semantics tree, not yet
  with Orca on the live system.
- The NVIDIA driver is tested as far as a VM allows: it installs, its kernel
  module is built for the installed kernel, the open-source driver is kept
  from loading, and the system still boots. No NVIDIA card was involved. With
  Secure Boot on the kernel loads only signed modules: the installer signs
  the driver's with the computer's key, Portage signs every rebuild of it, and
  in the VM the kernel accepts it (it stops at "No such device", not at the
  signature).
- The live session itself always uses the open-source graphics driver.
- Microsoft's core fonts are not among the media extras: their licence does
  not allow shipping them on the ISO.
- The installer's own packages stay on the installed system; they are not
  removed after the installation.
- The simulated disk is not Windows. That a real Windows starts unharmed
  afterwards follows from the comparison above, but has not been observed.

## Updates

"Updates" in the application menu shows what is pending and installs it with
one click. The window only displays; the work is done by a system service, so
closing the window, logging out or restarting does not lose an update.

- **What is looked for.** System packages (Portage, with Gentoo's signed daily
  snapshot and its binary package host), Flatpak applications, and firmware
  that `fwupd` reports. Firmware is listed for information only and does not
  count as an update to install. A timer looks once a day; the app looks when
  it is opened.
- **Our own packages too.** The packages in [`overlay/`](overlay) and the sets
  that say what belongs to the system come from us, not from Gentoo. After
  Gentoo's information the updater fetches the newest state of ours, over
  HTTPS from this repository's releases. It takes a state only if it is
  signed with a key the system already has and has a higher number than the
  one there; an older one is refused even though its signature is genuine.
  The new tree then changes places with the old one in a single step. A
  package that is new in a set is installed with the next update, and a new
  set becomes part of the system once: whoever takes it out of
  `/var/lib/portage/world_sets` keeps it out. If our server is away or hands
  over something wrong, the app says so and Gentoo's updates go on.
  `emerge --sync` does not fetch this;
  `sudo PYTHONPATH=/usr/lib/oboro-updater python3 -m oboro_updater refresh-own`
  does it by hand.
- **How it is installed.** In four recorded phases: restore point, download,
  install, finish. Everything is downloaded before anything is installed. A
  package that fails is skipped and named at the end, also when emerge's
  summary cannot be read; Flatpak failures are named the same way. The others
  go on.
- **Carrying on after a power cut.** The phase is written to disk before it
  starts. If the machine is switched off in the middle, the service finds that
  note at the next start and redoes the phase. Packages that are already up to
  date are skipped and a package cut off half-way is installed again.
- **Restore points.** Before installing, the system subvolume is snapshotted.
  Each of the last three restore points has an entry in the boot menu under
  "Oboro OS restore points" and starts with the kernel it was taken with.
  Started that way, the app offers "Keep this state" (once per start), which
  makes the restore point the system again and sets the current one aside; it
  offers no updates then, those are installed from the normal system. A
  restore point is only kept once the download worked: an attempt that fails
  early leaves none behind. `/home` is a separate subvolume and is never
  rolled back. On an encrypted system, where the kernels are on a `/boot`
  partition of their own, each restore point keeps a copy of its kernel
  there (`/boot/oboro-restore`), and keeping it puts that kernel back; on one
  that starts from kernel images, that copy is a signed kernel image made
  for the restore point's subvolume, and keeping takes nothing else from
  there. Such a restore point asks for the disk's password, also on a
  system the TPM opens.
- **The NVIDIA driver keeps to the card.** Before an update moves the NVIDIA
  driver to a new series, the list of supported cards that NVIDIA ships with
  that series is read from its `.run` file, which Portage downloads and checks
  against Gentoo's checksums. If that series has moved the card to a legacy
  branch, `/etc/portage/package.mask/oboro-nvidia-series` keeps the driver at
  that branch and the app says so once. If the list cannot be read, the
  driver stays where it is for this update and the next one checks again. A
  look for updates downloads nothing for this; it decides only when the file
  is already there.
- **Who may do it.** Administrators at the machine start it without a
  password; anyone else is asked for an administrator's.
- **Offline is not "up to date".** If the servers cannot be reached the app
  says so and keeps the last result.
- **Nor is an old snapshot.** The snapshot's signature covers what is in it,
  not when it was made: someone between the computer and the server could
  keep every newer one back, and the sync would still end without an error.
  Since 0.8 the package information comes over HTTPS
  (`GENTOO_MIRRORS="https://distfiles.gentoo.org"`; Portage's default is plain
  HTTP), and a refresh that ends with a snapshot older than three days
  (`metadata/timestamp.x`) counts as failed: the app says from when the
  information is and keeps the last result.

`scripts/test-update.sh` checks this on an installed system in a VM. It
installs three test packages, offers an update for each, starts the update and
kills the VM while the second package is being installed. After switching on
again the update must finish without anyone starting it; then the restore
point is started from the boot menu, must show the system as it was before,
and is kept. With `--sync` it fetches Gentoo's current package information
instead and reports the real pending updates, and with `--sync-apply` it
installs them.

`scripts/test-repo.sh` checks the way our own packages take, with the real
Portage in a container of the rootfs image: it brings an 0.8.8 to it, publishes
new states on a server in the container and fetches them, among them one signed
by a stranger and one that is older. With `--build` it also installs sexy-oom
from the overlay and looks whether its services are switched on. The keys are
made for the test and deleted after it.

Known limits:

- Keeping a restore point swaps two subvolumes with two renames. A power cut
  between them leaves a machine that cannot start until the next keep builds
  `@` again from the restore point.
- Someone between the computer and our server cannot change our packages or
  bring back old ones, but can keep new ones away. The app cannot tell that
  from a time without news, so it shows the day our packages are from.
- Only packages and sets reach installed systems this way. Files that are
  copied into the image (`build/rootfs-overlay/`, the updater itself, the
  installer for .deb and .rpm files) are in no package and still need a
  script like `scripts/upgrade-to-0.8.8.sh`.
- A package set edited in `/var/db/repos/oboro/sets` is overwritten by the
  next state. Packages of one's own belong into `world` (`emerge --noreplace`)
  or into a set in `/etc/portage/sets`.
- Updates come straight from Gentoo. Nobody has tested a given day's set on
  Oboro OS before it is offered, and a dependency conflict upstream stops the
  update with a message instead of being resolved.
- A few packages have no ready-made build and are compiled on the machine.
- A restore point covers the system subvolume. It does not cover `/home`, the
  EFI system partition or Flatpak applications' data.
- A power cut while a core package is being replaced can leave a system that
  does not start. That is what the restore point in the boot menu is for; it
  has been tested with small packages, not by breaking a core one.
- Configuration files the user changed are left alone by Portage and not
  merged; the app does not mention them.
- No desktop notification yet when updates are found.
- The NVIDIA series check has been tested against NVIDIA's list format and
  Makeself's layout as Gentoo's `unpacker.eclass` reads it, not against a
  real `.run` file of a new series or a real NVIDIA card. Once the driver is
  held, it stays held until the mask file is deleted, also if the card is
  replaced.

## When memory runs out

Without help Linux reacts late to full memory: the desktop stands still for
minutes before the kernel ends anything.
[sexy-oom](https://github.com/zerox80/sexy-oom) steps in earlier. It is a
package in [`overlay/`](overlay/sys-apps/sexy-oom), part of the image and
switched on for everyone; the installer does not ask about it.

- **zram.** The system had no swap at all. Now there is one in compressed
  memory, as large as the RAM, made anew at every start.
- **Slowing down first.** When a user's programs together use so much that
  less than 15 % of the RAM would be left, they are slowed down. The desktop
  itself is not among them.
- **Ending programs from 90 %.** The system service then looks for the program
  that filled the memory, whoever started it, and ends as many of its
  processes as needed. If none stands out it takes the largest. When memory
  fills up very fast it acts a little earlier. A notification says what was
  ended.
- **A machine that only waits.** When the programs need more memory than
  they get, the kernel can move the same pages to zram and back without the
  90 % ever being reached. If everything has waited for memory for eight
  seconds and at least half of the RAM is in use, sexy-oom ends processes of
  the program that grew the most.
- **Updates are left alone.** sexy-oom passes over every process with a
  negative `oom_score_adj`. The updater's services and the package installer's
  helper carry -1, and everything they start inherits it, so no package stays
  half installed because of it. The kernel's own last resort still sees them
  with their full size.
- **Not in the live session.** There an installation runs as root in the
  background, and ending a part of it would do more harm than a slow desktop.
  Both units have `ConditionKernelCommandLine=!rd.live.image`.

`systemctl status sexy-oom` and `journalctl -u sexy-oom` show what it did.
To go without it: `sudo systemctl disable --now sexy-oom` and
`sudo systemctl --global disable sexy-oom`, then restart.

Known limits:

- What was not saved in a program that is ended is lost.
- `emerge` started by hand in a terminal is not protected. If a large package
  is compiled that way with little memory, a compiler process can be ended
  and the build fails.
- A virtual machine is one large process and often the first to go.
- Systems installed before this get it with an update only after
  `scripts/upgrade-own-packages.sh` was run on them once (see "Publishing").
  The package switches its services on when it is installed for the first time,
  and they start with the next restart.
- A sexy-oom that was installed by hand (`sexy-oom install-system`) goes before
  the package and is left as it is. To change to the package: `sudo sexy-oom
  uninstall-system`, then `sudo systemctl enable sexy-oom` and `sudo systemctl
  --global enable sexy-oom`, then restart.

## Scroll speed

"Scrolling" in the application menu sets how far a movement on the touchpad
or a step of the mouse wheel scrolls. It is a window for the settings file of
the scroll shim, `~/.config/libinput-scroll-shim/settings.conf`: every change
is written to that file at once, and the shim, which sits inside GNOME Shell,
reads the file again while scrolling. So a slider is felt as soon as it is let
go, in the area beside the settings or in any other window.

- **Speed.** One slider for vertical and one for horizontal scrolling
  (`SCROLL_SCALE_Y`, `SCROLL_SCALE_X`). 1.00× is what the device reports; the
  system's default is 0.40× vertically and is marked on the slider.
- **Devices.** One slider each for touchpad, mouse wheel and pointing stick
  (`SCROLL_SCALE_FINGER`, `SCROLL_SCALE_WHEEL`, `SCROLL_SCALE_CONTINUOUS`).
  It is multiplied with the speed of the direction: 0.40× vertically and 0.50×
  for the wheel make a wheel step scroll 0.20× as far.
- **Off.** A switch passes scrolling through as the devices report it
  (`SCROLL_DISABLE`). Another one has the shim write every scroll movement to
  the system journal (`SCROLL_DEBUG`), for finding a problem.
- **Reset to Defaults** takes the shim's settings out of the file, and the
  file away if nothing else was in it. It can be undone for a few seconds.

The shim has a sixth scale, `SCROLL_SCALE`, for both directions at once. It
has no slider: the system's default sets the vertical scale, and a setting
for one direction always wins over the one for both, so on Oboro OS it could
never change vertical scrolling. A line for it in the file is left alone and
still counts for the horizontal direction until that has a value of its own.

The file can be edited by hand as before, for example `SCROLL_SCALE_Y=0.6` or
`SCROLL_DISABLE=1`, and the window follows while it is open. It rewrites the
line of the setting that was changed and nothing else: comments, blank lines
and settings it does not know stay where they are. A value outside a slider's
range (0.10× to 3.00×) is shown as it is and kept until that slider is moved;
a negative one, which reverses the direction, keeps its sign. The shim ignores
the whole file if it cannot read one line of it. The window then says so and
offers to turn the lines in question into comments.

### How this is tested

The unit tests (`scroll/tests`) cover what the file means and how it is
changed, with the shim's own rules for numbers, switches and precedence:
reading and writing back unchanged, comments and unknown settings kept,
values the shim would refuse, a missing file, reset and undo.

The window was tried by hand in a VM, first on the 0.4 ISO with the working
tree laid over it (`vm_overlay` in `scripts/vm.sh`), then on the 0.5 ISO as
built: started from the application menu, the logging switched on in the
window, and a wheel step sent to the VM after each change. The shim logged a
scale of 0.400 at first, 0.800 after the vertical slider was moved there,
0.775 with 1.55× vertically and 0.50× for the wheel, and nothing while the
adjustment was switched off. With an unreadable line in the file it went on
with the scale it had, and took the file's again once the window had turned
the line into a comment. Reset, undo and a file edited by hand were tried the
same way. A VM has no touchpad and no pointing stick: their sliders write
their settings like the others, but their effect has not been seen.

## Background apps

"Background Apps" in the application menu lists every program of the session
that is running, also one whose window is closed: a chat program, a password
manager, a VPN's window. Other desktops keep such programs in a tray; GNOME has
none, so they go on unseen. There is one row per program, however many
processes it has, with how many there are, its memory and its CPU use. A
right-click on it opens its menu (so does a long press on a touchscreen, its
⋮ button, or Enter):

- **Quit Completely** asks the program first. Its own processes, those whose
  parent is not part of it, get SIGTERM and have four seconds to end what they
  started; sending it to every process at once would have a browser see its
  helpers die under it, which it takes for a crash. What is left then gets
  SIGTERM too, and two seconds later the whole of it SIGKILL.
- **Force Quit** starts with SIGKILL.

What belongs to a program is what systemd keeps together. GNOME Shell starts
every application in a scope of its own in the user's `app.slice`
(`app-gnome-<id>-<pid>.scope`), Flatpak does the same for each sandbox,
Chromium and Electron move their main process into one more
(`app-<id>-<pid>.scope`), and systemd starts what is autostarted as
`app-<id>@autostart.service`. Every unit with the same application id is one
program: Discord's launcher script and Discord itself are one row, and so are
two Bitwarden sandboxes. Quitting it ends every process in them, also those
started from it, such as a terminal's shells or an editor's language servers.

Not every application gets a scope. What the session bus starts, as GNOME
starts Files, Settings, Console or Text Editor (`--gapplication-service`),
runs where dbus-daemon runs, in `session.slice/dbus.service`, among the bus's
own services; GNOME Software runs as a service of its own. Such a program
holds its application id as a name on the session bus, and is known by that
when a desktop entry that is not hidden goes by the same id. A process that a
program started but that sits outside its scope, as Electron's helpers do when
they are forked before the program moved into its scope, is the program's by
its parent; so is what runs in a terminal. These loose processes share a
cgroup with other things, so they are signalled one by one, each only while
it is still the process it was (its start time is compared), and their
cgroup is never killed as a whole.

The desktop's own services are not listed, nor what GNOME's session starts as
a part of the desktop (`X-GNOME-AutoRestart`), nor hidden applications.

Whether a program has a window GNOME tells only for sandboxed ones, through
the desktop portal's list of background apps, which GNOME's quick settings
show too. Those are marked "In Background" and come first. For any other
program GNOME Shell does not say (its introspection interface refuses other
callers), and it is listed without the mark.

The memory is the program's own, its shared memory and what the kernel keeps
for it (`anon`, `shmem` and `kernel` in the cgroups' `memory.stat`): what
quitting gives back. `memory.current` counts the cache of the files it read
as well, which for a program that read a lot is gigabytes and stays when it
ends.

The window is in English and German, and in colours of its own, a soft sage,
light or dark as the system is set.

### How this is tested

The unit tests (`bgapps/tests`) cover how unit names become programs (as
GNOME Shell, Flatpak, GLib, Chromium, systemd and dbus-broker name them,
escaped and not), programs the session bus started, processes outside their
program's scope and in a terminal, what is left out, how the units of a
program are added up, and quitting, also of loose processes, never their
cgroup, and not of a pid another process got meanwhile:
with made-up processes which process is signalled when, and with real ones a
program whose children outlive it, one that ignores SIGTERM and one that is
force-quit. No test touches a real cgroup.

The window was tried on an installed 0.8.8 (GNOME 50), not yet in an ISO or a
VM. It listed Bitwarden as two Flatpak sandboxes in one row, marked as in the
background, Chromium (a Flatpak with a window, not marked), Discord, Mullvad
VPN and two other Electron applications, each as one program, and left out
GNOME's disk utility notifier. Programs made for the test with
`systemd-run --user --scope` in `app.slice` were quit from the menu: one ended
on SIGTERM, one that ignored it was killed after six seconds, and their scopes
were gone. The menu was opened from a script in the running window, at the
place a right-click would; a real click has not been recorded.

At first the programs the session bus starts were missing, so all 206
processes of the session were then gone through as `ps` lists them: 137 are
under the 11 programs listed, now with Files, Settings, Console, Text Editor
and GNOME Software, and the other 69 are GNOME's own (the shell, Xwayland,
IBus, PipeWire, the settings daemons, portals, gvfs, Evolution's data
services, the file indexer, the keyring). GNOME Clocks, started through D-Bus
for the test, was found in `dbus.service` and quit from there, and every
other process in that cgroup kept running.

## Software from .deb and .rpm files

Opening a `.deb` or `.rpm` file starts "Package Installer". It shows what the
package is, what is known about where the file came from, and the two ways it
can be installed.

### Directly on Oboro OS

The package is installed into the system itself, as a package Portage knows
about: its files are recorded, it shows up in `emerge` like any other package,
and it can be removed completely, here or with `emerge --unmerge`. Nothing is
built; the files are unpacked as they are. This takes an administrator's
password.

Before that, the package is unpacked into a temporary directory and checked:

- It has to be built for this kind of machine.
- It must not replace a file that is already on the system. Portage enforces
  the same rule again while installing.
- Every program in it has to find the shared libraries it asks for: on this
  system, among a list of common libraries that can be added from Gentoo
  first, or in the package itself, where the program's loader looks for it:
  `/usr/lib64`, a folder the package names in `etc/ld.so.conf.d`, or the
  program's RUNPATH or RPATH. Debian's `/usr/lib/x86_64-linux-gnu` layout is
  refused and pointed to the environment, and so is a 64-bit library placed
  directly in `/usr/lib`.

The file is not trusted, so the unpacking itself is limited: it is stopped when
it would use more than 32 GiB or leave less than 1 GiB of the disk free, because
a few MiB of compressed data can hold far more than a disk. Closing the window
stops it, and whatever a killed analysis left in `/var/tmp` is removed at the
next one.

What is installed is a copy that only root can change, so that what was
checked is what gets installed. Since 0.8 the file is read with the rights
of the user who asked (pkexec says who), never root's: the folder it is in
may belong to another user, who could swap the file for a link to a file
only root may read after the window looked at it. The copy goes into a
directory of its own that only root can open, its checksum is taken as it is
copied, and it becomes readable for Portage only once it is installed.

A package that fails a check is refused with the reason. It is not installed
half-working. Two things this way cannot do: the package's setup scripts are
not run, because they are written for Debian or Fedora, and Oboro OS cannot
update the program; a newer file has to be opened, which replaces the older
version.

### In a compatibility environment

A package the direct way has to refuse, or one that relies on its setup
scripts, is installed where it was made for: a small Ubuntu (for `.deb`) or
Fedora (for `.rpm`) system that is kept in the user's home folder as a
rootless container, made with Distrobox and podman. `apt` or `dnf` install the
package there together with everything it needs, and its setup scripts run.

- **The program appears like any other.** Its menu entry and icon are written
  to `~/.local/share`, its commands to `~/.local/bin`; each starts the program
  inside the environment. The home folder is shared, so documents and
  settings are where one expects them.
- **No administrator is needed and the system is not changed.** Everything
  lies in the home folder. A command or menu entry that already exists keeps
  its place; the window says which commands were left out for that reason. A
  menu entry or command you have edited or replaced is never overwritten or
  removed; the window lists what was left.
- **It is kept up to date.** A timer in the user's session updates each
  environment once a day with `apt` or `dnf`. A package that registers its
  publisher's package source in its setup script gets new versions this way;
  for any other, at least the libraries it uses are kept current.
- **It moves to newer bases by itself.** Every package file is kept. When a
  release of Oboro OS names a newer Ubuntu or Fedora in
  [`container.py`](pkgtool/oboro_pkg/container.py), the daily update makes a
  new environment, installs the kept files into it and removes the old one. A
  package the new one refuses stays where it works and is offered again a
  week later.
- **Nothing is left behind.** Removing a package removes its menu entry,
  icons and commands; removing the last one of an environment removes the
  environment and its image. An environment in which a program is still
  running stays until that program is closed; the daily update removes it
  afterwards. A failed installation is undone, so it cannot block the next one.

An environment is not a sandbox. A program in it can read and change the
user's files like any other program the user starts. It cannot change the
system. The first installation downloads a few hundred MB and takes some
minutes; an administrator can name other images in
`/etc/oboro-pkg/environments.json`.

### Where a file came from

Neither way can prove who made a package: a `.deb` file carries no signature,
and an `.rpm`'s could only be checked against a key that would have to be
trusted first. The window shows what can be known and lets the user check the
rest:

- the address the file was downloaded from, if the browser recorded it with
  the file;
- the file's SHA-256 checksum, with a field to paste the checksum its
  publisher gives (SHA-256, SHA-512, SHA-1 or MD5). From the first character
  typed until the comparison says they match, the install buttons are
  switched off, and they stay off if they differ;
- the file that gets installed is the one whose checksum was shown. Both ways
  refuse a file that changed in between;
- the file is read once. It may lie in a folder of another user's, or on a
  network share, and be another file at every reading. The window's tool
  copies it into a folder of the user's own, looks at that copy and takes
  every checksum of it; the publisher's checksum is compared with those, and
  the installation is tied to the copy's SHA-256. Up to 0.8.2 the file was
  read anew for what the window showed, for the SHA-256, for the comparison
  and for the installation, and only the comparison's reading decided
  whether installing was allowed: whoever could swap the file between the
  readings showed the publisher's file to the comparison and had another
  one installed, as root.

What an environment adds to that: everything the package needs comes from
Ubuntu's or Fedora's signed package sources, not from the file.

### Limits

- Directly installed programs get no updates and their setup scripts do not
  run; the window offers the environment as the alternative.
- Only the libraries a program is linked against are checked for the direct
  way. A program that loads others later, or calls programs that are not
  installed, can still fail when it runs.
- A program in an environment starts a little slower, and the first one after
  switching the computer on has to start the environment, which takes a few
  seconds. Programs that need to change the system itself (drivers, system
  services) cannot work from an environment.
- With the proprietary NVIDIA driver, the environment is made with
  Distrobox's NVIDIA integration. That has never been run on a real card.
- The Updates window does not show the environments; their daily update runs
  on its own.
- Closing the Package Installer's window during an installation asks first.
  The installation goes on without the window and its result is not shown.
  That the tools keep running once the window is gone has not been confirmed
  in a VM.
- A package that also exists in Ubuntu or Fedora is replaced by their newer
  build at the next daily update, like any package there.

### How this is tested

`scripts/test-pkg.sh` checks the direct way on an installed system in a VM. It
fetches GNU hello as Debian and as Fedora ship it, installs the `.deb`, runs
it, installs the `.rpm` over it as the newer version, and removes it without a
trace. It also installs, updates and removes a small program with a menu
entry, and tries a package that would replace `/usr/bin/bash` and one whose
program needs a library that does not exist; both must be refused and leave
the system as it was.

`scripts/test-pkg.sh --env` checks the environments, as the test user and
without root. Debian's xterm, which the direct way refuses for a missing
library, is installed into Ubuntu 24.04. The test looks at its menu entry,
icon and command, runs it, and checks that its setup script registered it as
a terminal. GNU hello is installed beside it. The daily update is started the
way its timer starts it, with the environment stopped, and has to leave the
environment running when it ends. Then the base is switched to Ubuntu 26.04:
the next update has to move both programs and remove the old environment.
Fedora's hello goes into Fedora 45. Removing everything has to leave no
container, no image and no file. On the day of the test the daily update
replaced the file's xterm 388 with Ubuntu's own newer build, 390 on 24.04 and
407 after the move.

The window was clicked through by hand in a VM: a wrong and a right checksum,
installing xterm with its progress, starting it from the application menu,
the list of installed packages, and removing it there.

## Publishing

The download page and the script that puts the ISO and that page on web
servers are not part of this repository. They are kept in a repository of
their own, which takes the image and its `.sha256` from `out/` here.

### Publishing our own packages

Installed systems fetch the overlay and the package sets as a signed archive
(see "Updates"). It is made from the last commit:

1. Change `overlay/` or `build/portage/sets/`, raise the number in
   `build/repo/serial`, and commit.
2. `scripts/make-repo.sh --key ~/.ssh/oboro-repository` builds the archive and
   its signed index into `out/repo/` and checks them with the updater's own
   code. It stops if the number is not higher than the published one.
3. It uploads nothing. It prints the `gh release` commands for that: the
   archive first, the index that names it last.

A mistake is not taken back by uploading the previous state, which every system
refuses, but by a new one with a higher number.

**The keys.** `build/repo/allowed_signers` holds the public keys installed
systems accept. There should be two from the start: the one in use, and a spare
one that is kept somewhere else and offline.

```
ssh-keygen -t ed25519 -C oboro-repository -f ~/.ssh/oboro-repository
ssh-keygen -t ed25519 -C oboro-repository-spare -f <a USB stick>/oboro-repository-spare
```

Each public key gets a line `oboro namespaces="oboro-repository" ssh-ed25519
AAAA...` in that file. Both private keys get a passphrase and stay out of this
repository and out of GitHub's secrets: whoever has one can run anything as root
on every installed system. That is also why the archive is signed at home and
not by a workflow; somebody who takes over the GitHub account can then delete
the archive, but not change it.

The keys travel with the archive, so a new one replaces an old one like any
other change. If the key in use is lost or stolen, make a new one, put it in
that file in place of the old one, and sign with the spare. A system that was
off for a long time may still know only older keys; `make-repo.sh` says when
that is so, and a second `--key` signs with one of those as well. If both keys
are lost, no installed system can be reached any more.

**Systems installed before this** know neither the keys nor the way. Once per
system, from a copy of this repository that has the keys in it:

```
sudo bash scripts/upgrade-own-packages.sh
```

It installs the updater that fetches our packages and puts the overlay with its
sets and keys in place. It installs no package: what is new is in "Updates"
afterwards. The first state should be published before that, or the app says
that the server could not be reached. An image built without a key in
`allowed_signers` works, but its systems never look for our packages; the build
warns about it.

## Planned

- The disk plan on the installer's summary page.
- More hardware that needs a proprietary driver (for example Broadcom Wi-Fi).
- A package server of our own with tested snapshots, so that an update has
  been installed and booted in a VM before any user is offered it.
- A notification when updates are found.
- The compatibility environments in the Updates window, beside the system's
  own updates.

## Layout

```
distro.conf             name, version, pinned Gentoo snapshot
build/Containerfile     the live system as cached container layers
build/portage/          package sets, USE flags, make.conf
build/flatpak-apps      Flatpak applications installed into the image
build/build-extras.sh   optional software as binary packages for the ISO
build/prune-binpkgs.py  keeps the build's cache of compiled packages bounded
build/install-sources.sh  our own files into the rootfs image, in one build step
build/repo/             number, keys and addresses of what installed systems fetch of overlay/
build/assemble-repo.sh  puts overlay/, the package sets and build/repo/ together
build/artwork/          the drawing the boot menu's pictures are made from
installer/extras.json   what that optional software is
build/rootfs-overlay/   files copied into the system as they are
overlay/                Portage repository with our own packages
build/build.sh          image -> squashfs -> hybrid ISO
installer/diskguard/    safety rules for the installer
installer/oboro_installer/  the installer's helper: disks, settings, installation, verification
installer/app/          the installer's window (Flutter), in 17 languages
installer/tests/        unit tests
updater/oboro_updater/  the updater's service: looking, installing, restore points
updater/gui/            the "Updates" window (GTK 4)
updater/tests/          unit tests
pkgtool/oboro_pkg/      installer for .deb and .rpm files, directly or in a container
pkgtool/gui/            its window (GTK 4)
pkgtool/tests/          unit tests
scroll/oboro_scroll/    the scroll shim's settings file, and what the session gave the shim
scroll/gui/             the "Scrolling" window (GTK 4)
scroll/tests/           unit tests
bgapps/oboro_bgapps/    which processes make up a program, and how one is quit
bgapps/gui/             the "Background Apps" window (GTK 4)
bgapps/tests/           unit tests
scripts/test-qemu.sh    boot test
scripts/test-install.sh installation tests against a simulated Windows disk
scripts/tamper-boot-menu.py  edits /boot of an installed disk image, as the TPM test's attacker
scripts/make-windows-vm.sh  a real Windows 11 with BitLocker, TPM and Secure Boot, for:
scripts/test-dualboot.sh    Oboro OS next to it; Windows must start without its recovery key
scripts/windows/        unattended Windows setup and its reports on the serial port
scripts/vm-mokmanager.py  works MokManager in a test VM the way a person does
scripts/try-installer.sh  the same VM with a window, for trying by hand
scripts/flutter.sh      Flutter for the installer's window, in the build's container
scripts/image-data.sh   the live system's locale, keyboard and zone data for the tests
scripts/make-boot-art.py  makes those pictures (run when the drawing changes)
scripts/upgrade-to-0.8.8.sh  brings an installed 0.8.6 or 0.8.7 to the start of 0.8.8
scripts/upgrade-own-packages.sh  lets an installed system get our own packages with its updates
scripts/make-repo.sh    makes and signs what installed systems fetch of our own packages
scripts/test-repo.sh    tests that with the real Portage, in a container
scripts/test-update.sh  updater tests on an installed system
scripts/test-pkg.sh     .deb/.rpm installer tests on an installed system
```
