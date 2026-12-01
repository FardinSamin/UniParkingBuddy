"""Real end-to-end cloud snapshot test in disposable Postgres only.

Never connects to the user's actual Neon database. Never drops real data.
"""
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Lock
import unittest

import psycopg
from fastapi.testclient import TestClient

from backend.cloud_snapshot import CloudSnapshotRepository
from backend.occupancy_repository import SCHEMA_PATH
from backend.status_api import create_status_app


ROOT = Path(__file__).resolve().parents[2]
CONFIG = {
    "version": 1,
    "next_space_id": 8,
    "spaces": [
        {"id": 2, "points": [[0, 0], [10, 0], [10, 10], [0, 10]]},
        {"id": 7, "points": [[20, 0], [30, 0], [30, 10], [20, 10]]},
    ],
}


class HostedSnapshotDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ.get("TEST_DATABASE_URL")
        if not cls.dsn:
            raise unittest.SkipTest("No disposable TEST_DATABASE_URL set")
        with psycopg.connect(cls.dsn) as conn:
            name = conn.execute("SELECT current_database()").fetchone()[0]
            if name != "uniparkingbuddy_test":
                raise RuntimeError("Refusing database tests outside the disposable test DB")
            if conn.execute("SELECT to_regclass('public.parking_lot')").fetchone()[0] is None:
                conn.execute(SCHEMA_PATH.read_text(encoding="utf-8"))
            conn.execute((ROOT / "backend/cloud_schema.sql").read_text(encoding="utf-8"))
        cls.repo = CloudSnapshotRepository(cls.dsn)

    def setUp(self):
        with psycopg.connect(self.dsn) as conn:
            conn.execute(
                "TRUNCATE camera_detection_snapshot, occupancy_record, "
                "parking_space_region, parking_space, parking_lot RESTART IDENTITY"
            )
        self.repo.register_lot_configuration("lot1", "Lot 1", CONFIG)
        self.observed = datetime.now(timezone.utc)
        self.expected_statuses = [{"id": 2, "open": True}, {"id": 7, "open": False}]

    def publish(self):
        self.repo.save_camera_inference(
            "camera_1", self.expected_statuses, 2, 1, 1, self.observed
        )

    def test_persisted_inference_reappears_with_exact_counts_via_fastapi(self):
        self.publish()
        provider = lambda camera: self.repo.fresh_camera_status(camera, CONFIG["spaces"])
        cameras = {"camera_1": {"config": CONFIG}}
        client = TestClient(create_status_app(
            cameras, {}, Lock(), persistence=self.repo, current_provider=provider,
        ))
        status = client.get("/api/status/camera_1")
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.json()["cars_detected"], 2)
        self.assertEqual(status.json()["vehicles_outside_spaces"], 1)
        self.assertEqual(status.json()["parking_spaces"], [
            {"id": 2, "occupied": False},
            {"id": 7, "occupied": True},
        ])
        self.assertEqual(status.json()["observed_at"], self.observed.isoformat())
        lot = client.get("/api/lots").json()["lots"][0]
        self.assertTrue(lot["has_current_data"])
        self.assertEqual(lot["available_spaces"], 1)
        self.assertEqual(lot["occupied_spaces"], 1)
        self.assertEqual(len(self.repo.space_history("lot1", "7")), 1)
        self.assertEqual(client.get("/api/trends/lot1").status_code, 200)

    def test_stale_processed_frame_never_serves_as_current(self):
        self.publish()
        later = self.observed + timedelta(minutes=40)
        self.assertIsNone(self.repo.fresh_camera_status(
            "camera_1", CONFIG["spaces"], now=later, max_age_seconds=1800,
        ))

    def test_incomplete_or_mismatched_snapshot_is_unavailable(self):
        self.publish()
        with psycopg.connect(self.dsn) as conn:
            conn.execute(
                "UPDATE parking_space SET current_status_at = current_status_at "
                "- INTERVAL '1 minute' WHERE lot_id = 'lot1' AND space_id = '7'"
            )
        self.assertIsNone(self.repo.fresh_camera_status("camera_1", CONFIG["spaces"]))

    def test_history_without_camera_metadata_is_not_current_availability(self):
        self.repo.record_observations("lot1", [
            {"space_id": "2", "status": "AVAILABLE"},
            {"space_id": "7", "status": "OCCUPIED"},
        ], self.observed)
        self.assertIsNone(self.repo.fresh_camera_status("camera_1", CONFIG["spaces"]))
