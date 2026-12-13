"""Check source binding and real clipping with the bundled interpreter."""
import ast
import importlib.metadata
import json
from pathlib import Path
import ssl
import sys
import tempfile

root = Path(__file__).resolve().parents[2]
runtime = Path(sys.argv[1]).resolve()
version = json.loads((root/'desktop/package.json').read_text('utf-8'))['version']
assert importlib.metadata.version('pku-course-sync') == version
import pku_sync
from pku_sync.panel import note_videos
package = Path(pku_sync.__file__).resolve().parent
assert package.is_relative_to(runtime)
if sys.platform == "darwin":
    import os
    import pip
    import av, cv2, numpy, pypdfium2
    import subprocess

    with tempfile.TemporaryDirectory(prefix="coton-profile-") as profile:
        env = dict(os.environ, PKU_DESKTOP_APP="1", PKU_DESKTOP_DATA_DIR=profile)
        probe = (
            "import os, sys, pathlib; from pku_sync import mac_whisper; "
            "base = pathlib.Path(os.environ['PKU_DESKTOP_DATA_DIR']) / 'Whisper'; "
            "assert mac_whisper.root() == base; "
            "assert pathlib.Path(os.environ['HF_HUB_CACHE']) == base / 'models/hub'; "
            "assert sys.flags.isolated and sys.dont_write_bytecode"
        )
        subprocess.run([sys.executable, "-I", "-B", "-c", probe], env=env, check=True)

    assert Path(pip.__file__).resolve().is_relative_to(runtime)
    subprocess.run([sys.executable, "-I", "-B", "-m", "pip", "check"], check=True)
    # Verify live PyAV <-> NumPy <-> OpenCV ABI and data exchange compatibility
    _sample_bgr = numpy.zeros((32, 32, 3), dtype=numpy.uint8)
    _sample_bgr[:, :, 1] = 180
    _sample_frame = av.VideoFrame.from_ndarray(_sample_bgr, format="bgr24")
    _sample_gray = cv2.cvtColor(_sample_frame.to_ndarray(format="bgr24"), cv2.COLOR_BGR2GRAY)
    assert _sample_gray.shape == (32, 32) and int(_sample_gray[0, 0]) > 0
    assert not (runtime / ".bundle-requirements.txt").exists()
    if os.environ.get("COTON_PRUNE_RUNTIME", "1") == "1":
        assert not (runtime / "lib/python3.11/test").exists()
        assert not (runtime / "include").exists()
    assert not (runtime / "lib/python3.11/site-packages/faster_whisper").exists()

    # Verify every Mach-O binary in runtime (and enclosing .app bundle if present)
    # targets <= COTON_MACOS_MIN_VERSION (default 13.0) and avoids macOS 14+ symbols.
    import re as _re

    def _parse_ver(raw: str) -> tuple[int, ...]:
        return tuple(int(p) for p in raw.strip().split(".") if p.isdigit())

    max_allowed_str = os.environ.get("COTON_MACOS_MIN_VERSION", "13.0").strip() or "13.0"
    max_allowed = _parse_ver(max_allowed_str)
    scan_root = runtime
    for parent in runtime.parents:
        if parent.name.endswith(".app"):
            scan_root = parent
            break

    offenders: list[str] = []
    max_seen = (0, 0)
    checked_macho = 0
    for candidate in scan_root.rglob("*"):
        if candidate.is_symlink() or not candidate.is_file():
            continue
        is_candidate = (
            candidate.suffix in {".so", ".dylib"}
            or candidate.parent.name in {"MacOS", "bin"}
        )
        if not is_candidate:
            continue
        try:
            magic = candidate.read_bytes()[:4]
        except OSError:
            continue
        if magic not in {
            b"\xcf\xfa\xed\xfe",  # MH_MAGIC_64
            b"\xfe\xed\xfa\xcf",  # MH_CIGAM_64
            b"\xca\xfe\xba\xbe",  # FAT_MAGIC
            b"\xbe\xba\xfe\xca",  # FAT_CIGAM
        }:
            continue
        checked_macho += 1
        out = subprocess.run(
            ["/usr/bin/otool", "-l", str(candidate)],
            capture_output=True,
            text=True,
            check=False,
        ).stdout
        for m in _re.finditer(r"\bminos\s+(\d+\.\d+(?:\.\d+)?)", out):
            v = _parse_ver(m.group(1))
            if v > max_seen:
                max_seen = v
            if v > max_allowed:
                offenders.append(f"{candidate.relative_to(scan_root)} (minos {m.group(1)} > {max_allowed_str})")
        # Ensure PyAV binaries never hard-link macOS-14-only Continuity Camera symbol
        if "site-packages/av/" in candidate.as_posix():
            nm_out = subprocess.run(
                ["/usr/bin/nm", "-u", str(candidate)],
                capture_output=True,
                text=True,
                check=False,
            ).stdout
            if "_AVCaptureDeviceTypeContinuityCamera" in nm_out:
                offenders.append(
                    f"{candidate.relative_to(scan_root)} references _AVCaptureDeviceTypeContinuityCamera (macOS 14+ only)"
                )
    assert not offenders, "macOS compatibility check FAILED:\n" + "\n".join(offenders[:20])
    print(
        json.dumps(
            {
                "macos_min_target": max_allowed_str,
                "max_macho_minos": ".".join(str(x) for x in max_seen),
                "checked_macho_binaries": checked_macho,
                "bundled_av": av.__version__,
                "bundled_numpy": numpy.__version__,
            }
        )
    )

count = 0
for file in (root/'pku_sync').rglob('*'):
    if file.is_file() and '__pycache__' not in file.parts and file.suffix != '.pyc':
        bundled = package/file.relative_to(root/'pku_sync')
        # Git normalizes line endings while Windows source files may use CRLF.
        assert bundled.read_bytes().replace(b'\r\n',b'\n') == file.read_bytes().replace(b'\r\n',b'\n'), str(file)
        count += 1
tree = ast.parse((root/'tests/test_panel_note_videos.py').read_text('utf-8'))
names = {'_write_sample_recording',
         'test_extract_clip_produces_keyframe_aligned_playable_clip',
         'test_extract_clip_rejects_markers_outside_the_recording',
         'test_extract_clip_requires_a_video_track'}
namespace = {'note_videos':note_videos}
for node in tree.body:
    if isinstance(node,ast.FunctionDef) and node.name in names:
        exec(compile(ast.Module(body=[node],type_ignores=[]),'<bundled-regression>','exec'),namespace)
for name in sorted(names-{'_write_sample_recording'}):
    with tempfile.TemporaryDirectory(prefix='pku-bundled-clip-') as directory:
        namespace[name](Path(directory))
assert ssl.create_default_context().cert_store_stats()['x509_ca'] > 0
print(json.dumps({'version':version,'source_files':count,'real_clip_checks':3,'tls':True}))
