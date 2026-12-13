import json
import os
import time
from types import SimpleNamespace

import pytest

from pku_sync import ai_provider, note_editor, transcription
from pku_sync.panel import note_images as images, refined_notes as refined
from pku_sync.panel.recordings_api import _cleanup_job_transient_media


@pytest.fixture
def lecture(tmp_path, monkeypatch):
    folder = tmp_path / "keyframes"
    folder.mkdir()
    names = [f"frame_{i:04d}_00m{i:02d}s.jpg" for i in range(24)]
    rows = [{"timestamp": i, "file": name, "board": i == 1} for i, name in enumerate(names)]
    for name in names:
        (folder / name).write_bytes(name.encode())
    note_editor.write_json(folder / "index.json", {"keyframes": rows, "source": "test"})
    (tmp_path / "notes.md").write_text("# Lecture", "utf-8")
    monkeypatch.setattr(images, "_frame_content_signature", lambda p: p.read_bytes())
    monkeypatch.setattr(images, "_are_near_duplicate_frames", lambda a, b: a == b)
    monkeypatch.setattr(images, "_visual_score", lambda p: 1)
    return SimpleNamespace(directory=tmp_path, course_dir=tmp_path.parent), folder, names


def compact(job, visuals=(), hints=()):
    return images.prune_unreferenced_keyframes(
        job, list(visuals), "# Lecture", course_id="c", recording_id="r", candidates=list(hints)
    )


def test_protect_dynamic_published_and_archived_frames(lecture):
    job, folder, names = lecture
    for i, name in enumerate(["notes.md", "refined_notes.md", "refined-notes.md", "notes.previous-1.md"]):
        (job.directory / name).write_text(f"![fig](keyframes/{names[i]}?v=2)", "utf-8")
    (folder / names[23]).write_bytes((folder / names[0]).read_bytes())
    (folder / "custom.jpg").touch()
    thumbs = folder / ".thumbs"
    thumbs.mkdir()
    thumbnail = thumbs / (names[23][:-4] + "_w300.webp")
    thumbnail.touch()
    visual = [{"frame_url": "/frames/" + names[4]}]
    hints = [{"file": name, "content": "a=b" if i == 5 else ""} for i, name in enumerate(names)]
    assert compact(job, visual, hints) == 13
    index = json.loads((folder / "index.json").read_text("utf-8"))
    saved = {row["file"] for row in index["keyframes"]}
    assert index["source"] == "test" and images.has_pruned_keyframes(job.directory)
    assert set(names[:6]) <= saved and names[23] not in saved
    assert {p.name for p in folder.glob("*.jpg")} == saved | {"custom.jpg"}
    assert not thumbnail.exists()
    assert compact(job, visual, hints) == 0


@pytest.mark.parametrize("used,expected", [(0, 6), (12, 16), (19, 19)])
def test_spare_budget_and_soft_cap(lecture, used, expected):
    job, folder, names = lecture
    assert compact(job, [{"frame_file": n} for n in names[:used]]) == len(names) - expected
    saved = {p.name for p in folder.glob("*.jpg")}
    assert set(names[:used]) <= saved
    if not used:
        assert names[1] in saved


def test_failed_index_write_leaves_images_intact(lecture, monkeypatch):
    job, folder, names = lecture

    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(note_editor, "write_json", fail)
    with pytest.raises(OSError):
        compact(job)
    assert len(list(folder.glob("*.jpg"))) == len(names)
    assert not images.has_pruned_keyframes(job.directory)


def test_invalid_index_cannot_delete_unowned_images(lecture):
    job, folder, names = lecture
    outside = job.directory / names[0]
    outside.touch()
    note_editor.write_json(folder / "index.json", {"keyframes": [
        {"file": names[1]}, {"file": "../" + outside.name},
    ]})
    assert compact(job) == 0
    assert outside.exists() and (folder / names[1]).exists()


