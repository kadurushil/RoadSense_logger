# DOGMa Occupancy Grid Mathematics & Curved Road Corridor — Technical Deep-Dive

> **Module Scope:** Exact mathematical formulation of Stage 2A (`StaticOccupancyGrid`), inverse-sensor log-odds updates, free-space ray carving, bilinear ego-warping, `ZONE_BEYOND_STRUCTURE` ray casting, asymmetric road corridor smoothing, and Stage 2C dynamic drivable free-space length.  
> **Navigation Hub:** [`00_CUSTOM_RADAR_PERCEPTION_MASTER_MIND_MAP.md`](00_CUSTOM_RADAR_PERCEPTION_MASTER_MIND_MAP.md)  
> **Source Files:**  
> - Python: `tools/radar_perception_core/occupancy_grid.py`, `road_corridor.py`  
> - C++17: `app/src/main/cpp/radar_perception_core/src/grid/occupancy_grid.cpp`, `src/scene/road_corridor.cpp`, `structure_classifier.cpp`  
> **Last Updated:** 2026-12-19  

---

## 1. Grid Discretization & Data Structures

`StaticOccupancyGrid` models the local stationary environment in a rolling vehicle-centered Cartesian BEV grid:
- **Lateral Bounds ($X$):** $[-30.0,\; +30.0]\text{ m}$ $\rightarrow$ $N_X = 120$ columns
- **Longitudinal Bounds ($Y$):** $[0.0,\; +80.0]\text{ m}$ $\rightarrow$ $N_Y = 160$ rows
- **Resolution ($\Delta s$):** $0.50\text{ m} \times 0.50\text{ m}$ ($19,200$ total cells)
- **Cell Center Mapping:**
  $$x_{\text{center}}(i_x) = -30.0 + (i_x + 0.5) \cdot 0.50, \quad y_{\text{center}}(i_y) = 0.0 + (i_y + 0.5) \cdot 0.50$$

Rather than a single scalar probability, each cell stores a **7-layer Structure-of-Arrays (SoA)** state vector:
1. `log_odds` $\in [-3.0,\; +8.0]$
2. `hits` $\in [0,\; 50]$ (cumulative static-frame hit counter)
3. `snr_mean` ($\text{dB}$, EMA excess SNR)
4. `snr_var` ($\text{dB}^2$, EMA amplitude scintillation/speckle)
5. `micro_dop_sq` ($\text{m}^2/\text{s}^2$, EMA $v_{r,\text{world}}^2$ for leaf motion)
6. `z_w_sum` (sum of range-dependent `z_trust_weight`)
7. `z_val_sum` (trust-weighted elevation sum $\sum w_z z_{\text{up}}$)

### 1.1 Intuitive Guide: The 7 Transparent Sheets
Think of the grid as a chessboard of $0.5\text{ m} \times 0.5\text{ m}$ squares with **7 stacked transparent sheets** over the road:

1. **`log_odds` (*"How sure are we something is there?"*):** Confidence from `-3.0` (empty air) to `+8.0` (solid). Hits add `+1.45` (more if bright), while rays passing *through* a square subtract `-0.14` (*ray carving*). Drives DOGMa drawing (`occ_prob >= 0.55`) and occupation (`>= 2.0`).
2. **`hits` (*"How many times have we seen it?"*):** Persistence counter (`0–50`). Separates real walls (`3–5+` hits) from 1-frame noise or patchy trees (`1.2–2.5` hits).
3. **`snr_mean` (*"How shiny / metallic is it?"*):** Average `excess_snr_db`. Tells **metal** (cars/poles: `+3` to `+13 dB`) apart from **nature** (leaves/dirt: `-2` to `+2 dB`).
4. **`snr_var` (*"Does its brightness flicker?"*):** Frame-to-frame brightness variance (*scintillation*). Brick walls are steady; wind-blown leaves flicker (`>= 7.0 dB²`).
5. **`micro_dop_sq` (*"Are tiny pieces inside it wiggling?"*):** Average squared residual velocity ($v_{r,\text{world}}^2$). Catches swaying leaves (`0.3–0.8 m/s`) on stationary tree trunks so they become `CLUTTER_FOLIAGE`, not parked cars.
6. **`z_w_sum` (*"How much do we trust height here?"*):** Accumulated `z_trust_weight` (high `< 12 m`, near-zero far away). Ensures height is only trusted when `z_w_sum >= 1.2`.
7. **`z_val_sum` (*"How high off the ground is it?"*):** Trust-weighted sum of $Z$. Dividing `z_val_sum / z_w_sum` gives average height; if `>= 3.85 m` (with `z_w_sum >= 1.2`), the cell is labeled `CLUTTER_OVERHEAD_SIGN` (safe to drive under).

