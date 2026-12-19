# TI AWR1843BOOST Radar Point-Cloud Characterization Protocol (Plan #131)

> **Purpose:** Standard, reproducible experimental protocol to empirically measure how our TI AWR1843BOOST (Custom MRR 3.125 Mbps) DSP observes real-world targets, clutter, multipath, and ego-motion—before locking parameters for our standalone custom perception tracker (`Phase 2`) and Android real-time engine (`Phase 3`).  
> **Navigation Hub:** [`00_CUSTOM_RADAR_PERCEPTION_MASTER_MIND_MAP.md`](00_CUSTOM_RADAR_PERCEPTION_MASTER_MIND_MAP.md)

---

## Division of Labor: Phone vs. PC

- **Android Phone (RoadSense App — No Code Changes Needed):** Record normal drives or short 20–30 s controlled clips using RoadSense's standard **Record** button (Camera + Radar + 200 Hz IMU + GNSS + CAN) and pull sessions to the PC via `sync_and_process_logs.bat` or the Web Dashboard.
- **PC (`tools/radar_characterization/run_characterization.py` — 100% Automated):** Parses raw `radar_frames.bin`, `*_vision_tracks.json`, and `*_with_vision.mcap`, runs all 7 physics analyzers, generates 6 PNG charts + HTML/Markdown report, and writes the ~3 KB `radar_sensor_profile.json`.

---

## Test 0: Automated Vision-Guided Fleet Characterization (Zero Fieldwork — Run First!)

Mines all existing RoadSense drives (`logs/`, `D:\Work\Android_logs`, `tools/vision/output/json/`, and `tools/vision/output/mcap/`) to immediately establish our Day-0 empirical baseline:

```powershell
conda run -n roadsense-mcap python tools/radar_characterization/run_characterization.py `
    --fleet logs/ `
    --archive-dir D:\Work\Android_logs `
    --vision-dir tools/vision/output/json/ `
    --mcap-dir tools/vision/output/mcap/
```

**Outputs:**
1. Empirical Z-scatter curve $\sigma_z(R)$ & 3D `myDBSCAN` shattering rate.
2. Standstill Doppler & spatial jitter distribution vs. onboard's `0.05 m/s` gate.
3. Empirical two-way azimuth antenna gain roll-off LUT $2 G_{\text{dB}}(\theta)$.
4. **Class × Range Signature Matrix** (`truck_bus`, `car`, `two_wheeler`, `person`, `in_fov_unmatched` across `0–15, 15–30, 30–50, 50–80 m`).
5. Multipath $\Delta\text{SNR}$ signatures & onboard 2 m Y-row false deletion audit.
6. Pure-Radar Doppler RANSAC & Phone IMU gyro accuracy vs. VCU CAN.
7. Onboard TLV 3 recall, standstill dropout, track churn, and in-FOV false-positive audit.

---

## Controlled Field Tests (Tests 1–6)

Run these short, targeted 20–30 s recordings outdoors to fill any controlled gaps not isolated in general road driving (especially isolated foliage, signboards, overhead gantries, and clean azimuth sweeps). Name session notes clearly using the suggested tags below.

| Test ID | Scenario | Physical Setup & Recording Action (RoadSense App) | Primary Parameters Calibrated |
| :--- | :--- | :--- | :--- |
| **Test 1** | **Static Reference & Distance Ladder** | Park vehicle (engine/motor OFF, zero ego motion) in an open lot. Place a parked vehicle or metallic reflector at **5 m, 10 m, 20 m, 35 m, 50 m, 70 m** along boresight (`X ≈ 0`). Record 20–30 s per stop (or one continuous session pressing RoadSense **Bookmark** at each distance). | Exact $\sigma_R(R)$, $\sigma_\theta(R)$, $\sigma_z(R)$ Z-trust cutoff, standstill Doppler floor, and static range bias. |
| **Test 2** | **Azimuth Antenna Sweep** | Place a single isolated metallic pole or parked car at `12–15 m`. Slowly rotate the radar mount (or drive a slow circular arc keeping target at ~15 m) from `-55°` to `+55°` azimuth over 30 s. | Exact two-way azimuth gain LUT $2 G_{\text{dB}}(\theta)$ and FOV-edge azimuth distortion. |
| **Test 3A** | **Clutter Zoo: Windy Foliage** | Aim radar + camera at roadside trees/bushes moving in the breeze at `5–20 m` (20 s stationary + 1 slow pass at `10 km/h`). Tag: `char_t3_foliage`. | Foliage `RCS_cal` upper bound, temporal `SNR_std`, and leaf micro-Doppler floor. |
| **Test 3B** | **Clutter Zoo: Metal Signboards & Poles** | Aim at isolated metal roadside signboards / lamp posts at `8–25 m` (20 s stationary + 1 slow pass). Tag: `char_t3_signboard`. | Specular point-like RCS vs. spatial extent signature (distinguishing signboards from vehicles). |
| **Test 3C** | **Clutter Zoo: Overhead Gantry / Bridge** | Drive straight underneath an overhead highway gantry, pedestrian bridge, or tall traffic-signal boom from `60 m -> 0 m`. Tag: `char_t3_gantry`. | Close-range ($<22\text{ m}$) weighted-Z elevation ramp and near-field elevation beam exit signature. |
| **Test 3D** | **Clutter Zoo: Clean Reference Targets** | Isolated parked car, 2-wheeler, and walking pedestrian (radial + lateral) at `10–30 m`. Tag: `char_t3_ref_targets`. | Ground-truth reference separation vs. 3A/3B/3C. |
| **Test 4** | **Multipath & Mirror-Wall Stress** | Drive alongside a continuous metallic guardrail or concrete divider with a lead car `10–25 m` ahead; also follow a large truck/bus closely. Tag: `char_t4_multipath`. | Mirror-wall ghost geometry ($x_g \approx 2 x_{\text{wall}} - x_t$), double-bounce ($2R, 2v_r$), and trailing wake bounds. |
| **Test 5** | **Dynamic Resolution & Cross-Traffic** | (a) Two vehicles/2-wheelers passing side-by-side (`1.5–2.5 m` apart); (b) pedestrian/2-wheeler crossing **perpendicularly** ($90^\circ$, near-zero Doppler) at `10–20 m`. Tag: `char_t5_dynamic`. | Polar DBSCAN separation limits & Static-to-Dynamic cross-cell promotion tuning. |
| **Test 6** | **Ego-Motion & Creep Transition** | Stop (`5 s`) → slow creep (`2–5 km/h`) → cruise (`30 km/h`) → full stop (`5 s`) → tight U-turn. Repeat once with VCU CAN disconnected (optional). Tag: `char_t6_ego`. | ZUPT standstill lock hysteresis, RANSAC creep accuracy, and Phone 200 Hz IMU gyro yaw scaling. |

---

## Ingesting Controlled Test 3 Clips (`clutter_manifest.json`)

Once you sync Test 3 clips to your PC, create a small manifest JSON pointing each clutter label to its synced session folder(s):

```json
{
  "foliage": ["logs/session_YYYYMMDD_HHMMSS"],
  "signboard": ["logs/session_YYYYMMDD_HHMMSS"],
  "overhead_gantry": ["logs/session_YYYYMMDD_HHMMSS"],
  "parked_car": ["logs/session_YYYYMMDD_HHMMSS"]
}
```

Then re-run:
```powershell
conda run -n roadsense-mcap python tools/radar_characterization/run_characterization.py `
    --fleet logs/ `
    --vision-dir tools/vision/output/json/ `
    --clutter-manifest tools/radar_characterization/clutter_manifest.json
```
