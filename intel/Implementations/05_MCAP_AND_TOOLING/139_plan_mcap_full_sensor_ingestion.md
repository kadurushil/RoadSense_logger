# Implementation Plan — Full GNSS & Radar TLV (2, 3, 4, 7) MCAP Ingestion

## Goal Description
Update [convert_session_to_mcap.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/convert_session_to_mcap.py) so all recorded GNSS metrics and all TI Radar TLV 2, 3, 4, and 7 fields are ingested into the `.mcap` container for Foxglove inspection and plotting, while:
- Keeping **TLV 1** (`/radar/points`) raw (`x, y, z, velocity, snr` only; `clusterNumber` & `isOutlier` remain in `track_history.json` via [sync_and_process_sessions.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/sync_and_process_sessions.py#L964-L974)).
- Leaving **TI Packet Header** fields out of MCAP.
- Leaving **IMU** (`imu_frames.csv`) untouched (pending upcoming `.bin` migration).
- Skipping non-bookmark **`session_timeline.csv`** anchor rows.

---

## User Review Required

> [!NOTE]
> **Design Choices Confirmed:**
> 1. **`/gnss/telemetry` (`roadsense.GnssTelemetry`):** New JSON channel emitted alongside `/gnss/fix` (and `/gnss/network`) carrying `satellites_used`, `satellites_in_view`, `accuracy_m`, `speed_mps`, `speed_kmh`, `bearing_deg`, `altitude_m`, `provider`, plus optional NMEA-derived `hdop`, `vdop`, `pdop`, `fix_quality` (matched by UTC second from `gnss/gnss_raw.nmea` when present). `gnss/gnss_raw.nmea` is also embedded as an MCAP attachment (`gnss_raw.nmea`) if present.
> 2. **TLV 2 (`/radar/clusters`):** Extend the `foxglove.PointCloud` `PackedElementField` layout on `/radar/clusters` to include `x_size`, `y_size`, `cid`, `num_pts`, `is_outlier`, `is_stationary`, and `is_dead_zone` (12 × `FLOAT32`).
> 3. **TLV 3 (`/radar/tracks_telemetry`):** Keep `/radar/tracks` (`foxglove.SceneUpdate`) for 3D visualization, and add `/radar/tracks_telemetry` (`roadsense.RadarTracks` JSON) carrying structured per-track fields (`tid`, `cid`, `status`, `x_fwd`, `y_left`, `vx_fwd`, `vy_left`, `major_size`, `minor_size`, `heading_deg`, `tti`, `risk`, `is_stationary`, `ttc_cat`, `confidence_pct`).
> 4. **TLV 7 (`/radar/version`):** Emit `roadsense.RadarVersion` (`dss_version`, `mss_version`, `tracking_version`) once when first seen (or if it changes).

---

## Proposed Changes

### MCAP Converter (`tools/convert_session_to_mcap.py`)
- Update `parse_gnss_csv()` + add `parse_gnss_nmea()`, populate `LocationFix.position_covariance`, emit `/gnss/telemetry`, and attach `gnss_raw.nmea`.
- Extend `parse_radar_stream()` for TLV 2 (12-float cluster fields), TLV 3 (`is_stationary`, `ttc_cat`, `confidence_pct`), and TLV 4 (`ax_dynamics`, `imu_stuck_flag`).
- Register and emit `/radar/tracks_telemetry` and `/radar/version`.

### Unit Tests (`tools/tests/test_full_sensor_mcap_ingestion.py`)
- End-to-end synthetic MCAP verification covering GNSS, NMEA, and Radar TLVs 1, 2, 3, 4, and 7.

---

## Verification Plan
```powershell
conda run -n roadsense-mcap python -m unittest discover -s tools/tests -p "test_*.py" -v
conda run -n roadsense-mcap python -m unittest tools/radar_perception_core/tests/test_sidecar_and_mcap_integration.py -v
```