def test_compact_only_after_successful_refinement(lecture, monkeypatch):
    job, folder, names = lecture
    monkeypatch.setattr(refined, "_collect_allowed_visuals", lambda *args: ([], set()))
    monkeypatch.setattr(refined, "_collect_matched_courseware", lambda *args: ([], [], [], set()))
    monkeypatch.setattr(refined, "_extract_slide_visual_ocr", lambda *args, **kw: ({}, [], 0))
    monkeypatch.setattr(refined, "estimate_refine_cost", lambda *a, **kw: {"model": "test", "raw_chars": 9})
    monkeypatch.setattr(images, "build_note_visual_sections", lambda *args, **kw: [])
    monkeypatch.setattr(images, "_visual_score", lambda p: 0)
    service = SimpleNamespace(refine_note=lambda *args, **kwargs: {"content": ""})

    def generate(raw="# Lecture", force=False):
        return refined.generate_refined_lecture_note(
            job, course_id="c", recording_id="r", title="Test", raw_markdown=raw, platform_service=service, force=force
        )

    with pytest.raises(ValueError):
        generate()
    assert len(list(folder.glob("*.jpg"))) == len(names)
    service.refine_note = lambda *args, **kwargs: {"content": "# Finished"}
    assert generate("# Stale")["ok"]
    assert len(list(folder.glob("*.jpg"))) == len(names)
    assert generate(force=True)["ok"]
    assert not list(folder.glob("*.jpg")) and images.has_pruned_keyframes(job.directory)
    assert generate()["reused"]


def test_transcription_can_retry_after_final_write_error(tmp_path, monkeypatch):
    target = tmp_path / "transcript.json"
    cache = tmp_path / ".transcription-parts"
    parts = [(tmp_path / "1.m4a", 0), (tmp_path / "2.m4a", 5)]
    monkeypatch.setattr(ai_provider, "resolve_asr_config", lambda s: {
        "configured": True, "backend": "openai", "base_url": "", "api_key": "", "model": "test",
    })
    uploads = []

    def upload(*args):
        uploads.append(args[-1])
        return {"segments": [{"start": 0, "end": 1, "text": "test"}]}

    monkeypatch.setattr(transcription, "_upload_openai", upload)
    original = transcription._atomic_json

    def interrupt(path, data):
        if path == target:
            raise OSError("full")
        original(path, data)

    monkeypatch.setattr(transcription, "_atomic_json", interrupt)
    with pytest.raises(OSError):
        transcription.transcribe_memory_parts(parts, target, None)
    assert not target.exists() and len(list(cache.glob("*.json"))) == 2
    monkeypatch.setattr(transcription, "_atomic_json", original)
    other = cache / "1111111111111111-0000.json"
    other.touch()
    result = transcription.transcribe_memory_parts(parts, target, None)
    assert result["segments"][1]["start"] == 5 and len(uploads) == 2
    assert list(cache.iterdir()) == [other]
    other.unlink()
    target.unlink()
    transcription.transcribe_memory_parts(parts, target, None)
    assert target.exists() and not cache.exists()


def age(*files):
    old = time.time() - 25 * 3600
    for path in files:
        os.utime(path, (old, old))


def test_cleanup_respects_recent_files_and_live_owners(tmp_path, monkeypatch):
    monkeypatch.setattr(transcription.tempfile, "gettempdir", lambda: str(tmp_path))
    for suffix in ["inactive", "hasowner", "personal", "recent01"]:
        folder = tmp_path / ("pku-sync-local-asr-" + suffix)
        folder.mkdir()
        (folder / "part-0001.m4a").touch()
        if suffix == "hasowner":
            (folder / ".owner").write_text(str(os.getpid()), "ascii")
        if suffix == "personal":
            (folder / "note.txt").touch()
        if suffix != "recent01":
            age(folder, *folder.iterdir())
    transcription.cleanup_stale_audio()
    assert {p.name[-8:] for p in tmp_path.iterdir()} == {"hasowner", "personal", "recent01"}


def test_startup_cleanup_skips_live_download(tmp_path):
    video = tmp_path / "video.mp4"
    video.touch()
    parts = tmp_path / ".video.mp4-parts-123"
    parts.mkdir()
    part = parts / "part"
    part.touch()
    age(parts)
    _cleanup_job_transient_media(tmp_path, stale_only=True)
    assert part.exists() and video.exists()
    age(part, video)
    _cleanup_job_transient_media(tmp_path, stale_only=True, remove_video=False)
    assert video.exists() and not parts.exists()


