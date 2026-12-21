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
