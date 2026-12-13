#!/usr/bin/env bash
# One-command local macOS DMG builder (run directly on a Mac with Xcode CLT, Rust, Node.js, and uv).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "Error: scripts/build_macos_local.sh must be executed on macOS." >&2
  echo "If you are on Windows, push this folder to GitHub and run Actions -> 'Build Coton macOS DMG Release'." >&2
  exit 1
fi

for cmd in uv node npm cargo rustc; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "Missing required build tool: $cmd" >&2
    exit 1
  fi
done

chmod +x desktop/scripts/build-macos.sh desktop/scripts/stage-sidecar.sh desktop/scripts/macos-tools/codesign

echo "==> [1/4] Checking Python compilation and frontend bundle..."
uv sync --locked --extra dev
uv run python -m compileall -q pku_sync
uv run python -m pku_sync.panel.bundle_frontend --check
uv run python scripts/check_frontend_js.py

echo "==> [2/4] Building Python wheel..."
uv build --wheel

echo "==> [3/4] Building Tauri macOS app & DMG..."
(
  cd desktop
  npm ci
  npm run build:macos
)

echo "==> [4/4] Verifying bundled runtime and exporting DMG to dist/..."
TARGET_ROOT="${PKU_MACOS_TARGET_DIR:-/private/tmp/pku-all-in-notion-target}"
APP="$TARGET_ROOT/release/bundle/macos/Coton.app"
PY="$APP/Contents/Resources/resources/runtime/bin/python"
"$PY" -B -I desktop/scripts/verify-bundled-source.py "$APP/Contents/Resources/resources/runtime"
codesign --verify --deep --strict "$APP"

VERSION="$(node -p "require('./desktop/package.json').version")"
HOST_ARCH="$(uname -m)"
if [[ "$HOST_ARCH" == "arm64" ]]; then
  DMG_ARCH="aarch64"
  LABEL="Apple-Silicon"
else
  DMG_ARCH="x64"
  LABEL="Intel"
fi

mkdir -p "$REPO_ROOT/dist"
SRC_DMG="$TARGET_ROOT/release/bundle/dmg/Coton_${VERSION}_${DMG_ARCH}.dmg"
OUT_DMG="$REPO_ROOT/dist/Coton-${VERSION}-${LABEL}.dmg"
cp -f "$SRC_DMG" "$OUT_DMG"
shasum -a 256 "$OUT_DMG" > "$REPO_ROOT/dist/SHA256SUMS.txt"

echo ""
echo "=== macOS DMG BUILD COMPLETE ==="
ls -lh "$OUT_DMG"
cat "$REPO_ROOT/dist/SHA256SUMS.txt"
