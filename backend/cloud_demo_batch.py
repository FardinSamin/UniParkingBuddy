"""Run one real headless YOLO processing pass per selected demo camera.

Intended for an operator-triggered GitHub Actions job, not scheduled,
24/7 monitoring. Never fabricates occupancy states from static diagrams.
"""
import argparse
import os
from datetime import datetime, timezone
from pathlib import Path

from .cloud_snapshot import CloudSnapshotRepository
from .occupancy_writer import CAMERA_LOTS, initialize_lots
from .parking_config import load_config
from .yolo_detection import detect_boxes, detector_settings
from .space_matching import (
    MATCHING_MODES, OccupancySmoother, match_detections, build_space_statuses,
)

ROOT = Path(__file__).resolve().parent.parent
SOURCES = {
    "camera_1": "footage/stockvidsample2.mp4",
    "camera_2": "footage/parkinglotfootage1_1.mp4",
    "camera_3": "footage/parkinglot3.mp4",
}


def create_camera_configurations():
    return {
        camera: {"config": load_config(ROOT / "configs" / f"{camera}.json")}
        for camera in CAMERA_LOTS
    }


def initialize_cloud_demo(repository, cameras):
    """Use the approved tables, register configurations, add only demo metadata.

    No drop/truncate/reset. The supplemental table has a separate schema file
    so the approved original four-table DB model remains unchanged.
    """
    import psycopg

    with psycopg.connect(repository.dsn, connect_timeout=8) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('public.parking_lot')")
            if cur.fetchone()[0] is None:
                raise RuntimeError("Apply backend/schema.sql to your private Neon DB first")
    initialize_lots(repository, cameras)
    with psycopg.connect(repository.dsn, connect_timeout=8) as conn:
        with conn.cursor() as cur:
            cur.execute((ROOT / "backend" / "cloud_schema.sql").read_text(encoding="utf-8"))


def run_batch(*, cameras=None, frame_index=0, database_url=None):
    """Process real frames; only publish verified YOLO results to Postgres."""
    if type(frame_index) is not int or frame_index < 0:
        raise ValueError("frame_index must be a nonnegative integer")
    chosen = cameras or tuple(CAMERA_LOTS)
    if not chosen or any(camera not in CAMERA_LOTS for camera in chosen):
        raise ValueError("Unknown demo camera")

    dsn = database_url or os.environ.get("DATABASE_URL")
    if not dsn:
        raise RuntimeError("DATABASE_URL is not configured in the operator environment")

    settings_override = os.environ.get("PARKING_MATCHING")
    if settings_override is not None and settings_override not in MATCHING_MODES:
        raise ValueError("Invalid PARKING_MATCHING override")

    import cv2
    import numpy as np
    from ultralytics import YOLO

    repository = CloudSnapshotRepository(dsn)
    configured = create_camera_configurations()
    initialize_cloud_demo(repository, configured)

    loaded_models = {}
    for camera in chosen:
        path = ROOT / SOURCES[camera]
        capture = cv2.VideoCapture(str(path))
        if not capture.isOpened():
            raise RuntimeError(f"Cannot open prerecorded input for {camera}")
        try:
            capture.set(cv2.CAP_PROP_POS_FRAMES, frame_index)
            ok, frame = capture.read()
        finally:
            capture.release()
        if not ok:
            raise RuntimeError(f"No decodable frame {frame_index} for {camera}")

        weights = detector_settings(camera)["weights"]
        if weights not in loaded_models:
            loaded_models[weights] = YOLO(str(ROOT / weights))
        boxes = detect_boxes(loaded_models[weights], frame, camera, device="cpu")
        spaces = configured[camera]["config"]["spaces"]
        contours = [np.array(s["points"], dtype=np.int32).reshape((-1, 1, 2))
                    for s in spaces]
        mode = settings_override or detector_settings(camera)["matching"]
        matches, occupied = match_detections(boxes, contours, camera=camera, mode=mode)
        if mode == "overlap":
            smoother = OccupancySmoother(len(contours))
            occupied = smoother.update(occupied)

        in_spaces = sum(matched is not None for matched in matches)
        outside_spaces = len(matches) - in_spaces
        statuses = build_space_statuses(spaces, occupied)
        at = datetime.now(timezone.utc)
        repository.save_camera_inference(
            camera, statuses, len(boxes), in_spaces, outside_spaces, at,
        )
        lot, _ = CAMERA_LOTS[camera]
        # Never print credentials, plates, video, or individual identities.
        print(
            f"{lot}: {len(spaces)} configured, "
            f"{sum(occupied)} occupied by matching, "
            f"{in_spaces} matched detections, "
            f"{outside_spaces} unassigned detections; "
            "saved to hosted demo database."
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--camera", choices=tuple(CAMERA_LOTS), action="append",
        help="Selected camera (repeat). Defaults to all three."
    )
    parser.add_argument(
        "--frame", type=int, default=0, help="0-based prerecorded video frame index"
    )
    args = parser.parse_args()
    run_batch(cameras=args.camera, frame_index=args.frame)


if __name__ == "__main__":
    main()
