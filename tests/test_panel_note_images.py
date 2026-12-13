from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from pku_sync.panel.note_images import publish_note_images


def test_publish_note_images_places_one_per_window_and_retry_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr("pku_sync.panel.note_images._visual_score", lambda path: 2.0)
    frames = tmp_path / "keyframes"
    frames.mkdir()
    rows = []
    for index, seconds in enumerate((60, 240, 600)):
        name = f"frame_{index:04d}.jpg"
        (frames / name).write_bytes(b"jpeg")
        rows.append({"file": name, "timestamp": seconds, "time": f"{seconds // 60:02d}:00"})
    (frames / "index.json").write_text(json.dumps({"keyframes": rows}), "utf-8")
    blocks = [
        {"id": "h1", "type": "heading_2", "heading_2": {"rich_text": [{"plain_text": "00:00–08:00"}]}},
        {"id": "p1", "type": "paragraph", "paragraph": {"rich_text": [{"plain_text": "讲解"}]}},
        {"id": "h2", "type": "heading_2", "heading_2": {"rich_text": [{"plain_text": "08:00–16:00"}]}},
    ]

    class Notion:
        def __init__(self):
            self.uploads = []
            self.insertions = []
        def list_children(self, page_id):
            assert page_id == "note"
            return blocks
        def upload_file(self, path):
            self.uploads.append(path.name)
            return "file-upload://" + path.stem
        def append_blocks(self, page_id, values, *, after, retry):
            assert page_id == "note" and retry is False
            self.insertions.append((after, values[0]))
            value = values[0]
            image = value["image"]
            image["caption"] = [{"plain_text": image["caption"][0]["text"]["content"]}]
            blocks.append({"id": f"image-{len(self.insertions)}", **value})
            return []
    notion = Notion()
    assert publish_note_images(notion, "note", tmp_path) == 2
    assert notion.uploads == ["frame_0001.jpg", "frame_0002.jpg"]
    assert [after for after, _ in notion.insertions] == ["h1", "h2"]
    assert all(value["type"] == "image" for _, value in notion.insertions)
    assert publish_note_images(notion, "note", tmp_path) == 0
    assert len(notion.uploads) == 2


def test_publish_note_images_ignores_untrusted_paths(tmp_path):
    folder = tmp_path / "keyframes"
    folder.mkdir()
    (folder / "index.json").write_text(json.dumps({"keyframes": [
        {"file": "../outside.jpg", "timestamp": 3, "time": "00:03"},
        {"file": "missing.jpg", "timestamp": 5, "time": "00:05"},
    ]}), "utf-8")
    class Notion:
        def list_children(self, page_id):
            raise AssertionError("No valid files should reach Notion")
    assert publish_note_images(Notion(), "note", tmp_path) == 0