---

## 2. Bayesian Inverse Sensor Model & Decay

Occupancy probability follows the standard log-odds formulation $L(m) = \log\frac{P(m)}{1 - P(m)}$, $P(m) = \frac{1}{1 + e^{-L(m)}}$.

### 2.1 Dynamic-First Carve-Out
Before ingesting points, any point falling inside the predicted oriented footprint of an active moving `D*` track (`wspd >= 1.50 m/s`, or `>= 0.65 m/s` for compact `VRU`) is excluded from updating DOGMa—even if individual points on that car's wheel arches or bumper happened to have near-zero residual Doppler.

### 2.2 Occupied Cell Update & Texture Accumulation
Every remaining `MOTION_STATIC` / `MOTION_JITTER_AMBIGUOUS` point $k$ updates its cell $(i_y, i_x)$:
$$\Delta L_k = \text{clip}\!\left(1.45 + 0.14 \cdot \text{excess\_snr\_db}_k,\; 0.75,\; 2.80\right)$$
$$L[i_y, i_x] \leftarrow \min(8.0,\; L[i_y, i_x] + \Delta L_k), \qquad \text{hits}[i_y, i_x] \leftarrow \min(50.0,\; \text{hits}[i_y, i_x] + 1.0)$$
With EMA smoothing ($\alpha = 0.25$) for texture features:
$$\bar{s} \leftarrow (1 - \alpha)\bar{s} + \alpha\,\text{ex\_snr}, \qquad \sigma_s^2 \leftarrow (1 - \alpha)\sigma_s^2 + \alpha(\text{ex\_snr} - \bar{s})^2, \qquad \overline{v_{\mu}^2} \leftarrow (1 - \alpha)\overline{v_{\mu}^2} + \alpha\,v_{r,\text{world}}^2$$

**Why `log_odds` & How `excess_snr_db` Drives $\Delta L$ (Plain-English Guide):**
- **Why not `0%–100%` probability?** Multiplying percentages via Bayes' rule every frame is slow and gets stuck at `0%` or `100%`. Using `log_odds` turns evidence fusion into simple **addition (`+` hit)** and **subtraction (`-` ray carve)** on a `[-3.0, +8.0]` scorecard (`0.0` = 50% unsure, `+0.20` = 55% visible, `+2.0` = 88.1% occupied, `+8.0` = 99.97% solid).
- **Why scale $\Delta L$ by `excess_snr_db`?** Because `excess_snr_db` is already normalized for **range** (`-3.1 dB/dec`) and **azimuth angle** (25-pt gain LUT), strong metallic targets (poles/cars at `+10 dB`) earn the `+2.80` max boost (clearing `>= 2.0` on 1–2 hits), normal walls (`0 dB`) earn `+1.45` (2 hits), and weak foliage/noise (`<= -5 dB`) is capped at `+0.75` (requiring `3+` hits so 1-frame noise never turns solid).

### 2.3 Free-Space Ray Carving
For every static detection at $R_k \ge 4.0\text{ m}$, 6 uniformly spaced ray samples from near-ego up to $R_k - 1.5\text{ m}$ decrement `log_odds` by **`-0.14`** per point:
- Carves away stray multipath/ghost noise inside open drivable lanes.
- Establishes clear contrast between open asphalt ($L < 0$) and solid facades ($L \ge 2.0$).

---

