"""Regression tests for expired QR/cookie sessions and stream error surfacing."""
from __future__ import annotations

import httpx
import pytest

from pku_sync import auth, discover, pipeline, recordings, sync
from pku_sync.config import Settings
from pku_sync.models import Course, Recording
from pku_sync.panel import recordings_api


def _mock_client(handler, base_url: str = auth.BB_BASE) -> httpx.Client:
    return httpx.Client(
        base_url=base_url,
        follow_redirects=True,
        transport=httpx.MockTransport(handler),
    )


def test_cookie_session_transport_raises_session_expired_on_login_redirect(monkeypatch):
    def fake_new_client(*args, **kwargs):
        return _mock_client(
            lambda req: httpx.Response(
                302,
                headers={"Location": "https://iaaa.pku.edu.cn/iaaa/oauth.jsp?appID=blackboard"},
            )
        )

    monkeypatch.setattr(auth, "new_client", fake_new_client)
    client = auth._build_cookie_session("JSESSIONID=expired; session_id=old", verify=False)
    try:
        with pytest.raises(auth.CampusSessionExpired) as caught:
            client.get("/webapps/portal/execute/tabs/tabAction?tab_tab_group_id=_1_1")
        assert "教学网登录状态已过期" in str(caught.value)
        assert "教学网连接" in str(caught.value)
    finally:
        client.close()


def test_cookie_session_transport_raises_session_expired_on_401(monkeypatch):
    def fake_new_client(*args, **kwargs):
        return _mock_client(lambda req: httpx.Response(401))

    monkeypatch.setattr(auth, "new_client", fake_new_client)
    client = auth._build_cookie_session("JSESSIONID=expired", verify=False)
    try:
        with pytest.raises(auth.CampusSessionExpired):
            client.get("/learn/api/public/v1/users/me/courses")
    finally:
        client.close()


def test_cookie_session_verify_true_keeps_explicit_verification_error(monkeypatch):
    def fake_new_client(*args, **kwargs):
        return _mock_client(
            lambda req: httpx.Response(
                200,
                text='<form><input name="user_id"><input name="password"></form>',
                request=req,
            )
        )

    monkeypatch.setattr(auth, "new_client", fake_new_client)
    with pytest.raises(auth.CampusLoginRejected) as caught:
        auth._build_cookie_session("JSESSIONID=bad", verify=True)
    assert "教学网浏览器 Cookie 无效或已过期" in str(caught.value)


def test_discover_courses_raises_session_expired_instead_of_empty():
    def handler(req: httpx.Request) -> httpx.Response:
        if "/learn/api/" in req.url.path:
            return httpx.Response(401, request=req)
        return httpx.Response(
            200,
            text='<html><form><input name="user_id"><input name="password"></form></html>',
            request=req,
        )

    with _mock_client(handler) as client:
        with pytest.raises(auth.CampusSessionExpired) as caught:
            discover.discover_courses(client)
        assert "教学网登录状态已过期" in str(caught.value)


def test_discover_courses_falls_back_to_portal_when_rest_401_but_portal_valid():
    def handler(req: httpx.Request) -> httpx.Response:
        if "/learn/api/" in req.url.path:
            return httpx.Response(401, request=req)
        return httpx.Response(
            200,
            text='<a href="/webapps/blackboard/execute/launcher?course_id=_12345_1">测试课程</a>',
            request=req,
        )

    with _mock_client(handler) as client:
        courses = discover.discover_courses(client)
    assert [c.course_id for c in courses] == ["_12345_1"]


def test_recordings_and_resolve_media_detect_login_redirect():
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "iaaa.pku.edu.cn":
            return httpx.Response(200, text="<html>IAAA Login</html>", request=req)
        return httpx.Response(
            302,
            headers={"Location": "https://iaaa.pku.edu.cn/iaaa/oauth.jsp"},
            request=req,
        )

    with _mock_client(handler) as client:
        with pytest.raises(auth.CampusSessionExpired):
            recordings.list_recordings(client, "_12345_1")

        rec = Recording(
            course_id="_12345_1",
            title="第10节课",
            play_url="playVideo.action?token=abc",
        )
        with pytest.raises(auth.CampusSessionExpired):
            recordings.resolve_media(client, rec)


