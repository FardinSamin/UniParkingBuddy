"""Read-only hosted FastAPI facade: no camera windows, video, or YOLO imports."""
import os
from pathlib import Path
from threading import Lock

from .parking_config import load_config
from .occupancy_repository import OccupancyRepository
from .occupancy_writer import CAMERA_LOTS
from .status_api import create_status_app
from .cloud_snapshot import CloudSnapshotRepository

ROOT = Path(__file__).resolve().parent.parent


def make_cloud_app():
    cameras = {
        name: {"config": load_config(ROOT / "configs" / f"{name}.json")}
        for name in CAMERA_LOTS
    }
    dsn = os.environ.get("DATABASE_URL")
    repo = CloudSnapshotRepository(dsn) if dsn else None

    def current(camera):
        if repo is None or camera not in cameras:
            return None
        return repo.fresh_camera_status(
            camera, cameras[camera]["config"]["spaces"],
        )

    app = create_status_app(
        cameras, {}, Lock(), persistence=repo, current_provider=current,
    )

    @app.get("/api/health")
    def health():
        # This does not claim a database connection, worker, or live video exists.
        return {"service": "UniParkingBuddy", "api": "ready", "database_configured": bool(dsn)}

    return app


app = make_cloud_app()
