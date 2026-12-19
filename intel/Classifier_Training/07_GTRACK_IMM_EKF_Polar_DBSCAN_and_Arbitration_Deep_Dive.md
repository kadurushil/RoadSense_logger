# GTRACK 6D IMM-EKF, Polar 2D DBSCAN & Dual-Path Arbitration — Mathematical Deep-Dive

> **Module Scope:** Complete algorithmic & mathematical specification of Stage 2B (`GtrackDynamicTracker`), Polar 2D DBSCAN clustering, the 2-Model Interacting Multiple Model Extended Kalman Filter (IMM-EKF), and Dual-Path `D* ↔ S*` Arbitration.  
> **Navigation Hub:** [`00_CUSTOM_RADAR_PERCEPTION_MASTER_MIND_MAP.md`](00_CUSTOM_RADAR_PERCEPTION_MASTER_MIND_MAP.md)  
> **Source Files:**  
> - Python: `tools/radar_perception_core/gtrack_dynamic_tracker.py`, `polar_dbscan.py`, `engine.py`  
> - C++17: `app/src/main/cpp/radar_perception_core/src/tracking/imm_ekf.cpp`, `polar_dbscan.cpp`, `gtrack_manager.cpp`, `src/engine.cpp`  
> **Last Updated:** 2026-12-19  

---

## 1. Why a World-Velocity 6D IMM-EKF?

Standard single-model Kalman filters fail in urban traffic for two opposite reasons:
1. A cruising car moves with **Constant Velocity (`CV`)**—giving it high acceleration process noise makes velocity noisy and jittery.
2. A braking/cutting-in car undergoes sharp **Constant Acceleration (`CA`)**—a pure `CV` filter lags behind and drops measurements outside its Mahalanobis gate.
3. Tracking velocity in **sensor-relative** coordinates mixes ego braking/turning directly into target states (`TrackBug #1`).

RoadSense runs a **world-velocity 6-state 2-Model IMM-EKF**:
$$\mathbf{x}_k = \begin{bmatrix} p_x & p_y & v_{x,w} & v_{y,w} & a_{x,w} & a_{y,w} \end{bmatrix}^T$$
- $(p_x, p_y)$: Position in **Radar ISO** coordinates ($+X$ right, $+Y$ forward)
- $(v_{x,w}, v_{y,w}, a_{x,w}, a_{y,w})$: **World-frame** velocity & acceleration rotated into the current sensor orientation

---

## 2. Step-by-Step IMM-EKF Equations (`imm_ekf.cpp`)

### 2.1 Initialization
For every newly birthed dynamic cluster at $(p_x, p_y)$ with estimated initial world velocity $(v_{x0}, v_{y0})$:
$$\mathbf{x}_0 = \begin{bmatrix} p_x & p_y & v_{x0} & v_{y0} & 0 & 0 \end{bmatrix}^T$$
$$\mathbf{P}_0 = \text{diag}(0.7,\; 0.7,\; 2.5,\; 2.0,\; 1.0,\; 1.8)$$
Initial mode probabilities: $\mu^{(0)} = \begin{bmatrix} 0.65 & 0.35 \end{bmatrix}^T$ (`CV` = 65%, `CA` = 35%).

### 2.2 Frame-to-Frame Ego Compensation (`ego_compensate_state`)
When `ego.is_standstill == 0`, both state mean and covariance rotate by $\Delta\psi = \text{ego.delta\_yaw\_rad}$ and translate by $(\Delta x, \Delta y)$:
$$\mathbf{R}_2 = \begin{bmatrix} \cos\Delta\psi & \sin\Delta\psi \\ -\sin\Delta\psi & \cos\Delta\psi \end{bmatrix}, \quad \mathbf{R}_6 = \text{blkdiag}(\mathbf{R}_2, \mathbf{R}_2, \mathbf{R}_2)$$
$$\mathbf{p} \leftarrow \mathbf{R}_2 (\mathbf{p} - \Delta\mathbf{p}), \quad \mathbf{v} \leftarrow \mathbf{R}_2 \mathbf{v}, \quad \mathbf{a} \leftarrow \mathbf{R}_2 \mathbf{a}, \quad \mathbf{P} \leftarrow \mathbf{R}_6 \mathbf{P} \mathbf{R}_6^T$$
*(Because $\mathbf{v}$ and $\mathbf{a}$ are world-frame vectors expressed in the current heading frame, rotating them preserves true world trajectory without subtracting ego velocity twice.)*

