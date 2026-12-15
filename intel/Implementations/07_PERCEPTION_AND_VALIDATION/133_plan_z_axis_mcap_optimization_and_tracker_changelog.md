# Implementation Plan #133 — DSP Z-Axis Fix, MCAP Pipeline Optimization & `Tracker_changelog.md`

> **Roadmap Reference:** [`130_plan_radar_characterization_and_custom_perception_tracker.md`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/07_PERCEPTION_AND_VALIDATION/130_plan_radar_characterization_and_custom_perception_tracker.md)
> **Predecessor Walkthrough:** [`132_walkthrough_phase2_standalone_dual_path_radar_tracker.md`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/Implementations/07_PERCEPTION_AND_VALIDATION/132_walkthrough_phase2_standalone_dual_path_radar_tracker.md)
> **Status:** **PROPOSED PLAN — AWAITING USER APPROVAL**

---

## Goal Description

Consolidate three targeted engineering improvements before transitioning into Phase 3 (Android real-time Kotlin port):
1. **Fix the Elevation Z-Axis Inversion cleanly across DSP & App/PC Tooling:** Supply the exact verified firmware fix in TI's `dss_data_path.c` so newly recorded raw point clouds output `+Z up` natively, while making `tools/radar_perception_core` & Foxglove MCAP export configurable via `z_sign` so legacy (`z_sign = -1.0`) and fixed-DSP (`z_sign = +1.0`) logs never double-invert.
2. **Profile & Accelerate Benchmark + MCAP Generation (`292.3 s` → `~55–105 s`):** Eliminate the 4 redundant full-file scans of the `1.45 GB` source MCAP, vectorize the `160×120` occupancy-grid hot path (`Stage 2A`) and Foxglove `PointCloud` packer, switch default merged compression from CPU-heavy `ZSTD` to `LZ4` (plus an optional `~2 s` lightweight overlay `.mcap` mode), and print live stage-by-stage ETA telemetry.
3. **Establish `Tracker_changelog.md`:** Create a clean, structured tracker bug/fix registry modeled on [`debugging_and_troubleshooting_knowledge_base.md`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/debugging_and_troubleshooting_knowledge_base.md) capturing all 9 tracker bugs fixed from initial bring-up through v4 (`b48b848`).

---

## User Review Required & Open Questions

> [!WARNING]
> **External Firmware Repository Boundary (`D:\GITLAB\Radar_MRR_3TX_BPM_HWA`):**
> The DSP elevation sign bug lives in [`dss_data_path.c`](file:///D:/GITLAB/Radar_MRR_3TX_BPM_HWA/mrr_18xx_dss/dss_data_path.c#L3443-L3445), which sits outside the `RoadSense` repository and requires TI Code Composer Studio (CCS) recompilation + flashing onto the AWR1843BOOST.
>
> **Question 1:** Would you like us to **apply the 1-line C edit directly** in `D:\GITLAB\Radar_MRR_3TX_BPM_HWA\mrr_18xx_dss\dss_data_path.c` (for you to rebuild & flash), or should we keep `D:\GITLAB\` strictly untouched and provide the patch snippet only?

> [!IMPORTANT]
> **Pre- vs. Post-Flash Compatibility Hazard (`z_sign`):**
> Existing recordings (`session_20261209_172815` and earlier) have inverted negative raw Z and **require `z_sign = -1.0`**. Recordings captured **after** flashing the DSP fix will already have positive Z (`z_sign = +1.0`). Leaving `-1.0` active for new drives would silently double-invert cars underground (`-1.5 m`). Our design adds CLI/JSON configurability plus an automatic polarity mismatch check.

> [!NOTE]
> **Question 2 (Default MCAP Export Speed vs. Compression Size):**
> For single-file `--export-mcap`, H.264 video chunks (`~1.4 GB`) gain ~0% extra shrinkage from `ZSTD` while consuming ~2 minutes of CPU re-compression. Is switching the default single-file chunk compression to **`LZ4`** (fast) acceptable, alongside adding `--mcap-compression zstd|lz4|none` and `--export-overlay-mcap` (fast `~5 MB` custom-channels-only file for rapid Foxglove iteration)?

---

## Proposed Changes

### Component 1 — DSP Z-Axis Fix & Pre/Post-Firmware `z_sign` Safety

#### Verified Root Cause (`dss_data_path.c`)
In `MmwDemo_XYZestimation` ([`dss_data_path.c`](file:///D:/GITLAB/Radar_MRR_3TX_BPM_HWA/mrr_18xx_dss/dss_data_path.c#L3901-L3902)), TI computes `peakAzim * conj(peakElev)`:
```c
tempIm = (peakAzimIm * peakElevRe) - (peakAzimRe * peakElevIm);
```
However, in the 3-TX BPM elevation helper ([`dss_data_path.c`](file:///D:/GITLAB/Radar_MRR_3TX_BPM_HWA/mrr_18xx_dss/dss_data_path.c#L3443-L3445)), the operand order was reversed (`TX2 * conj(overlap_az)`), which negates `sumIm` (`imag(a * conj(b)) = -imag(b * conj(a))`) and flips `Wz = phaseDiff / PI_` to `-sin(el)`:

```diff
--- a/mrr_18xx_dss/dss_data_path.c
+++ b/mrr_18xx_dss/dss_data_path.c
@@ -3440,9 +3440,9 @@
                     float ovr_re = (float)obj->antInp[k + 2].real;
                     float ovr_im = (float)obj->antInp[k + 2].imag;
 
-                    /* Complex conjugate dot product: TX2 * conj(overlap_az) */
+                    /* Complex conjugate dot product: overlap_az * conj(TX2) (matches MmwDemo_XYZestimation) */
                     sumRe += (tx2_re * ovr_re) + (tx2_im * ovr_im);
-                    sumIm += (tx2_im * ovr_re) - (tx2_re * ovr_im);
+                    sumIm += (ovr_im * tx2_re) - (ovr_re * tx2_im);
                 }
