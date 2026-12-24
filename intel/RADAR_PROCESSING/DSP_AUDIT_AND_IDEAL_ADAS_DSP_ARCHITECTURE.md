# TI AWR1843BOOST DSP Forensic Audit & Ideal ADAS DSP Architecture

> **Document Name:** `DSP_AUDIT_AND_IDEAL_ADAS_DSP_ARCHITECTURE.md`  
> **Location:** `intel/RADAR_PROCESSING/DSP_AUDIT_AND_IDEAL_ADAS_DSP_ARCHITECTURE.md`  
> **Audited Codebase:** `D:\GITLAB\Radar_MRR_3TX_BPM_HWA\mrr_18xx_dss` (`dss_version 3.6.2`, `mss 1.0.0`, `trk 1.1.8`)  
> **Target Hardware:** TI AWR1843BOOST (76–81 GHz, 3 TX / 4 RX = 12 virtual antennas, HWA 1.0 + 600 MHz C674x DSP + Cortex-R4F MSS, `3.125 Mbps` UART)  
> **Target Use Case:** Indian Urban & Highway ADAS (FCW / AEB / VRU / Narrow-Alley Perception) feeding RoadSense's Dual-Path Perception Engine (DOGMa + 6D IMM-EKF + Stage 2D)  
> **Date:** 2026-12-23  

---

## 1. Executive Summary

A line-by-line forensic audit of `mrr_18xx_dss` (`dss_data_path.c`, `dss_main.c`, `config_hwa_util.c`, `mrr_config_consts.h`, `mrr_config_chirp_design_MRR120.h`) shows that **almost every major perception failure we had to patch downstream in our custom tracker (`TrackBug #1`–`#9`) originates directly from 10 specific defects and shortcuts in the current DSP chain**.

At the same time, the current single-subframe `MRR120` waveform only uses **`4.16 ms` of RF time per `50 ms` frame (8.3% duty cycle)**, leaving **~92% of the frame timeline and substantial C674x DSP headroom completely unused**.

This report:
1. Documents the **exact physics & active configuration** of the current `mrr_18xx_dss` build.
2. Catalogs **10 code-verified DSP defects & missing capabilities** (with exact file/line citations and field impact).
3. Specifies the **Ideal 7-Stage ADAS DSP Architecture** tailored for AWR1843BOOST on Indian roads.
4. Provides a **3-Phase Implementation Roadmap** (from 1-day surgical hotfixes to full dual-subframe + Capon/MVDR super-resolution).

---

## 2. Current DSP Baseline: Exact Active Waveform & Pipeline (`dss 3.6.2`)

From `mrr_config_consts.h` (`#define MRR_RANGE_120m`, `#define SUBFRAME_CONF_MRR`, `NUM_SUBFRAMES = 1`) and `mrr_config_chirp_design_MRR120.h`:

