# Oboro OS package repository

EAPI=8

inherit gnome2-utils

# Upstream publishes no release tags; this is the commit the version refers to.
COMMIT="c235395bfcceb64473d27a8c971b5f7bcf3735db"
EXTENSION_UUID="gdx-dock@zerox80.github.io"

DESCRIPTION="Full-width bottom dock for GNOME Shell with launcher and system controls"
HOMEPAGE="https://github.com/zerox80/gdx-dock"
SRC_URI="https://github.com/zerox80/gdx-dock/archive/${COMMIT}.tar.gz -> ${P}.tar.gz"
S="${WORKDIR}/gdx-dock-${COMMIT}"

LICENSE="MIT"
SLOT="0"
KEYWORDS="amd64"

# The upper bound mirrors "shell-version" in metadata.json. It keeps a GNOME
# upgrade from being installed before the dock supports that release.
RDEPEND="
	app-eselect/eselect-gnome-shell-extensions
	dev-libs/glib:2
	>=gnome-base/gnome-shell-50
	<gnome-base/gnome-shell-52
"
BDEPEND="sys-devel/gettext"

src_compile() {
	local catalog lang
	for catalog in po/*.po; do
		lang=${catalog##*/}
		lang=${lang%.po}
		mkdir -p "locale/${lang}/LC_MESSAGES" || die
		msgfmt --check --check-format "${catalog}" \
			-o "locale/${lang}/LC_MESSAGES/gdx-dock.mo" || die
	done
}

src_install() {
	insinto /usr/share/gnome-shell/extensions/${EXTENSION_UUID}
	doins extension.js prefs.js metadata.json stylesheet.css
	doins -r core dock preferences search services system

	# Installed system-wide, the extension reads its schema and translations
	# from the system locations instead of its own directory.
	insinto /usr/share/glib-2.0/schemas
	doins schemas/*.gschema.xml
	insinto /usr/share
	doins -r locale

	dodoc README.md
}

pkg_preinst() {
	gnome2_schemas_savelist
}

pkg_postinst() {
	gnome2_schemas_update
	ebegin "Updating list of installed extensions"
	eselect gnome-shell-extensions update
	eend $?
}

pkg_postrm() {
	gnome2_schemas_update
}
