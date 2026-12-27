#!/bin/sh
# 砌 ibus-quickplus_<version>_all.deb（唔使 debhelper）。
#
# 用法：
#   ./build-deb.sh             # 用 build/data.db（冇就即刻砌）
#   ./build-deb.sh --rebuild   # 強制重砌字庫
#
# 產物：build/ibus-quickplus_<version>-1_all.deb
set -eu

ROOT=$(cd "$(dirname "$0")" && pwd)
cd "$ROOT"

PKG="ibus-quickplus"
VERSION=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' src/quickplus/__init__.py)
DEB_VERSION="${VERSION}-1"
STAGE="$ROOT/build/pkg"
OUT="$ROOT/build/${PKG}_${DEB_VERSION}_all.deb"

if [ "${1:-}" = "--rebuild" ] || [ ! -f build/data.db ]; then
    python3 tools/build_data.py
fi

rm -rf "$STAGE"
mkdir -p "$STAGE/DEBIAN" \
         "$STAGE/usr/lib/python3/dist-packages" \
         "$STAGE/usr/libexec" "$STAGE/usr/bin" \
         "$STAGE/usr/share/quickplus" \
         "$STAGE/usr/share/ibus/component" \
         "$STAGE/usr/share/applications" \
         "$STAGE/usr/share/icons/hicolor/scalable/apps" \
         "$STAGE/usr/share/doc/$PKG"

# 程式
cp -r src/quickplus "$STAGE/usr/lib/python3/dist-packages/"
find "$STAGE/usr/lib/python3/dist-packages" -name __pycache__ -type d -prune -exec rm -rf {} +
find "$STAGE/usr/lib/python3/dist-packages" -type f -exec chmod 0644 {} +
install -m 0755 bin/ibus-engine-quickplus "$STAGE/usr/libexec/ibus-engine-quickplus"
install -m 0755 bin/quickplus-setup "$STAGE/usr/bin/quickplus-setup"

# 資料同註冊檔
install -m 0644 build/data.db "$STAGE/usr/share/quickplus/data.db"
install -m 0644 component/quickplus.xml "$STAGE/usr/share/ibus/component/quickplus.xml"
install -m 0644 desktop/quickplus-setup.desktop "$STAGE/usr/share/applications/quickplus-setup.desktop"
install -m 0644 icons/ibus-quickplus.svg "$STAGE/usr/share/icons/hicolor/scalable/apps/ibus-quickplus.svg"

# 文件
install -m 0644 debian/copyright "$STAGE/usr/share/doc/$PKG/copyright"
install -m 0644 README.md "$STAGE/usr/share/doc/$PKG/README.md"
gzip -9cn debian/changelog > "$STAGE/usr/share/doc/$PKG/changelog.Debian.gz"

# DEBIAN/control：攞 debian/control 入面「Package:」嗰段（binary stanza），加 Version 同 Installed-Size
awk '/^Package:/ { p = 1 } p { print }' debian/control \
    | sed -e 's/, ${misc:Depends}//' > "$STAGE/DEBIAN/control.body"
{
    # Version 插喺 Package 後面（body 本身已經有 Package: 一行）
    awk -v ver="$DEB_VERSION" '/^Package:/ { print; print "Version: " ver; next } { print }' \
        "$STAGE/DEBIAN/control.body"
    echo "Installed-Size: $(du -k -s "$STAGE" | cut -f1)"
} > "$STAGE/DEBIAN/control"
rm -f "$STAGE/DEBIAN/control.body"
install -m 0755 debian/postinst "$STAGE/DEBIAN/postinst"
install -m 0755 debian/postrm "$STAGE/DEBIAN/postrm"

dpkg-deb --root-owner-group --build "$STAGE" "$OUT"
echo "完成：$OUT"
