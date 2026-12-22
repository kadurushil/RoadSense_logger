# Plan #139 Walkthrough — Full GNSS & Radar TLV (2, 3, 4, 7) MCAP Ingestion

> **Status:** Implemented & verified (`6/6` Python unit/integration tests passing in `roadsense-mcap`).
> **Approved Plan:** [139_plan_mcap_full_sensor_ingestion.md](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/05_MCAP_AND_TOOLING/139_plan_mcap_full_sensor_ingestion.md)

---

## 1. Changes Made

### [convert_session_to_mcap.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/convert_session_to_mcap.py)
- **GNSS (`/gnss/fix`, `/gnss/network`, `/gnss/telemetry`, `gnss_raw.nmea`):**
  - Updated `parse_gnss_csv()` to parse `satellites` (`satellites_used`, `satellites_in_view`), `speed_kmh`, and `utc_time_ms`.
  - Added `parse_gnss_nmea()` to extract `fix_quality`, `hdop`, `vdop`, and `pdop` from `$GxGGA` / `$GxGSA` sentences in `gnss/gnss_raw.nmea` keyed by UTC `hhmmss`.
  - Populated `LocationFix.position_covariance` (`APPROXIMATED`) from `accuracy_m` on `/gnss/fix` and `/gnss/network`.
  - Registered and emitted `/gnss/telemetry` (`roadsense.GnssTelemetry`) with `latitude`, `longitude`, `altitude_m`, `speed_mps`, `speed_kmh`, `bearing_deg`, `accuracy_m`, `provider`, `satellites_used`, `satellites_in_view`, plus matched NMEA `hdop`, `vdop`, `pdop`, and `fix_quality`.
  - Embedded `gnss/gnss_raw.nmea` as a native MCAP attachment (`text/plain`) when present.
- **Radar TLV 1 (`/radar/points`):** Kept raw (`20`-byte stride: `x, y, z, velocity, snr` only); `clusterNumber` & `isOutlier` remain in `track_history.json` via `sync_and_process_sessions.py`.
- **Radar TLV 2 (`/radar/clusters`):** Extended `foxglove.PointCloud` to `48`-byte stride (`12 × FLOAT32`), adding `x_size`, `y_size`, `cid`, `num_pts`, `is_outlier`, `is_stationary`, and `is_dead_zone`.
- **Radar TLV 3 (`/radar/tracks_telemetry`):** Preserved `is_stationary`, `ttc_cat`, and `confidence_pct` alongside `tid`, `cid`, `status`, `x_fwd`, `y_left`, `vx_fwd`, `vy_left`, `major_size`, `minor_size`, `heading_deg`, `tti`, and `risk`, and emitted them on `/radar/tracks_telemetry` (`roadsense.RadarTracks`).
- **Radar TLV 4 (`/radar/diagnostics`):** Added `ax_dynamics` and `imu_stuck_flag` to `frame_data["diags"]` and the `roadsense.RadarDiagnostics` schema.
- **Radar TLV 7 (`/radar/version`):** Registered `/radar/version` (`roadsense.RadarVersion`) and emitted `dss_version`, `mss_version`, and `tracking_version` once on first sight (or if changed).
- **Unchanged per request:** TI packet header fields omitted, IMU (`imu_frames.csv`) left as-is, and non-bookmark `session_timeline.csv` anchor rows skipped.

### [test_full_sensor_mcap_ingestion.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/tests/test_full_sensor_mcap_ingestion.py)
- Added end-to-end synthetic MCAP conversion test verifying `/radar/points` raw stride (`20`), `/radar/clusters` extended stride (`48`), `/radar/tracks_telemetry`, `/radar/diagnostics`, `/radar/version`, `/gnss/fix` covariance, `/gnss/telemetry` (including NMEA DOPs), and the `gnss_raw.nmea` attachment.

---

## 2. Verification Results
- `conda run -n roadsense-mcap python -m unittest discover -s tools/tests -p "test_*.py" -v`: **`Ran 3 tests in 0.105s — OK`**
- `conda run -n roadsense-mcap python -m unittest tools/radar_perception_core/tests/test_sidecar_and_mcap_integration.py -v`: **`Ran 3 tests in 0.052s — OK`**
