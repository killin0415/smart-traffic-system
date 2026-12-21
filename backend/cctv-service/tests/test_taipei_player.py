import json
import threading

import httpx
import pytest

from src.taipei_player import (
    CameraNotResponding,
    PollTimeout,
    RateLimited,
    Stopped,
    StreamOpenFailed,
    stream_url,
)

CAM = {"name": "路口", "fqid": "test", "state": "Responding"}
INIT = [{"status": "ok"}]
WAIT = {"status": "processing"}
READY = {"status": "ready", "path": "https://hls.bote.gov.taipei/a/index.m3u8"}


def play(responses, calls, sleeps=None, stop=None):
    def respond(req):
        assert all(0 < s <= 30 for s in req.extensions["timeout"].values())
        body = json.loads(req.content) if req.content else None
        calls.append((req.method, req.url.path, body))
        result = responses[len(calls) - 1]
        if isinstance(result, Exception):
            raise result
        if isinstance(result, int):
            return httpx.Response(result)
        return httpx.Response(200, json=result)

    return stream_url(
        "001",
        transport=httpx.MockTransport(respond),
        wait=sleeps.append if sleeps is not None else lambda _: False,
        stop=stop,
    )


@pytest.mark.parametrize(
    "path,expected",
    [
        (READY["path"], READY["path"]),
        ("/hls/index.m3u8", "https://hls.bote.gov.taipei/hls/index.m3u8"),
        ("hls/index.m3u8", "https://hls.bote.gov.taipei/live/hls/index.m3u8"),
    ],
)
def test_ready_on_third_poll(path, expected):
    calls, sleeps = [], []
    assert (
        play([CAM, INIT, WAIT, WAIT, {**READY, "path": path}], calls, sleeps)
        == expected
    )
    assert (
        calls
        == [
            ("GET", "/live/_api/camera/by-ccd/001", None),
            (
                "POST",
                "/api/initVideoWithIP",
                {"fqid": "test", "ccd_id": "001", "name": "路口"},
            ),
        ]
        + [("POST", "/api/checkVideoStatus", {"ccd_id": "001"})] * 3
    )
    assert sleeps == [2, 2, 2]


@pytest.mark.parametrize("step", [0, 1, 2])
@pytest.mark.parametrize(
    ("bad", "error"),
    [
        (429, RateLimited),
        (500, StreamOpenFailed),
        (302, StreamOpenFailed),
        (httpx.ReadTimeout("timeout"), StreamOpenFailed),
        ({}, StreamOpenFailed),
        ([], StreamOpenFailed),
        ("bad", StreamOpenFailed),
    ],
)
def test_fails_without_retry(step, bad, error):
    calls = []
    with pytest.raises(error):
        play([CAM, INIT][:step] + [bad], calls)
    assert len(calls) == step + 1


@pytest.mark.parametrize("path", [None, "", "  ", "file:///local.mp4", 42])
def test_no_unusable_ready_url(path):
    with pytest.raises(StreamOpenFailed):
        play([CAM, INIT, {**READY, "path": path}], [])


def test_inactive_includes_actual_state():
    with pytest.raises(CameraNotResponding, match="cancel"):
        play([{**CAM, "state": "cancel"}], [])


def test_limit_and_no_retry():
    calls = []
    with pytest.raises(PollTimeout):
        play([CAM, INIT] + [WAIT] * 30, calls)
    assert len(calls) == 32


def test_stop_prevents_even_the_first_request():
    stop = threading.Event()
    stop.set()
    with pytest.raises(Stopped):
        play([], [], stop=stop)
