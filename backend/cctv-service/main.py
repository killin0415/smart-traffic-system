"""Local camera controls and de-identified snapshots."""

import logging
import os
from contextlib import asynccontextmanager
from typing import Annotated

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from src.classifier import Classifier
from src.config import CAMERAS, LABELS, MODEL, SessionId, load_cameras
from src.pipeline import CameraWorker, ModelUnavailable

logger = logging.getLogger(__name__)


class ReplayBody(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    session_ids: list[SessionId] = Field(min_length=1)


class LiveBody(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    duration_s: int = Field(ge=1, le=150)


def create_app(
    *,
    cameras_path=CAMERAS,
    model_path=MODEL,
    classifier=None,
    root=None,
    labels_path=LABELS,
    worker_factory=CameraWorker,
):
    @asynccontextmanager
    async def lifespan(app):
        cameras = load_cameras(cameras_path)
        model = classifier if classifier is not None else Classifier(model_path)
        app.state.model_loaded = model.model_loaded
        workers = app.state.workers = {
            c.camera_id: worker_factory(c, model, root=root, labels_path=labels_path)
            for c in cameras
        }
        mode = os.getenv("CCTV_MODE", "replay")
        if mode not in {"idle", "replay"}:
            raise ValueError("CCTV_MODE must be idle or replay")
        try:
            if mode == "replay" and model.model_loaded:
                for camera in cameras:
                    try:
                        workers[camera.camera_id].replay(camera.replay_clips)
                    except (FileNotFoundError, ValueError) as exc:
                        logger.warning("%s remains idle: %s", camera.camera_id, exc)
            yield
        finally:
            for worker in workers.values():
                worker.stop()

    app = FastAPI(title="cctv-service", lifespan=lifespan)
    no_store = {"Cache-Control": "no-store"}

    def worker(camera_id):
        if camera_id not in app.state.workers:
            raise HTTPException(404, "unknown camera", headers=no_store)
        return app.state.workers[camera_id]

    def start(command, arg):
        try:
            return command(arg)
        except ModelUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/health")
    def health():
        return {
            "status": "healthy",
            "service": app.title,
            "model_loaded": app.state.model_loaded,
            "cameras": len(app.state.workers),
        }

    @app.get("/cameras")
    def cameras():
        return [w.status() for w in app.state.workers.values()]

    @app.get("/cameras/{camera_id}/snapshot.jpg")
    def snapshot(
        camera_id: str,
        observed_at: Annotated[str | None, Query(alias="observedAt")] = None,
    ):
        image = worker(camera_id).snapshots.get(observed_at)
        if image is None:
            raise HTTPException(404, "snapshot unavailable", headers=no_store)
        return Response(image, media_type="image/jpeg", headers=no_store)

    @app.post("/cameras/{camera_id}/replay")
    def replay(camera_id: str, body: ReplayBody):
        return start(worker(camera_id).replay, body.session_ids)

    @app.post("/cameras/{camera_id}/live-segment", status_code=202)
    def live(camera_id: str, body: LiveBody):
        return start(worker(camera_id).live, body.duration_s)

    @app.post("/cameras/{camera_id}/stop")
    def stop(camera_id: str):
        return worker(camera_id).stop()

    return app


app = create_app()


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8010)
