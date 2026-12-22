# TI AWR1843BOOST Corner Reflector Characterization & Field Testing Guide

> **Document Name:** `CORNER_REFLECTOR_CHARACTERIZATION_FIELD_GUIDE.md`  
> **Location:** `intel/Classifier_Training/CORNER_REFLECTOR_CHARACTERIZATION_FIELD_GUIDE.md`  
> **Hardware Under Test:** TI AWR1843BOOST (77 GHz FMCW, Custom MRR 3-TX BPM HWA, `3.125 Mbps` UART, `20 Hz`) mounted on test vehicle  
> **Companion Documents:**  
> - Existing Fleet & Road Test Protocol: [`RADAR_CHARACTERIZATION_TEST_PROTOCOL.md`](RADAR_CHARACTERIZATION_TEST_PROTOCOL.md)  
> - Phase 1 Empirical Baseline Deep-Dive: [`02_Radar_Sensor_Characterization_and_Classifier_Training_Deep_Dive.md`](02_Radar_Sensor_Characterization_and_Classifier_Training_Deep_Dive.md)  
> - Active Sensor Physics Profile: [`app/src/main/assets/radar_sensor_profile.json`](../../app/src/main/assets/radar_sensor_profile.json)  
> - Tracker & DSP Quirk Post-Mortems: [`Tracker_changelog.md`](../RADAR_PROCESSING/Tracker_changelog.md)  
> **Scope:** Dual-phase field reference — **Phase A (Today's First Pass with Makeshift Foil + Cardboard Reflector)** and **Phase B (Full Precision Qualification with Machined Calibrated Corner Reflector)**.

---

## 1. Where This Fits in Our Existing Radar Characterization Plan

Before today, our Phase 1 radar characterization (`Plan #131`, `tools/radar_characterization/`) mined **34 uncontrolled road drives (501,583 radar frames + 9 Vision MCAPs)** to build our Day-0 physics profile (`radar_sensor_profile.json`). That fleet baseline revealed **6 critical properties** of our exact AWR1843BOOST Custom MRR firmware — and also exposed **specific blind spots** that *only* a controlled corner reflector test can resolve:

| Property / Parameter | Day-0 Uncontrolled Fleet Measurement (`radar_sensor_profile.json`) | Why a Controlled Corner Reflector Test Is Needed |
| :--- | :--- | :--- |
| **Range vs. SNR Decay** | **`-3.06 dB/decade`** at boresight (NOT free-space `-40 dB/dec`!) because TI DSP outputs Range-CFAR-normalized SNR (`snr_db = peakVal / 512 × 6.0206`). | Street data mixes trucks at 60 m with cars at 10 m (survivorship bias). Moving **one constant-RCS reflector** from `3 m → 75 m` isolates true CFAR SNR decay, Fresnel ground-bounce nulls, and exact max detection range. |
| **Two-Way Azimuth Antenna Gain LUT** | 25-point LUT (`-60°` to `+60°`) shows **left/right asymmetry** (`-20°: -6.0 dB` vs `+20°: -1.5 dB`) and an **artificial rebound** at `±60°` (`-3.6/-4.6 dB` vs `-8.7 dB` at `-50°`). | Roadside walls bias wide-angle street samples. A **constant-radius reflector sweep** separates true antenna + vehicle-bumper gain pattern and mounting squint from road geometry bias. |
| **Hard Azimuth FOV Edge & Sidelobe Alias** | DSP `dss_data_path.c` runs an **unwindowed** 8-antenna azimuth FFT capped at `maxAllowedBin = 13/32` (**`±54.3°`**). Walls beyond `±55°` alias inward by $\Delta\sin\theta = \pm 3/8$ (`TrackBug #6`). | Sweeping the reflector cleanly through `50° → 55° → 60° → 70°` directly maps the FOV cliff and confirms the exact sidelobe ghost jump angle and `-13 dB` amplitude ratio. |
| **Elevation (`Z`) Polarity & Scatter** | Raw DSP Z is **inverted** (`z_sign = -1.0`, `TrackBug #9`), with $\sigma_z(R) = 0.38 + 0.115 R\text{ m}$ (unreliable past `~10–12 m`). | Placing a single isolated reflector at 4 known heights (`0.2 m` to `3.0 m`) directly measures radar pitch tilt, confirms Z polarity, and bounds true elevation accuracy without street clutter. |
| **Polar Noise & Quantization** | Range bin $\approx 0.68\text{ m}$ ($\sigma_R \approx 0.05\text{–}0.22\text{ m}$), boresight $\sigma_\theta \approx 0.47^\circ$, Doppler bin $= 0.4744\text{ m/s}$, standstill Doppler ceiling $= 0.65\text{ m/s}$, `Q7` step $= 0.0078\text{ m}$. | Controlled stationary dwells verify true per-angle $\sigma_\theta(\theta) \propto 1/\cos^2\theta$, static range/angle bias, and zero-Doppler vs. moving-reflector SNR. |
| **Resolution & CFAR Masking** | Sparse point counts (`2 pts` for cars past `15 m`), bumper mask `r < 1.35 m`, unverified two-target Rayleigh separation. | Two-target spacing and big-next-to-small reflector tests directly measure real range/azimuth resolution and when a high-RCS car masks an adjacent pedestrian/2-wheeler. |

---

## 2. Physics of a 77 GHz Corner Reflector: Makeshift vs. Precision Calibrated

At **$f = 77\text{ GHz}$**, the radar wavelength is tiny:
$$\lambda = \frac{c}{f} \approx \mathbf{3.89\text{ mm}}$$

### 2.1 Theoretical Peak RCS by Corner Reflector Size ($77\text{ GHz}$)

For a **triangular trihedral** (three right-isosceles triangular plates joined along inner edge length $a$):
$$\sigma_{\text{tri}} = \frac{4\pi a^4}{3 \lambda^2} \approx 2.76 \times 10^5 \cdot a^4 \quad [\text{m}^2], \qquad \sigma_{\text{dBsm}} = 10 \log_{10}(\sigma_{\text{tri}})$$
*(If your reflector uses three **square** plates of edge $a$, multiply $\sigma$ by $9\times$, i.e. add **$+9.54\text{ dB}$**.)*

| Inner Seam Edge $a$ | Triangular Trihedral Theoretical RCS | Square Trihedral Theoretical RCS | Equivalent Real-World Road Target | Approx. Reflector Far-Field $R_{\text{ff}} \approx \frac{2a^2}{\lambda}$ |
| :---: | :---: | :---: | :--- | :---: |
| **8 cm** (`0.08 m`) | `11.3 m²` (**`+10.5 dBsm`**) | `102 m²` (`+20.1 dBsm`) | Compact hatchback / motorcycle (broadside) | `3.3 m` |
| **10 cm** (`0.10 m`) | `27.6 m²` (**`+14.4 dBsm`**) | `249 m²` (`+24.0 dBsm`) | Passenger car (typical rear/front) | `5.1 m` |
| **15 cm** (`0.15 m`) | `140 m²` (**`+21.5 dBsm`**) | `1,259 m²` (`+31.0 dBsm`) | Large SUV / bus / truck rear | `11.6 m` |
| **20 cm** (`0.20 m`) | `442 m²` (**`+26.5 dBsm`**) | `3,979 m²` (`+36.0 dBsm`) | Heavy commercial truck / metallic gantry | `20.5 m` |
| **25 cm** (`0.25 m`) | `1,079 m²` (**`+30.3 dBsm`**) | `9,715 m²` (`+39.9 dBsm`) | Very bright calibration beacon (risk of close-range saturation!) | `32.1 m` |

> **Rule of Thumb for Everyday Targets:** Pedestrian $\approx -3\text{ to } 0\text{ dBsm}$ · Two-wheeler $\approx +3\text{ to } +6\text{ dBsm}$ · Passenger car $\approx +10\text{ to } +18\text{ dBsm}$ · Truck/bus $\approx +20\text{ to } +30\text{ dBsm}$.

### 2.2 What Your Makeshift Foil + Cardboard Reflector CAN and CANNOT Measure

Because $\lambda = 3.89\text{ mm}$, the quarter-wavelength phase tolerance is only **$\lambda/4 \approx 0.97\text{ mm}$**:
- **Orthogonality Error ($90^\circ \pm \Delta\alpha$):** A $1^\circ\text{–}2^\circ$ error in the $90^\circ$ dihedral corners of cardboard splits the retro-reflected beam and lowers peak RCS by **6–15 dB** compared to the table above.
- **Foil Wrinkles & Seams:** Surface bumps $> 0.5\text{ mm}$ scatter mmWaves diffusely, reducing peak RCS by **3–10 dB** and causing small amplitude ripples if the reflector is rotated relative to the radar.
- **The Key Insight:** Even if your makeshift reflector's *actual* RCS is `10 dB` lower than theory (say `+10 dBsm` instead of `+20 dBsm`), **as long as the reflector stays rigid and pointed straight back at the radar**, its RCS $\sigma_{\text{actual}}$ is a **fixed constant** across every test stop!

| Measurement Goal | Phase A: Makeshift Foil + Cardboard (TODAY) | Phase B: Machined Calibrated Reflector |
| :--- | :---: | :---: |
| **Relative Azimuth Gain Roll-Off Curve** $2G_{\text{dB}}(\theta) - 2G_{\text{dB}}(0^\circ)$ | **EXCELLENT** *(self-cancels unknown $\sigma_0$)* | **GOLD** *(sub-0.5 dB repeatability)* |
| **Relative Range vs. SNR Curve & CFAR Slope** (`dB/decade`) | **EXCELLENT** *(constant $\sigma_0$ across range)* | **GOLD** |
| **Hard FOV Cutoff (`±54.3°`) & Sidelobe Alias Angle** | **EXCELLENT** | **GOLD** |
| **Range / Azimuth Bias, Mounting Squint & Polar Jitter ($\sigma_R, \sigma_\theta$)** | **EXCELLENT** | **GOLD** |
| **Elevation Z-Polarity (`z_sign`) & $\sigma_z(R)$ Scatter Growth** | **EXCELLENT** | **GOLD** |
| **Two-Ray Ground Bounce (Fresnel Null) Characterization** | **EXCELLENT** | **GOLD** |
| **Two-Target Resolution & CFAR Masking Behavior** | **GOOD** *(relative separation limits)* | **GOLD** *(exact $\Delta\text{RCS}$ masking ratio)* |
| **Absolute RCS Zero-Point Calibration** (`SNR ↔ dBsm`) | **NO** *(unknown foil/angle loss)* | **REQUIRED** |
| **Certified Max Detection Range for a `10 dBsm` / `0 dBsm` Target** | **APPROXIMATE ONLY** | **REQUIRED** |
| **Bumper / Radome Exact dB Insertion Loss Sign-Off** | **GOOD (A/B relative)** | **GOLD** |

### 2.3 Quick Mechanical Hardening Checklist for Your Makeshift Reflector (5 Mins Before Going Out)
1. **Smooth the Foil:** Re-smooth aluminum foil flat against the cardboard with a credit card / ruler using glue stick or spray adhesive (avoid air bubbles and loose flapping corners).
2. **Check the $90^\circ$ Corners:** Hold a notebook corner, set square, or L-ruler inside all 3 seams and **reinforce the back with rigid cardboard gussets + duct tape** so the $90^\circ$ angle cannot flex in the wind or when carried.
3. **Mark the True Aim Axis (CRITICAL!):** A trihedral's retro-reflection axis points along the **$(1, 1, 1)$ space diagonal** — **tilted $35.26^\circ$ upward** relative to any single flat face!
   - *Common Mistake:* Placing one flat face horizontally on a table aims the reflector **$35^\circ$ into the sky**, losing 6–12 dB!
   - *Correct Orientation:* Tilt the reflector forward on its stand (or mount it in a diamond/cradle bracket) so that when you look from the radar toward the reflector, **all three faces look symmetric and equal in area** (the center vertex sits dead-center behind the open triangular mouth, horizontal at radar height).
4. **Mount on a Non-Metallic Support:** Tape/clamp it onto a **PVC pipe, wooden broomstick, cardboard box stack, or plastic stool** — never a thick steel tripod pole right behind the open mouth, and **never hold it pressed against your chest**.

---

## 3. Critical Field Physics Traps (Avoid These 6 Mistakes!)

1. **Operator Body Contamination (Trap #1):**
   - A human standing behind the reflector has RCS $\approx 0\text{ dBsm}$ and sits inside the same `0.68 m` range bin, corrupting SNR and Doppler.
   - **Rule:** For every static stop, set the reflector on its stand and **walk $\ge 4\text{ m}$ behind or completely outside the azimuth sector** during the 10 s dwell. For continuous walking sweeps, hold the reflector out to your side/front on a **`1.5–2.0 m` wooden or PVC pole** so your body is in a different range/azimuth bin!
2. **Two-Ray Ground Bounce / Fresnel Multipath Nulls (Trap #2 — HUGE at 77 GHz!):**
   - Direct radar rays and asphalt-reflected rays interfere constructively and destructively vs. range. For radar height $h_r$ and reflector height $h_t$, adjacent deep nulls are spaced by:
     $$\Delta R_{\text{null}} \approx \frac{R^2 \lambda}{2 h_r h_t}$$
   - Example ($h_r = h_t = 0.65\text{ m}$, $\lambda = 3.89\text{ mm}$): Null spacing is **`0.46 m` at `R = 10 m`**, **`1.04 m` at `15 m`**, **`1.84 m` at `20 m`**, **`4.1 m` at `30 m`**, and **`11.5 m` at `50 m`**!
   - If a static stop accidentally lands in a Fresnel null, SNR can drop **10–20 dB** and look like a dead radar!
   - **Rule:** During range tests, **always combine discrete stops with a slow continuous radial walk (`S2B`)**, OR nudge the reflector radially by `±0.5 m` at each stop so PC analysis fits the **upper Fresnel envelope**. During azimuth sweeps (`S1`), keep **$R$ and $h_t$ strictly constant** (using a taut rope!) so the ground-bounce phase stays identical across all angles!
3. **CFAR Clutter Masking (Trap #3):**
   - Because AWR1843 computes Range-CFAR SNR against neighboring range cells, any bright parked car, steel shutter, or wall within `±4 m` of your reflector's range ring artificially raises the local noise floor and **depresses measured SNR**.
   - **Rule:** Pick a wide-open asphalt lot or straight empty test track with **$\ge 15\text{–}20\text{ m}$ clearance** on both sides, and always run **Scenario `S0` (Empty Background)** first.
4. **Near-Field Saturation & Bumper Mask (Trap #4):**
   - RoadSense's custom tracker masks `r < 1.35 m`, and a large reflector (`> 20 dBsm`) closer than `3 m` can clip the AWR1843 receiver LNA/IF stage, flattening SNR.
   - **Rule:** Start all sweeps at **`R >= 3 m`** (prefer `R = 10 m` or `15 m` for azimuth sweeps).
5. **Aiming Inconsistency During Azimuth Sweeps (Trap #5):**
   - A trihedral has a wide $\approx \pm 15^\circ\text{–}20^\circ$ (`3 dB`) retro-reflection cone, which makes it very forgiving — **provided you rotate the reflector to face the vehicle at each azimuth stop** rather than keeping it facing parallel to the car's bumper!
   - **Rule:** At every angle $\theta$, aim the reflector mouth **straight back toward the radar bumper** (along the taut rope line).
6. **Vehicle Movement / Engine Vibration (Trap #6):**
   - Keep vehicle **parked, handbrake engaged, engine/motor OFF** (if 12V battery/power bank supports radar) so chassis vibration doesn't smear static Doppler. If engine must idle, note `engine_idle=true` in session notes.

---

## 4. Site Preparation & 5-Minute Ground Layout (Zero Surveyor Tools Needed)

### 4.1 Required Field Kit
- Vehicle with **TI AWR1843BOOST mounted** at its normal operating height ($h_r$ — measure from flat ground to antenna center with tape measure!) + Android phone running **RoadSense** (Camera + Radar + IMU enabled).
- **Corner Reflector** (makeshift today; machined calibrated later) + **non-metallic stand** placing reflector center at exact height **$h_t = h_r$** (same height as radar!).
- **1.5–2.0 m wooden/PVC pole** (for continuous walking sweeps `S1B`, `S2B`, `S4`, `S6`).
- **Measuring tape** (minimum 15 m, or 30–50 m reel) + **non-metallic twine/rope** cut to **`10.0 m`** (or **`15.0 m`**) with knots at `10 m` and `15 m`.
- **Chalk / masking tape / plastic cones** (non-metallic!) to mark ground stations.

### 4.2 Establishing True Radar Origin `O` and Boresight (`0°`)
1. Park vehicle on **flat, level asphalt** facing the longest open stretch (`≥ 60 m` ideal, `≥ 35 m` minimum).
2. Drop a plumb line (stone on string) straight down from the **center of the AWR1843 PCB antenna** to the ground. Mark **`O = (0, 0)`** with chalk.
3. Establish the **True Vehicle Centerline (`+Y` axis, `0°` azimuth):**
   - Stretch a string from the vehicle's rear-center emblem/axle straight underneath the center of the front bumper through `O` and out to `20–30 m` ahead. Mark chalk ticks every `5 m` along `+Y`.
   - *(Note: If the radar is mounted off-center by $\Delta X_{\text{mount}}$, offset the boresight ray parallel to the vehicle centerline by $\Delta X_{\text{mount}}$ so `0°` is truly perpendicular to the radar PCB face — measure any deliberate mount yaw angle separately!)*

### 4.3 Taut-Rope Arc Layout Table (`R = 10.0 m` and `R = 15.0 m`)

Anchor one end of your non-metallic rope directly at **`O = (0, 0)`** (under the radar) with a non-metallic water bottle / brick. Walk the taut rope out to mark the arc points using either **(a) Cartesian $(X, Y)$ offsets** OR **(b) Chord Step Spacing along the arc**:
- At **`R = 10.0 m`**: Every **`10°` step = `1.74 m`** straight-line chord (`5°` step = `0.87 m`).
- At **`R = 15.0 m`**: Every **`10°` step = `2.61 m`** straight-line chord (`5°` step = `1.31 m`).

```text
                           +Y (0° Boresight)
                                 ▲
                        -10°     │     +10°
                  -20°     ●     ●     ●     +20°
             -30°    ●           │           ●    +30°
         -40°   ●                │                ●   +40°
      -50°  ●                    │                    ●  +50°
    -55° ●  ····· DSP ±54.3° FFT Cutoff Cliff ·····    ● +55°
   -60° ●                        │                      ● +60°
  -70° ●                         │                       ● +70°
  ──────●────────────────────────O────────────────────────●──────► +X (Right)
                             [VEHICLE]
                        (Radar at O=(0,0))
```

| True Azimuth $\theta$ | `R = 10.0 m`: $(X_{\text{right}}, Y_{\text{fwd}})$ | `R = 15.0 m`: $(X_{\text{right}}, Y_{\text{fwd}})$ | What We Expect to Observe on AWR1843BOOST |
| :---: | :---: | :---: | :--- |
| **`0°`** *(Boresight)* | `(0.00 m, 10.00 m)` | `(0.00 m, 15.00 m)` | Peak reference gain **`0.0 dB`**, tightest $\sigma_\theta \approx 0.5^\circ$. |
| **`±5°`** | `(±0.87 m, 9.96 m)` | `(±1.31 m, 14.94 m)` | Checks boresight squint / peak offset (should be within `±0.5 dB` of `0°`). |
| **`±10°`** | `(±1.74 m, 9.85 m)` | `(±2.60 m, 14.77 m)` | Main lobe plateau (`~ -0.5 to -1.5 dB`). |
| **`±15°`** | `(±2.59 m, 9.66 m)` | `(±3.88 m, 14.49 m)` | Fleet LUT showed `3.5 dB` L/R asymmetry here — **verify if real!** |
| **`±20°`** | `(±3.42 m, 9.40 m)` | `(±5.13 m, 14.10 m)` | Main lobe roll-off begins (`~ -1.5 to -3.5 dB`). |
| **`±30°`** | `(±5.00 m, 8.66 m)` | `(±7.50 m, 12.99 m)` | Mid-FOV (`~ -4 to -6 dB`); near edge of smartphone camera HFOV. |
| **`±40°`** | `(±6.43 m, 7.66 m)` | `(±9.64 m, 11.49 m)` | Wide-FOV (`~ -6 to -7 dB`); azimuth beam widens by $1/\cos 40^\circ = 1.31\times$. |
| **`±50°`** | `(±7.66 m, 6.43 m)` | `(±11.49 m, 9.64 m)` | Near FOV edge (`~ -7.5 to -9 dB`); check angle linearity distortion. |
| **`±55°`** | `(±8.19 m, 5.74 m)` | `(±12.29 m, 8.60 m)` | **CRITICAL CLIFF:** Just outside DSP `maxAllowedBin = 13/32` (`±54.3°`)! |
| **`±60°`** | `(±8.66 m, 5.00 m)` | `(±12.99 m, 7.50 m)` | **Sidelobe Alias Zone:** Unwindowed FFT wraps strong peak inward to **`±29.4°`** ($\sin 60^\circ - 3/8$)! |
| **`±70°`** | `(±9.40 m, 3.42 m)` | `(±14.10 m, 5.13 m)` | **Sidelobe Alias Zone:** Strong peak aliases to **`±34.4°`** ($\sin 70^\circ - 3/8$) or drops out. |

---

## 5. RoadSense App Recording & Bookmarking Workflow (Zero Code Changes)

Use the existing RoadSense Android app identically across **Phase A (Today)** and **Phase B (Calibrated Reflector)**:

1. **Preflight Check (Before Scenario `S0`):**
   - Open RoadSense → check the `IDLE` Preflight panel:
     - **Radar:** Connected at `3.125 Mbps`, steady `20 Hz` (`0` drops).
     - **Camera:** Enabled (`AUTO ROAD AE` + `Infinity Focus` locked) — gives visual verification of every reflector placement and enables `S9` extrinsic check automatically!
     - **IMU & GNSS:** Active (confirms vehicle is strictly stationary).
   - **Tag Session Metadata** before tapping `REC`:
     - Set `notes` to the structured tag for each scenario, e.g.:
       - Today (Makeshift): `cr_makeshift_a15cm_S1A_az_10m` *(adjust `aXXcm` to your reflector's inner edge length!)*
       - Later (Calibrated): `cr_calibrated_10dbsm_S1A_az_10m`
2. **Record One Separate Session Per Scenario (`S0`, `S1A`, `S1B`, `S2A`, `S2B`, ...):**
   - Keeping each scenario in its own short 1–3 minute session prevents one botched stop from ruining an entire 20-minute recording and makes automated PC parsing trivial.
3. **Standard `EVENT → BRAKE` Dwell Bookmarking Protocol:**
   - We reuse the exact RoadSense 4-way swipe bookmark convention from `01_DOGMa_Scene_Classifier_Training_and_Calibration_Guide.md`:
     - Place reflector at Stop #k → walk clear (`≥ 4 m` away) → tap **`EVENT`** *(dwell START — hold clean for **10 seconds = 200 frames**)*.
     - After 10 s → tap **`BRAKE`** *(dwell END — safe to walk in and move reflector to Stop #k+1)*.
     - If a passing car/person accidentally enters the lot mid-dwell, tap **`FALSE_ALARM`** to invalidate that window and repeat the 10 s dwell!
   - *(Solo Operator Tip: If testing completely alone without a partner sitting in the car to tap bookmarks, simply hold a **3-second hand wave** or walk away cleanly for **15 full seconds** at each stop and keep a phone stopwatch/voice memo calling out each stop time, e.g. `"00:25 — plus 20 degrees placed, stepping clear"` — the PC script easily slices stationary dwells by timestamp or video frames!)*

---

## 6. Master Test Suite: Scenarios `S0` Through `S10`

### Quick Execution Plan: What to Run TODAY vs. Later

| Track | Scenarios to Execute | Est. Time | Primary Deliverable |
| :--- | :--- | :---: | :--- |
| **TODAY — Phase A First Pass** *(Makeshift Foil + Cardboard)* | **`S0`** → **`S1A`** → **`S1B`** → **`S2A`** → **`S2B`** *(+ **`S4`** if time permits)* | **35–45 min** | First controlled Azimuth Gain Curve, Range vs. SNR CFAR + Fresnel envelope, FOV cutoff (`±54.3°`), boresight squint, and Z-polarity check. |
| **Phase A+ — Extended Makeshift Diagnostics** *(2nd Visit or Extra 20 min)* | **`S3`** + **`S5A/B`** + **`S6`** + **`S7A/B/C`** + **`S9`** | **30–40 min** | Off-axis radial coupling, Rayleigh range/angle resolution, perpendicular crossing tracker check, sidelobe & CFAR masking limits, radar-camera pixel check. |
| **Phase B — Precision Qualification** *(Machined Calibrated Reflector)* | **`S0`** → **`S1A`** (`5°` grid) → **`S2A/B`** → **`S4`** → **`S8`** → **`S10`** | **60 min** | Certified `radar_sensor_profile.json` v2 with absolute `SNR ↔ dBsm` calibration, radome insertion loss, and `< ±0.5 dB` repeatability sign-off. |

---

### Scenario `S0`: Empty-Scene Background & Static Noise Floor `[TODAY — MANDATORY]`
- **Session Tag:** `cr_<type>_S0_empty_bg`
- **Duration:** `20 s` (`400 frames`)
- **Procedure:**
  1. Remove the corner reflector and all personnel completely out of the radar FOV (`> 70°` off-axis or behind the vehicle).
  2. Start recording for `20 s` with zero movement in the lot.
- **Why It Matters:** Records every permanent background reflector (curbs, distant poles, manhole covers, asphalt seams) so the PC post-processor can build a **static clutter mask** and isolate *only* the corner reflector point in `S1–S10`.

---

### Scenario `S1`: Constant-Radius Azimuth Antenna Gain & FOV Sweep `[TODAY — PRIORITY #1]`

#### `S1A` — Discrete Angle Stops (High-Precision Gain LUT & Angle Accuracy)
- **Session Tag:** `cr_<type>_S1A_az_10m` *(or `15m`)*
- **Radius:** Fixed **`R = 10.0 m`** (makeshift / compact lot) or **`R = 15.0 m`** (calibrated / large lot — ensures full far-field for `a <= 15 cm`).
- **Reflector Height:** **$h_t = h_r$** (exact radar height), reflector mouth aimed directly at radar `O` at every stop.
- **Angle Sequence (Left → Right, then Boresight Repeatability Check):**
  - **Today (Makeshift, 15 stops, ~4 min):**  
    `-60°, -55°, -50°, -40°, -30°, -20°, -10°, 0°, +10°, +20°, +30°, +40°, +50°, +55°, +60°`  
    *(Add **`-70°` and `+70°`** if lot width allows to explicitly capture sidelobe wrap!)*  
    *(Finish by returning to **`0°` one final time** — if the final `0°` SNR matches the first `0°` within `±1 dB`, your reflector did not warp or shift during the sweep!)*
  - **Phase B (Calibrated Reflector, 25 stops):**  
    Full **`5°` grid** from **`-60°` to `+60°`** matching every single bin of `radar_sensor_profile.json`'s `azimuth_grid_deg` (`-60, -55, ..., +60`), plus `-65°, -70°, +65°, +70°` and a `0°` re-check.
- **Per-Stop Dwell:** `10 s` (`200 frames`) stationary with operator clear (`EVENT` → wait 10 s → `BRAKE`).
- **Metrics Extracted:**
  1. **Empirical Two-Way Azimuth Gain LUT:** $2G_{\text{dB}}(\theta) = \text{median}(\text{SNR}(\theta)) - \text{median}(\text{SNR}(0^\circ))$.
  2. **3 dB & 6 dB Beamwidth** and **Left/Right Symmetry** ($G(-\theta)$ vs. $G(+\theta)$) — reveals bumper/fascia skew or radar bracket yaw squint.
  3. **Azimuth Bias & Linearity Curve:** $\theta_{\text{radar}} - \theta_{\text{true}}$ vs. $\theta_{\text{true}}$ (checks FOV-edge angle compression).
  4. **Angle Precision vs. Off-Boresight:** $\sigma_\theta(\theta)$ vs. theoretical $\sigma_{\theta,0} / \cos^2\theta$.
  5. **Hard FOV Cutoff & Sidelobe Wrap Verification:** Confirm detection loss / jump at `±54.3°` (`maxAllowedBin = 13/32`).

#### `S1B` — Continuous Smooth Arc Walk (Fine `0.5°` Ripple & Null Inspection)
- **Session Tag:** `cr_<type>_S1B_az_walk_10m`
- **Procedure:**
  1. Hold the reflector at radar height on a **`1.5–2.0 m` wooden/PVC pole** facing the radar, keeping the `10 m` (or `15 m`) rope taut with your free hand/foot.
  2. Tap `EVENT` at `-65°` and walk **slowly and steadily** along the circular arc from **`-65° → +65°`** over **`45–60 s`** (`~2°/s`), keeping the reflector pointed at the vehicle. Tap `BRAKE` at `+65°`.
  3. *(Optional)* Walk back **`+65° → -65°`** to verify hysteresis / symmetry.
- **Why Both `S1A` and `S1B`?** `S1A` gives clean, operator-free static dwells; `S1B` exposes any narrow **antenna pattern nulls or radome ripple lobes** that fall between `10°` discrete stops!

---

### Scenario `S2`: Boresight Range vs. SNR, CFAR Slope & Ground-Bounce Envelope `[TODAY — PRIORITY #2]`

#### `S2A` — Discrete Boresight Distance Ladder
- **Session Tag:** `cr_<type>_S2A_range_ladder`
- **Ray:** Strictly along **`0°` boresight** (`X = 0`), reflector height **$h_t = h_r$**, facing straight back at radar.
- **Range Stations (11 stops, or as far as lot allows):**  
  **`3 m, 5 m, 7.5 m, 10 m, 15 m, 20 m, 25 m, 30 m, 40 m, 50 m, 60 m`** *(plus **`75 m, 90 m`** with calibrated reflector on open track)*.
- **Fresnel Null Mitigation at Each Stop (`R >= 10 m`):**
  - Place at nominal $R$ (`10 s` dwell, `EVENT → BRAKE`).
  - *(Recommended for `R = 10, 15, 20, 30 m`)* Also step **`+0.5 m` forward** (`5 s` dwell) if SNR on the RoadSense live view suddenly looks suspiciously weak — prevents a single two-ray ground null from corrupting that station!
- **Metrics Extracted:**
  1. **Range-CFAR SNR Slope (`dB/decade`):** Fit $\text{SNR}(R)$ vs. $\log_{10}(R)$ and compare directly against our Day-0 fleet slope of **`-3.06 dB/dec`** (and check whether `SNR + 40 log10(R)` behaves linearly or over-compensates!).
  2. **Range Accuracy & Bias:** $R_{\text{radar}} - R_{\text{true}}$ vs. $R_{\text{true}}$ (checks radar timing/calibration offset in meters and quantization step `0.68 m`).
  3. **Range & Azimuth Jitter vs. Range:** $\sigma_R(R), \sigma_\theta(R), \sigma_{v_r}(R)$ at standstill.
  4. **Detection Probability $P_d(R)$:** Fraction of the `200 frames` per dwell where the reflector is detected (pinpoints the `P_d = 90%` and `50%` range drop-off!).
  5. **Near-Field Saturation Check:** Check if `3 m` and `5 m` SNR flattens/clips compared to `10 m`.

#### `S2B` — Continuous Slow Radial Walk (`3 m ↔ 60 m`) `[TODAY — HIGHEST-VALUE 90-SECOND TEST!]`
- **Session Tag:** `cr_<type>_S2B_range_walk`
- **Procedure:**
  1. Stand at **`3.0 m`** on boresight holding the reflector at radar height on the pole facing the vehicle.
  2. Tap `EVENT` and walk **straight backward/away** along the chalked boresight line at a steady **`~0.8–1.2 m/s`** pace from **`3 m → 60 m`** (or lot end, ~60 s).
  3. Pause `3 s` at max range, tap `BRAKE` (or keep going), then walk **straight toward the vehicle** from **`60 m → 3 m`** (tap `EVENT` → `BRAKE`).
- **Why This Single 90-Second Clip Is Gold:**
  - Moving at `~1.0 m/s` shifts the reflector **2 Doppler bins away (`±1.0 m/s`)** from `0 m/s` static ground/building clutter — making the reflector **100% isolated in Range-Doppler space** with zero background interference!
  - Samples every `5 cm` of range continuously, revealing the **complete Fresnel two-ray ground-bounce ripple** and allowing exact extraction of the smooth **upper SNR envelope** vs. range!
  - Directly tests whether **moving target SNR** differs from **stationary target SNR** (checks static clutter removal / zero-Doppler bin suppression in TI firmware!).

---

### Scenario `S3`: Off-Boresight Radial Cuts (`±20°`, `±40°`) `[EXTENDED / PHASE B]`
- **Session Tag:** `cr_<type>_S3_offaxis_rays`
- **Procedure:**
  1. Chalk two diagonal rays from `O` at **`+20°`** (`X = 0.342 R, Y = 0.940 R`) and **`+40°`** (`X = 0.643 R, Y = 0.766 R`) — and `-20° / -40°` if testing bumper asymmetry.
  2. Perform a continuous slow radial walk (`S2B` style) from **`5 m → 40 m`** along each ray, keeping the reflector pointed straight back at the vehicle.
- **What It Answers:** Confirms whether our tracker's separable attenuation model $\text{SNR}_{\text{bg}}(R, \theta) = \text{SNR}_0 + m \log_{10}(R) + 2G_{\text{dB}}(\theta)$ holds across the full 2D $(R, \theta)$ FOV, and maps the **true 2D polar detection footprint** (heart-shaped max-range contour of the vehicle!).

---

### Scenario `S4`: Elevation Sweep, Z-Polarity & Vertical Beamwidth `[TODAY BONUS / PHASE B]`
- **Session Tag:** `cr_<type>_S4_elevation_z`
- **Procedure:**
  1. Perform at **`R = 5.0 m`**, **`R = 10.0 m`**, and **`R = 20.0 m`** along boresight (`0°`).
  2. At each range, hold/mount the reflector at **4 measured heights** above ground (10 s dwell each, `EVENT → BRAKE`):
     - **Low / Curb:** $z_{\text{gnd}} = 0.25\text{ m}$ (below radar plane)
     - **Radar Level:** $z_{\text{gnd}} = h_r$ (`Δz = 0.0 m`)
     - **Roof / Head:** $z_{\text{gnd}} = 1.65\text{ m}$ (`Δz ≈ +1.0 m`)
     - **Overhead Pole:** $z_{\text{gnd}} = 2.8\text{–}3.5\text{ m}$ (using long wooden/PVC pole, simulating a traffic-signal arm / overhead gantry!)
- **What It Answers:**
  1. Directly verifies raw DSP **`z_sign = -1.0`** inversion (when you raise the reflector from `0.25 m → 3.0 m`, raw TLV 1 `z` moves *negative* while our flipped `zr_up` moves *positive*!).
  2. Measures **physical radar mounting pitch tilt** ($\theta_{\text{pitch}}$) from the `z` reading at $h_t = h_r$.
  3. Measures **elevation scatter $\sigma_z(R)$** on a single pure point target at `5, 10, 20 m` to validate our `reliable_max_range_m = 10–12 m` cutoff and `overhead_z_min_m = 3.85 m` gate.
  4. Maps the **elevation antenna gain roll-off** (useful for understanding when close-range overhead gantries exit the vertical beam!).

---

### Scenario `S5`: Two-Target Range & Azimuth Resolution (Rayleigh Limit) `[EXTENDED / PHASE B]`
*Requires **2 reflectors** (e.g., today's foil reflector + a second quick makeshift reflector, OR 1 reflector + a vertical metal pole / parked scooter).*

#### `S5A` — Range Separation Test (Chirp Bandwidth Limit $\Delta R \approx 0.68\text{ m}$)
- **Session Tag:** `cr_<type>_S5A_range_res`
- **Procedure:** At boresight (`X = 0`), fix Reflector #1 at **`R = 10.0 m`**. Place Reflector #2 directly behind/slightly offset (`X = +0.3 m` so #1 doesn't physically shadow #2) at **`R = 13.0, 12.0, 11.5, 11.0, 10.7, 10.5 m`** (`10 s` dwell each).
- **What It Answers:** Exact radial spacing where 2 distinct targets merge into 1 single TLV 1 detection (and whether CFAR side-guard cells suppress the weaker target before geometric merging!).

#### `S5B` — Azimuth Separation Test (8-Antenna Aperture Limit $\Delta\theta \approx 14^\circ\text{–}15^\circ$)
- **Session Tag:** `cr_<type>_S5B_az_res`
- **Procedure:**
  1. At **`R = 10.0 m`** (same exact range bin!), place two equal reflectors symmetrically about boresight (`-ΔX/2` and `+ΔX/2`) at total lateral separations **`ΔX = 5.0 m (28°), 4.0 m (23°), 3.0 m (17°), 2.5 m (14°), 2.0 m (11°), 1.5 m (8.6°)`** (`10 s` dwell each).
  2. *(Optional)* Repeat at **`R = 10.0 m` centered around `+30°` azimuth** to verify angular resolution widening by $1/\cos 30^\circ = 1.15\times$.
- **What It Answers:** Tells us the exact physical distance at which two adjacent 2-wheelers or a pedestrian beside a parked car become **physically unresolvable** in a single range bin by the AWR1843 hardware — directly setting the ground-truth floor for Polar DBSCAN and FCW/AEB expectations!

---

### Scenario `S6`: Dynamic Motion, Doppler Resolution & Perpendicular Crossing `[EXTENDED / PHASE B]`
- **Session Tag:** `cr_<type>_S6_dynamic_crossing`
- **Procedure:** Holding the reflector on the pole at radar height facing the radar:
  1. **Radial Slow/Fast Walk (`0°`):** Walk toward radar from `25 m → 5 m` slowly (`~0.5 m/s`, right on the `0.65 m/s` static gate!) and briskly (`~2.0 m/s`).
  2. **Perpendicular Crossing (`90°`, Zero Doppler!):** Walk strictly **left-to-right (`X = -8 m → +8 m`)** and **right-to-left (`+8 m → -8 m`)** at constant **`Y = 10.0 m`** and again at **`Y = 20.0 m`** (`~1.2–1.5 m/s`), keeping the reflector angled toward the vehicle.
  3. **Diagonal Cut-In (`45°`):** Walk from `(X = -8 m, Y = 20 m)` straight toward `(X = 0 m, Y = 6 m)`.
- **What It Answers:**
  - Measures exact Doppler FFT bin staircase (`0.4744 m/s` quantization steps) and static-vs-dynamic transition threshold.
  - Stress-tests our custom tracker's **`is_promoted_crossing` zero-Doppler promotion (`Plan #132C`)** on a clean, high-SNR laterally moving target — confirming it promotes from `S*` to `D*` without smearing into a false `WALL` (`W9404` bug!).

---

### Scenario `S7`: Multipath, Beyond-FOV Sidelobes & CFAR Masking Stress `[EXTENDED / PHASE B]`
- **Session Tag:** `cr_<type>_S7_multipath_masking`
- **Sub-Tests:**
  1. **`S7A` — Beyond-FOV Sidelobe Injection:** Place reflector at **`R = 8 m`** at **`+60°, +65°, +70°, +75°`** (10 s each). Observe the ghost popping up at `~29°–36°` and measure exact $\Delta\text{SNR}$ vs. boresight (validates `TrackBug #6` sidelobe math).
  2. **`S7B` — Wall Double-Bounce / Mirror Ghost:** Park `5 m` parallel to a flat concrete/metal wall (`X = +5 m`). Place reflector at `(X = +2.5 m, Y = 12 m)` (`2.5 m` from wall). Look for mirror ghost at `(X ≈ +7.5 m, Y = 12 m)` and check $\Delta R, \Delta\theta, \Delta\text{SNR}$ against `multipath_gates`.
  3. **`S7C` — Large-Target CFAR Masking of a Pedestrian (Safety-Critical!):** Place the bright corner reflector (car-like RCS) at **`(X = 0 m, Y = 15 m)`**. Have a pedestrian stand **without** a reflector at the same range `Y = 15 m` at lateral offsets **`X = +4.0 m, +3.0 m, +2.0 m, +1.5 m, +1.0 m`**, and also radially `1.5 m` behind/in front of the reflector. Record when the pedestrian disappears from TLV 1!

---

### Scenario `S8`: Bumper / Radome Cover & Wet-Radome Attenuation `[PHASE B — CALIBRATED]`
- **Session Tag:** `cr_calibrated_S8_radome_ab`
- **Procedure:**
  1. Run **`S1A` (`-50°..+50°`, `10°` steps at `R = 10 m`)** with the vehicle bumper/radome fascia **installed** (normal vehicle state).
  2. If the mount allows removing the fascia/cover (or testing with a wet/mud-sprayed bumper vs. clean dry bumper), repeat the **exact same stations** without moving the vehicle or reflector stands.
- **What It Answers:** Quantifies two-way bumper insertion loss (typically `1–4 dB` dry, `3–8 dB` wet/muddy) and proves whether any left/right asymmetry seen in `S1A` comes from the bumper curvature vs. the TI antenna PCB itself.

---

### Scenario `S9`: Radar–Camera Spatial Extrinsic Verification `[AUTOMATIC FROM S1A & S2A!]`
- **No Extra Recording Needed!** Because RoadSense records synchronized Camera + Radar during `S1A` and `S2A`, every reflector stop inside `[-35°, +35°]` is simultaneously visible in `camera_video.mp4`!
- **Verification:** In Foxglove Studio (or `tools/radar_characterization/projection.py`), project the reflector's radar `(X, Y, Z=0)` through `radar_camera_calib.json` onto the video frame and measure pixel error $(\Delta u, \Delta v)$ across `5–50 m` and `-30°..+30°`. Any systematic horizontal pixel shift reveals **camera-to-radar yaw offset ($\Delta\psi$)**; any range-dependent vertical drift reveals **pitch ($\Delta\theta$) or height ($\Delta Z$) error**.

---

### Scenario `S10`: Absolute RCS Calibration & Repeatability Sign-Off `[PHASE B — MACHINED REFLECTOR ONLY]`
- **Session Tag:** `cr_calibrated_S10_abs_rcs`
- **Equipment:** Precision machined aluminum trihedral corner reflector(s) with certified tolerance ($\le 0.1^\circ$ orthogonality, known $\sigma_0$ in `dBsm` — ideally two sizes, e.g. **`+10 dBsm`** and **`+20 dBsm`**, to verify linear `dB`-for-`dB` SNR response!).
- **Procedure:**
  1. **Linearity & Absolute Offset Check:** At `R = 15 m` and `R = 25 m` on boresight, alternate Reflector A (`10 dBsm`) and Reflector B (`20 dBsm`) on the exact same stand (`3 repeats × 10 s` each). Verify measured $\Delta\text{SNR} = 10.0 \pm 1.0\text{ dB}$ and compute the absolute calibration constant:
     $$C_{\text{cal}}(R) = \sigma_{\text{dBsm}} - \text{SNR}_{\text{measured}}(R)$$
  2. **Saturation Floor Test:** Move the larger reflector inward (`15 m → 10 m → 7 m → 5 m → 3 m`) to identify the exact close-range `1 dB` compression point where the RX front-end saturates.
  3. **3-Trial Repeatability Gate:** Pick up and re-place the reflector at `(R = 15 m, θ = 0°)` and `(R = 15 m, θ = +30°)` three independent times; confirm median SNR repeatability **`< ±0.5 dB`** and range repeatability **`< ±0.10 m`**.
  4. **Profile Lock:** Update `app/src/main/assets/radar_sensor_profile.json` (`schema_version: 2.0`) with the controlled 25-point `two_way_gain_lut_db`, verified `cfar_snr_slope_db_per_dec`, and absolute `rcs_cal_offset_db`.

---

## 7. Printable / Copyable Field Log Sheet (Use Today & Future Sessions)

```text
================================================================================
ROADSENSE RADAR CORNER REFLECTOR CHARACTERIZATION — FIELD LOG SHEET
================================================================================
Date: _____________________   Operator(s): _____________________________________
Location / Surface: __________________________________ (Asphalt / Concrete / Wet?)
Vehicle ID: _______________   Engine State: [ ] OFF   [ ] IDLE
DSP Firmware Version (TLV 7): DSS ________ / MSS ________ / TRK ________
Radar Mount Height h_r: _______ m   | Lateral Offset X_mount: _______ m
Radar Mount Pitch (approx): _______ deg  | Bumper Cover: [ ] ON  [ ] OFF

Reflector Type: [ ] Makeshift (Foil + Cardboard)   [ ] Machined Calibrated
Reflector Shape: [ ] Triangular Trihedral   [ ] Square Trihedral
Inner Edge Length a: _______ cm   | Nominal RCS (if calibrated): _______ dBsm
Reflector Stand Height h_t: _______ m   (Target: h_t == h_r)

--------------------------------------------------------------------------------
SESSION INDEX
--------------------------------------------------------------------------------
S0  Empty BG          Session ID: session_______________  Notes: _______________
S1A Azimuth Stops     Session ID: session_______________  Radius R = _____ m
S1B Azimuth Walk      Session ID: session_______________  Radius R = _____ m
S2A Range Ladder      Session ID: session_______________  Max R = _____ m
S2B Range Walk        Session ID: session_______________  Range: ___m <-> ___m
S3  Off-Axis Rays     Session ID: session_______________  Angles: ______________
S4  Elevation Z       Session ID: session_______________  Ranges: ______________
S5  2-Target Res      Session ID: session_______________  Mode: [ ] R  [ ] Az
S6  Dynamic/Crossing  Session ID: session_______________  Range Y = _____ m
S7  Multipath/Mask    Session ID: session_______________  Subtests: ____________
S8  Radome A/B        Session ID: session_______________  Condition: ___________
S10 Calibrated RCS    Session ID: session_______________  Reflectors: __________

--------------------------------------------------------------------------------
S1A AZIMUTH SWEEP STOP LOG (Radius R = _____ m | Mark Bookmark # or Time)
--------------------------------------------------------------------------------
Stop# | True Angle | Time / BM# | Live SNR (dB) | Live Az (°) | Live R (m) | Notes
------+------------+------------+---------------+-------------+------------+------
  01  |   -70°     |            |               |             |            |
  02  |   -60°     |            |               |             |            |
  03  |   -55°     |            |               |             |            |
  04  |   -50°     |            |               |             |            |
  05  |   -40°     |            |               |             |            |
  06  |   -30°     |            |               |             |            |
  07  |   -20°     |            |               |             |            |
  08  |   -10°     |            |               |             |            |
  09  |     0°     |            |               |             |            |
  10  |   +10°     |            |               |             |            |
  11  |   +20°     |            |               |             |            |
  12  |   +30°     |            |               |             |            |
  13  |   +40°     |            |               |             |            |
  14  |   +50°     |            |               |             |            |
  15  |   +55°     |            |               |             |            |
  16  |   +60°     |            |               |             |            |
  17  |   +70°     |            |               |             |            |
  18  |   0° (chk) |            |               |             |            |

--------------------------------------------------------------------------------
S2A RANGE LADDER STOP LOG (0° Boresight | Mark Bookmark # or Time)
--------------------------------------------------------------------------------
Stop# | True R (m) | Time / BM# | Live SNR (dB) | Live R (m) | Live Z (m) | Notes
------+------------+------------+---------------+------------+------------+------
  01  |    3.0 m   |            |               |            |            |
  02  |    5.0 m   |            |               |            |            |
  03  |    7.5 m   |            |               |            |            |
  04  |   10.0 m   |            |               |            |            |
  05  |   15.0 m   |            |               |            |            |
  06  |   20.0 m   |            |               |            |            |
  07  |   25.0 m   |            |               |            |            |
  08  |   30.0 m   |            |               |            |            |
  09  |   40.0 m   |            |               |            |            |
  10  |   50.0 m   |            |               |            |            |
  11  |   60.0 m   |            |               |            |            |
  12  |   75.0 m   |            |               |            |            |
================================================================================
```

---

## 8. PC Extraction, Visualization & Analysis Workflow (After Returning to Desk)

### 8.1 Step 1 — Pull Sessions & Build MCAPs
1. Connect the phone via USB and either:
   - Open the **RoadSense Web Dashboard** (`http://localhost:8088`) and click **`Pull Selected`** for today's sessions (auto-converts to Foxglove `.mcap`), **OR**
   - Run `sync_and_process_logs.bat` from the workspace root.
2. Open `logs/session_YYYYMMDD_HHMMSS/session_YYYYMMDD_HHMMSS.mcap` in **Foxglove Studio**:
   - View `/camera/video` + `/radar/points` (color points by `snr` or `velocity`) + `/events` (your `EVENT` / `BRAKE` bookmarks jump straight to every stop!).
   - Verify visually that the corner reflector appears as a clean, bright isolated point at each stop and note any unexpected clutter or sidelobe ghosts.

### 8.2 Step 2 — Run Existing Characterization Pipeline on Today's Clips
You can immediately inspect standstill jitter, Z-scatter, and raw SNR curves on any single session via our existing CLI:
```powershell
conda run -n roadsense-mcap python tools/radar_characterization/run_characterization.py `
    --session logs/session_YYYYMMDD_HHMMSS `
    --out-dir reports/corner_reflector_day1
```

### 8.3 Step 3 — Exact Quantitative Equations for Corner Reflector Post-Processing
When analyzing the pulled `radar_frames.bin` (loaded via `tools/radar_characterization/session_reader.py -> load_raw_session`) across your `EVENT → BRAKE` windows:

1. **Background Subtraction (using `S0`):**
   - Bin all `S0` detections into a `(0.5 m × 2°)` static clutter map (cells hit in `> 20%` of `S0` frames).
   - For each `S1A` / `S2A` dwell window, search inside a tight gate around the expected stop coordinates $(R_{\text{true}} \pm 1.2\text{ m}, \theta_{\text{true}} \pm 6^\circ)$ (excluding `S0` static background cells unless the reflector SNR exceeds the `S0` cell by `> 6 dB`), selecting the highest-SNR point per frame.
2. **Azimuth Gain Roll-Off Curve (`S1A` & `S1B`):**
   $$2 G_{\text{dB}}(\theta) = \text{median}_{t \in \text{dwell}(\theta)}\big(\text{SNR}_{\text{dB}}(t)\big) - \text{median}_{t \in \text{dwell}(0^\circ)}\big(\text{SNR}_{\text{dB}}(t)\big)$$
   - Overlay this controlled curve directly onto the 25-point Day-0 fleet LUT in `app/src/main/assets/radar_sensor_profile.json`!
   - **Key Checks:**
     - Does the `±60°` rebound in the fleet LUT vanish? *(Expected: YES — proves it was roadside-wall bias!)*
     - Does the `-15°/-20°` vs `+15°/+20°` asymmetry persist? *(If YES → physical bumper/mount skew that MUST stay in our LUT! If NO → symmetrize the LUT!)*
     - Fit the parabolic approximation $2G_{\text{dB}}(\theta) \approx -k_{\text{az}} \theta_{\text{rad}}^2$ and compare against the Day-0 value `k_az = 9.102 dB/rad²`.
3. **Range vs. SNR Curve & CFAR Verification (`S2A` & `S2B`):**
   - For `S2B` (continuous radial walk), filter points by Doppler (`|vr| >= 0.4 m/s` matching walking direction) to reject 100% of stationary clutter!
   - Plot raw `snr_db(R)` vs. `R` (linear) and vs. `log10(R)` (log-scale):
     - Extract the **upper 90th-percentile envelope** across `1 m` sliding bins to remove Fresnel two-ray ground-bounce dips.
     - Fit $\text{SNR}_{\text{env}}(R) = a + m \cdot \log_{10}(R)$:
       - If $m \approx -3\text{ to }-10\text{ dB/dec}$, **Range-CFAR normalization is confirmed** on a true constant-RCS target (validating our `excess_snr_db` design over textbook `+40 log10(R)`!).
       - If $m \approx -40\text{ dB/dec}$, then `peakVal` follows raw radar equation $R^{-4}$ and the Day-0 `-3.1 dB/dec` slope was purely target-size survivorship bias — a **game-changing discovery** that would refine Stage 1 `excess_snr`!
4. **Detection Reliability & Precision Metrics per Stop:**
   - Detection probability: $P_d = N_{\text{detected}} / N_{\text{dwell\_frames}}$
   - Range bias & noise: $\mu_{\Delta R} = \text{median}(R_{\text{meas}} - R_{\text{true}})$, $\sigma_R = \text{IQR}(R_{\text{meas}}) / 1.349$
   - Azimuth bias & noise: $\mu_{\Delta\theta} = \text{median}(\theta_{\text{meas}} - \theta_{\text{true}})$, $\sigma_\theta = \text{IQR}(\theta_{\text{meas}}) / 1.349$
   - Elevation bias & noise (after `z_sign = -1.0`): $\mu_z = \text{median}(-z_{\text{raw}})$, $\sigma_z = \text{IQR}(z_{\text{raw}}) / 1.349$

> **Next Automation Step (Once You Record Today's Data):** Drop today's session IDs into chat after syncing them to `logs/`, and we can run a dedicated `tools/radar_characterization/analyze_corner_reflector.py` script to automatically plot **Measured Azimuth Gain vs. Day-0 Fleet LUT**, **Range vs. SNR + Fresnel Envelope**, **Angle/Range Bias**, and **Sidelobe Alias Map**!