### 2.3 Mode Mixing & Process Models (`CV` vs. `CA`)
Markov transition probability matrix (`kPiTrans`):
$$\Pi = \begin{bmatrix} 0.94 & 0.06 \\ 0.10 & 0.90 \end{bmatrix}$$

For each step $\Delta t$:
- **Model 0 (`CV` — Constant Velocity, acceleration damped $0.4\times$):**
  $$p \leftarrow p + v\,\Delta t, \quad a \leftarrow 0.4\,a, \quad q_{a_x} = 0.55^2, \quad q_{a_y} = 1.20^2, \quad \mathbf{G} = \begin{bmatrix} \frac{1}{2}\Delta t^2 & \Delta t & 0.2 \end{bmatrix}^T$$
- **Model 1 (`CA` — Constant Acceleration, damped $0.92\times$):**
  $$p \leftarrow p + v\,\Delta t + \frac{1}{2}a\,\Delta t^2, \quad v \leftarrow v + a\,\Delta t, \quad a \leftarrow 0.92\,a$$
  $$q_{j_x} = 0.65^2, \quad q_{j_y} = 1.80^2, \quad \mathbf{G}_j = \begin{bmatrix} \frac{1}{6}\Delta t^3 & \frac{1}{2}\Delta t^2 & \Delta t \end{bmatrix}^T$$

### 2.4 Non-Linear Polar Measurement Model & Jacobian
Radar measures in **sensor polar** space $\mathbf{z} = [r,\; \theta,\; v_r]^T$ where $v_r$ is **sensor-relative** radial velocity. Given sensor velocity $(v_{\text{sens},x}, v_{\text{sens},y})$:
$$v_{x,\text{rel}} = v_{x,w} - v_{\text{sens},x}, \quad v_{y,\text{rel}} = v_{y,w} - v_{\text{sens},y}, \quad r = \sqrt{p_x^2 + p_y^2}$$
$$\mathbf{h}(\mathbf{x}) = \begin{bmatrix} r \\ \text{atan2}(p_x, p_y) \\ \dfrac{p_x v_{x,\text{rel}} + p_y v_{y,\text{rel}}}{r} \end{bmatrix}$$
Notice how $\mathbf{H} = \frac{\partial\mathbf{h}}{\partial\mathbf{x}}$ analytically couples radial position errors with cross-range velocity ($H_{2,0} = \frac{v_{x,\text{rel}}}{r} - \frac{p_x(\mathbf{p}\cdot\mathbf{v}_{\text{rel}})}{r^3}$), allowing lateral cut-in motion to be observed cleanly as an approaching vehicle tracks across azimuth bins.

---

## 3. Polar 2D DBSCAN (`polar_dbscan.cpp`)

Standard Euclidean DBSCAN (`eps = 1.5 m`) either **splits** distant vehicles (`40–70 m`, where azimuth resolution $r\,\Delta\theta$ widens to `2–4 m`) or **merges** close parallel objects.

RoadSense normalizes neighbors on a **range-adaptive polar ellipsoid**:
$$\epsilon_\theta(r_i) = \max\!\left(\theta_{\min},\; \text{atan2}\!\left(W_{\text{veh}}, \max(r_i, 2.0)\right)\right)$$
Two unassigned dynamic points $(i, j)$ are connected iff:
$$\left(\frac{r_i - r_j}{\epsilon_r}\right)^2 + \left(\frac{\text{wrap}(\theta_i - \theta_j)}{\frac{1}{2}(\epsilon_{\theta,i} + \epsilon_{\theta,j})}\right)^2 + \left(\frac{v_{r,i}^{\text{world}} - v_{r,j}^{\text{world}}}{\epsilon_{v_r}}\right)^2 \le 1.0$$
- **Far-Field Single-Point Birth (`allow_single_pt_far_birth`):** At long range ($R \ge R_{\min}$), a small motorcycle or car (`<= 1–2` points in Vision priors!) can produce a single clean high-SNR return (`excess_snr >= threshold`, `|world_vr| >= min_wvr`, inside ego corridor `|x| <= max_x`). Polar DBSCAN creates a 1-point `TENTATIVE` candidate, which must still pass multi-frame temporal confirmation before ever becoming `CONFIRMED`.

