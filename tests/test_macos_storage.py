"""Offline tests for macOS storage and the optional desktop recognizer."""
import errno
import os
from pathlib import Path
import runpy
import subprocess
import sys
from types import SimpleNamespace

import pytest

from pku_sync import mac_whisper as whisper, pipeline, whisper_runtime
from pku_sync.panel import recordings_api as api

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def lecture(tmp_path):
    folder = tmp_path / "course"
    folder.mkdir()
    video = folder / "video.mp4"
    video.write_bytes(b"lecture" * 321)
    (folder / ".keep-video").touch()
    job = SimpleNamespace(video=video, directory=folder, course_name="Algebra",
                          recording=SimpleNamespace(date="2026-03-01", title="Intro"))
    cfg = SimpleNamespace(data_dir=tmp_path, recordings_download_dir=str(tmp_path / "external"))
    return cfg, job, api.exported_recording_path(cfg, job)


def cross_device(*args, **kw):
    raise OSError(errno.EXDEV, "different volumes")


def test_same_drive_hard_link_and_changed_download_setting(lecture):
    cfg, job, dest = lecture
    assert api._export_recording_to_download_dir(cfg, job) == dest
    assert dest.read_bytes() == job.video.read_bytes()
    if os.name == "posix":
        assert dest.samefile(job.video)
    cfg.recordings_download_dir = str(job.directory / "other")
    unrelated = api.exported_recording_path(cfg, job)
    unrelated.parent.mkdir(parents=True)
    unrelated.write_bytes(b"personal")
    assert api._saved_export(job) == dest
    api._remove_recording_files(job)
    assert not dest.exists() and not job.video.exists()
    assert unrelated.read_bytes() == b"personal"


def test_unrelated_file_same_length_is_never_replaced_or_deleted(lecture):
    cfg, job, dest = lecture
    dest.parent.mkdir(parents=True)
    payload = b"x" * job.video.stat().st_size
    dest.write_bytes(payload)
    fresh = api._export_recording_to_download_dir(cfg, job)
    assert fresh != dest and fresh.read_bytes() == job.video.read_bytes()
    api._remove_recording_files(job)
    assert dest.read_bytes() == payload and not fresh.exists()


def test_wrong_digest_preserves_only_original(lecture, monkeypatch):
    cfg, job, dest = lecture
    monkeypatch.setattr(os, "link", cross_device)
    monkeypatch.setattr(api, "_video_digest", lambda path: b"wrong")
    assert api._export_recording_to_download_dir(cfg, job) == job.video
    assert not dest.exists() and job.video.read_bytes() == b"lecture" * 321


def test_link_failure_rolls_back_export(lecture, monkeypatch):
    cfg, job, dest = lecture
    monkeypatch.setattr(os, "link", cross_device)
    monkeypatch.setattr(api, "_USE_VIDEO_SYMLINKS", True)
    monkeypatch.setattr(Path, "symlink_to", cross_device)
    assert api._export_recording_to_download_dir(cfg, job) == job.video
    assert not dest.exists() and job.video.is_file()


@pytest.mark.skipif(os.name != "posix", reason="requires Unix symlinks")
@pytest.mark.parametrize("legacy", [False, True])
def test_cross_volume_export_uses_one_copy_and_guards_disconnected_drive(lecture, monkeypatch, legacy):
    cfg, job, dest = lecture
    original = job.video.read_bytes()
    if legacy:
        dest.parent.mkdir(parents=True)
        dest.write_bytes(original)
    monkeypatch.setattr(os, "link", cross_device)
    assert api._export_recording_to_download_dir(cfg, job) == dest
    assert job.video.is_symlink() and job.video.read_bytes() == original
    assert api._export_recording_to_download_dir(cfg, job) == dest
    assert api._saved_export(job) == dest
    unplugged = dest.with_suffix(".offline")
    dest.rename(unplugged)
    assert pipeline.download_job(None, job).error
    with pytest.raises(ValueError):
        api._remove_recording_files(job)
    assert job.video.is_symlink()
    unplugged.rename(dest)
    api._remove_recording_files(job)
    assert not job.video.is_symlink()
    assert dest.exists() == legacy  # pre-existing copies have no ownership receipt


@pytest.fixture
def private_install(tmp_path, monkeypatch):
    base = tmp_path / "Private Profile" / "Whisper"
    monkeypatch.setattr(whisper, "root", lambda: base)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    monkeypatch.setattr(os, "environ", os.environ.copy())
    # The developer environment may already have its own copy of Whisper.
    # Run the probe with only the stdlib and the synthetic packages below.
    run = subprocess.run

    def isolated_probe(cmd, **kwargs):
        return run([cmd[0], "-S", *cmd[1:]], **kwargs)

    monkeypatch.setattr(subprocess, "run", isolated_probe)
    return base