@pytest.mark.parametrize("heading", ["#", "##", "###"])
def test_merged_topic_images_use_chapter_times_and_leave_student_heading_alone(tmp_path, monkeypatch, heading):
    from pku_sync import transcript_notes
    from pku_sync.notion import markdown_to_blocks
    monkeypatch.setattr("pku_sync.panel.note_images._visual_score", lambda path: 2.0)
    folder = tmp_path / "keyframes"
    folder.mkdir()
    frames = []
    for n, stamp in enumerate((10, 610)):
        name = f"frame_{n}.jpg"
        (folder / name).write_bytes(b"original-image")
        frames.append({"file": name, "timestamp": stamp, "time": f"{stamp//60:02}:{stamp%60:02}"})
    (folder / "index.json").write_text(json.dumps({"keyframes": frames}), "utf-8")
    target = tmp_path / "notes.md"
    lecture = {"segments": [{"start": 0, "end": 20, "text": "第一段。"},
        {"start": 600, "end": 625, "text": "第二段。"}]}
    transcript_notes.write_topic_notes(lecture, target,
        SimpleNamespace(notes_model="qwen3.5-flash", pku_username="student"), "课程",
        ask=lambda *a: "分段知识点。",
        merge_ask=lambda *a: f"{heading} 知识点甲 [00:00–00:20]\n\n定义与例子。\n\n{heading} 知识点乙 [10:00–10:25]\n\n解释与条件。")
    saved = target.read_bytes()
    blocks = markdown_to_blocks("来源提示\n\n" + target.read_text("utf-8"))
    for n, block in enumerate(blocks):
        block["id"] = f"b{n}"
    student = markdown_to_blocks("## 学生补充 [00:00–00:20]")[0]
    student["id"] = "student-heading"
    blocks.append(student)
    insertions, uploads = [], []
    class Notion:
        def list_children(self, page_id): return blocks
        def upload_file(self, path):
            uploads.append(path)
            return "file-upload://" + path.stem
        def append_blocks(self, page_id, values, *, after, retry):
            assert after != "student-heading" and retry is False
            insertions.append(after)
            position = next(i for i, b in enumerate(blocks) if b["id"] == after)
            value = values[0]
            value["id"] = f"image-{len(insertions)}"
            blocks.insert(position + 1, value)
    notion = Notion()
    assert publish_note_images(notion, "note", tmp_path, body_offset=1) == 2
    assert insertions == ["b2", "b4"]
    assert publish_note_images(notion, "note", tmp_path, body_offset=1) == 0
    assert len(uploads) == 2 and blocks[-1] == student and target.read_bytes() == saved
    assert transcript_notes.topic_record_issues(target, lecture) == []


@pytest.mark.parametrize("staged", [False, True])
def test_plain_organized_notes_place_images_between_sections_without_rewriting_text(tmp_path, monkeypatch, staged):
    from pku_sync import transcript_notes
    from pku_sync.notion import markdown_to_blocks

    monkeypatch.setattr("pku_sync.panel.note_images._visual_score", lambda path: 2.0)
    folder = tmp_path / "keyframes"
    folder.mkdir()
    rows = []
    for number, stamp in enumerate((10, 610)):
        name = f"frame_{number}.jpg"
        (folder / name).write_bytes(b"original-jpeg")
        rows.append({"file":name,"timestamp":stamp,"time":f"{stamp//60:02}:{stamp%60:02}"})
    (folder / "index.json").write_text(json.dumps({"keyframes":rows}), "utf-8")
    target = tmp_path / ("notes.revised.md" if staged else "notes.md")
    if staged:
        (tmp_path / "notes.md").write_text("# 保留的旧版\n\n不能拿来定位新版插图。", "utf-8")
    calls = []
    raw = ["## 相同标题\n\n第一段原讲述。", "## 相同标题\n\n第二段例子，可能需要回听。"]
    transcript_notes.write_notes({"segments":[
        {"start":0,"end":20,"text":"第一段"}, {"start":600,"end":625,"text":"第二段"}]},
        target, SimpleNamespace(notes_model="qwen3.5-flash",pku_username="student"), "课程",
        ask=lambda *args: calls.append(args) or raw[len(calls)-1])
    saved = target.read_bytes()
    blocks = markdown_to_blocks("回看提示\n\n" + target.read_text("utf-8"))
    for number, block in enumerate(blocks):
        block["id"] = f"b{number}"
    blocks.append({"id":"student-annotation", "type":"paragraph", "paragraph":{
        "rich_text":[{"type":"text","text":{"content":"学生自己的批注，必须保留。"}}]}})

    class Notion:
        def __init__(self): self.uploads=[]
        def list_children(self, page_id): return blocks
        def upload_file(self, path):
            self.uploads.append(path.name)
            return "file-upload://" + path.stem
        def append_blocks(self, page_id, values, *, after, retry):
            assert page_id == "note" and retry is False and after is not None
            position = next(index for index, block in enumerate(blocks) if block["id"] == after)
            for value in values:
                value["id"] = "image-" + str(len(self.uploads))
                blocks.insert(position+1, value)

    notion = Notion()
    assert publish_note_images(notion,"note",tmp_path,notes_path=target,body_offset=1) == 2
    assert notion.uploads == ["frame_0.jpg","frame_1.jpg"]
    types = [block["type"] for block in blocks]
    assert types == ["paragraph","heading_1","heading_2","image","paragraph","heading_2","image","paragraph","paragraph"]
    assert blocks[-1]["id"] == "student-annotation"
    assert publish_note_images(notion,"note",tmp_path,notes_path=target,body_offset=1) == 0
    assert len(notion.uploads) == 2 and len(calls) == 2
    assert target.read_bytes() == saved
    assert transcript_notes.record_issues(target,{"segments":[
        {"start":0,"end":20,"text":"第一段"}, {"start":600,"end":625,"text":"第二段"}]}) == []