| Parameter | Current Active Value | Physical Consequence |
| :--- | :--- | :--- |
| **Subframes Active** | **1 (`MRR120` only)** — `USRR30` is compiled out | No high-resolution short-range mode (`0.68 m` coarse range everywhere) |
| **Start Freq / Slope / ADC** | `76.01 GHz` / `10.75 MHz/µs` / `256` samples @ `12.5 MHz` | $T_{\text{ADC}} = 20.48\ \mu\text{s}$, $B_{\text{eff}} = \mathbf{220.16\text{ MHz}}$ |
| **Range Resolution ($\Delta R$)** | **`0.681 m`** (`R_max ≈ 157 m`, capped at `0.9 × 256 × dR`) | Coarser than a pedestrian (`0.5 m`) or 2-wheeler width; merges close targets |
| **Chirp Timing & Duty Cycle** | $T_{\text{idle}} = 5\ \mu\text{s}$, $T_{\text{ramp}} = 27.5\ \mu\text{s}$ → $T_{\text{PRI}} = \mathbf{32.5\ \mu\text{s}}$, `128` chirps | Active RF burst = **`4.16 ms`** out of `50 ms` (**8.3% duty cycle**) |
| **Doppler Resolution ($\Delta v$)** | **`0.4744 m/s`** (`1.71 km/h`) | Standstill quantization causes `±0.47 m/s` ripple on static poles/walls |
| **Unambiguous Velocity** | Raw `±30.36 m/s` → **cut to `±15.18 m/s` (`54.6 km/h`)** by TX2 `N/2` BPM, and **`±7.59 m/s` (`27.3 km/h`)** by TX3 `N/4` DDM | **No CRT / dual-chirp disambiguation** (`CHIRP_MRR_1` removed) → highway speeds alias into TX2/TX3 bands! |
| **TX MIMO Scheme** | 3-TX simultaneous BPM/DDM (`TX1: 0`, `TX2: N/2`, `TX3: N/4 & 3N/4`) | 8 virtual azimuth + 4 virtual elevation antennas, but severely contaminated by Doppler aliasing |
| **Angle FFT** | **Unwindowed `32`-bin FFT**, clipped at `±54.3°` (`13/32`) | `-13.2 dB` sidelobes; `multiObjBeamForming` disabled (`= 0`) |
| **CFAR & Pruning** | 1D Doppler CA-SO + 1D Range CA-SO on **ghost-subtracted** `detMatrix`; `MRR_MAX_OBJ_OUT = 200` | Broken noise floor, no OS-CFAR, no Doppler peak pruning, `25 dB` `<5 m` cliff |
| **Calibration & Interference** | `rxChanPhaseBias` commented out; `calibDcRangeSig = 0`; `interfZeroOutEn = 0`; `RX_GAIN = 44 dB` | Uncalibrated Z/azimuth phase, bumper leakage, no mutual-radar interference immunity |

---

## 3. Forensic Audit: 10 Critical Flaws in Current `mrr_18xx_dss`

### Flaw 1 — Destructive Ghost-Map Subtraction & Unsigned Underflow Bug (`dss_data_path.c:4739–4811`)
- **What the code does:** `MmwDemo_computeGhostRemovedMapHWA()` runs a 2nd 2D FFT with a sign-inverted `[1, -1, -1, 1]` window, finds a **single scalar per range bin** `uint32_t delta_q8 = maxNorm - maxGhost`, and overwrites `detMatrix[idx] = max(0, detMatrixNorm[idx] - (detMatrixGhost[idx] + delta_q8))`.
- **Why this is severely broken:**
  1. **Silent `uint32_t` Underflow Wipeout:** Whenever `maxGhost > maxNorm` in a range bin, `maxNorm - maxGhost` wraps to `~4.29 × 10⁹`, forcing `diff < 0` and **erasing every single target in that entire range bin**!
  2. **Weak-Target Annihilation:** Subtracting `maxNorm - maxGhost` across *all* Doppler bins of a range row crushes low-RCS VRUs (pedestrians, bicycles) whenever a high-RCS car or wall occupies the same range bin at a different speed.
  3. **Destroys CFAR Statistics:** Clamping negative bins to `0` fills the CFAR training window (`winLen = 8`) with zeros, breaking constant-false-alarm regulation and distorting reported SNR.

### Flaw 2 — Inverted Elevation (`Z`) Polarity & Broken 3D Geometry (`dss_data_path.c:3439–3473`)
- **What the code does:**
  ```c
  /* dss_data_path.c:3443-3445 — BUG: computes TX2 * conj(overlap_az) -> outputs -sin(el) */
  sumRe += (tx2_re * ovr_re) + (tx2_im * ovr_im);
  sumIm += (tx2_im * ovr_re) - (tx2_re * ovr_im);
  ```