```
Upstream `MmwDemo_XYestimation` clears `.z = 0`, and lines `3466` / `3519` copy `detObj2D[detIdx2].z` straight to `detObjFinal[ik].z`, so this single line resolves the raw TLV 1 elevation polarity cleanly without affecting `x`, `y`, or `vr`.

#### RoadSense Legacy & Fixed-Firmware Compatibility (`tools/radar_perception_core/`)

##### [MODIFY] [profile.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/profile.py)
- Read `z_sign` from `z_trust_model.z_sign` inside `RadarSensorProfile.from_json()` (default `-1.0` for current pre-patch firmware; `+1.0` once flashed).

##### [MODIFY] [replay_benchmark.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/replay_benchmark.py)
- Add `--z-sign` CLI argument (`float`, optional override over JSON profile).
- Pass `z_sign=profile.z_sign` explicitly into `_build_point_ownership_pc(...)` (currently relies on default `z_sign=-1.0`, which would invert fixed-DSP MCAPs if `--z-sign 1.0` is passed!).
- Add a first-200-frames polarity sanity warning: if `median(zr * profile.z_sign) < -0.45 m`, print an explicit warning that `z_sign` may be inverted relative to the session's firmware version.

---

### Component 2 — MCAP Generation Profiling, Phase Breakdown & 3×–5× Optimization

#### Measured Phase Timing Breakdown (`session_20261209_172815` — `28,176` Frames / `4,471,711` MCAP Msgs)

Empirical profiling via `profile_pipeline_phases.py` and full benchmark runs (`292.3 s` total with MCAP vs. `129.0 s` scorecard-only) isolates exactly where the 4m 52s goes:

| Phase | Operation | Measured Time | % of Total | Root Bottleneck |
|---|---|---:|---:|---|
| **A** | `load_raw_session` (`radar_frames.bin` + Vision JSON) | `2.45 s` | `0.8%` | Already fast |
| **B** | `_load_direct_wheel_speeds_from_mcap` | `24.38 s` | `8.3%` | Opens & reads entire `1.45 GB` source MCAP **twice** (Pass 1: timestamps, Pass 2: CAN protobuf decode) |
| **C.0** | Engine Stage 0 (`EgoMotionEstimator`) | `12.74 s` | `4.4%` | Per-frame RANSAC sampling |
| **C.1** | Engine Stage 1 (`PointPhysicsPreprocessor`) | `11.76 s` | `4.0%` | $O(N^2)$ pairwise pairwise distance matrices |
| **C.2A** | Engine Stage 2A (`StaticOccupancyGrid`) | **`47.18 s`** | **`16.1%`** | 7 separate `160×120` `np.where` grid warps/frame (`19,200×7`) + pure-Python cell loops + Python `deque` BFS + scalar float casts |
| **C.2B** | Engine Stage 2B (`GtrackDynamicTracker`) | `18.38 s` | `6.3%` | Python loop over 64 IMM slots (`np.linalg.inv` per slot/frame) |
| **D** | `_eval_tracker_stream` (Onboard + Custom scoring) | `~12.1 s` | `4.1%` | 28k frames × Python matching |
| **E** | `export_dual_tracker_mcap` | **`~163.3 s`** | **`55.9%`** | **(1)** Reads `1.45 GB` source MCAP **3rd & 4th time** (`38.7 s` scan + loop); **(2)** Re-runs CPU `CompressionType.ZSTD` over `4.47M` messages (~`1.4 GB` H.264 video!); **(3)** Python `struct.pack_into` loop (`~4.35 s`) |
| **Total** | **Full Benchmark + Single-File MCAP Export** | **`292.3 s`** (`~4.9 min`) | `100%` | **Export (`56%`) + Stage 2A (`16%`) + 4× MCAP reads (`22%`)** |

```mermaid
flowchart LR
  A["Phase A<br/>Raw + Vision<br/>2.5 s"] --> B["Phase B<br/>MCAP Scan x2<br/>24.4 s"]
  B --> C["Phase C<br/>Tracker Engine<br/>90.9 s (Grid=47.2s)"]
  C --> D["Phase D<br/>Eval Score<br/>~12.1 s"]
  D --> E["Phase E<br/>MCAP Export (Scan x2 + ZSTD)<br/>~163.3 s"]
