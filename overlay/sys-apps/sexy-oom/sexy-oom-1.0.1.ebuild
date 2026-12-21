# Oboro OS package repository

EAPI=8

# It uses no crates from elsewhere.
CRATES=""
RUST_MIN_VER="1.80.0"

inherit cargo systemd

DESCRIPTION="Ends the processes that fill the memory before the desktop stalls, and sets up zram"
HOMEPAGE="https://github.com/zerox80/sexy-oom"
SRC_URI="https://github.com/zerox80/sexy-oom/archive/refs/tags/v${PV}.tar.gz -> ${P}.tar.gz"

LICENSE="MIT"
SLOT="0"
KEYWORDS="amd64"

# "sexy-oom install-system" is not used: it needs a running systemd, writes to
# /usr/local and /etc, and leaves files there that no package owns. The units
# in files/ are the ones it would write (src/setup/units.rs, with --zram), with
# the path of this package and without the live session. Compare them with that
# file when the version changes.
src_install() {
	cargo_src_install
	systemd_dounit "${FILESDIR}/system/sexy-oom.service"
	systemd_douserunit "${FILESDIR}/user/sexy-oom.service"
	dodoc README.md
}

# On a system that gets this package with an update nobody else would switch
# it on. Only when it comes for the first time: whoever switches it off later
# is not overruled by the next version. It starts with the system, so the
# updater is told that a restart is due (oboro_updater.service, RESTART_FILE).
pkg_postinst() {
	[[ -z ${REPLACING_VERSIONS} ]] || return 0

	# Installed by hand before ("sexy-oom install-system"): those units come
	# before the ones of this package and go on running that program.
	if [[ -e ${EROOT}/etc/systemd/system/sexy-oom.service ]]; then
		ewarn "There is a sexy-oom on this system that was installed by hand; it is left"
		ewarn "as it is. To use this package instead, remove it and then run:"
		ewarn "  systemctl enable sexy-oom && systemctl --global enable sexy-oom"
		return 0
	fi

	systemctl --root="${EROOT:-/}" enable sexy-oom.service ||
		ewarn "sexy-oom could not be switched on: systemctl enable sexy-oom"
	systemctl --root="${EROOT:-/}" --global enable sexy-oom.service ||
		ewarn "sexy-oom could not be switched on: systemctl --global enable sexy-oom"
	if [[ -z ${ROOT} && -d /run/systemd/system ]]; then
		mkdir -p /run/oboro-updater && touch /run/oboro-updater/restart-required
	fi
}
