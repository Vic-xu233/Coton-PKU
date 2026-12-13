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
    assert not (runtime / ".bundle-requirements.txt").exists()
    if os.environ.get("COTON_PRUNE_RUNTIME", "1") == "1":
        assert not (runtime / "lib/python3.11/test").exists()
        assert not (runtime / "include").exists()
    assert not (runtime / "lib/python3.11/site-packages/faster_whisper").exists()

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
