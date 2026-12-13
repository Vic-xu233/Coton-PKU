#!/usr/bin/env bash
# Stage the Tauri sidecar and private Python runtime on macOS/Linux.
# Windows uses stage-sidecar.ps1 because its relocatable runtime layout and
# executable suffix differ.

set -euo pipefail

if [[ "$(uname -s)" == "Darwin" ]]; then
  export MACOSX_DEPLOYMENT_TARGET="${COTON_MACOS_MIN_VERSION:-13.0}"
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
SRC_TAURI="$REPO_ROOT/desktop/src-tauri"
BINARIES="$SRC_TAURI/binaries"
RUNTIME_LINK="$SRC_TAURI/resources/runtime"
RUNTIME="$RUNTIME_LINK"

DEV_STUB_ONLY=0
SKIP_RUNTIME=0
for arg in "$@"; do
  case "$arg" in
    --dev-stub-only) DEV_STUB_ONLY=1 ;;
    --skip-runtime) SKIP_RUNTIME=1 ;;
    -h|--help)
      echo "Usage: $0 [--dev-stub-only] [--skip-runtime]"
      exit 0
      ;;
  esac
done

mkdir -p "$BINARIES" "$SRC_TAURI/resources"

TRIPLE="${TAURI_ENV_TARGET_TRIPLE:-$(rustc -vV | awk '/^host:/{print $2}')}"
SIDECAR_DEST="$BINARIES/pku-sync-${TRIPLE}"

LAUNCHER="$REPO_ROOT/desktop/sidecar-launcher"

echo "==> Building pku-sync-sidecar for $TRIPLE"
PROFILE=release
CARGO_ARGS=(--release)
if [[ "$DEV_STUB_ONLY" -eq 1 ]]; then
  PROFILE=debug
  CARGO_ARGS=()
fi
(
  cd "$LAUNCHER"
  cargo build "${CARGO_ARGS[@]}"
)
BUILT="${CARGO_TARGET_DIR:-$LAUNCHER/target}/$PROFILE/pku-sync-sidecar"
if [[ ! -f "$BUILT" ]]; then
  echo "missing $BUILT" >&2
  exit 1
fi
cp -f "$BUILT" "$SIDECAR_DEST"
chmod +x "$SIDECAR_DEST"
echo "    staged $SIDECAR_DEST"

if [[ "$DEV_STUB_ONLY" -eq 1 ]]; then
  RUNTIME="$RUNTIME_LINK"
  if [[ -L "$RUNTIME" ]]; then
    rm "$RUNTIME"
  fi
  mkdir -p "$RUNTIME"
  cat > "$RUNTIME/README.txt" <<'EOF'
Dev stub: no portable Python here.
Windows production staging: desktop/scripts/stage-sidecar.ps1
EOF
  echo "==> Done (dev stub)."
  exit 0
fi

if [[ "$SKIP_RUNTIME" -eq 1 ]]; then
  echo "==> Skipping runtime (--skip-runtime)."
  exit 0
fi

if ! command -v uv >/dev/null 2>&1; then
  echo "uv is required to stage the private Python runtime." >&2
  exit 1
fi

case "$(uname -s)" in
  Darwin)
    PLATFORM_LABEL="macOS"
    export MACOSX_DEPLOYMENT_TARGET="${COTON_MACOS_MIN_VERSION:-13.0}"
    # Desktop may be managed by iCloud/File Provider, which can reject copies
    # of the managed Python distribution and attach metadata that breaks code
    # signing. Assemble it on the local temporary volume and expose a stable
    # resource symlink for Tauri to follow.
    RUNTIME="${PKU_MACOS_RUNTIME_DIR:-/private/tmp/pku-all-in-notion-runtime}"
    PYTHON_INSTALL="${PKU_MACOS_PYTHON_INSTALL_DIR:-/private/tmp/pku-all-in-notion-python-install}"
    ;;
  Linux) PLATFORM_LABEL="Linux" ;;
  *) echo "unsupported Unix platform: $(uname -s)" >&2; exit 1 ;;
esac