- **Impact:** All ground targets report **negative `Z`** (`-2.7 m` to `-7.5 m` verified in today's logs), opposite to `MmwDemo_XYZcalc:3886` (`overlap_az * conj(TX2)`). Additionally, `MmwDemo_XYcalc` computes `y = sqrt(R^2 - x^2)` ignoring `z` and `aziEleProcessing` overwrites `z = R * Wz` afterward, violating $x^2 + y^2 + z^2 = R^2$ at close range.

### Flaw 3 — Unwindowed 32-Bin Azimuth FFT + `±54.3°` Hard Clipping = Edge Wall Ghosts (`dss_data_path.c:530–573, 3345–3386`)
- **What the code does:** Copies `antInp[0..7]` directly into `azimuthIn` with **rectangular (no) windowing**, runs a coarse `32`-bin FFT, and restricts peak search to `local_i <= 13` or `>= 19` (`±54.3°`).
- **Impact:** Rectangular windowing has **`-13.2 dB` sidelobes**. Strong walls at `63°–75°` are clipped out of the search window, causing the peak picker to lock onto the `-13.2 dB` sidelobe shifted inward by $\Delta\sin\theta = \pm 3/8$ (`±30°–36°`) while retaining the wall's slow Doppler — directly causing **TrackBug #6** (floating dynamic edge wall ghosts).

### Flaw 4 — Multi-Object Beamforming Disabled (`dss_main.c:1229`)
- **What the code does:** `obj->multiObjBeamFormingCfg.enabled = 0`.
- **Impact:** At most **1 target** can ever be output per `(range, doppler)` cell. Two stationary cars parked across from each other at `R = 12 m`, or a pedestrian standing at the same range as a roadside wall, **cannot both be detected** — only the brighter one survives.

### Flaw 5 — Uncalibrated Antenna Array & Disabled DC Bumper Cancellation (`dss_data_path.c:3329`, `dss_main.c:1233`)
- **What the code does:** `MmwDemo_rxChanPhaseBiasCompensation` is commented out, and `calibDcRangeSigCfg.enabled = 0`.
- **Impact:**
  1. Uncompensated TX1/TX2/TX3 PCB trace phase mismatches directly corrupt elevation phase `atan2(sumIm, sumRe)` (driving $\sigma_z(R) = 0.38 + 0.115 R\text{ m}$) and degrade azimuth sidelobes.
  2. Uncancelled TX-to-RX / bumper DC leakage forced `dss_main.c:1241–1255` to impose brutal close-range gates (**`25 dB` SNR + `peakVal > 1750` for `< 5 m`**, **`20 dB` for `5–10 m`**), which **blinds close-range pedestrians and 2-wheelers** right in the AEB danger zone!

### Flaw 6 — No Velocity Disambiguation (`±15.18 m/s` BPM / `±7.59 m/s` DDM Aliasing)
- **What the code does:** `CHIRP_MRR_1` (dual-chirp CRT) was deleted and `MAX_VEL_POINT_CLOUD_PROCESSING_IS_ENABLED = 0`.
- **Impact:** Any target with $|v_r| > 7.59\text{ m/s}$ (`27 km/h`) aliases into TX3's `N/4` band; any target with $|v_r| > 15.18\text{ m/s}$ (`55 km/h`) flips TX2's phase by `180°`, projecting stationary walls into **V-shaped dynamic sky/ground ghosts (`TrackBug #1`)**.

### Flaw 7 — Disabled Doppler Peak Pruning & Unsorted `200`-Point Cap (`dss_data_path.c:1099, 1305`)
- **What the code does:** `pruneToPeaks()` on Doppler-CFAR is commented out (`line 1305`), and `rangeBasedPruning` hard-breaks at `MRR_MAX_OBJ_OUT = 200` in raw Doppler-line iteration order.
- **Impact:** High-RCS parked cars (`30–50 dB`) leak across `±2–3` Doppler bins (`-1.0` to `-1.8 m/s`), spawning false dynamic points (`TrackBug #5`). In cluttered urban scenes, hitting the `200`-point cap silently drops higher-Doppler-index moving vehicles!

### Flaw 8 — Dead PAR Quality Filter & Excessive `44 dB` RX Gain (`dss_data_path.c:3409`, `mrr_config_chirp_design_MRR120.h:61`)
- **What the code does:** `par = max_peak / mean_level; if (par < 1.0f) continue;` — mathematically, $\max(x) \ge \text{mean}(x)$ is **always $\ge 1.0$**, so this filter is **100% dead code**! Meanwhile, `RX_GAIN = 44 dB` saturates the IF chain on close-range metallic vehicles (`< 5 m`).

### Flaw 9 — Zero Mutual-Radar Interference Mitigation (`config_hwa_util.c:190`, `dss_main.c:1322`)
- **What the code does:** `interfZeroOutEn = 0` and `interferenceThreshold = 0xFFFFFF`.
- **Impact:** On Indian highways, oncoming 77 GHz ADAS vehicles cause wideband chirp-cross interference spikes that elevate the noise floor by `10–20 dB`, causing temporary blindouts.

### Flaw 10 — Telemetry Contract Drops True CFAR SNR & Noise Floor (`dss_data_path.c:2346, 3516`)
- **What the code does:** `detObj2DRaw.peakVal` stores raw ghost-subtracted `sumAbsRange` (which decays `-40 dB/dec` with $R^{-4}$, as confirmed in today's corner reflector logs), while `rangeSNRdB` is stored separately and **not** paired with the noise floor in standard TLV 1. Downstream perception cannot distinguish a weak target in a clean scene from a strong target in elevated interference/clutter.

---

### 3.1 Empirical Verification: Vision-Locked Corner Reflector Evidence (`2026-12-23`, `6,372` Frames)

Cross-referencing `mrr_18xx_dss` against **3 Vision-locked corner reflector sessions** (`session_20261223_121519`, `122525`, `123036` — `15,886` radar frames, `6,372` YOLO26 `person`+reflector matched frames, `10 cm` sheet-metal trihedral `+14.4 dBsm`) directly confirmed four of the DSP defects above with hard numbers (diagnostic plot: [`reports/corner_reflector_20261223/vision_locked_corner_reflector_analysis.png`](../../reports/corner_reflector_20261223/vision_locked_corner_reflector_analysis.png)):

| Empirical Observation (`6,372` Vision-Locked Frames) | Measured Value | DSP Root Cause Proven |
| :--- | :--- | :--- |
| **Constant `+8.5°` Elevation Pitch/Phase Bias** | `Z_up` p50 grows linearly from `+0.57 m` (`2–5 m`) → `+1.09 m` (`5–10 m`) → `+1.77 m` (`10–15 m`) → `+2.72 m` (`15–25 m`) → `+3.93 m` (`25–35 m`), locking onto **`+8.2° to +9.7°`** at every range; meanwhile true single-target $\sigma_z$ is **`2.5×–3×` tighter** than Day-0 (`0.20 m` at 3.5 m, `0.61 m` at 12.5 m). | **Flaw 2 + Flaw 5:** Inverted `sumIm` conjugation (`z_sign = -1`) **plus** commented-out `MmwDemo_rxChanPhaseBiasCompensation` (`dss_data_path.c:3329`) — a `~26°` uncalibrated TX2–TX1/TX3 phase offset (and/or bracket tilt) injects a permanent `+8.5°` elevation skew that pushed ground cars to `+3 m` in `TrackBug #9`! |
| **Close-Range Receiver Saturation (`R < 6 m`)** | `P90 + 40·log10(R)` is flat at **`85–89 dB`** across `8–25 m` (confirming true $R^{-4}$ power law, `-33.1 dB/dec` pooled / `-40.4 dB/dec` in `122525`), but **collapses by `-17 dB`** at `2.7 m` (`69.2 dB`) and `-8 dB` at `5.4 m` (`78.3 dB`) as `peakVal` clips at `~50–52 dB`. | **Flaw 8 + Flaw 10:** `PROFILE_MRR_RX_GAIN_VAL = 44 dB` saturates the IF chain on car-sized (`+14.4 dBsm`) targets inside `6 m`; and TLV 1 streams raw `peakVal` ($R^{-4}$) rather than Range-CFAR `rangeSNRdB` + `noise_db`. |
| **Mid-Range Detection Dropouts (`15–25 m`)** | Overall Vision-matched $P_d$ drops from `77–91%` (`0–5 m`) and `68–90%` (`5–10 m`) down to **`6.4%–32.4%`** at `15–25 m` (compounded when reflector faces away / body-only, which sits `22–25 dB` below reflector peak). | **Flaw 1 + Flaw 5:** `MmwDemo_computeGhostRemovedMapHWA` range-row subtraction + `uint32_t delta_q8` underflow crushes weaker VRU returns whenever static background occupies the same range bin. |
| **Hard `±57.5°` FOV Cutoff & Bright-Target Sidelobes** | Wide-angle detections drop from `n = 655 / 626` at `±55°` to **`n = 3 / 4`** at `±60°`; `2.8%` of `>= 38 dB` frames in `121519` exhibit same-range-Doppler azimuth sidelobe ghosts (`>= 12°` away). | **Flaw 3:** Unwindowed 8-ant azimuth FFT (`-13.2 dB` sidelobes) + `maxAllowedBin = 13/32` (`±54.3°`) hard clip. |
| **Reflector-Over-Body Margin & Cam-Rad Yaw** | Sheet-metal `10 cm` reflector delivers **`+22.7 to +25.7 dB`** above bare human body across `4–15 m`; radar-camera horizontal residual `du = -34.5 px` (`~ -1.9°` yaw nudge needed in `radar_camera_calib.json`). | Validates handheld `10 cm` sheet-metal reflector as a high-contrast target for future open-ground `r = 120 m` calibration and `compRxChanCfg` phase calibration! |

---

## 4. Designing the "Perfect DSP" for Our Use Case (AWR1843BOOST ADAS)

### 4.1 Design Philosophy: Clean 4D Point Cloud First
Our custom C++17 perception engine (DOGMa + 6D IMM-EKF + Stage 2D) already outperforms the onboard tracker on tracking, road-corridor carving, and scene classification. **The DSP's job is NOT to run fragile heuristics — its job is to deliver a calibrated, high-resolution, ghost-free, interference-immune 4D point cloud `(x, y, z, vr, snr_db, noise_db, azim_snr, subframe_id)` at a rock-solid 20 Hz.**

```mermaid
flowchart LR
    subgraph RF["Stage 1: Dual-Subframe RF (16 ms / 50 ms)"]
        SF0["SF0: MRR-120\n4-Subband DDMA\n(0.45m res, ±45 m/s)"]
        SF1["SF1: USRR-30\n3-TX TDM-MIMO\n(6.5cm res, 0.5-30m)"]
    end

    subgraph HWA["Stage 2-3: HWA Front-End"]
        INT["Interference Zeroing\n+ DC Bumper Calib"]
        FFT1["1D Range FFT\n(Blackman Window)"]
        FFT2["2D Doppler FFT\n(Hann Window)"]
    end

    subgraph DET["Stage 4: Detection & Disambiguation (C674x)"]
        CFAR["2D CFAR:\nOS-CFAR (Range)\n+ Pruned CA-SO (Doppler)"]
        DDMA["SF0: Empty-Band DDMA\nHypothesis Disambig\n(Zero Ghost Subtraction!)"]
        SUB["Sub-Bin Parabolic\nRange & Doppler Interp"]
    end

    subgraph AOA["Stage 5-6: Calibrated 3D AoA (C674x)"]
        CAL["12-Ant Complex\nPhase/Gain Calib"]
        AZ["Chebyshev 64-Bin FFT\n+ Multi-Peak\n(Phase 3: Capon MVDR)"]
        EL["Fixed-Sign Elevation\n+ 3D Spherical (x,y,z)"]
    end

    subgraph OUT["Stage 7: Rich TLV Out"]
        TLV["Top-400 Prioritized\n4D Points + SNR + Noise\n(3.125 Mbps UART)"]
    end

    SF0 --> INT
    SF1 --> INT
    INT --> FFT1 --> FFT2 --> CFAR --> DDMA --> SUB --> CAL --> AZ --> EL --> TLV
```

---

### 4.2 Stage 1 — Dual-Subframe Waveform Design (`50 ms` Frame = `20 Hz`)

Use `NUM_SUBFRAMES = 2` (`SUBFRAME_CONF_MRR_USRR`) to exploit the `45.8 ms` of currently idle RF time:

| Parameter | Subframe 0: **MRR-120 (Highway & Mid-Range)** | Subframe 1: **USRR-30 (Urban / VRU / Alley)** |
| :--- | :--- | :--- |
| **Role** | Long-range vehicles, oncoming highway traffic (`10–120 m`) | Pedestrians, 2-wheelers, parked cars, curbs, poles (`0.5–30 m`) |
| **MIMO Scheme** | **3-TX DDMA (4-Subband: TX1, TX2, TX3 + 1 Empty Band)** | **3-TX TDM-MIMO** (Zero BPM/DDM ghost cross-talk!) |
| **Start Freq / Bandwidth** | `76.01 GHz` / $B_{\text{eff}} = \mathbf{330\text{ MHz}}$ ($S = 16.1\text{ MHz/}\mu\text{s}$) | `77.01 GHz` / $B_{\text{eff}} = \mathbf{2.30\text{ GHz}}$ ($S = 56.25\text{ MHz/}\mu\text{s}$) |
| **Range Resolution ($\Delta R$)** | **`0.45 m`** *(1.5× sharper than current `0.68 m`)* | **`0.065 m` (`6.5 cm`)** *(10.5× sharper than current!)* |
| **Max Range ($R_{\max}$)** | **`105–115 m`** (`256` ADC samples @ `12.5 MHz`) | **`30 m`** (`512` ADC samples @ `12.5 MHz`) |
| **Chirps & Active Time** | `128` chirps, $T_{\text{PRI}} = 45\ \mu\text{s}$ → **`5.76 ms`** | `3 TX × 48 loops = 144` chirps, $T_{\text{PRI}} = 49\ \mu\text{s}$ → **`7.06 ms`** |
| **Doppler Resolution ($\Delta v$)** | **`0.34 m/s`** (`1.2 km/h`) | **`0.27 m/s`** (`1.0 km/h`) |
| **Max Unambiguous Velocity** | **`±43.5 m/s` (`±157 km/h`)** via 4-subband DDMA empty-band check | **`±13.0 m/s` (`±47 km/h`)** *(extended to `±26 m/s` with 1-hyp Doppler comp)* |
| **RX Gain** | `40 dB` (high sensitivity, no close saturation) | `32 dB` (clean linear dynamic range at `0.5–30 m`) |
| **Total RF Active Time** | **`5.76 + 7.06 = 12.82 ms`** out of `50 ms` (**25.6% duty cycle** — leaves `37 ms` for processing & thermal margin!) | |

**Why 4-Subband DDMA Beats Current BPM-Subtraction on MRR-120:**
- Assign chirp-to-chirp phase shifts on the 3 TX channels using AWR1843's hardware phase shifter:
  - `TX1`: $\Delta\phi_1 = 0^\circ$ (subband `0`)
  - `TX2`: $\Delta\phi_2 = 90^\circ$ (subband `N/4`)
  - `TX3`: $\Delta\phi_3 = 180^\circ$ (subband `N/2`)
  - **Subband `3N/4`: EMPTY (zero TX power!)**
- **How Disambiguation Works (Zero Ghost Subtraction!):** For any CFAR peak at Doppler bin $d$, test the 4 hypotheses $h \in \{0, 1, 2, 3\}$ for which subband is the true `TX1` peak. Under the **true hypothesis**, the 3 active subbands `{TX1, TX2, TX3}` have high energy AND the **empty subband has pure noise floor**! Under any false hypothesis, the empty subband lands on a real TX peak!
- **Result:** **3× TX power gain (`+4.8 dB` SNR = +32% longer detection range)**, **zero BPM V-line ghosts**, **unambiguous velocity up to `±43 m/s`**, and **zero damage to `detMatrix` or CFAR noise floor!**

---

### 4.3 Stage 2 — Interference Mitigation & DC Bumper Calibration
1. **HWA Interference Zeroing (`config_hwa_util.c`):** Enable `interfZeroOutEn = 1` with an adaptive per-frame ADC magnitude threshold (e.g. `4×` median ADC envelope). Zeroing corrupted ADC samples before 1D FFT recovers `10–15 dB` of lost SNR when facing oncoming 77 GHz radars.
2. **DC Range Signature Calibration (`calibDcRangeSigCfg.enabled = 1`):** Capture `64` chirps across range bins `0..4` (`0–3 m`) during open-lot / boot-time calibration and subtract the complex static TX-RX/bumper coupling vector before 1D FFT. This eliminates the `r < 1.35 m` phantom bumper target **at the RF level** and allows lowering the `< 5 m` SNR gate from `25 dB` down to `14–16 dB` so close-range pedestrians and 2-wheelers are never missed!

---

### 4.4 Stage 3 & 4 — Windowed FFTs, OS-CFAR & Sub-Bin Interpolation
1. **Windows:**
   - **1D Range FFT:** Blackman window (`-58 dB` sidelobes — stops a `40 dB` truck at `10 m` from masking a `10 dB` pedestrian at `12 m`).
   - **2D Doppler FFT:** Hann window (`-31.5 dB` sidelobes) + **re-enable `pruneToPeaks()`** on Doppler-CFAR (eliminates `±2–3` bin Doppler leakage tails around parked cars, `TrackBug #5`).
2. **OS-CFAR (Ordered-Statistics CFAR) in Range:**
   - Replace `cfarCadB_SO_withSNR` with **OS-CFAR** (`winLen = 16`, `guardLen = 2`, rank `k = 12` = 75th percentile) on the **unmodified** `detMatrix`.
   - *Why:* Unlike CA/CA-SO CFAR, OS-CFAR tolerates up to `4` interfering targets inside the reference window without raising the noise threshold — **directly defeating large-car-masks-pedestrian CFAR suppression**!
3. **Sub-Bin Parabolic Interpolation (Range & Doppler):**
   - Apply `quadraticInterpFltPeakLoc` (already in `dss_data_path.c` for angle!) to both **Range** and **Doppler** peaks before quantizing to `Q7` (`0.0078 m`). Cuts standstill Doppler ripple from `0.47 m/s` down to `< 0.15 m/s` and range jitter by `3×`.
4. **SNR-Prioritized Output Cap (`MRR_MAX_OBJ_OUT = 400`):**
   - Sort raw detections by `(in_path_priority, rangeSNRdB)` before truncating to `400` objects (easily fits inside `3.125 Mbps` UART at `20 Hz`: `400 pts × 16 B × 20 Hz = 128 KB/s` vs. `312 KB/s` UART capacity!).

---

### 4.5 Stage 5 & 6 — Calibrated 12-Antenna Array & Super-Resolution AoA
1. **Re-enable `MmwDemo_rxChanPhaseBiasCompensation`:**
   - Measure the `12` complex RX/TX channel weights once per radar hardware unit using our **sheet-metal `10 cm` corner reflector at `R = 10–15 m` boresight** (zero extra lab gear needed!). Store the 12 Q15 complex weights in flash/config.
2. **Fix Elevation Conjugation & 3D Spherical Projection:**
   - Change `dss_data_path.c:3445` to `sumIm += (ovr_im * tx2_re) - (ovr_re * tx2_im);` (true `+Z up`).
   - Compute `y = sqrt(max(0, R^2 - x^2 - z^2))` so 3D geometry is exact.
3. **Azimuth AoA Tier A (Immediate — Windowed 64-Bin FFT + Multi-Peak):**
   - Apply a **Dolph-Chebyshev (`-30 dB`) or Hann window** to the 8-antenna azimuth vector (drops sidelobes from `-13.2 dB` → **`-30 dB`**, killing `TrackBug #6` edge-wall sidelobe ghosts!).
   - Increase `numAngleBins` from `32 → 64`, expand valid search to `±60°`, **fix the dead PAR check** (`par < 2.2f` instead of `1.0f`), and **enable `multiObjBeamFormingCfg.enabled = 1`** (`multiPeakThrsScal = 0.25f`) so 2 targets in the same `(range, doppler)` bin resolve cleanly.
4. **Azimuth AoA Tier B (Ideal — Capon / MVDR Beamformer on C674x):**
   - On the 8-element virtual azimuth ULA, form the diagonally loaded spatial covariance matrix $\mathbf{R}_{xx} = \mathbf{x}\mathbf{x}^H + \epsilon \mathbf{I}$ (using forward-backward spatial smoothing with `L = 6` subarrays so coherent multipath targets decorrelate!), invert the tiny `6×6` Hermitian matrix on C674x (`~15 µs` per detected point = **`< 3 ms`** for `200` points!), and evaluate $P_{\text{MVDR}}(\theta) = \frac{1}{\mathbf{a}^H(\theta) \mathbf{R}_{xx}^{-1} \mathbf{a}(\theta)}$.
   - **Payoff:** Effective azimuth resolution tightens from **`~14.3°` → `~5°–7°`** (separating two side-by-side 2-wheelers at `15 m`!) with dramatically lower sidelobes — using the **exact same AWR1843BOOST hardware**.

---

### 4.6 Stage 7 — Ideal TLV 1 Point-Cloud Output Contract
Extend TLV 1 per-point stride from `12 B` → `16 B` (keeping `Q7` or `Q8` precision):
- `x, y, z` (`int16` Q7, `+Z up`, `y = sqrt(R^2 - x^2 - z^2)`)
- `doppler` (`int16` Q7, sub-bin interpolated, disambiguated)
- `snr_db` (`uint16` Q8 — **true CFAR SNR in dB**, NOT raw power!)
- `noise_db` (`uint16` Q8 — **local CFAR noise floor**, allowing exact `RCS_dB = snr_db + noise_db + 40 log10(R) - 2G(θ)`!)
- `azim_snr` (`uint8` — angle spectrum quality/PAR) + `subframe_id` (`uint8` — `0 = MRR120`, `1 = USRR30`)

---

## 5. Phased Execution Roadmap (For DSP Team Handoff)

| Phase | Effort | Exact Changes in `mrr_18xx_dss` | Immediate Measurable Gain |
| :--- | :---: | :--- | :--- |
| **Phase 1: Surgical Hotfixes** *(Zero Architecture Risk)* | **1–2 Days** | 1. Fix `sumIm` Z-conjugation (`dss_data_path.c:3445`) & 3D `y = sqrt(R²-x²-z²)`.<br>2. Fix `uint32_t` underflow in `delta_q8` (`maxNorm > maxGhost ? ... : 0`).<br>3. Apply **Chebyshev/Hann window** to 8-ant `azimuthIn` + `numAngleBins = 64`.<br>4. Re-enable Doppler `pruneToPeaks()` (`line 1305`) & fix dead `par < 1.0f` (`line 3409`).<br>5. Re-enable `MmwDemo_rxChanPhaseBiasCompensation` (calibrated with our `10 cm` corner reflector).<br>6. Enable `multiObjBeamFormingCfg.enabled = 1` (`multiPeakThrsScal = 0.25f`). | Fixes inverted Z; eliminates `±36°` edge-wall sidelobe ghosts; stops parked-car Doppler tails; resolves 2 targets per range-Doppler cell; tightens Z & azimuth accuracy. |
| **Phase 2: Detection & Velocity Overhaul** | **1–2 Weeks** | 1. Replace `computeGhostRemovedMapHWA` with **4-subband DDMA empty-band disambiguation** (`±43 m/s` unambiguous).<br>2. Replace Range CA-SO with **OS-CFAR** (`k = 0.75 N`).<br>3. Add **sub-bin parabolic Range & Doppler interpolation** + SNR-sorted `400`-pt cap.<br>4. Stream both `rangeSNRdB` + `noise_db` in TLV 1. | Eliminates BPM V-line ghosts & weak-target erasure; stops big-car CFAR masking of pedestrians; cuts standstill Doppler jitter `< 0.15 m/s`; unlocks true absolute RCS. |
| **Phase 3: Ideal Dual-Subframe + Super-Res DSP** | **3–4 Weeks** | 1. Enable **Dual-Subframe (`SUBFRAME_CONF_MRR_USRR`)**: `MRR-120` (`0.45 m`) + `USRR-30` (`6.5 cm` 3-TX TDM).<br>2. Enable **HWA Interference Zeroing** + **DC Bumper Calibration** (lower `< 5 m` gate to `14–16 dB`).<br>3. Implement **Forward-Backward Smoothed Capon/MVDR** azimuth estimator on C674x. | `10×` sharper urban VRU/alley point clouds (`6.5 cm`); `2×` sharper azimuth resolution (`~6°`); mutual-radar highway immunity; full close-range VRU sensitivity. |