def test_missing_slide_window_uses_original_video_and_preserves_paid_note(tmp_path, monkeypatch):
    import cv2
    import numpy as np
    from pku_sync import transcript_notes
    from pku_sync.notion import markdown_to_blocks

    video = tmp_path / "video.mp4"
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"mp4v"), 5, (320, 180))
    assert writer.isOpened()
    try:
        for n in range(60):
            frame = np.full((180, 320, 3), 240, dtype=np.uint8)
            cv2.putText(frame, "Old diagram" if n < 15 else "New table", (25, 95),
                        cv2.FONT_HERSHEY_SIMPLEX, .9, (20, 20, 20), 2)
            writer.write(frame)
    finally:
        writer.release()
    folder = tmp_path / "keyframes"
    folder.mkdir()
    cv2.imwrite(str(folder / "old.jpg"), np.full((180, 320, 3), 240, dtype=np.uint8))
    (folder / "index.json").write_text(json.dumps({"keyframes": [
        {"file": "old.jpg", "timestamp": 0, "time": "00:00"}]}), "utf-8")
    target = tmp_path / "notes.md"
    lecture = {"segments": [{"start": 0, "end": 11, "text": "本段说明新表。"}]}
    transcript_notes.write_topic_notes(lecture, target,
        SimpleNamespace(notes_model="qwen3.5-flash", pku_username="student"), "课程",
        ask=lambda *a: "分段。", merge_ask=lambda *a: "## 新表 [00:03–00:07]\n\n表中关系。")
    preserved = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    blocks = markdown_to_blocks(target.read_text("utf-8"))
    for n, block in enumerate(blocks):
        block["id"] = f"b{n}"
    blocks.append({"id": "student", **markdown_to_blocks("## 批注 [00:08–00:10]")[0]})
    uploads, insertions = [], []
    class Notion:
        def list_children(self, page_id): return blocks
        def upload_file(self, path):
            uploads.append(path)
            return "file-upload://" + path.stem
        def append_blocks(self, page_id, values, *, after, retry):
            assert after == "b1" and retry is False
            insertions.extend(values)
            blocks.extend(values)
    notion = Notion()
    assert publish_note_images(notion, "note", tmp_path, body_offset=0) == 1
    assert uploads[0].parent == tmp_path / "note-frames"
    assert "00:05" in insertions[0]["image"]["caption"][0]["text"]["content"]
    assert len(list((tmp_path / "note-frames").glob("*.jpg"))) == 3
    assert all(p.read_bytes() == body for p, body in preserved.items())
    monkeypatch.setattr(cv2, "VideoCapture", lambda *a: pytest.fail("Retry must reuse original/time cache"))
    assert publish_note_images(notion, "note", tmp_path, body_offset=0) == 0
    assert len(uploads) == 1 and blocks[3]["id"] == "student"


def test_missing_window_with_unreadable_video_does_not_publish_previous_slide(tmp_path):
    from pku_sync import transcript_notes
    from pku_sync.notion import markdown_to_blocks
    from pku_sync.panel.note_images import NoteFrameError
    (tmp_path / "video.mp4").write_bytes(b"damaged-video")
    target = tmp_path / "notes.md"
    lecture = {"segments": [{"start": 0, "end": 10, "text": "讲述。"}]}
    transcript_notes.write_topic_notes(lecture, target,
        SimpleNamespace(notes_model="qwen3.5-flash", pku_username="student"), "课程",
        ask=lambda *a: "分段。", merge_ask=lambda *a: "## 新图 [00:03–00:07]\n\n说明。")
    saved = target.read_bytes()
    blocks = markdown_to_blocks(target.read_text("utf-8"))
    for n, block in enumerate(blocks): block["id"] = f"b{n}"
    class Notion:
        def list_children(self, page_id): return blocks
        def upload_file(self, path): pytest.fail("No unrelated gallery image may be published")
    with pytest.raises(NoteFrameError, match="原录像"):
        publish_note_images(Notion(), "note", tmp_path, body_offset=0)
    assert target.read_bytes() == saved


