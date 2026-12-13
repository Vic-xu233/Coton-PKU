from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from pku_sync.board_ocr import OCR_GLOSSARY_LOCATOR, extract_ocr_glossary_source
from pku_sync.knowledge_workflow import _fit_units, _match_unit_courseware
from pku_sync.panel.refined_notes import (
    _MD_IMG_ANY_RE,
    _build_bounded_refine_user_json,
    _inject_fallback_visuals_if_sparse,
    _load_board_notes_ocr,
)


def test_load_board_notes_ocr_reads_dict_notes_schema(tmp_path):
    kf = tmp_path / "keyframes"
    kf.mkdir()
    (kf / "board-notes.json").write_text(
        json.dumps(
            {
                "version": 1,
                "notes": {
                    "frame_b.jpg": {"timestamp": 200.0, "time": "03:20", "text": "后半推导"},
                    "frame_a.jpg": {"timestamp": 60.0, "time": "01:00", "text": "前半推导"},
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    items = _load_board_notes_ocr(tmp_path)
    assert len(items) == 2
    assert items[0].startswith("[01:00] 前半推导")
    assert items[1].startswith("[03:20] 后半推导")


def test_bounded_refine_json_preserves_visual_anchors_when_slide_ocr_is_large():
    payload = {
        "course_id": "c1",
        "lecture_title": "论文写作",
        "raw_note_chars": 15000,
        "available_visuals": [
            {
                "url": f"keyframes/frame_{i:04d}_{i+5:02d}m00s.jpg",
                "time": f"{i+5:02d}:00",
                "kind": "slide",
                "slide_title": f"关键页{i}",
                "slide_content": f"关键页{i}的详细语义内容 " + ("细节" * 100),
                "ocr_hint": f"关键页{i}核心要点 " + ("要点" * 60),
            }
            for i in range(10)
        ],
        "matched_courseware": [],
        "matched_courseware_pages": [],
        "slide_visual_ocr": [
            {
                "file": f"frame_{i:04d}.jpg",
                "time": f"{i:02d}:00",
                "kind": "slide",
                "title": f"页面{i}",
                "content": f"冗余OCR正文{i} " + ("内容" * 160),
            }
            for i in range(48)
        ],
        "board_notes_ocr": [],
        "raw_markdown": "正文内容。" * 800,
    }
    # Force compression via tight max_bytes while still fitting trimmed slide_visual_ocr.
    raw_full = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    out_json = _build_bounded_refine_user_json(
        payload,
        system="SYS",
        model="deepseek-chat",
        operation_context=None,
        max_bytes=int(raw_full * 0.65),
    )
    parsed = json.loads(out_json)
    vis0 = parsed["available_visuals"][0]
    assert vis0["slide_title"] == "关键页0"
    assert len(vis0.get("ocr_hint", "")) >= 100
    assert "slide_content" in vis0


def test_inject_fallback_visuals_inserts_chronological_semantic_images_when_zero():
    md = (
        "# 摘要与 LaTeX · 精编考点讲义\n\n"
        "## 🎯 本讲核心考点速览\n\n"
        "> [!logic] 摘要 ➔ 模板 ➔ 文献 ➔ 公式\n\n"
        "## 一、摘要四要素 PMRC\n\n"
        "### 1.1 Purpose 与 Methods\n\n"
        "摘要四要素 PMRC 包括 Purpose、Methods、Results、Conclusion，方法部分使用过去时。\n\n"
        "## 二、LaTeX 本地工具链\n\n"
        "### 2.1 TeXstudio 与 XeLaTeX 配置\n\n"
        "在 TeXstudio 中配置 XeLaTeX 编译器与 SumatraPDF 外部查看器。\n\n"
        "## 三、BibTeX 文献导出\n\n"
        "### 3.1 Springer 与 Scopus 清理\n\n"
        "Scopus 导出的 URL 指向 Scopus 本身，Springer 只给 RIS，需要清理并保留 DOI。\n\n"
        "## 四、公式排版与 upgreek\n\n"
        "### 4.1 函数名与张量字体\n\n"
        "函数名用 \\mathrm 正体，张量与希腊字母使用 upgreek 宏包区分。\n\n"
        "## ⚠️ 考前必看：易错陷阱与自检清单\n\n"
        "1. 记得编译两次。\n"
    )
    visuals = [
        {"url": "keyframes/frame_0001_01m00s.jpg", "time": "01:00", "kind": "slide", "slide_title": "课程封面", "slide_content": "英文科技论文写作封面"},
        {"url": "keyframes/frame_0010_12m00s.jpg", "time": "12:00", "kind": "slide", "slide_title": "PMRC 四要素", "slide_content": "Purpose Methods Results Conclusion 摘要结构"},
        {"url": "keyframes/frame_0030_40m00s.jpg", "time": "40:00", "kind": "slide", "slide_title": "TeXstudio 构建配置", "slide_content": "TeXstudio XeLaTeX SumatraPDF 编译器配置"},
        {"url": "keyframes/frame_0050_75m00s.jpg", "time": "75:00", "kind": "slide", "slide_title": "Scopus 与 Springer BibTeX", "slide_content": "Scopus URL 清理 Springer RIS 保留 DOI"},
        {"url": "keyframes/frame_0070_94m00s.jpg", "time": "94:00", "kind": "slide", "slide_title": "upgreek 希腊字母与张量", "slide_content": "upgreek 宏包 \\mathrm 正体函数名张量"},
    ]
    allowed = {v["url"] for v in visuals}
    result = _inject_fallback_visuals_if_sparse(md, visuals, allowed)
    imgs = _MD_IMG_ANY_RE.findall(result)
    assert len(imgs) == 4
    urls = [u for _, u in imgs]
    # Opening 01:00 cover frame is skipped; remaining 4 appear in strict chronological order.
    assert urls == [
        "keyframes/frame_0010_12m00s.jpg",
        "keyframes/frame_0030_40m00s.jpg",
        "keyframes/frame_0050_75m00s.jpg",
        "keyframes/frame_0070_94m00s.jpg",
    ]
    # Running again when already >= 3 images must be a no-op.
    assert _inject_fallback_visuals_if_sparse(result, visuals, allowed) == result


def test_ocr_glossary_extraction_and_global_unit_injection(tmp_path):
    kf = tmp_path / "keyframes"
    kf.mkdir()
    (kf / "board-notes.json").write_text(
        json.dumps(
            {
                "version": 1,
                "notes": {
                    "f1.jpg": {
                        "timestamp": 100.0,
                        "time": "01:40",
                        "text": "左1：`Midterm II: Dec 3rd (Thursday) 7:00–8:30 pm 新奥 1006`\n核心概念：Turbulence 湍流与 Nusselt 数。",
                    }
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (kf / "slide-ocr.json").write_text(
        json.dumps(
            {
                "version": 1,
                "frames": {
                    "s1.jpg": {
                        "time": "10:00",
                        "title": "LaTeX 宏包配置",
                        "content": "使用 upgreek、pgfplots、elsarticle 与 \\mathrm 排版，期刊 CMME，基金 DFG。",
                    }
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    glossary = extract_ocr_glossary_source(tmp_path, course_title="传热与论文写作")
    assert glossary is not None
    assert glossary["locator"] == OCR_GLOSSARY_LOCATOR
    assert "新奥 1006" in glossary["text"]
    assert "upgreek" in glossary["text"]
    assert "pgfplots" in glossary["text"]
    assert "Turbulence" in glossary["text"]

    courseware = [
        {"title": "第1页", "locator": "p1", "text": "与本段无关的其他章节内容", "status": "readable"},
        glossary,
    ]
    matched = _match_unit_courseware([{"start": 0, "end": 10, "text": "普通口述"}], courseware)
    assert 1 in matched

    # Even when Stage 1 specifies explicit courseware_indices=[0], _fit_units guarantees glossary (idx=1) is included.
    original = [{"start": 0.0, "end": 10.0, "text": "本段讲授内容。"}]
    units = [{"title": "单元一", "first_segment": 0, "last_segment": 0, "reference_segments": [], "courseware_indices": [0]}]
    fitted = _fit_units("测试课", original, units, courseware, "id1", "deepseek-chat")
    assert fitted[0]["courseware_indices"][0] == 1
    assert 0 in fitted[0]["courseware_indices"]