echo "==> Staging relocatable $PLATFORM_LABEL runtime"
PYTHON_INSTALL="${PYTHON_INSTALL:-$SRC_TAURI/resources/python-install}"
export UV_PYTHON_INSTALL_DIR="$PYTHON_INSTALL"
mkdir -p "$PYTHON_INSTALL"
uv python install 3.11 --install-dir "$PYTHON_INSTALL"
if [[ "$RUNTIME" != /* || "$RUNTIME" == "/" || "$RUNTIME" == "$HOME" || "$RUNTIME" == "$REPO_ROOT" ]]; then
  echo "Unsafe staging path: $RUNTIME" >&2
  exit 1
fi
if [[ -e "$RUNTIME" && ! -L "$RUNTIME" && ! -f "$RUNTIME/.bundle-ok" &&
      ! -f "$RUNTIME/.bundle-requirements.txt" && ! -f "$RUNTIME/.coton-staging" &&
      ! -f "$RUNTIME/README.txt" && -n "$(ls -A "$RUNTIME")" ]]; then
  echo "Unexpected contents in runtime staging directory: $RUNTIME" >&2
  exit 1
fi
rm -rf "$RUNTIME"
if [[ "$PLATFORM_LABEL" == "macOS" ]]; then
  # uv 0.6's relocatable venv still leaves an absolute `bin/python` symlink
  # and omits libpython/stdlib on macOS. Ship the complete managed interpreter
  # instead; its Mach-O loader path is already @executable_path/../lib.
  PYTHON_BIN="$(cd "$PYTHON_INSTALL" && uv python find --system 3.11 --managed-python)"
  PYTHON_HOME="$(cd "$(dirname "$PYTHON_BIN")/.." && pwd -P)"
  PYTHON_INSTALL="$(cd "$PYTHON_INSTALL" && pwd -P)"
  case "$PYTHON_HOME" in
    "$PYTHON_INSTALL"/*) ;;
    *) echo "managed Python resolved outside $PYTHON_INSTALL: $PYTHON_HOME" >&2; exit 1 ;;
  esac
  mkdir -p "$RUNTIME"
  touch "$RUNTIME/.coton-staging"
  /usr/bin/ditto --noextattr --noqtn "$PYTHON_HOME" "$RUNTIME"
else
  uv venv "$RUNTIME" --python 3.11 --relocatable --clear --link-mode copy
fi
# Build this checkout, then install only the runtime dependencies in uv.lock.
# A same-version wheel or an unconstrained pip resolve can drift from the
# revision checked by CI and the published source tag.
uv build --wheel "$REPO_ROOT"
VERSION="$("$RUNTIME/bin/python" -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb"))["project"]["version"])' "$REPO_ROOT/pyproject.toml")"
WHEEL="$REPO_ROOT/dist/pku_course_sync-${VERSION}-py3-none-any.whl"
REQUIREMENTS="$RUNTIME/.bundle-requirements.txt"
uv export --project "$REPO_ROOT" --locked --no-dev --no-emit-project \
  --format requirements.txt --output-file "$REQUIREMENTS" >/dev/null
INSTALL_ARGS=(--python "$RUNTIME/bin/python")
if [[ "$PLATFORM_LABEL" == "macOS" ]]; then
  INSTALL_ARGS+=(--system --break-system-packages)
  # Ensure bundled pip is available BEFORE downloading macOS-13-compatible wheels.
  if ! "$RUNTIME/bin/python" -B -I -m pip --version >/dev/null 2>&1; then
    uv pip install "${INSTALL_ARGS[@]}" --no-index --no-deps \
      "$RUNTIME"/lib/python3.11/ensurepip/_bundled/pip-*.whl
  fi

  # Split packages whose locked macOS wheel targets > MACOSX_DEPLOYMENT_TARGET
  # (arm64: av 18.1.0 is macosx_14_0 only, numpy has a macosx_14_0 variant;
  #  x86_64: opencv-python 5.0.0.93 is macosx_14_0 only, numpy has a macosx_14_0 variant)
  # so we install wheels guaranteed to target <= MACOSX_DEPLOYMENT_TARGET (default 13.0),
  # avoiding macOS-14-only symbols such as _AVCaptureDeviceTypeContinuityCamera.
  PY_ARCH="$(uname -m)"
  REQUIREMENTS_FILTERED="$RUNTIME/.bundle-requirements-compat.txt"
  NUMPY_VER="$("$RUNTIME/bin/python" -B -I -c '
import re, sys
from pathlib import Path
src = Path(sys.argv[1]).read_text("utf-8").splitlines()
py_arch = sys.argv[3]
skip_pkgs = {"av", "numpy"}
if py_arch == "x86_64":
    skip_pkgs.add("opencv-python")
out = []
skip = False
numpy_ver = ""
for line in src:
    stripped = line.strip()
    if stripped and not stripped.startswith(("#", "--")):
        m = re.match(r"^([A-Za-z0-9_.-]+)==([^\s;\\]+)", stripped)
        pkg = m.group(1).lower() if m else ""
        if pkg == "numpy" and m:
            if ">= \x273.12\x27" not in stripped and ">= \"3.12\"" not in stripped and ">= \x273.13\x27" not in stripped:
                numpy_ver = m.group(2)
            elif not numpy_ver:
                numpy_ver = m.group(2)
        skip = pkg in skip_pkgs
    if not skip:
        out.append(line)
    if skip and not stripped.endswith("\\"):
        skip = False
Path(sys.argv[2]).write_text("\n".join(out) + "\n", "utf-8")
print(numpy_ver)
' "$REQUIREMENTS" "$REQUIREMENTS_FILTERED" "$PY_ARCH")"

  # The exported requirements file already contains the full transitive closure
  # with hashes; --no-deps avoids uv trying to re-resolve stripped packages
  # (such as opencv-python -> numpy) before the macOS-13-compatible wheels are
  # installed immediately below.
  uv pip install "${INSTALL_ARGS[@]}" --require-hashes --no-deps -r "$REQUIREMENTS_FILTERED"
  rm -f "$REQUIREMENTS_FILTERED"

  MACOS_MIN_VER="${COTON_MACOS_MIN_VERSION:-13.0}"
  MACOS_MIN_TAG="${MACOS_MIN_VER//./_}"
  MACOS_WHEEL_DIR="$RUNTIME/.macos-compat-wheels"
  rm -rf "$MACOS_WHEEL_DIR"
  mkdir -p "$MACOS_WHEEL_DIR"
  COMPAT_SPECS=("av>=12")
  if [[ "$PY_ARCH" == "x86_64" ]]; then
    COMPAT_SPECS+=("opencv-python>=4.10")
  fi
  if [[ -n "$NUMPY_VER" ]]; then
    COMPAT_SPECS=("numpy==${NUMPY_VER}" "${COMPAT_SPECS[@]}")
  fi
  echo "==> Downloading macOS ${MACOS_MIN_VER}+ (${PY_ARCH}) compatible wheels: ${COMPAT_SPECS[*]}"
  "$RUNTIME/bin/python" -B -I -m pip download \
    --no-cache-dir \
    --only-binary=:all: \
    --no-deps \
    --platform "macosx_${MACOS_MIN_TAG}_${PY_ARCH}" \
    --python-version 3.11 \
    --implementation cp \
    --dest "$MACOS_WHEEL_DIR" \
    "${COMPAT_SPECS[@]}"
  ls -lh "$MACOS_WHEEL_DIR"
  uv pip install "${INSTALL_ARGS[@]}" --no-deps "$MACOS_WHEEL_DIR"/*.whl
  rm -rf "$MACOS_WHEEL_DIR"
else
  uv pip install "${INSTALL_ARGS[@]}" --require-hashes -r "$REQUIREMENTS"
fi
uv pip install "${INSTALL_ARGS[@]}" --no-deps "$WHEEL"
if [[ "$PLATFORM_LABEL" == "macOS" ]]; then
  if [[ "${COTON_PRUNE_RUNTIME:-1}" == "1" ]]; then
    "$RUNTIME/bin/python" -B -I "$SCRIPT_DIR/prune-macos-runtime.py" "$RUNTIME"
  else
    rm -f "$REQUIREMENTS"
  fi
  "$RUNTIME/bin/python" -B -I -m pip --version
  "$RUNTIME/bin/python" -B -I -m pip check
  "$RUNTIME/bin/python" -B -I -c 'import ssl, sqlite3, av, cv2, numpy, pypdfium2, fastapi, pku_sync.mac_whisper; arr = numpy.zeros((16, 16, 3), dtype=numpy.uint8); arr[:, :, 1] = 128; frame = av.VideoFrame.from_ndarray(arr, format="bgr24"); gray = cv2.cvtColor(frame.to_ndarray(format="bgr24"), cv2.COLOR_BGR2GRAY); assert gray.shape == (16, 16) and int(gray[0, 0]) > 0; print("BUNDLED_AV=", av.__version__, "CV2=", cv2.__version__, "NUMPY=", numpy.__version__)'
fi
"$RUNTIME/bin/python" -B -I -m pku_sync --help >/dev/null
echo ok > "$RUNTIME/.bundle-ok"
rm -f "$RUNTIME/.coton-staging"
if [[ "$PLATFORM_LABEL" == "macOS" ]]; then
  if [[ -e "$RUNTIME_LINK" || -L "$RUNTIME_LINK" ]]; then
    rm -rf "$RUNTIME_LINK"
  fi
  ln -s "$RUNTIME" "$RUNTIME_LINK"
fi
echo "==> Runtime ready: $RUNTIME"