def test_visual_sections_keep_monotonic_timestamps_across_sibling_h3(tmp_path, monkeypatch):
    from pku_sync.panel.note_images import build_note_visual_sections

    folder = tmp_path / "keyframes"
    folder.mkdir()
    frames = [
        {"file": "f_0400.jpg", "timestamp": 400.0, "time": "06:40"},
        {"file": "f_0900.jpg", "timestamp": 900.0, "time": "15:00"},
    ]
    for row in frames:
        (folder / row["file"]).write_bytes(b"jpg")
    (folder / "index.json").write_text(json.dumps({"keyframes": frames}), "utf-8")

    # Even though the later frame scores higher, sibling ### headings under one ## window
    # must advance chronologically rather than picking 15:00 then 06:40.
    scores = {"f_0400.jpg": 1.0, "f_0900.jpg": 9.0}
    monkeypatch.setattr("pku_sync.panel.note_images._visual_score", lambda p: scores[p.name])
    monkeypatch.setattr("pku_sync.panel.note_images._saved_visual_windows", lambda j, m: [])
    monkeypatch.setattr("pku_sync.panel.note_images._is_useless_visual_frame", lambda *a, **k: False)
    monkeypatch.setattr("pku_sync.board_ocr.is_blackboard_frame", lambda *a, **k: False)
    monkeypatch.setattr("pku_sync.panel.note_images._frame_content_signature", lambda p: (p.name,))
    monkeypatch.setattr("pku_sync.panel.note_images._are_near_duplicate_frames", lambda a, b: a == b)
    monkeypatch.setattr("pku_sync.panel.note_images._load_small_frame", lambda p: None)

    md = (
        "# 课程\n\n"
        "## 大节 [06:00–18:00]\n\n"
        "### 小节一\n\n" + ("内容甲。" * 40) + "\n\n"
        "### 小节二\n\n" + ("内容乙。" * 40) + "\n"
    )
    job = SimpleNamespace(directory=tmp_path, course_dir=tmp_path.parent)
    vis = build_note_visual_sections(job, "c1", "r1", md)
    assert vis is not None
    stamps = [v["timestamp"] for v in vis]
    assert stamps == sorted(stamps)
    assert stamps == [400.0, 900.0]


