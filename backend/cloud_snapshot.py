"""Optional additive hosting metadata, without changing approved four-table SDD.

The base schema stores only per-space observations. This small supplemental
table stores exact detected-vehicle counters from a processed demo frame so
the hosted API never needs to invent cars/outside-space counts.
"""
from datetime import datetime, timezone
import os

import psycopg

from .occupancy_repository import OccupancyRepository
from .occupancy_writer import CAMERA_LOTS
from .occupancy_contract import snapshot_from_cv, accept_occupancy_update


DEFAULT_MAX_AGE_SECONDS = 1800


def snapshot_max_age_seconds():
    raw = os.environ.get("PARKING_DEMO_STATUS_MAX_AGE_SECONDS", "1800")
    try:
        seconds = int(raw)
    except ValueError:
        raise ValueError("PARKING_DEMO_STATUS_MAX_AGE_SECONDS must be an integer")
    if seconds < 30 or seconds > 3600:
        raise ValueError("PARKING_DEMO_STATUS_MAX_AGE_SECONDS must be 30..3600")
    return seconds


class CloudSnapshotRepository(OccupancyRepository):
    def fresh_camera_status(self, camera, configured_spaces, *, now=None, max_age_seconds=None):
        """Return a complete time-consistent processed snapshot or unavailable.

        No most-recent-ever fallback. The per-camera metadata must have exactly
        the same timestamp as every configured DB space's current state.
        """
        if camera not in CAMERA_LOTS:
            return None
        lot_id, _ = CAMERA_LOTS[camera]
        ids = [space["id"] for space in configured_spaces]
        if not ids or len(ids) != len(set(ids)):
            return None

        with psycopg.connect(self.dsn, connect_timeout=8) as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT lot_id, observed_at, cars_detected,
                           vehicles_in_spaces, vehicles_outside_spaces
                    FROM camera_detection_snapshot WHERE camera = %s
                """, (camera,))
                meta = cur.fetchone()
                if meta is None or meta[0] != lot_id:
                    return None
                _, observed_at, cars, inside, outside = meta
                instant = now or datetime.now(timezone.utc)
                age = (instant - observed_at).total_seconds()
                max_age = max_age_seconds if max_age_seconds is not None else snapshot_max_age_seconds()
                if not (-30 <= age <= max_age):
                    return None
                cur.execute("""
                    SELECT space_id, current_status, current_status_at
                    FROM parking_space WHERE lot_id = %s
                """, (lot_id,))
                rows = cur.fetchall()

        by_id = {space_id: (status, timestamp) for space_id, status, timestamp in rows}
        if len(rows) != len(ids) or set(by_id) != {str(x) for x in ids}:
            return None
        if any(status not in ("AVAILABLE", "OCCUPIED") or at != observed_at
               for status, at in by_id.values()):
            return None
        occupied = sum(by_id[str(x)][0] == "OCCUPIED" for x in ids)
        if inside + outside != cars or inside < occupied:
            return None
        return {
            "cars": cars,
            "in_space_vehicles": inside,
            "outside_space_vehicles": outside,
            "spaces": [
                {"id": x, "open": by_id[str(x)][0] == "AVAILABLE"}
                for x in ids
            ],
            "observed_at": observed_at.isoformat(),
        }

    def save_camera_inference(self, camera, statuses, cars, inside, outside, at):
        """Validate genuine YOLO output, persist history and exact counters.

        Metadata follows the existing atomic historical write. If its write
        fails, timestamp consistency prevents the public API from serving an
        incomplete or stale snapshot; no fabricated fallback is permitted.
        """
        if any(type(x) is not int or x < 0 for x in (cars, inside, outside)):
            raise ValueError("Vehicle counts must be nonnegative integers")
        if cars != inside + outside:
            raise ValueError("Vehicle breakdown must total cars_detected")
        snapshot = snapshot_from_cv(camera, statuses, at, CAMERA_LOTS)
        if inside < sum(not s["open"] for s in statuses):
            raise ValueError("Detected in-space vehicles cannot be fewer than occupied spaces")
        accept_occupancy_update(self, snapshot)
        with psycopg.connect(self.dsn, connect_timeout=8) as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    INSERT INTO camera_detection_snapshot
                        (camera, lot_id, observed_at, cars_detected,
                         vehicles_in_spaces, vehicles_outside_spaces)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (camera) DO UPDATE SET
                        lot_id = EXCLUDED.lot_id,
                        observed_at = EXCLUDED.observed_at,
                        cars_detected = EXCLUDED.cars_detected,
                        vehicles_in_spaces = EXCLUDED.vehicles_in_spaces,
                        vehicles_outside_spaces = EXCLUDED.vehicles_outside_spaces
                    WHERE camera_detection_snapshot.observed_at <= EXCLUDED.observed_at
                """, (camera, snapshot.lot_id, at, cars, inside, outside))
