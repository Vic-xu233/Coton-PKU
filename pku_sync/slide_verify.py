"""Zero-token local visual verification & 8-second confirmation gate for lecture PDFs.

When a lecture has candidate PDF courseware (date-matched, manually selected, or
uploaded locally), this module verifies whether the PDF was actually projected
on screen using ``slide_alignment.py`` (pypdfium2 + Sobel edges + Viterbi):

  - Verified (>= MIN_VERIFIED_FRAMES hits): saves ``slide-alignment.json`` and
    admits the PDF into note generation (also saving VLM slide-OCR calls).
  - Mismatch (< MIN_VERIFIED_FRAMES hits): scans other course PDFs locally
    (0 tokens) to find any genuinely projected deck, pauses briefly (default 8s)
    for user confirmation (switch to recommended / force-use as text reference /
    skip immediately), and automatically skips on timeout so background batches
    never stall and mismatched PDFs never pollute notes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
import os
from pathlib import Path
import secrets
import threading
import time
from typing import Any, Callable

from .slide_alignment import ALIGNMENT_FILENAME, _ALIGNMENT_VERSION, build_timeline

logger = logging.getLogger(__name__)

VERIFY_FILENAME = "slide-verify.json"
MIN_VERIFIED_FRAMES = 3
MIN_VERIFIED_UNIQUE_PAGES = 3
STRONG_AVG_DISTANCE = 0.34
DEFAULT_PAUSE_SECONDS = 8.0
MAX_SCAN_CANDIDATES = 12


def _pause_seconds() -> float:
    raw = os.environ.get("PKU_SLIDE_VERIFY_PAUSE_SECONDS", "").strip()
    if raw:
        try:
            return max(0.0, min(60.0, float(raw)))
        except ValueError:
            pass
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return 0.0
    return DEFAULT_PAUSE_SECONDS


@dataclass
class _PendingPrompt:
    token: str
    course_id: str
    recording_id: str
    lecture_label: str
    candidate_title: str
    candidate_hits: int
    recommended: dict[str, Any] | None
    started_at: float
    deadline: float
    timeout_seconds: float
    event: threading.Event = field(default_factory=threading.Event)
    decision: str = ""
    resolved: bool = False

    def snapshot(self) -> dict[str, Any]:
        remaining = max(0.0, self.deadline - time.time())
        return {
            "token": self.token,
            "course_id": self.course_id,
            "recording_id": self.recording_id,
            "lecture_label": self.lecture_label,
            "candidate_title": self.candidate_title,
            "candidate_hits": self.candidate_hits,
            "recommended": self.recommended,
            "timeout_seconds": round(self.timeout_seconds, 1),
            "remaining_seconds": round(remaining, 1),
            "deadline_epoch": round(self.deadline, 3),
        }


_PROMPT_LOCK = threading.RLock()
_ACTIVE_PROMPTS: dict[str, _PendingPrompt] = {}


def get_active_prompt(
    *, course_id: str = "", recording_id: str = ""
) -> dict[str, Any] | None:
    """Return the active 8-second slide verification prompt, if any."""
    now = time.time()
    with _PROMPT_LOCK:
        for prompt in list(_ACTIVE_PROMPTS.values()):
            if prompt.resolved or now > prompt.deadline + 1.0:
                continue
            if course_id and prompt.course_id and prompt.course_id != course_id:
                continue
            if recording_id and prompt.recording_id and prompt.recording_id != recording_id:
                continue
            return prompt.snapshot()
    return None


def submit_decision(token: str, decision: str) -> dict[str, Any]:
    """Deliver a user decision ('use_recommended' | 'force_original' | 'skip') to a paused verification."""
    clean_decision = str(decision or "").strip().lower()
    if clean_decision not in {"use_recommended", "force_original", "skip"}:
        raise ValueError("不支持的校验操作。")
    with _PROMPT_LOCK:
        prompt = _ACTIVE_PROMPTS.get(str(token or "").strip())
        if prompt is None or prompt.resolved:
            return {"ok": False, "expired": True, "message": "倒计时已结束，任务已按默认策略继续执行。"}
        if clean_decision == "use_recommended" and not prompt.recommended:
            raise ValueError("当前没有可供切换的推荐课件。")
        prompt.decision = clean_decision
        prompt.resolved = True
        prompt.event.set()
        return {"ok": True, "decision": clean_decision}


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    from .storage_paths import win_long_path

    safe_target = win_long_path(path)
    safe_target.parent.mkdir(parents=True, exist_ok=True)
    tmp = win_long_path(path.with_name(path.name + ".tmp"))
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(safe_target)
    finally:
        tmp.unlink(missing_ok=True)


def load_verify_receipt(keyframe_directory: Path) -> dict[str, Any] | None:
    from .storage_paths import win_long_path

    path = win_long_path(Path(keyframe_directory) / VERIFY_FILENAME)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text("utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def save_verify_receipt(keyframe_directory: Path, receipt: dict[str, Any]) -> None:
    try:
        _atomic_write_json(Path(keyframe_directory) / VERIFY_FILENAME, receipt)
    except OSError as exc:
        logger.warning("slide verify receipt could not be saved: %s", type(exc).__name__)


def save_slide_alignment(
    keyframe_directory: Path, timeline: dict[str, Any], frame_count: int
) -> None:
    folder = Path(keyframe_directory)
    stored = folder / ALIGNMENT_FILENAME
    try:
        _atomic_write_json(
            stored,
            {"version": _ALIGNMENT_VERSION, "frames": int(frame_count), **timeline},
        )
        (folder / ".visual-sections-cache.json").unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("slide alignment could not be saved: %s", type(exc).__name__)


def clear_slide_alignment(keyframe_directory: Path) -> None:
    folder = Path(keyframe_directory)
    stored = folder / ALIGNMENT_FILENAME
    try:
        stored.unlink(missing_ok=True)
        (folder / ".visual-sections-cache.json").unlink(missing_ok=True)
    except OSError:
        pass


def evaluate_pdf_against_keyframes(
    pdf_path: Path,
    keyframes: list[dict[str, Any]],
    keyframe_directory: Path,
    course_directory: Path,
    *,
    duration: float | None = None,
) -> dict[str, Any]:
    """Run local 0-token visual alignment of one PDF against extracted keyframes."""
    pdf_resolved = Path(pdf_path).resolve()
    course_resolved = Path(course_directory).resolve()
    try:
        rel_path = str(pdf_resolved.relative_to(course_resolved))
    except ValueError:
        rel_path = str(pdf_resolved)
    title = pdf_resolved.name
    synthetic_sources = [
        {
            "title": title,
            "path": rel_path,
            "locator": "第 1 页",
            "text": "",
            "status": "readable",
        }
    ]
    timeline = build_timeline(
        keyframes,
        Path(keyframe_directory),
        synthetic_sources,
        course_resolved,
        duration=duration,
    )
    anchors = list(timeline.get("anchors") or [])
    pages = sorted({int(a.get("page") or 0) for a in anchors if int(a.get("page") or 0) > 0})
    avg_dist = (
        round(sum(float(a.get("distance") or 0.0) for a in anchors) / len(anchors), 4)
        if anchors
        else 1.0
    )
    deck_pages = int((timeline.get("decks") or {}).get(title) or 0)
    return {
        "title": title,
        "local_path": str(pdf_resolved),
        "rel_path": rel_path,
        "matched_frames": len(anchors),
        "matched_pages": pages,
        "matched_page_count": len(pages),
        "deck_pages": deck_pages,
        "avg_distance": avg_dist,
        "timeline": timeline,
    }


def _is_strong_match(ev: dict[str, Any]) -> bool:
    """True when a PDF unambiguously matches the projected slides (low distance & multi-page)."""
    return (
        ev["matched_frames"] >= MIN_VERIFIED_FRAMES
        and ev["matched_page_count"] >= MIN_VERIFIED_UNIQUE_PAGES
        and ev["avg_distance"] <= STRONG_AVG_DISTANCE
    )


def _is_plausible_match(ev: dict[str, Any]) -> bool:
    return (
        ev["matched_frames"] >= MIN_VERIFIED_FRAMES
        and ev["matched_page_count"] >= MIN_VERIFIED_UNIQUE_PAGES
    )


def _deck_score(ev: dict[str, Any]) -> tuple[int, float, int, int]:
    return (
        1 if _is_strong_match(ev) else 0,
        -round(float(ev.get("avg_distance") or 1.0), 3),
        int(ev.get("matched_frames") or 0),
        int(ev.get("matched_page_count") or 0),
    )


def _is_clearly_better(challenger: dict[str, Any], candidate: dict[str, Any]) -> bool:
    """True when another deck in the course matches substantially better than the candidate."""
    if not _is_plausible_match(challenger):
        return False
    if not _is_plausible_match(candidate):
        return True
    ch_pages = int(challenger.get("matched_page_count") or 0)
    ca_pages = int(candidate.get("matched_page_count") or 0)
    ch_frames = int(challenger.get("matched_frames") or 0)
    ca_frames = int(candidate.get("matched_frames") or 0)
    ch_dist = float(challenger.get("avg_distance") or 1.0)
    ca_dist = float(candidate.get("avg_distance") or 1.0)
    if ch_dist + 0.08 <= ca_dist and ch_frames >= MIN_VERIFIED_FRAMES:
        return True
    if ch_pages >= max(ca_pages + 3, int(ca_pages * 1.4)) and ch_frames >= max(ca_frames + 3, int(ca_frames * 1.3)):
        return True
    if ch_dist + 0.05 <= ca_dist and ch_pages >= ca_pages and ch_frames >= ca_frames:
        return True
    return False
def _merge_timelines(evals: list[dict[str, Any]], duration: float | None) -> dict[str, Any]:
    decks: dict[str, int] = {}
    anchors: list[dict[str, Any]] = []
    for ev in evals:
        tl = ev.get("timeline") or {}
        for k, v in (tl.get("decks") or {}).items():
            decks[k] = int(v)
        anchors.extend(tl.get("anchors") or [])
    anchors.sort(key=lambda row: (float(row.get("start", 0.0)), float(row.get("distance", 1.0))))
    return {
        "decks": decks,
        "anchors": anchors,
        "duration": round(float(duration), 2) if duration else 0.0,
    }


def verify_and_resolve_lesson_pdfs(
    *,
    job: Any,
    recording_key: str,
    settings: Any,
    candidate_paths: list[Path],
    keyframes: list[dict[str, Any]],
    duration: float | None = None,
    force_include: bool = False,
    explicit_none: bool = False,
    stage: Callable[[str], None] | None = None,
    allow_pause: bool = True,
    pause_seconds: float | None = None,
    scan_candidates_fn: Callable[[], list[dict[str, Any]]] | None = None,
    persist_switch_fn: Callable[[dict[str, Any]], None] | None = None,
) -> tuple[list[Path], dict[str, Any]]:
    """Verify candidate PDFs visually against keyframes; pause briefly on mismatch.

    Returns ``(admitted_paths, receipt)``.
    """
    keyframe_dir = job.directory / "keyframes"
    course_dir = job.course_dir
    course_id = str(getattr(job.recording, "course_id", "") or "")
    lecture_label = str(getattr(job, "label", "") or getattr(job.recording, "title", "") or "")
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%S")

    if explicit_none:
        clear_slide_alignment(keyframe_dir)
        receipt = {
            "status": "disabled",
            "verified_at": now_iso,
            "message": "本讲已设为不使用课件（仅基于课堂回放与 VLM 识图）。",
            "verified_files": [],
            "skipped_files": [],
            "recommended": None,
        }
        save_verify_receipt(keyframe_dir, receipt)
        return [], receipt

    pdf_candidates = [Path(p) for p in candidate_paths if Path(p).is_file() and Path(p).suffix.lower() == ".pdf"]
    other_candidates = [Path(p) for p in candidate_paths if Path(p).is_file() and Path(p).suffix.lower() != ".pdf"]

    # If no PDF was pre-selected (e.g. courseware filenames have no date), do a fast 0-token scan
    # across course PDFs if keyframes exist and a scanner was provided.
    if not pdf_candidates and not other_candidates:
        if keyframes and scan_candidates_fn is not None:
            if stage:
                stage("比对课程课件与课堂画面")
            best = _scan_other_pdfs(
                scan_candidates_fn,
                exclude_paths=set(),
                keyframes=keyframes,
                keyframe_dir=keyframe_dir,
                course_dir=course_dir,
                duration=duration,
                stage=stage,
            )
            if best is not None:
                save_slide_alignment(keyframe_dir, best["timeline"], len(keyframes))
                if persist_switch_fn is not None:
                    try:
                        persist_switch_fn(best)
                    except Exception:
                        pass
                receipt = {
                    "status": "verified",
                    "verified_at": now_iso,
                    "auto_discovered": True,
                    "message": (
                        f"已通过画面视觉自动匹配课件：{best['title']}"
                        f"（命中 {best['matched_page_count']} 页 / {best['matched_frames']} 帧）"
                    ),
                    "verified_files": [
                        {
                            "title": best["title"],
                            "material_path": best.get("material_path", ""),
                            "local_path": best["local_path"],
                            "matched_frames": best["matched_frames"],
                            "matched_page_count": best["matched_page_count"],
                            "matched_pages": best["matched_pages"][:40],
                            "deck_pages": best["deck_pages"],
                        }
                    ],
                    "skipped_files": [],
                    "recommended": None,
                }
                save_verify_receipt(keyframe_dir, receipt)
                return [Path(best["local_path"])], receipt

        clear_slide_alignment(keyframe_dir)
        receipt = {
            "status": "none",
            "verified_at": now_iso,
            "message": "本讲未匹配到课件，基于课堂回放与 VLM 识图生成笔记。",
            "verified_files": [],
            "skipped_files": [],
            "recommended": None,
        }
        save_verify_receipt(keyframe_dir, receipt)
        return [], receipt

    # If keyframes are unavailable, only admit explicitly forced PDFs or non-PDFs.
    if not keyframes:
        clear_slide_alignment(keyframe_dir)
        if force_include:
            receipt = {
                "status": "forced",
                "verified_at": now_iso,
                "force_include": True,
                "message": "已按人工设置强制纳入参考课件（无关键帧跳过投影比对）。",
                "verified_files": [{"title": p.name, "local_path": str(p), "matched_frames": 0, "matched_page_count": 0} for p in pdf_candidates],
                "skipped_files": [],
                "recommended": None,
            }
            save_verify_receipt(keyframe_dir, receipt)
            return [*pdf_candidates, *other_candidates], receipt
        return other_candidates, {
            "status": "no_keyframes",
            "verified_at": now_iso,
            "message": "本讲无关键帧可供视觉校验。",
            "verified_files": [],
            "skipped_files": [{"title": p.name, "matched_frames": 0} for p in pdf_candidates],
            "recommended": None,
        }

    if stage and pdf_candidates:
        stage("视觉校验 PDF 课件与课堂画面")

    verified_evals: list[dict[str, Any]] = []
    ambiguous_evals: list[dict[str, Any]] = []
    mismatched_evals: list[dict[str, Any]] = []
    for pdf in pdf_candidates:
        try:
            ev = evaluate_pdf_against_keyframes(
                pdf, keyframes, keyframe_dir, course_dir, duration=duration
            )
        except Exception as exc:
            logger.warning("slide visual verification failed for %s: %s", pdf.name, type(exc).__name__)
            ev = {
                "title": pdf.name,
                "local_path": str(pdf.resolve()),
                "rel_path": pdf.name,
                "matched_frames": 0,
                "matched_pages": [],
                "matched_page_count": 0,
                "deck_pages": 0,
                "avg_distance": 1.0,
                "timeline": {"decks": {}, "anchors": []},
            }
        if _is_strong_match(ev):
            verified_evals.append(ev)
        elif _is_plausible_match(ev):
            ambiguous_evals.append(ev)
        else:
            mismatched_evals.append(ev)

    # If a candidate only has a weak/template-level match (ambiguous_evals), check if another
    # deck in the same course is a much stronger visual match before trusting it!
    pre_scanned_best: dict[str, Any] | None = None
    if ambiguous_evals and not verified_evals and not force_include:
        if scan_candidates_fn is not None:
            if stage:
                stage("正在交叉校验同课程其他 PDF，防止相同模板误判…")
            tested_amb = {str(Path(ev["local_path"]).resolve()) for ev in [*ambiguous_evals, *mismatched_evals]}
            pre_scanned_best = _scan_other_pdfs(
                scan_candidates_fn,
                exclude_paths=tested_amb,
                keyframes=keyframes,
                keyframe_dir=keyframe_dir,
                course_dir=course_dir,
                duration=duration,
            )
        for ev in ambiguous_evals:
            if pre_scanned_best is not None and _is_clearly_better(pre_scanned_best, ev):
                mismatched_evals.append(ev)
            else:
                verified_evals.append(ev)
    elif ambiguous_evals:
        verified_evals.extend(ambiguous_evals)

    # Case 1: All candidate PDFs passed visual verification!
    if verified_evals and not mismatched_evals:
        merged_tl = _merge_timelines(verified_evals, duration)
        save_slide_alignment(keyframe_dir, merged_tl, len(keyframes))
        summary_parts = [
            f"{ev['title']}（命中 {ev['matched_page_count']} 页 / {ev['matched_frames']} 帧）"
            for ev in verified_evals
        ]
        receipt = {
            "status": "verified",
            "verified_at": now_iso,
            "message": "已视觉对齐课件：" + "、".join(summary_parts),
            "verified_files": [
                {
                    "title": ev["title"],
                    "local_path": ev["local_path"],
                    "matched_frames": ev["matched_frames"],
                    "matched_page_count": ev["matched_page_count"],
                    "matched_pages": ev["matched_pages"][:40],
                    "deck_pages": ev["deck_pages"],
                }
                for ev in verified_evals
            ],
            "skipped_files": [],
            "recommended": None,
        }
        save_verify_receipt(keyframe_dir, receipt)
        return [*[Path(ev["local_path"]) for ev in verified_evals], *other_candidates], receipt

    # Case 2: User explicitly forced inclusion (e.g. non-projected handout/notes PDF).
    if force_include and not verified_evals:
        clear_slide_alignment(keyframe_dir)
        names = "、".join(ev["title"] for ev in mismatched_evals)
        receipt = {
            "status": "forced",
            "verified_at": now_iso,
            "force_include": True,
            "message": f"已按人工设置强制纳入参考课件：{names}（未投影上屏，仅作文本参考，不标投影页码）。",
            "verified_files": [
                {
                    "title": ev["title"],
                    "local_path": ev["local_path"],
                    "matched_frames": ev["matched_frames"],
                    "matched_page_count": ev["matched_page_count"],
                }
                for ev in mismatched_evals
            ],
            "skipped_files": [],
            "recommended": None,
        }
        save_verify_receipt(keyframe_dir, receipt)
        return [*[Path(ev["local_path"]) for ev in mismatched_evals], *other_candidates], receipt

    # Case 3: Some PDFs passed and some didn't -> keep only verified ones, drop mismatched.
    if verified_evals:
        merged_tl = _merge_timelines(verified_evals, duration)
        save_slide_alignment(keyframe_dir, merged_tl, len(keyframes))
        receipt = {
            "status": "verified",
            "verified_at": now_iso,
            "message": "已视觉对齐课件：" + "、".join(
                f"{ev['title']}（命中 {ev['matched_page_count']} 页 / {ev['matched_frames']} 帧）"
                for ev in verified_evals
            ),
            "verified_files": [
                {
                    "title": ev["title"],
                    "local_path": ev["local_path"],
                    "matched_frames": ev["matched_frames"],
                    "matched_page_count": ev["matched_page_count"],
                    "matched_pages": ev["matched_pages"][:40],
                    "deck_pages": ev["deck_pages"],
                }
                for ev in verified_evals
            ],
            "skipped_files": [
                {"title": ev["title"], "matched_frames": ev["matched_frames"]}
                for ev in mismatched_evals
            ],
            "recommended": None,
        }
        save_verify_receipt(keyframe_dir, receipt)
        return [*[Path(ev["local_path"]) for ev in verified_evals], *other_candidates], receipt

    # Case 4: Suspected mismatch (0 verified PDFs)! Reuse pre-scan or scan other course PDFs locally (0 tokens).
    recommended_eval: dict[str, Any] | None = pre_scanned_best
    if recommended_eval is None and scan_candidates_fn is not None:
        if stage:
            stage("原课件未命中画面，本地扫描同课程其他 PDF")
        tested_paths = {str(Path(ev["local_path"]).resolve()) for ev in mismatched_evals}
        recommended_eval = _scan_other_pdfs(
            scan_candidates_fn,
            exclude_paths=tested_paths,
            keyframes=keyframes,
            keyframe_dir=keyframe_dir,
            course_dir=course_dir,
            duration=duration,
            stage=stage,
        )

    recommended_meta: dict[str, Any] | None = None
    if recommended_eval is not None:
        recommended_meta = {
            "title": recommended_eval["title"],
            "material_title": recommended_eval.get("material_title") or recommended_eval["title"],
            "material_path": recommended_eval.get("material_path") or "",
            "material_index": recommended_eval.get("material_index"),
            "local_path": recommended_eval["local_path"],
            "matched_frames": recommended_eval["matched_frames"],
            "matched_page_count": recommended_eval["matched_page_count"],
        }

    primary = mismatched_evals[0]
    wait_secs = _pause_seconds() if pause_seconds is None else max(0.0, float(pause_seconds))
    decision = ""
    timed_out = False

    if allow_pause and wait_secs > 0:
        token = secrets.token_urlsafe(12)
        now_t = time.time()
        prompt = _PendingPrompt(
            token=token,
            course_id=course_id,
            recording_id=recording_key,
            lecture_label=lecture_label,
            candidate_title=primary["title"],
            candidate_hits=primary["matched_frames"],
            recommended=recommended_meta,
            started_at=now_t,
            deadline=now_t + wait_secs,
            timeout_seconds=wait_secs,
        )
        with _PROMPT_LOCK:
            _ACTIVE_PROMPTS[token] = prompt
        if stage:
            if recommended_meta:
                stage(
                    f"课件疑似错配（{int(wait_secs)}秒内可一键改用 {recommended_meta['title']}）"
                )
            else:
                stage(f"课件未命中课堂画面（{int(wait_secs)}秒后自动跳过）")
        try:
            signaled = prompt.event.wait(timeout=wait_secs)
            with _PROMPT_LOCK:
                decision = prompt.decision if signaled else ""
                prompt.resolved = True
                _ACTIVE_PROMPTS.pop(token, None)
            if not signaled:
                timed_out = True
        finally:
            with _PROMPT_LOCK:
                prompt.resolved = True
                _ACTIVE_PROMPTS.pop(token, None)

    if decision == "use_recommended" and recommended_eval is not None:
        if stage:
            stage(f"已切换推荐课件《{recommended_eval['title']}》，正在解析课件")
        save_slide_alignment(keyframe_dir, recommended_eval["timeline"], len(keyframes))
        if persist_switch_fn is not None:
            try:
                persist_switch_fn(recommended_eval)
            except Exception:
                pass
        receipt = {
            "status": "verified",
            "verified_at": now_iso,
            "switched_from": primary["title"],
            "message": (
                f"已切换并视觉对齐推荐课件：{recommended_eval['title']}"
                f"（命中 {recommended_eval['matched_page_count']} 页 / {recommended_eval['matched_frames']} 帧）"
            ),
            "verified_files": [
                {
                    "title": recommended_eval["title"],
                    "material_path": recommended_eval.get("material_path", ""),
                    "local_path": recommended_eval["local_path"],
                    "matched_frames": recommended_eval["matched_frames"],
                    "matched_page_count": recommended_eval["matched_page_count"],
                    "matched_pages": recommended_eval["matched_pages"][:40],
                    "deck_pages": recommended_eval["deck_pages"],
                }
            ],
            "skipped_files": [
                {"title": ev["title"], "matched_frames": ev["matched_frames"]}
                for ev in mismatched_evals
            ],
            "recommended": None,
        }
        save_verify_receipt(keyframe_dir, receipt)
        return [Path(recommended_eval["local_path"]), *other_candidates], receipt

    if decision == "force_original":
        if stage:
            stage("已确认使用原课件，正在解析课件与板书")
        clear_slide_alignment(keyframe_dir)
        names = "、".join(ev["title"] for ev in mismatched_evals)
        receipt = {
            "status": "forced",
            "verified_at": now_iso,
            "force_include": True,
            "message": f"已按人工确认强制纳入参考课件：{names}（未投影上屏，仅作文本参考）。",
            "verified_files": [
                {
                    "title": ev["title"],
                    "local_path": ev["local_path"],
                    "matched_frames": ev["matched_frames"],
                    "matched_page_count": ev["matched_page_count"],
                }
                for ev in mismatched_evals
            ],
            "skipped_files": [],
            "recommended": recommended_meta,
        }
        save_verify_receipt(keyframe_dir, receipt)
        return [*[Path(ev["local_path"]) for ev in mismatched_evals], *other_candidates], receipt

    # Default (skip or 8s timeout): drop mismatched PDF so it never pollutes notes!
    if stage:
        stage("已跳过错配课件，正在识别板书与投影画面")
    clear_slide_alignment(keyframe_dir)
    if recommended_meta:
        msg = (
            f"原课件《{primary['title']}》与课堂画面未对齐（命中 {primary['matched_frames']} 帧），"
            f"已自动跳过以防污染笔记；本地视觉检测到《{recommended_meta['title']}》命中 "
            f"{recommended_meta['matched_frames']} 帧（{recommended_meta['matched_page_count']} 页），可一键改用并重新生成。"
        )
    else:
        msg = (
            f"原课件《{primary['title']}》与课堂画面未对齐（命中 {primary['matched_frames']} 帧），"
            "已自动跳过以防污染笔记；若该文件为非投影讲义，可在上方改选或手动强制纳入后重新生成。"
        )
    receipt = {
        "status": "mismatch_skipped",
        "verified_at": now_iso,
        "timed_out": timed_out,
        "message": msg,
        "verified_files": [],
        "skipped_files": [
            {"title": ev["title"], "local_path": ev["local_path"], "matched_frames": ev["matched_frames"]}
            for ev in mismatched_evals
        ],
        "recommended": recommended_meta,
    }
    save_verify_receipt(keyframe_dir, receipt)
    return other_candidates, receipt


def _scan_other_pdfs(
    scan_candidates_fn: Callable[[], list[dict[str, Any]]],
    *,
    exclude_paths: set[str],
    keyframes: list[dict[str, Any]],
    keyframe_dir: Path,
    course_dir: Path,
    duration: float | None,
    stage: Callable[[str], None] | None = None,
) -> dict[str, Any] | None:
    try:
        candidates = scan_candidates_fn() or []
    except Exception as exc:
        logger.warning("slide scan candidate fetch failed: %s", type(exc).__name__)
        return None
    valid_items: list[tuple[dict[str, Any], Path]] = []
    for item in candidates:
        if len(valid_items) >= MAX_SCAN_CANDIDATES:
            break
        raw_path = item.get("local_path")
        if not raw_path:
            continue
        pdf = Path(raw_path).resolve()
        if str(pdf) in exclude_paths or not pdf.is_file() or pdf.suffix.lower() != ".pdf":
            continue
        valid_items.append((item, pdf))
    best: dict[str, Any] | None = None
    total = len(valid_items)
    for checked, (item, pdf) in enumerate(valid_items, start=1):
        if stage:
            stage(f"比对课程课件与课堂画面（{checked}/{total} 份 PDF）")
        try:
            ev = evaluate_pdf_against_keyframes(
                pdf, keyframes, keyframe_dir, course_dir, duration=duration
            )
        except Exception:
            continue
        if not _is_plausible_match(ev):
            continue
        ev["material_path"] = str(item.get("material_path") or "")
        ev["material_title"] = str(item.get("material_title") or ev["title"])
        ev["material_index"] = item.get("material_index")
        if best is None or _deck_score(ev) > _deck_score(best):
            best = ev
    return best


__all__ = [
    "VERIFY_FILENAME",
    "MIN_VERIFIED_FRAMES",
    "DEFAULT_PAUSE_SECONDS",
    "get_active_prompt",
    "submit_decision",
    "load_verify_receipt",
    "save_verify_receipt",
    "save_slide_alignment",
    "clear_slide_alignment",
    "evaluate_pdf_against_keyframes",
    "verify_and_resolve_lesson_pdfs",
]
