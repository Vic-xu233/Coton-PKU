"""Regression tests for cross-semester study data preservation and selective course deletion."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from pku_sync.config import Settings
from pku_sync.models import Course
from pku_sync.panel.connection import build_fake_connection_service
from pku_sync.panel.recordings_api import (
    RecordingWorkManager,
    _catalog_sync_status,
    _local_course_ids_on_disk,
    _write_catalog_diff,
)
from pku_sync.panel.webapi import create_app


def _seed_course(
    root: Path,
    course_id: str,
    title: str,
    *,
    term: str,
    dir_name: str,
    notes_count: int = 0,
) -> Path:
    cdir = root / dir_name
    cdir.mkdir(parents=True, exist_ok=True)
    (cdir / "course.json").write_text(
        json.dumps(
            {
                "course_id": course_id,
                "name": title,
                "code": f"{term}-code-{course_id}",
                "term": term,
                "snapshot_complete": True,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    for i in range(notes_count):
        rec_dir = cdir / "recordings" / f"2026-09-{i + 1:02d}_第{i + 1}讲"
        rec_dir.mkdir(parents=True, exist_ok=True)
        (rec_dir / "notes.md").write_text(f"# 第{i + 1}讲笔记\n\n重要复习资料", encoding="utf-8")
    return cdir


def test_background_sync_discovery_preserves_previous_semester_courses(tmp_path, monkeypatch):
    """When a new semester starts, sync discovery must NEVER delete previous-semester courses."""
    old_math = _seed_course(
        tmp_path,
        "_old_math_1",
        "高等数学(25-26学年第2学期)",
        term="25-26学年第2学期",
        dir_name="高等数学_25-26学年第2学期",
        notes_count=2,
    )
    old_pe = _seed_course(
        tmp_path,
        "_old_pe_1",
        "体育(25-26学年第2学期)",
        term="25-26学年第2学期",
        dir_name="体育_25-26学年第2学期",
        notes_count=1,
    )
    new_cs = _seed_course(
        tmp_path,
        "_new_cs_1",
        "数据结构(26-27学年第1学期)",
        term="26-27学年第1学期",
        dir_name="数据结构_26-27学年第1学期",
        notes_count=0,
    )

    new_course_obj = Course(
        course_id="_new_cs_1",
        name="数据结构(26-27学年第1学期)",
        code="26271-001",
        term="26-27学年第1学期",
    )

    monkeypatch.setattr(
        "pku_sync.auth.get_session",
        lambda **kwargs: SimpleNamespace(close=lambda: None),
    )
    monkeypatch.setattr("pku_sync.discover.discover_courses", lambda client: [new_course_obj])
    monkeypatch.setattr("pku_sync.discover.select_courses", lambda courses, settings: list(courses))

    settings = Settings(
        _env_file=None,
        data_dir=tmp_path,
        pku_username="2400000001",
        pku_password="secret",
    )
    manager = RecordingWorkManager(settings)
    ids = manager._background_course_ids(lambda _stage: None)

    assert ids == ["_new_cs_1"]
    acct_root = Path(settings.data_dir)
    migrated_math = acct_root / old_math.name
    migrated_pe = acct_root / old_pe.name
    migrated_cs = acct_root / new_cs.name
    assert migrated_math.is_dir(), "Previous semester course folder must NOT be deleted on sync"
    assert (migrated_math / "recordings" / "2026-09-01_第1讲" / "notes.md").is_file()
    assert migrated_pe.is_dir(), "Second previous semester course folder must NOT be deleted on sync"
    assert migrated_cs.is_dir()

    diff = json.loads((acct_root / "portal-catalog-diff.json").read_text("utf-8"))
    assert diff["out_of_sync"] is True
    assert set(diff["stale_course_ids"]) == {"_old_math_1", "_old_pe_1"}


def test_selective_per_course_deletion_and_enhanced_protection(tmp_path):
    """API requires explicit confirmation, blocks deleting active courses, and supports deleting one course."""
    old_math = _seed_course(
        tmp_path,
        "_old_math_1",
        "高等数学(25-26学年第2学期)",
        term="25-26学年第2学期",
        dir_name="高等数学_25-26学年第2学期",
        notes_count=2,
    )
    old_pe = _seed_course(
        tmp_path,
        "_old_pe_1",
        "体育(25-26学年第2学期)",
        term="25-26学年第2学期",
        dir_name="体育_25-26学年第2学期",
        notes_count=1,
    )
    new_cs = _seed_course(
        tmp_path,
        "_new_cs_1",
        "数据结构(26-27学年第1学期)",
        term="26-27学年第1学期",
        dir_name="数据结构_26-27学年第1学期",
        notes_count=1,
    )
    _write_catalog_diff(
        tmp_path,
        out_of_sync=True,
        reason="courses_changed",
        stale_course_ids=["_old_math_1", "_old_pe_1"],
    )
    (tmp_path / "portal-read-status.json").write_text(
        json.dumps(
            {
                "complete": True,
                "reason": "complete",
                "courses": {"_new_cs_1": {"complete": True}},
            }
        ),
        encoding="utf-8",
    )

    settings = Settings(_env_file=None, data_dir=tmp_path)
    app = create_app(settings=settings, connection_service=build_fake_connection_service())
    client = TestClient(app)

    # 1. Verify stale course metadata includes term and notes_count
    courses_res = client.get("/api/campus/courses")
    assert courses_res.status_code == 200
    stale_by_id = {row["id"]: row for row in courses_res.json()["stale_courses"]}
    assert stale_by_id["_old_math_1"]["notes_count"] == 2
    assert stale_by_id["_old_math_1"]["term"] == "25-26学年第2学期"
    assert stale_by_id["_old_pe_1"]["notes_count"] == 1

    # 2. Bare POST without confirmation must fail with 400 and delete nothing
    r_no_confirm = client.post("/api/campus/prune-stale-courses")
    assert r_no_confirm.status_code == 400
    assert _local_course_ids_on_disk(tmp_path) == {"_old_math_1", "_old_pe_1", "_new_cs_1"}

    # 3. confirm=false must fail with 400
    r_false = client.post(
        "/api/campus/prune-stale-courses",
        json={"course_ids": ["_old_pe_1"], "confirm": False},
    )
    assert r_false.status_code == 400
    assert old_pe.is_dir()

    # 4. Attempting to delete an active current-semester course must be blocked by default
    r_active = client.post(
        "/api/campus/prune-stale-courses",
        json={"course_ids": ["_new_cs_1"], "confirm": True},
    )
    assert r_active.status_code == 400
    assert new_cs.is_dir()

    # 5. Selective deletion of ONE specified stale course preserves the other stale course and active course
    r_one = client.post(
        "/api/campus/prune-stale-courses",
        json={"course_ids": ["_old_pe_1"], "confirm": True},
    )
    assert r_one.status_code == 200
    body_one = r_one.json()
    assert body_one["removed"] == 1
    assert body_one["removed_ids"] == ["_old_pe_1"]
    assert not old_pe.exists()
    assert old_math.is_dir(), "Unselected previous-semester course must stay intact"
    assert (old_math / "recordings" / "2026-09-01_第1讲" / "notes.md").is_file()
    assert new_cs.is_dir()

    # portal-catalog-diff.json should still track the remaining unselected stale course
    diff_after_one = json.loads((tmp_path / "portal-catalog-diff.json").read_text("utf-8"))
    assert diff_after_one["stale_course_ids"] == ["_old_math_1"]

    # 6. Explicit bulk delete clears remaining stale course while preserving active current-semester course
    r_all = client.post(
        "/api/campus/prune-stale-courses",
        json={"delete_all_stale": True, "confirm": True},
    )
    assert r_all.status_code == 200
    assert r_all.json()["removed"] == 1
    assert r_all.json()["removed_ids"] == ["_old_math_1"]
    assert not old_math.exists()
    assert new_cs.is_dir()
    assert not (tmp_path / "portal-catalog-diff.json").exists()
