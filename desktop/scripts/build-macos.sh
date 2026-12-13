#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DESKTOP_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
SRC_TAURI="$DESKTOP_DIR/src-tauri"
TARGET_ROOT="${PKU_MACOS_TARGET_DIR:-/private/tmp/pku-all-in-notion-target}"
export CARGO_TARGET_DIR="$TARGET_ROOT"
export MACOSX_DEPLOYMENT_TARGET="${COTON_MACOS_MIN_VERSION:-13.0}"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "build-macos.sh must run on macOS" >&2
  exit 1
fi

HOST_ARCH="$(uname -m)"
case "$HOST_ARCH" in
  arm64) DMG_ARCH="aarch64" ;;
  x86_64) DMG_ARCH="x64" ;;
  *)
    echo "Unsupported macOS architecture: $HOST_ARCH" >&2
    exit 1
    ;;
esac

chmod +x "$SCRIPT_DIR/stage-sidecar.sh" "$SCRIPT_DIR/macos-tools/codesign" 2>/dev/null || true

cd "$DESKTOP_DIR"

# Build first without bundling. Repositories under Desktop/iCloud can attach
# com.apple.provenance/Finder metadata to generated binaries and copied icons;
# codesign rejects those attributes. Strip them after compilation and before
# Tauri assembles/signs the app bundle.
npx tauri build --no-bundle
xattr -cr \
  "$SRC_TAURI/icons" \
  "$SRC_TAURI/binaries" \
  "$SRC_TAURI/resources/runtime" \
  "$TARGET_ROOT/release"
APP="$TARGET_ROOT/release/bundle/macos/Coton.app"
DMG_DIR="$TARGET_ROOT/release/bundle/dmg"
DMG_STAGE="$TARGET_ROOT/release/bundle/dmg-stage"
VERSION="$(node -p "require('./package.json').version")"
DMG="$DMG_DIR/Coton_${VERSION}_${DMG_ARCH}.dmg"

# Tauri's Finder-based DMG decorator writes com.apple.FinderInfo back onto
# the already signed app when the repository lives under Desktop/iCloud. A
# plain hdiutil image is deterministic and still provides the conventional
# app + Applications drag target.
# The Windows release enables signed updater artifacts globally. A manually
# installed local DMG does not publish a Mac updater archive, so avoid asking
# for the Windows updater private key while bundling this app.
PATH="$SCRIPT_DIR/macos-tools:$PATH" npx tauri bundle --bundles app \
  --config '{"bundle":{"createUpdaterArtifacts":false}}'
/usr/bin/xattr -cr "$APP"
/usr/bin/codesign --verify --deep --strict "$APP"
rm -rf "$DMG_STAGE" "$DMG_DIR"/*.dmg
mkdir -p "$DMG_STAGE" "$DMG_DIR"
/usr/bin/ditto "$APP" "$DMG_STAGE/Coton.app"
ln -s /Applications "$DMG_STAGE/Applications"
REPO_ROOT="$(cd "$DESKTOP_DIR/.." && pwd)"
cp -f "$REPO_ROOT/LICENSE" "$DMG_STAGE/LICENSE"
cp -f "$REPO_ROOT/THIRD_PARTY_NOTICES.md" "$DMG_STAGE/THIRD_PARTY_NOTICES.md"
if [[ -d "$REPO_ROOT/licenses" ]]; then
  /usr/bin/ditto "$REPO_ROOT/licenses" "$DMG_STAGE/licenses"
fi
/usr/bin/hdiutil create \
  -volname "Coton" \
  -srcfolder "$DMG_STAGE" \
  -ov \
  -format UDZO \
  "$DMG"
rm -rf "$DMG_STAGE"
echo "DMG ready: $DMG"
