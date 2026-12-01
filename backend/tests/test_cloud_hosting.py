"""Cloud API tests must remain independent of Neon, YOLO, and network."""
import os
from datetime import datetime, timedelta, timezone
from threading import Lock
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.cloud_api import make_cloud_app
from backend.cloud_snapshot import CloudSnapshotRepository, snapshot_max_age_seconds
from backend.status_api import create_status_app


class CloudApiTests(TestCase):
    def test_cloud_app_configurations_without_neon_are_safe(self):
        with patch.dict(os.environ, {"DATABASE_URL": ""}):
            app = make_cloud_app()
        client = TestClient(app)
        self.assertEqual(client.get("/api/health").status_code, 200)
        self.assertFalse(client.get("/api/health").json()["database_configured"])
        lots = client.get("/api/lots")
        self.assertEqual(lots.status_code, 200)
        self.assertEqual([x["total_spaces"] for x in lots.json()["lots"]], [139, 57, 69])
        self.assertTrue(all(not x["has_current_data"] for x in lots.json()["lots"]))
        self.assertEqual(client.get("/api/status/camera_1").status_code, 503)
        self.assertEqual(client.get("/api/trends/lot1").status_code, 503)

    def test_cloud_provider_returns_exact_counts_and_observation_time(self):
        observed = datetime.now(timezone.utc).isoformat()
        expected = {
            "cars": 2, "in_space_vehicles": 1, "outside_space_vehicles": 1,
            "observed_at": observed,
            "spaces": [{"id": 1, "open": True}, {"id": 2, "open": False}],
        }
        capture = {"camera_1": {"config": {"spaces": [{"id": 1}, {"id": 2}]}}}
        app = create_status_app(
            capture, {}, Lock(), current_provider=lambda camera: expected,
        )
        client = TestClient(app)
        status = client.get("/api/status/camera_1")
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.json()["cars_detected"], 2)
        self.assertEqual(status.json()["observed_at"], observed)
        self.assertEqual(status.json()["parking_spaces"], [
            {"id": 1, "occupied": False}, {"id": 2, "occupied": True},
        ])
        lot = client.get("/api/lots").json()["lots"][0]
        self.assertTrue(lot["has_current_data"])
        self.assertEqual(lot["occupied_spaces"], 1)

    def test_database_provider_failure_is_unavailable_not_false_empty(self):
        def fail(_camera):
            raise RuntimeError("database unreachable")
        capture = {"camera_1": {"config": {"spaces": [{"id": 1}]}}}
        client = TestClient(create_status_app(
            capture, {}, Lock(), current_provider=fail,
        ))
        self.assertEqual(client.get("/api/status/camera_1").status_code, 503)
        lot = client.get("/api/lots").json()["lots"][0]
        self.assertFalse(lot["has_current_data"])
        self.assertIsNone(lot["available_spaces"])

    def test_counts_are_validated_before_saving_to_database(self):
        repo = CloudSnapshotRepository("postgresql://placeholder.invalid/none")
        with self.assertRaises(ValueError):
            repo.save_camera_inference(
                "camera_1", [{"id": 1, "open": True}], 1, 0, 0,
                datetime.now(timezone.utc),
            )

    def test_freshness_setting_is_bounded(self):
        for value in ("0", "3601", "bad"):
            with self.subTest(value=value), patch.dict(
                os.environ, {"PARKING_DEMO_STATUS_MAX_AGE_SECONDS": value},
            ):
                with self.assertRaises(ValueError):
                    snapshot_max_age_seconds()
        with patch.dict(
            os.environ, {"PARKING_DEMO_STATUS_MAX_AGE_SECONDS": "600"},
        ):
            self.assertEqual(snapshot_max_age_seconds(), 600)
