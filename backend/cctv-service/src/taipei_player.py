"""Single-use public Taipei player handshake, shared by recording and live mode."""

import logging
import threading
from urllib.parse import urljoin, urlsplit

import httpx

from src.config import safe_id

HOST = "https://hls.bote.gov.taipei"
PAGE = HOST + "/live/index.html"
logger = logging.getLogger(__name__)


class SourceError(Exception):
    reason = "stream_open_failed"

    def __str__(self):
        detail = super().__str__()
        return f"{self.reason}: {detail}" if detail else self.reason


class CameraNotResponding(SourceError):
    reason = "camera_not_responding"


class RateLimited(SourceError):
    reason = "rate_limited"


class PollTimeout(SourceError):
    reason = "poll_timeout"


class StreamOpenFailed(SourceError):
    reason = "stream_open_failed"


class FrameTimeout(SourceError):
    reason = "frame_timeout"


class Stopped(SourceError):
    reason = "stopped"


def stream_url(ccd_id: str, *, stop=None, wait=None, transport=None) -> str:
    """Poll at most 30 times. Only these three HTTP APIs can signal rate limits."""
    safe_id(ccd_id)
    stop = stop or threading.Event()
    wait = wait or stop.wait

    def request(path, payload=None):
        if stop.is_set():
            raise Stopped()
        if payload is None:
            response = client.get(HOST + path)
        else:
            response = client.post(HOST + path, json=payload)
        if response.status_code == 429:
            raise RateLimited()
        return response.raise_for_status().json()

    try:
        with httpx.Client(timeout=20, transport=transport) as client:
            camera = request(f"/live/_api/camera/by-ccd/{ccd_id}")
            if (
                not isinstance(camera, dict)
                or not isinstance(camera.get("state"), str)
                or not camera["state"]
            ):
                raise StreamOpenFailed("invalid camera metadata")
            if camera["state"] != "Responding":
                raise CameraNotResponding(camera["state"])
            if not all(
                isinstance(camera.get(k), str) and camera[k].strip()
                for k in ("fqid", "name")
            ):
                raise StreamOpenFailed("invalid camera metadata")
            if camera["fqid"] == "unKnown":
                raise StreamOpenFailed("unknown camera")
            init = request(
                "/api/initVideoWithIP",
                {"fqid": camera["fqid"], "ccd_id": ccd_id, "name": camera["name"]},
            )
            if not isinstance(init, list) or not init or not init[0]:
                raise StreamOpenFailed("invalid initialization")
            for _ in range(30):
                if wait(2) or stop.is_set():
                    raise Stopped()
                info = request("/api/checkVideoStatus", {"ccd_id": ccd_id})
                if (
                    not isinstance(info, dict)
                    or not isinstance(info.get("status"), str)
                    or not info["status"]
                ):
                    raise StreamOpenFailed("invalid status")
                if info["status"] == "ready":
                    path = info.get("path")
                    if not isinstance(path, str) or not path.strip():
                        raise StreamOpenFailed("missing HLS path")
                    url = urljoin(PAGE, path)
                    parts = urlsplit(url)
                    if parts.scheme not in {"http", "https"} or not parts.hostname:
                        raise StreamOpenFailed("invalid HLS path")
                    logger.info(
                        "ccd=%s ready; HLS path is %s",
                        ccd_id,
                        "absolute" if urlsplit(path).scheme else "relative",
                    )
                    return url
            raise PollTimeout()
    except httpx.HTTPStatusError as exc:
        raise StreamOpenFailed(
            f"{exc.request.url.path}: HTTP {exc.response.status_code}"
        ) from exc
    except (httpx.HTTPError, ValueError) as exc:
        # Avoid exposing signed HLS URLs in logs or in the control API.
        raise StreamOpenFailed(type(exc).__name__) from exc
