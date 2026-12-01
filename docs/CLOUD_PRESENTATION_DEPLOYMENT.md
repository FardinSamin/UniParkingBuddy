# Public presentation backend

The **existing** repository remains authoritative for configured parking spaces,
YOLO/OpenCV inference, PostgreSQL, FastAPI, and original documented baseline.

## Headless web API (Vercel)

- `backend/cloud_api.py` exports `app` without opening video windows,
  loading any YOLO weights, or changing the workstation app.
- Root `pyproject.toml` isolates the lightweight API dependencies; the original
  `requirements.txt` still describes the desktop CV dependencies.
- Root `vercel.json` excludes model weights, test videos, the historical frontend
  and tests from the deployable API bundle.
- Import [this GitHub repository](https://github.com/FardinSamin/UniParkingBuddy)
  into a new Vercel project; select the Python/FastAPI project, root at repository
  root, entrypoint `backend.cloud_api:app`.
- In Vercel **Environment Variables**, provide private `DATABASE_URL` from Neon
  (pooled connection suitable for the web service); do not share it in public.
- `/api/health` confirms the API initialized, `/api/lots` always lists the
  three validated configured lots, `/api/forecast` supports the synthetic demo,
  and `/api/trends`, `/api/history` query the existing four tables.
- `/api/status/{camera}` and lot availability remain unavailable until fresh,
  time-consistent YOLO observations (and exact vehicle counters) are in Neon.

## Database

The *approved* `backend/schema.sql` remains unchanged (four tables, enum,
indexes). It was already applied to the separate Neon database.

A supplemental **camera_detection_snapshot** table defined in
`backend/cloud_schema.sql` stores aggregate car/matched/outside counters that
the four-table schema cannot otherwise provide. It holds no video, faces, plates,
or vehicle identifiers. Created idempotently by the on-demand batch script
after registering the existing `139 + 57 + 69 = 265` configured spaces.

No production table is dropped, truncated, or reset.

## Headless YOLO demo worker (GitHub Actions)

1. Add GitHub repository secret **NEON_DATABASE_URL** in the original backend
   repository's Settings > Secrets and variables > Actions.
2. Open Actions > **Publish one prerecorded YOLO demo batch to Neon**.
   Select Run workflow, frame `0`, then run.
3. The workflow validates committed models/video inputs, runs real CPU YOLO
   on all three sample videos using the current configured detection settings,
   matches vehicles to configured polygons, and writes anonymous per-space
   history plus faithful aggregate counters to the hosted database.
4. Newly processed observations can appear on the site for up to 30 minutes;
   after the freshness window, current status returns unavailable rather than
   reporting recorded footage as live parking. Historical records remain.
5. The workflow is operator-triggered only: it does not incur continuous model
   compute, attempt camera streaming, or make up occupancy.

**Important:** This is a demonstration using stored recordings. A single sampled
video frame is not a controlled test of the model's real-world accuracy.

## Connect the public website

The independent `UniParkingBuddy-Web` repo can build with the public
environment variable `VITE_API_BASE_URL` set to the Vercel API origin
(`https://some-project.vercel.app`, without `/api`).

The API has GET-only CORS support. Never put `DATABASE_URL` or secrets into
`VITE_*` or into GitHub Pages source. Once linked, retest the public frontend,
all lot cards, synthetic forecasting and recorded historical trends.

## Limitations

The GitHub Actions worker executes only on demand, not continuously.
A live-source camera integration requires additional authorized capture
infrastructure. A completed deployment requires Vercel project setup,
private database credential configuration, and one end-to-end smoke test;
committing these files is **not** proof that hosting is already online.