def test_visual_sections_do_not_duplicate_or_far_borrow_board_notes(tmp_path, monkeypatch):
    from pku_sync.panel.note_images import build_note_visual_sections

    folder = tmp_path / "keyframes"
    folder.mkdir()
    frames = [
        {"file": "f_2830.jpg", "timestamp": 2830.0, "time": "47:10"},
        {"file": "f_3314.jpg", "timestamp": 3314.0, "time": "55:14"},
    ]
    for row in frames:
        (folder / row["file"]).write_bytes(b"jpg")
    (folder / "index.json").write_text(json.dumps({"keyframes": frames}), "utf-8")
    (folder / "board-notes.json").write_text(
        json.dumps({
            "version": 1,
            "notes": {
                "f_2774.jpg": {
                    "file": "f_2774.jpg",
                    "timestamp": 2774.0,
                    "time": "46:14",
                    "text": "黑板推导：$$q'' = -k \\frac{\\partial T}{\\partial r}$$",
                }
            },
        }),
        "utf-8",
    )

    monkeypatch.setattr("pku_sync.panel.note_images._visual_score", lambda p: 5.0)
    monkeypatch.setattr("pku_sync.panel.note_images._saved_visual_windows", lambda j, m: [])
    monkeypatch.setattr("pku_sync.panel.note_images._is_useless_visual_frame", lambda *a, **k: False)
    monkeypatch.setattr("pku_sync.board_ocr.is_blackboard_frame", lambda *a, **k: True)
    monkeypatch.setattr("pku_sync.board_ocr.find_static_leftover_boards", lambda *a, **k: set())
    monkeypatch.setattr("pku_sync.panel.note_images._board_panel_signature", lambda *a, **k: None)
    monkeypatch.setattr("pku_sync.panel.note_images._frame_content_signature", lambda p: (p.name,))
    monkeypatch.setattr("pku_sync.panel.note_images._are_near_duplicate_frames", lambda a, b: a == b)
    monkeypatch.setattr("pku_sync.panel.note_images._load_small_frame", lambda p: None)

    md = (
        "# 课程\n\n"
        "## 定热流与定壁温 [45:45–66:58]\n\n"
        "### 定热流条件\n\n" + ("公式一推导。" * 30) + "\n\n"
        "### 期中考试安排\n\n" + ("考试安排说明。" * 30) + "\n"
    )
    job = SimpleNamespace(directory=tmp_path, course_dir=tmp_path.parent)
    vis = build_note_visual_sections(job, "c1", "r1", md)
    assert vis is not None and len(vis) == 2
    # 47:10 is 56s from 46:14 so it may borrow the cached board note;
    # 55:14 is 540s away (and the note is already used) so it must NOT duplicate it.
    assert "黑板推导" in vis[0]["board_note"]
    assert vis[1]["board_note"] != vis[0]["board_note"]
    assert "黑板推导" not in vis[1]["board_note"]


def test_pdf_export_renders_board_note_latex_without_raw_commands():
    import io
    import numpy as np
    import cv2
    from pypdf import PdfReader
    from pku_sync.panel.pdf_export import NotePdfSection, _clean_math, build_watermarked_notes_pdf

    cleaned = _clean_math(
        r"公式：$f = \dfrac{4\tau_w}{\frac{1}{2}\rho V^2}$, $u = 2u_{\text{avg}}\left[1-\left(\frac{r}{R}\right)^2\right]\quad$"
    )
    for leaked in ("dfrac", "left[", "right]", "quad", "\\"):
        assert leaked not in cleaned

    ok, buf = cv2.imencode(".jpg", np.full((120, 200, 3), 230, dtype=np.uint8))
    assert ok
    jpg_bytes = buf.tobytes()

    board_note = (
        "黑板右四栏公式：\n"
        "- 管道摩擦因子定义：$ f = \\dfrac{4\\tau_w}{\\frac{1}{2}\\rho V^2} $\n"
        "- 速度分布：$ u = 2u_{\\text{avg}}\\left[1-\\left(\\frac{r}{R}\\right)^2\\right] $\n"
        "$$\n\\bar{f} = \\bar{\\phi} + \\tilde{f}, \\quad \\left.\\frac{\\partial T}{\\partial r}\\right|_{r=r_0} = -\\frac{q''}{k}\n$$"
    )
    sec = NotePdfSection(
        course_title="测试课程",
        doc_title="第1节",
        markdown="# 测试\n\n## 第一节 [00:00–10:00]\n\n正文内容。\n",
        images=[("keyframes/frame_0001.jpg", jpg_bytes)],
        visual_sections=[{
            "heading": "第一节 [00:00–10:00]",
            "timestamp": 60.0,
            "time": "01:00",
            "frame_url": "/frames/frame_0001.jpg",
            "frame_caption": "课堂板书特写 · 01:00",
            "is_blackboard": True,
            "board_note": board_note,
        }],
    )
    pdf_bytes = build_watermarked_notes_pdf([sec])
    reader = PdfReader(io.BytesIO(pdf_bytes))
    extracted = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "管道摩擦因子定义" in extracted
    for leaked in ("dfrac", "left[", "right]", "left(", "right)", "quad", "\\frac", "\\tau"):
        assert leaked not in extracted, f"Leaked raw LaTeX token {leaked!r} in PDF text:\n{extracted}"