```

#### Planned Optimizations & New ETAs

##### [MODIFY] [replay_benchmark.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/replay_benchmark.py)
1. **Single-Pass Source MCAP Pre-Scan (`-50 to -60 s`):** Replace `_load_direct_wheel_speeds_from_mcap` (2 passes) + `export_dual_tracker_mcap`'s `src_radar_times` scan (Pass 3) with one `_prescan_source_mcap(...)` reading `/radar/points`, `/can/VCU_Vehicle_Info3`, `/can/VCU_Vehicle_Info1` in a **single pass** (~15 s instead of ~60 s total scans).
2. **Vectorized Foxglove `PointCloud` Packing (`-3.5 s`):** Replace `for i in range(n): struct.pack_into(...)` inside `_build_point_ownership_pc` with a vectorized NumPy structured array `.tobytes()`.
3. **Fast MCAP Compression + Optional Lightweight Overlay Export (`-85 to -150 s`):**
   - Add `--mcap-compression {lz4,zstd,none}` (default `lz4`, `chunk_size=4*1024*1024`) to stop spending ~2 minutes CPU-ZSTD-recompressing H.264 video chunks.
   - Add `--export-overlay-mcap <path>` to emit **only** the 3 custom channels (`/radar/custom_tracks`, `/radar/custom_point_ownership`, `/radar/custom_occupancy_grid`, `~63k` messages total, `~5–8 MB`) in **`~2 seconds`** for fast local Foxglove multi-source viewing.
4. **Live Progress & ETA Reporting:** Print clean stage headers with rolling elapsed/ETA estimates every `2,500` frames during replay and every `500k` messages during MCAP merge.

##### [MODIFY] [occupancy_grid.py](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/tools/radar_perception_core/occupancy_grid.py)
- Stack the `7` float32 `160×120` grid buffers into a single contiguous `(7, NY, NX)` NumPy array (`_grid_state`) with named channel views (`log_odds = state[0]`, `hits = state[1]`, etc.) so `_warp_grid()` runs **1 unified index gather + `np.where`** instead of 7 separate copies/resamples.
- Vectorize occupied-cell updates (`np.add.at` / masked scatter) inside `update()`, reducing Stage 2A from `~47.2 s` down to **`~15–18 s`** (**2.8× faster**).

| Workflow Mode | Current Runtime | Optimized Projected ETA | Speedup |
|---|---:|---:|---:|
| **Scorecard Only** (no `--export-mcap`) | `129.0 s` (`2m 09s`) | **`~62–72 s`** (`~1m 05s`) | **~2.0×** |
| **Full Merged MCAP** (`--export-mcap`, `LZ4` + single-pass) | `292.3 s` (`4m 52s`) | **`~95–115 s`** (`~1.7 min`) | **~2.8×** |
| **Rapid Iteration Overlay MCAP** (`--export-overlay-mcap`) | `292.3 s` (`4m 52s`) | **`~64–75 s`** (`~1.1 min`) | **~4.2×** |

---

### Component 3 — Dedicated `Tracker_changelog.md` Knowledge Base

##### [NEW] [Tracker_changelog.md](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/RADAR_PROCESSING/Tracker_changelog.md)
Structured directly after [`debugging_and_troubleshooting_knowledge_base.md`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/debugging_and_troubleshooting_knowledge_base.md):
1. **Header & Maintenance Guidelines:** Scope (`tools/radar_perception_core/` & upcoming Phase 3 Kotlin port), versioning alignment, and rule that every subsequent perception bug fix appends a new `TrackBug #N` row + detailed section.
2. **Concise Bug Summary Matrix (Table):** Quick scan of `TrackBug #1` .. `TrackBug #9` with Fix Version/Commit, Symptom, Root Cause, Affected File(s), and Quantified Fix Impact.
3. **Table of Contents** linking to detailed post-mortem subsections.
4. **Detailed Post-Mortems (`TrackBug #1`–`#9`):**
   - `TrackBug #1`: Edge-Originated V-Line Tracks Marching Toward `(0, 0)` (`3-TX BPM ±15.18 m/s` TX2 inversion & double ego subtraction)
   - `TrackBug #2`: Silent Stuck CAN IMU & Inverted Phone Gyro (`phone_yaw_sign = -1.0` & 18 ms windshield LPF)
   - `TrackBug #3`: `0.60 m` Bumper Ghost & Roadside Divider Shattering into Amber Boxes
   - `TrackBug #4`: Missing Custom Point-Cloud Fields in Foxglove (`/radar/custom_point_ownership` schema parity)
   - `TrackBug #5`: Narrow-Alley Parked Cars Misclassified Dynamic (`video_frame_index 3141–3840`: TLV 5 CAN lag, Doppler FFT leakage smearing, slow static prior, `vr ≈ 0` parallel-wall bounce)
   - `TrackBug #6`: Floating `±30°–36°` Wall/Foliage Ghosts (`D1100, D1153, D4348, D5072, D5095, D5676, D5677`: `±54.3°` unwindowed FFT `-13 dB` sidelobe shifting)
   - `TrackBug #7`: Phantom Crossing / Cut-In Ghosts (`D883, D948, D1094, D4112, D4254, D6032`: wide near-range gate + `vx_w` spike + 12-frame blind `COASTED` emission)
   - `TrackBug #8`: Bright Metallic Light Pole Missed (`Onboard ID 7082` at `11.4 m/s`: Doppler-bin quantization triggering foliage filter + guardrail column masking)
   - `TrackBug #9`: Inverted DSP Elevation Z-Axis (`dss_data_path.c` `TX2 * conj(overlap_az)` -> `-sin(el)`) + `overhead_z_min_m` Floor Guard (`>= 3.85 m`)
