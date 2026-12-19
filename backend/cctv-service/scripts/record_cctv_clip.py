"""Record exactly one public Taipei CCTV segment. Never reconnect automatically."""

import argparse
import json
import sys
import threading
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.config import clips_dir, duration, safe_id
from src.sources import LiveSegmentSource
from src.taipei_player import SourceError, StreamOpenFailed


def _duration(raw):
    try:
        return duration(int(raw))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "duration must be an integer in 1–150 seconds"
        ) from exc


def main(argv=None, *, root=None, source=LiveSegmentSource):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--camera-id", required=True, type=safe_id)
    parser.add_argument("--ccd-id", required=True, type=safe_id)
    parser.add_argument("--duration", required=True, type=_duration)
    args = parser.parse_args(argv)
    folder = (root or clips_dir()) / args.camera_id
    segment = source(args.ccd_id, args.duration)
    error = None
    writer = None
    capture_offsets_us = []
    capture_time_estimated = False
    try:
        for frame in segment.frames(threading.Event()):
            if writer is None:
                started = frame.wall_time.astimezone()
                sid = started.strftime("%Y%m%dT%H%M%S")
                folder.mkdir(exist_ok=True, parents=True)
                path = folder / f"{sid}.mp4"
                if path.exists() or path.with_suffix(".json").exists():
                    raise FileExistsError(f"refusing to overwrite {sid}")
                height, width = frame.bgr.shape[:2]
                fps = frame.fps
                writer = cv2.VideoWriter(
                    str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height)
                )
                if not writer.isOpened():
                    raise StreamOpenFailed("cannot open MP4 writer")
            # HLS decoders deliver packets in bursts. Limit both media length
            # and wall time; do not write frames beyond the requested period.
            if len(capture_offsets_us) < round(fps * args.duration):
                writer.write(frame.bgr)
                # Fixed-rate MP4 timestamps can compress a gappy HLS stream.
                # Keep the presentation clock for calibration, not replay labels.
                capture_offsets_us.append(round(frame.elapsed_s * 1_000_000))
                capture_time_estimated |= frame.estimated_time
        if not segment.completed or not capture_offsets_us:
            raise StreamOpenFailed("segment ended early")
    except (SourceError, OSError, cv2.error) as exc:
        error = exc if isinstance(exc, SourceError) else StreamOpenFailed(str(exc))
        print(error, file=sys.stderr)
    finally:
        if writer is not None:
            writer.release()
            if not capture_offsets_us:
                path.unlink(missing_ok=True)
    if capture_offsets_us:
        sidecar = {
            "camera_id": args.camera_id,
            "ccd_id": args.ccd_id,
            "session_id": sid,
            "started_at": started.isoformat(),
            "duration_s": min(len(capture_offsets_us) / fps, args.duration),
            "fps": fps,
            "width": width,
            "height": height,
            "truncated": error is not None,
            "capture_offsets_us": capture_offsets_us,
            "capture_time_estimated": capture_time_estimated,
        }
        if error:
            sidecar["reason"] = error.reason
        path.with_suffix(".json").write_text(
            json.dumps(sidecar, indent=2), encoding="utf-8"
        )
        print(path)
    return int(error is not None)


if __name__ == "__main__":
    sys.exit(main())