---

## 4. Lifecycle Confirmation, Ghost Guards & Arbiters

### 4.1 Multi-Frame Confirmation Gate (Stops 1-Frame Reflections & BPM Walls)
Every newly spawned `D*` track starts hidden in `TRACK_STATE_TENTATIVE` (`hits = 1`) and only promotes to `TRACK_STATE_CONFIRMED` when **all** of the following hold:
1. **Bayesian Existence (`IPDA`-style):** $p_{\text{exist}} = \sigma(\text{log\_odds\_exist}) \ge 0.74$.
2. **Physical World Displacement Guard (`max_world_disp_m`):**
   - Tracks anchor `(birth_x_warped, birth_y_warped)` rotated/translated with ego each frame.
   - Standard road target: `max_world_disp_m >= 0.60 m`.
   - Target on `ZONE_ROAD_BOUNDARY`: **`max_world_disp_m >= 1.80 m`** (blocks wall/foliage reflections).
3. **Range-Rate vs. Doppler Consistency:**
   - $\text{disp\_rate} = \frac{\text{max\_world\_disp\_m}}{\max(\text{age}\cdot\Delta t, 0.15)} \ge 0.24 \min(v_w, 16.0)$ (or $\ge 1.8\text{ m}$ displacement).
   - Catches `±15.18 m/s` BPM aliased stationary walls whose Doppler says `15 m/s` while range stays anchored (`TrackBug #1` & `#6`).
4. **Hit-Count Hysteresis (`min_hits_conf`):**
   - Clean in-road (`not on_boundary`, `not sidelobe_suspect`, `rate_err <= 1.35`, `disp >= 1.0 m`): **`>= 3` hits**.
   - Normal road target: **`>= 4` hits**.
   - Sidelobe / rate-error suspect: **`>= 6` hits**.
   - On `ZONE_ROAD_BOUNDARY` (wall/foliage edge): **`>= 8` hits**.
5. **Lateral Velocity Spike Clamp (`TrackBug #7`):** Rejects young (`hits < 5`) targets with implausible lateral velocity `|vx_w| > 2.2 m/s` unless `dop_cons_dur_s >= 0.25 s` confirms genuine cross-traffic (`|vx_w| <= 6.5 m/s`).

### 4.2 Stage 6B — DOGMa Static-Dominance Pruner
Even if a `D*` track spawns *before* DOGMa matures on that patch of wall/foliage, `GtrackDynamicTracker` continuously queries `_classify_static_overlap(...)` returning:
- **`ov == 2` (Strong Static Structure):** Cell/box overlaps `WALL`, `BUILDING`, `FOLIAGE_CURB`, `POLE_EXEMPT`, or `HARD_GUARD`/`S*`.
  - Immediately kills `D*` if: `w_spd < 2.2 m/s`, OR `(hits <= 6 and w_spd < 5.5 m/s)` (eliminates 2–3 frame boundary wall/foliage flashes like `D5634`/`D5663`), OR `is_promoted_crossing` with low speed, OR `(age >= 6 and max_world_disp_m < 1.5 m)`.
- **`ov == 1` (Moderate Static Grid Evidence):** Confirmed road static object (`S* hits >= 4`).
  - Prunes `D*` if `w_spd < 1.65 m/s`, OR `(hits <= 4 and w_spd < 2.2 m/s)`, OR `(age >= 6 and disp < 1.25 m)`.

### 4.3 Part A — Dynamic-First OBB Mutual Exclusion
For genuinely moving `D*` tracks (`CONFIRMED`/`COASTED`, `hits >= 4`, `wspd >= 1.50 m/s` or `>= 0.65 m/s` compact `VRU`):
- **Before Stage 2A:** Their predicted OBBs carve out DOGMa so moving traffic never paints ghost trails onto the static map.
- **After Stage 2B:** Any `S*` track or `ROAD_OBJECT`/`HARD_GUARD` falling inside a moving `D*`'s oriented bounding box (`pad = 0.65 m + 0.5*min(minor, 2.0)`) is suppressed—guaranteeing **zero dual-track duplication** on real cars.
