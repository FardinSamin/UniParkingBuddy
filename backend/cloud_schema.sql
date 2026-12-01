-- ADDITIVE cloud-demo metadata only; approved four-table schema unchanged.
-- Run once after backend/schema.sql has already initialized the database.
-- Stores aggregate counts from actual detector output, no footage or identities.
CREATE TABLE IF NOT EXISTS camera_detection_snapshot (
    camera VARCHAR(64) PRIMARY KEY,
    lot_id VARCHAR(64) NOT NULL REFERENCES parking_lot(lot_id),
    observed_at TIMESTAMPTZ NOT NULL,
    cars_detected INTEGER NOT NULL CHECK (cars_detected >= 0),
    vehicles_in_spaces INTEGER NOT NULL CHECK (vehicles_in_spaces >= 0),
    vehicles_outside_spaces INTEGER NOT NULL CHECK (vehicles_outside_spaces >= 0),
    CHECK (cars_detected = vehicles_in_spaces + vehicles_outside_spaces)
);