def stage_dummy(stage):
    for mod in ("faster_whisper", "ctranslate2", "onnxruntime", "tokenizers", "huggingface_hub"):
        package = stage / mod
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("# local test module", "utf-8")


def test_private_packages_are_isolated_and_uninstall_scoped(private_install, monkeypatch):
    base = private_install
    with whisper.installation(base) as stage:
        stage_dummy(stage)
        cmd = whisper.install_command(stage, "", ("faster-whisper",))
        assert cmd[cmd.index("--target") + 1] == str(stage)
        assert "--no-cache-dir" in cmd and "--isolated" in cmd
        assert not whisper.installed(base)
    assert whisper.installed(base)
    assert sys.path[-1] == str(whisper.packages(base))
    hub = base / "models/hub"
    assert os.environ["HF_HUB_CACHE"] == str(hub)
    hub.mkdir(parents=True)
    (hub / "weight.bin").touch()
    shared = base.parent / "shared.model"
    shared.touch()
    user_file = base / "lecture.md"
    user_file.touch()
    captured = {}

    def load(name, **kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=load))
    whisper_runtime.get_whisper_model("small", "cpu", "int8")
    assert captured["download_root"] == str(hub)
    with whisper.exclusive(), pytest.raises(RuntimeError):
        whisper.uninstall(base)
    whisper.uninstall(base)
    assert hub.exists() and not whisper.installed(base)
    whisper.uninstall(base, remove_models=True)
    assert shared.exists() and user_file.exists()
    assert not hub.exists() and not whisper.installed(base)
    assert str(whisper.packages(base)) not in sys.path


def test_failed_install_keeps_existing_version(private_install, monkeypatch):
    base = private_install
    with whisper.installation(base) as stage:
        stage_dummy(stage)
    previous = whisper.packages(base) / "original"
    previous.touch()

    def fail(*args, **kw):
        raise subprocess.CalledProcessError(1, "import")

    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(subprocess.CalledProcessError), whisper.installation(base) as stage:
        stage_dummy(stage)
    assert previous.is_file() and not list(base.glob(".install-*"))


def test_no_uninstall_of_unmanaged_directory(private_install):
    base = private_install
    (base / "models").mkdir(parents=True)
    with pytest.raises(RuntimeError):
        whisper.uninstall(base)
    assert (base / "models").is_dir()


def test_runtime_pruning_only_affects_staged_files(tmp_path):
    prune = runpy.run_path(str(ROOT / "desktop/scripts/prune-macos-runtime.py"))["prune"]
    lib = tmp_path / "lib/python3.11"
    site = lib / "site-packages"
    keep = [site / "pku_sync/__init__.py", site / "pip/__init__.py", lib / "abc.py",
            lib / "lib-dynload/_ssl.so", tmp_path / "lib/libpython3.11.dylib",
            site / "example/tests/required.dat", site / "numpy/LICENSE.txt"]
    discard = [tmp_path / "include/python3.11/Python.h", tmp_path / "lib/libpython3.11.a",
               lib / "test/fixture", lib / "__pycache__/abc.cpython-311.pyc",
               site / "numpy/tests/example.py"]
    for file in keep + discard:
        file.parent.mkdir(exist_ok=True, parents=True)
        file.write_bytes(b"data")
    with pytest.raises(ValueError):
        prune(tmp_path)
    marker = tmp_path / ".bundle-requirements.txt"
    marker.touch()
    assert prune(tmp_path) == 4 * len(discard)
    assert all(p.is_file() for p in keep)
    assert not any(p.exists() for p in [marker, *discard])


def test_macos_default_and_custom_whisper_locations(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.delenv("PKU_DESKTOP_DATA_DIR", raising=False)
    monkeypatch.delenv("PKU_DESKTOP_APP", raising=False)
    assert whisper.root() is None
    monkeypatch.setenv("PKU_DESKTOP_APP", "1")
    assert whisper.root() == tmp_path / "Library/Application Support/Coton/Whisper"
    monkeypatch.setenv("PKU_DESKTOP_DATA_DIR", str(tmp_path / "Portable"))
    assert whisper.root() == tmp_path / "Portable/Whisper"


def test_private_install_reuses_bundled_numpy(private_install):
    stage = private_install / "packages"
    meta = stage / "numpy-2.0.dist-info"
    meta.mkdir(parents=True)
    (meta / "METADATA").write_text("Name: numpy\nVersion: 2.0\n", "utf-8")
    (meta / "RECORD").write_text(
        "numpy/__init__.py,,\nnumpy-2.0.dist-info/METADATA,,\nnumpy-2.0.dist-info/RECORD,,\n", "utf-8"
    )
    (stage / "numpy").mkdir()
    (stage / "numpy/__init__.py").touch()
    (stage / "keep.py").touch()
    whisper._reuse_bundled_dependencies(stage)
    assert not meta.exists() and not (stage / "numpy").exists()
    assert (stage / "keep.py").is_file()