def test_resolve_job_media_propagates_session_expired(tmp_path):
    rec = Recording(
        course_id="_12345_1",
        title="第10节课",
        play_url="playVideo.action?token=abc",
    )
    job = pipeline.RecordingJob(
        course_name="测试课程",
        course_dir=tmp_path / "course",
        recording=rec,
    )

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text='<html><form><input name="user_id"><input name="password"></form></html>',
            request=req,
        )

    with _mock_client(handler) as client:
        with pytest.raises(auth.CampusSessionExpired):
            pipeline._resolve_job_media(client, job)


def test_sync_step_propagates_session_expired():
    report = sync.SyncReport(course=Course(course_id="_12345_1", name="测试课程"))
    with pytest.raises(auth.CampusSessionExpired):
        sync._step(
            report,
            "recordings",
            lambda: (_ for _ in ()).throw(
                auth.CampusSessionExpired(auth.EXPIRED_COOKIE_SESSION_MESSAGE)
            ),
        )


def test_format_stream_open_error_preserves_sanitized_reason():
    fmt = recordings_api._format_stream_open_error
    assert "暂未开放" in fmt("no playback URL in session metadata")
    assert "重新登录" in fmt("HTTP 401")
    assert "HTTP 404" in fmt("HTTP 404")
    assert "录播服务器暂时异常" in fmt("HTTP 502")
    msg = fmt("无法获取录像播放地址：刷新课程目录后仍未找到该讲次 https://secret.example/a?token=xyz")
    assert "刷新课程目录后仍未找到该讲次" in msg
    assert "https://secret.example" not in msg
    assert "token=xyz" not in msg
    assert "网络连接" in fmt("ReadTimeout: timed out")


def test_run_action_surfaces_campus_session_expired(tmp_path):
    settings = Settings(_env_file=None, data_dir=tmp_path)
    manager = recordings_api.RecordingWorkManager(settings, startup_cleanup=False)
    manager._work = recordings_api.Work(kind="process", stage="转写并生成笔记")

    def boom() -> str:
        raise auth.CampusSessionExpired(auth.EXPIRED_COOKIE_SESSION_MESSAGE)

    manager._run_action(boom)
    assert manager._work.state == "failed"
    assert manager._work.error == auth.EXPIRED_COOKIE_SESSION_MESSAGE
    assert "请检查网络连接" not in manager._work.error


def test_background_sync_surfaces_campus_session_expired(tmp_path, monkeypatch):
    import time

    settings = Settings(
        _env_file=None,
        data_dir=tmp_path,
        pku_username="cookie-session",
        pku_password=auth.COOKIE_AUTH_SENTINEL,
        pku_bb_cookie="JSESSIONID=expired",
    )
    manager = recordings_api.RecordingWorkManager(settings, startup_cleanup=False)

    def fake_background_ids(stage):
        raise auth.CampusSessionExpired(auth.EXPIRED_COOKIE_SESSION_MESSAGE)

    monkeypatch.setattr(manager, "_background_course_ids", fake_background_ids)
    manager.start_background_sync()
    deadline = time.monotonic() + 5
    snap = manager.background_state()
    while snap["state"] == "running" and time.monotonic() < deadline:
        time.sleep(0.01)
        snap = manager.background_state()
    assert snap["state"] == "failed"
    assert snap["error"] == auth.EXPIRED_COOKIE_SESSION_MESSAGE
    assert "课程列表为空" not in snap["error"]


def test_background_sync_stops_immediately_on_mid_run_session_expired(tmp_path, monkeypatch):
    import time

    settings = Settings(
        _env_file=None,
        data_dir=tmp_path,
        pku_username="cookie-session",
        pku_password=auth.COOKIE_AUTH_SENTINEL,
        pku_bb_cookie="JSESSIONID=expired",
    )
    manager = recordings_api.RecordingWorkManager(settings, startup_cleanup=False)
    monkeypatch.setattr(manager, "_background_course_ids", lambda stage: ["c1", "c2"])
    calls = []

    def fake_run_course(cid):
        calls.append(cid)
        raise auth.CampusSessionExpired(auth.EXPIRED_COOKIE_SESSION_MESSAGE)

    monkeypatch.setattr(manager, "_run_background_course", fake_run_course)
    manager.start_background_sync()
    deadline = time.monotonic() + 5
    snap = manager.background_state()
    while snap["state"] == "running" and time.monotonic() < deadline:
        time.sleep(0.01)
        snap = manager.background_state()
    assert calls == ["c1"]
    assert snap["state"] == "failed"
    assert snap["error"] == auth.EXPIRED_COOKIE_SESSION_MESSAGE