def test_slide_renders_require_a_local_source_and_no_reference(lecture, monkeypatch):
    job, folder, _ = lecture
    source = job.directory / "lesson.pdf"
    source.touch()
    slides = folder / "slides-cache"
    slides.mkdir()
    for name in ["lesson.pdf_p1.jpg", "lesson.pdf_p2.jpg", "lesson.pdf_p3.jpg", "missing.pdf_p1.jpg"]:
        (slides / name).touch()
    monkeypatch.setattr(images, "_local_material", lambda job, name: source if name == "lesson.pdf" else None)
    (job.directory / "refined_notes.md").write_text("![slide](/slide-page?file=lesson.pdf&page=1)", "utf-8")
    compact(job, [{"slide_url": "/slide-page?file=lesson.pdf&page=2"}])
    assert {p.name for p in slides.iterdir()} == {
        "lesson.pdf_p1.jpg", "lesson.pdf_p2.jpg", "missing.pdf_p1.jpg"
    }


def test_pdf_keeps_embedded_frames_after_cleanup(tmp_path):
    import io

    import cv2
    import numpy as np
    from pypdf import PdfReader
    from pku_sync.panel import pdf_export

    folder = tmp_path / "keyframes"
    folder.mkdir()
    job = SimpleNamespace(directory=tmp_path, course_dir=tmp_path.parent, video=tmp_path / "video.mp4")
    frames = []
    for i in range(20):
        name = f"frame_{i:04d}_00m{i:02d}s.jpg"
        frames.append({"file": name, "timestamp": i})
        board = np.full((240, 360, 3), 240, np.uint8)
        cv2.putText(board, f"y = {i}x", (20, 140), cv2.FONT_HERSHEY_SIMPLEX, 2, (0, 0, 0), 3)
        ok, encoded = cv2.imencode(".jpg", board)
        assert ok
        (folder / name).write_bytes(encoded.tobytes())
    note_editor.write_json(folder / "index.json", {"keyframes": frames})
    notes = {}
    for i, note in enumerate(("notes.md", "refined_notes.md")):
        path = "keyframes/" + frames[i]["file"]
        notes[path] = f"# Algebra\n\n## Functions\n\n![graph]({path})\n"
        (tmp_path / note).write_text(notes[path], "utf-8")
    assert compact(job) >= 12
    for path, md in notes.items():
        assets, sections = pdf_export.load_recording_visual_assets(tmp_path, "c", "r", md, job=job)
        assert dict(assets)[path] == (tmp_path / path).read_bytes()
        page = pdf_export.NotePdfSection("Course", "Lecture", md, images=assets, visual_sections=sections)
        data = pdf_export.build_watermarked_notes_pdf([page])
        assert any(page.images for page in PdfReader(io.BytesIO(data)).pages)


def test_change_during_ranking_aborts_cleanup(lecture, monkeypatch):
    job, folder, names = lecture

    def changed(path):
        (job.directory / "notes.previous-2.md").write_text(f"![figure]({names[0]})", "utf-8")
        return 1

    monkeypatch.setattr(images, "_visual_score", changed)
    assert compact(job) == 0
    assert len(list(folder.glob("*.jpg"))) == len(names)
    assert not images.has_pruned_keyframes(job.directory)


def test_unlink_failure_is_retried_on_next_refinement(lecture, monkeypatch):
    from pathlib import Path

    job, folder, names = lecture
    locked = folder / names[0]
    unlink = Path.unlink

    def lock_one(path, **kw):
        if path == locked:
            raise PermissionError
        unlink(path, **kw)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", lock_one)
        assert compact(job) == 17
    index = json.loads((folder / "index.json").read_text("utf-8"))
    assert locked.exists() and names[0] in {row["file"] for row in index["keyframes"]}
    assert compact(job) == 1 and not locked.exists()