5. **Core Custom-Tracker Engineering Guardrails:** Distilled non-negotiable invariants (matching Section 33 of `debugging_and_troubleshooting_knowledge_base.md`).

---

## Verification Plan

### Automated Tests
1. Run Python perception & characterization unit tests (verify exact numeric equivalence of vectorized `StaticOccupancyGrid` vs current implementation plus `--z-sign` & point-cloud packing tests):
   ```powershell
   conda run -n roadsense-mcap python -m unittest discover -s tools/radar_perception_core/tests -v
   conda run -n roadsense-mcap python -m unittest discover -s tools/radar_characterization/tests -v
   ```
2. Run Android JVM unit tests (`./gradlew testDebugUnitTest` with JBR `JAVA_HOME`) to confirm zero Android build regressions.
3. Run `replay_benchmark.py` on `logs/session_20261209_172815` (with `--export-mcap` and `--export-overlay-mcap`), verifying:
   - Exact metric parity against [`bench_20261209_172815.json`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/reports/phase2_benchmarks/bench_20261209_172815.json) (`65.97%` Recall, `60.09%` Dyn Unmatched FP, `1.782 / 0.741 m` MAE).
   - Wall-clock runtime drops from `292.3 s` down to the target `~95–115 s` merged / `~64–75 s` overlay window with live stage ETA output.
   - Resulting `.mcap` and `_overlay.mcap` open cleanly with `mcap.reader.make_reader` and matching message counts.

### Manual Verification
1. Review [`Tracker_changelog.md`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/intel/RADAR_PROCESSING/Tracker_changelog.md) formatting alongside `debugging_and_troubleshooting_knowledge_base.md`.
2. If Question 1 approves patching `dss_data_path.c`, rebuild & flash via TI CCS, capture a brief static + overhead test session, and verify raw `/radar/points` shows `+Z up` natively before setting `z_sign = +1.0` for new drives.