## 3. Bilinear Ego-Warping & Low-Speed Diffusion Mechanics

Every frame when `ego.is_standstill == False`, the previous 7 layers are mapped into the current frame by inverse rigid motion $(-\Delta x, -\Delta y, -\Delta\psi)$:
$$x_{\text{old}} = x_{\text{cur}}\cos\Delta\psi - y_{\text{cur}}\sin\Delta\psi + \Delta x$$
$$y_{\text{old}} = x_{\text{cur}}\sin\Delta\psi + y_{\text{cur}}\cos\Delta\psi + \Delta y$$
Continuous coordinates $(f_x, f_y)$ in the old grid are sampled via **4-neighbor bilinear weights** $(1-u)(1-v),\; u(1-v),\; (1-u)v,\; uv$.

> **Engineering Note — Sub-Cell Diffusion Below 20 km/h:**  
> At $v = 10\text{ km/h}$ ($2.78\text{ m/s}$) @ 20 Hz, $\Delta y = 0.139\text{ m}$ ($0.28$ of a $0.50\text{ m}$ cell). Applying bilinear weights $(0.72, 0.28)$ at $20\text{ Hz}$ spreads sharp peaks slightly across adjacent trailing cells (which Foxglove's Turbo `occupancy` colormap highlights as yellow/green/blue tails). Above $\sim 20\text{ km/h}$ ($\ge 0.28\text{ m/frame}$, $\ge 0.56\text{ cells/frame}$), each update steps cleanly across cell centers with far less sub-cell blurring. Track peaks (`max_lo`) and `S*` positions remain stable throughout.

---

## 4. Curved Road Centerline & Shadow Casting (`road_corridor.cpp`)

Roads bend; assuming `x = 0` straight ahead at $40\text{ m}$ mislabels walls on curves as in-path hazards.

### 4.1 Curvature-Predicted Ego Centerline $x_c(y)$
Using `ego_spd` ($\text{m/s}$) and filtered yaw rate `yaw_r` (**$\text{rad/s}$** — converting CAN/IMU degrees properly!):
- When moving (`ego_spd >= 2.0 m/s` and `|yaw_r| >= 0.04 rad/s`):
  $$\kappa_{\text{raw}} = \text{clip}\!\left(\frac{\dot{\psi}}{\max(v_{\text{ego}}, 4.5)},\; -0.015,\; +0.015\right)\text{ m}^{-1}, \qquad \kappa_{\text{ema}} \leftarrow 0.15\,\kappa_{\text{raw}} + 0.85\,\kappa_{\text{ema}}$$
- Otherwise decays gently ($\kappa_{\text{ema}} \leftarrow 0.78\,\kappa_{\text{ema}}$).
- Parabolic centerline up to $30\text{ m}$ (switching smoothly to tangent linear beyond $30\text{ m}$ so $60\text{ m}$ doesn't over-bend in tight turns):
  $$x_c(y) = \begin{cases} -\frac{1}{2}\kappa_{\text{ema}} y^2, & y \le 30\text{ m} \\ -\frac{1}{2}\kappa_{\text{ema}}(30^2) - \kappa_{\text{ema}}\cdot 30 \cdot (y - 30), & y > 30\text{ m} \end{cases}$$

### 4.2 Outward Ray-Cast & `ZONE_BEYOND_STRUCTURE`
For every 1-meter bin $y_b \in [1\dots 60]\text{ m}$, Stage 2A-2 scans laterally **outward** from $x_c(y_b)$ left and right:
1. Any confirmed `WALL`, `BUILDING`, or `FOLIAGE_CURB` cell marks that boundary `x_left_inst[b]` / `x_right_inst[b]` and flips **`zone_grid[y, x] = ZONE_ROAD_BOUNDARY` (`1`)**.
2. Every cell **strictly behind** a solid `WALL`/`BUILDING` boundary along that row is marked **`ZONE_BEYOND_STRUCTURE` (`2`)**—preventing echoes from inside buildings or behind retaining walls from spawning tracks.
3. **Intersection / Side-Alley Safety:** Because `ZONE_BEYOND_STRUCTURE` is evaluated strictly **row-by-row** behind *present* wall cells, the instant a building corner ends at an intersection, subsequent rows stay `ZONE_DRIVABLE_ROAD` (`0`), catching emerging motorcycles/pedestrians with zero delay.

### 4.3 Smooth Asymmetric Corridor & Stage 2C `drivable_length_m`
- **Asymmetric EMA Widths (`[2.2 m, 10.0 m]`):** Left and right wall offsets from $x_c(y)$ are averaged separately over $y \in [2, 50]\text{ m}$ and smoothed (`alpha = 0.2`)—no jagged per-row staircase edges (`Plan #132B`).
- **Gentle Squeeze Precedence:** When a left/right barrier pinches inward, the corridor **first narrows laterally** down to a `0.85 m` half-width before ever truncating `drivable_length_m` forward.
- **Stage 2C Forward Free-Space Scan:** Evaluates both `D*` and `S*` tracks along $x_c(y)$ to publish real-time `drivable_length_m` (`OPEN`, `DYNAMIC`, `STATIC`, `WALL`, or `SQUEEZE`).

---

## 5. How the 7 Layers Become the Final Visualized DOGMa

Think of the 7 layers as **ingredients**, and what you see on screen (Android App or Foxglove) as the **2-part final output**: **Opacity** (from `log_odds`) + **Color** (from `cell_class`).

### 5.1 Visibility Filter (`occ_prob >= 0.55`)
1. `log_odds` is converted to occupancy probability:
   $$\text{occ\_prob} = \frac{1}{1 + e^{-\text{log\_odds}}}$$
2. Squares with `occ_prob < 0.55` (`log_odds < 0.20`) are **not drawn** (transparent empty air). Only squares with `occ_prob >= 0.55` are rendered.

### 5.2 Decision Tree for `cell_class` (Color)
The other 6 layers act as a classifier that stamps one `cell_class` ID onto each occupied square:
1. **Height (`z_w_sum` + `z_val_sum`):** If `z_w_sum >= 1.2` and `z_val_sum / z_w_sum >= 3.85 m` $\rightarrow$ **`OVERHEAD_SIGN` (`2`)**.
2. **Foliage (`snr_mean` + `snr_var` + `micro_dop_sq`):** If low `snr_mean` (`<= -2.5 dB`) with high flicker (`snr_var >= 7.0 dB²`) or leaf wiggle (`micro_dop_sq`), or moderate `snr_mean <= 3.5 dB` with *both* $\rightarrow$ **`FOLIAGE` (`1`)**.
3. **Scene Structures (`log_odds` + `hits` + `snr_mean`):** `SceneStructureAnalyzer` overwrites connected solid squares into **`BUILDING` (`6`)**, **`WALL / GUARDRAIL` (`3`)**, or **`STATIC OBJECT` (`0`)**.

### 5.3 Rendering in Android vs. Foxglove
- **Android App (`DOGMa ON` in `BevGlVertexPacker.kt`):**
  - **Color = `cell_class`:** Red (`WALL`), Purple (`BUILDING`), Green (`FOLIAGE`), Sky Blue (`OVERHEAD_SIGN`), Amber/Yellow (`STATIC OBJECT`).
  - **Opacity = `occ_prob`:** Scales linearly from `0.55` (faint, `alpha = 0.22` in 2D / `0.28` in 3D) to `1.0` (bright, `alpha = 0.67` in 2D / `0.78` in 3D).
- **Foxglove (`/radar/custom_occupancy_grid` in `replay_benchmark.py`):**
  - Packs 2 bytes per cell: `occupancy` (`clip((occ_prob - 0.55) / 0.45, 0, 1) * 255`) and `class_id` (`0, 1, 2, 3, 6`).
  - Coloring by **`occupancy`** shows a Turbo rainbow (`Red` = `1.0` peak, `Yellow/Green` = medium, `Blue` = `0.55–0.65` fading tail); coloring by **`class_id`** matches the Android semantic colors.
