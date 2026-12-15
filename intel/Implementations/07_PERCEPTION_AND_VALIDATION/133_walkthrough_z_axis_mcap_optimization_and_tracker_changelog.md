# Walkthrough #133 — DSP Z-Axis Configurability, 34× Faster MCAP Export & `Tracker_changelog.md`

> **Implementation Plan:** [`133_plan_z_axis_mcap_optimization_and_tracker_changelog.md`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/07_PERCEPTION_AND_VALIDATION/133_plan_z_axis_mcap_optimization_and_tracker_changelog.md)
> **Changelog Knowledge Base:** [`Tracker_changelog.md`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/RADAR_PROCESSING/Tracker_changelog.md)
> **Status:** **COMPLETE & VERIFIED**

---

## 1. Summary of Changes

1. **DSP Z-Axis Configurability & Handoff Documentation (`D:\GITLAB\` Untouched):**
   - [`profile.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/profile.py): `RadarSensorProfile.from_json()` now reads `z_trust_model.z_sign` (default `-1.0` for current pre-patch firmware).
   - [`replay_benchmark.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/replay_benchmark.py): Added `--z-sign` CLI override, explicitly forwarded `z_sign=profile.z_sign` to `_build_point_ownership_pc(...)`, and added a first-200-frames polarity sanity warning (`median(z_up) < -0.45 m`) to prevent accidental double-inversion once new fixed-DSP recordings arrive.
   - Documented the exact 1-line DSP firmware fix (`dss_data_path.c` lines `3443–3445`: `overlap_az * conj(TX2)`) under `TrackBug #9` in [`Tracker_changelog.md`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/RADAR_PROCESSING/Tracker_changelog.md) for the DSP team without modifying any external repository.

2. **Zero-Copy MCAP Chunk Passthrough, Single-Pass Prescan & Vectorized Occupancy Grid:**
   - [`replay_benchmark.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/replay_benchmark.py):
     - Replaced 2-pass CAN wheel-speed reading + 3rd `/radar/points` scan with single-pass `_prescan_source_mcap(...)` (`24.4 s → 12.5 s`, decoding CAN protobufs only).
     - Vectorized `_build_point_ownership_pc` via NumPy structured dtype `_PC_OWNERSHIP_DTYPE` (`.tobytes()`).
     - Implemented **Zero-Copy Source Chunk Passthrough** in `export_dual_tracker_mcap`: copies `[0 : DataEnd]` verbatim in 8 MB blocks (`0.90 s`), seeds `RawWriter` with original `Summary`/`ChunkIndex`/`AttachmentIndex`/`Statistics`, appends only the 3 new custom channels (`3.72 s`), and writes a CRC-validated `Summary` + `Footer` (`163.3 s → 4.8 s`, **34× faster**).
     - Added `--export-overlay-mcap` (`3.6 s`, `60.8 MB` custom-only sidecar), `--mcap-compression {zstd,lz4,none}`, and rolling `[Replay]` ETA output.
   - [`occupancy_grid.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/occupancy_grid.py) & [`engine.py`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/engine.py):
     - Stacked all 7 `160×120` float32 grid channels into a single contiguous `(7, 160, 120)` tensor with scratch swap (`np.take` single gather on warp), vectorized 6-step free-space ray carving, and gated `19,200`-cell `exp()` snapshot construction behind `build_grid_snapshot` (skipping unused snapshots on strided frames).

3. **Dedicated Tracker Changelog Knowledge Base:**
   - Created [`Tracker_changelog.md`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/RADAR_PROCESSING/Tracker_changelog.md) modeled on [`debugging_and_troubleshooting_knowledge_base.md`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/debugging_and_troubleshooting_knowledge_base.md), featuring a Quick-Reference Summary Matrix, Table of Contents, detailed post-mortems for `TrackBug #1` through `TrackBug #10`, and 7 Core Custom-Tracker Engineering Guardrails.

---

## 2. Verification & Measured Speedup (`session_20261209_172815`, `28,176` Frames)

| Stage / Metric | Before (Plan `#132` v4) | After (Plan `#133`) | Speedup / Parity |
|---|---:|---:|---|
| **Source MCAP Prescan** | `24.4 s` (2 passes + 3rd in export) | **`12.5 s`** (1 pass) | **2.0× faster** |
| **Python Engine Latency (P50 / P95)** | `5.46 ms / 10.62 ms` | **`3.29 ms / 5.08 ms`** | **1.7× P50 / 2.1× P95 faster** |
| **1.4 GB Merged MCAP Export** | `163.3 s` | **`4.8 s`** (`0.90 s` copy + `3.72 s` append) | **34.0× faster** |
| **Custom-Only Overlay MCAP** | — | **`3.6 s`** (`60.8 MB`) | New rapid-iteration mode |
| **Total End-to-End Runtime** | `292.3 s` (`4m 52s`) | **`115.8 s`** (`119.4 s` w/ both MCAPs) | **2.5× faster end-to-end** |
| **Vision Recall Overall / 40–70 m** | `65.97%` / `52.63%` | **`65.99%` / `52.63%`** | Full metric parity |
| **Lon / Lat MAE `<=35 m`** | `1.782 m / 0.741 m` | **`1.782 m / 0.742 m`** | Full metric parity |

- **Unit Tests:** `15/15 OK` (`0.332 s`) in `tools/radar_perception_core/tests` and `3/3 OK` (`1.185 s`) in `tools/radar_characterization/tests`.
- **MCAP Integrity (`validate_crcs=True`, `log_time_order=True`):**
  - `session_20261209_172815_dual_tracker.mcap` (`1,378.9 MB`): `2,542` chunks, `4,535,107` total messages (`28,176` `/radar/custom_tracks`, `28,176` `/radar/custom_point_ownership`, `7,044` `/radar/custom_occupancy_grid`, `42,479` `/camera/video`), all 5 attachments preserved, `bad_order = 0`.
  - `session_20261209_172815_custom_overlay.mcap` (`60.8 MB`): `357` chunks, `63,396` messages, `bad_order = 0`.
