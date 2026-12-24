# Today's Field Runbook — Handheld Corner Reflector Test (Solo Operator)

> **File:** `intel/Classifier_Training/TODAY_HANDHELD_CORNER_REFLECTOR_RUNBOOK.md`  
> **Primary Target:** Sheet-metal trihedral (`a = 10 cm`, front edge `14.1 cm`) · **Backup:** DIY foil trihedral (`a = 10 cm`)  
> **Mode:** Vehicle parked & stationary · Solo operator · Handheld reflector · Taut-rope arc (`5 m`, `10 m`, `15 m`)  
> **Full Reference Guide (for future open-field tripod test):** [`CORNER_REFLECTOR_CHARACTERIZATION_FIELD_GUIDE.md`](CORNER_REFLECTOR_CHARACTERIZATION_FIELD_GUIDE.md)

---

## 1. How to Hold & Aim the `10 cm` Sheet-Metal Reflector (Read Before Starting)

1. **Use the sheet-metal reflector** for all main tests (`S1`, `S2`, `S4`). Keep the foil reflector only for Session 1's quick 10 s comparison.
2. **Hold from BEHIND the back corner:** Pinch the outer back apex/edges behind the 3 metal plates. **Never** put fingers inside the open cavity or over the front edges.
3. **Tilt the front triangle VERTICAL (facing straight at the radar):** Do **not** hold the bottom plate flat/horizontal. Tilt the front bottom edge **down by ~35°** so all 3 inner triangular faces look equal in size when viewed from the radar bumper.
4. **Hold at FULL ARM'S LENGTH (`~0.6–0.7 m`)** at **exact radar mount height (`h_r`)**:
   - Stand **sideways** (shoulder toward radar, not chest-on) whenever holding stationary, extending the reflector out in front/side toward the radar.
   - Always keep the open mouth aimed **directly back along the rope/line toward the radar bumper**.

```text
   SIDE VIEW (Correct Aim)                      TOP VIEW (Body Offset)

   Radar                         Back Apex          Radar
   [===]  <──── Horizontal ────  ◁ (Hold here)      [===]
    h_r          Line of Sight    \                   ^
                                   \ 35° tilt         | (Aim straight at radar)
                                  Front face         [◁]  <-- Reflector at arm's length
                                  vertical             \
                                                       (O) <-- Your body sideways/behind
```

---

## 2. One-Time Site Setup (5 Minutes)

1. **Park vehicle** on the flattest, most open straight stretch available. Engage handbrake; switch **engine OFF** (if radar power permits; otherwise note `engine=idle`).
2. **Record 3 quick measurements** on your phone notes:
   - Radar height from ground: `h_r = _____ m`
   - Radar lateral offset from car center: `X_mount = _____ m` (usually `0.0 m`)
   - Approximate clear distance ahead: `R_max = _____ m`
3. **Mark ground origin `O`:** Drop a small weight/stone straight below the radar antenna center and mark **`O`** with chalk/tape.
4. **Mark `0°` boresight line:** Align straight ahead from vehicle center through `O` and place a small non-metallic chalk mark at **`3 m`, `5 m`, `10 m`, and `15 m`**.
5. **Prepare rope:** Anchor one end of non-metallic rope at **`O`** (under a brick/water bottle). Tie clear knots/tape flags at **`5.0 m`**, **`10.0 m`**, and **`15.0 m`**.
6. **RoadSense App Settings:** Radar streaming `20 Hz` (`3.125 Mbps`) + Camera ON (`AUTO ROAD AE` + `Infinity Focus`) + IMU ON.

---

## 3. Standard Solo Recording & Bookmark Pattern (Use for Every Session)

1. Set RoadSense session `notes` to the tag listed for that session.
2. Tap **`REC`**.
3. Step completely **behind/beside the vehicle** (out of radar FOV) and wait **15 seconds** (empty-scene baseline).
4. Return to car door → tap **`EVENT`** (Part 1 START).
5. Walk out, execute Part 1, walk back to car → tap **`BRAKE`** (Part 1 END).
6. For Part 2 (within the same session): tap **`EVENT`** → execute Part 2 → return to car → tap **`BRAKE`**.
7. Repeat until all parts of that session finish, then tap **`STOP`**.
8. *(If a car/person passes through the test zone mid-part, tap **`FALSE_ALARM`**, wait for them to clear, then tap **`EVENT`** and redo that part.)*

---

## 4. Today's Test Sessions (Execute in Order)

### Session 1 (`T1`): Body vs. Sheet-Metal vs. Foil Sanity Check — *CRITICAL (2 min)*
**Session Tag:** `cr_today_T1_ab_check_10m`  
**Location:** `10.0 m` mark on `0°` boresight (fixed spot for all 4 parts).

- **Empty Scene (`15 s`):** Start `REC`, stand behind car for `15 s`.
- **Part 1 (`EVENT` → `BRAKE`) — Bare Body Only:**
  1. Tap `EVENT`, walk to `10 m` boresight **without any reflector**.
  2. Stand sideways, completely still, for **10 full seconds**.
  3. Walk back to car → tap `BRAKE`.
- **Part 2 (`EVENT` → `BRAKE`) — Sheet-Metal Reflector (Correct Aim):**
  1. Tap `EVENT`, walk to `10 m` boresight with **sheet-metal reflector**.
  2. Hold sideways at arm's length, radar height `h_r`, mouth vertical facing radar, still for **10 full seconds**.
  3. Walk back to car → tap `BRAKE`.
- **Part 3 (`EVENT` → `BRAKE`) — DIY Foil Reflector (Correct Aim):**
  1. Tap `EVENT`, walk to `10 m` boresight with **DIY aluminum-foil reflector**.
  2. Hold identically (arm's length, height `h_r`, mouth vertical) still for **10 full seconds**.
  3. Walk back to car → tap `BRAKE`.
- **Part 4 (`EVENT` → `BRAKE`) — Sheet-Metal Reflector Held Flat (Aiming Check):**
  1. Tap `EVENT`, walk to `10 m` boresight with **sheet-metal reflector**.
  2. Hold bottom plate **flat/horizontal** (not tilted 35°) at height `h_r`, still for **10 full seconds**.
  3. Walk back to car → tap `BRAKE` → **`STOP`**.

---

### Session 2 (`S1A`): Discrete Azimuth Sweeps (`R = 5 m`, `10 m`, `15 m`) — *PRIORITY #1*
Create **one session per radius** (or combine all 3 radii into one session using `EVENT`/`BRAKE` per half-arc; separate sessions recommended):
- `cr_today_S1A_az_5m`
- `cr_today_S1A_az_10m`
- `cr_today_S1A_az_15m`

#### Step-Distance Cheat Sheet (Every Stop = `10°` Along the Taut Rope)

| Radius `R` | Distance Between `10°` Stops (Chord/Arc) | Approximate Pacing Guide | Stops Per Side (`0° → 60°` / `70°`) |
| :---: | :---: | :--- | :--- |
| **`5.0 m`** | **`0.87 m`** *(~0.9 m)* | **1 large pace** *(or 3 shoe lengths)* | 7 stops (`0, 10, 20, 30, 40, 50, 60°`, +`70°` if space) |
| **`10.0 m`** | **`1.74 m`** *(~1.75 m)* | **2 normal paces** *(or 6 shoe lengths)* | 7 stops (`0, 10, 20, 30, 40, 50, 60°`, +`70°` if space) |
| **`15.0 m`** | **`2.61 m`** *(~2.6 m)* | **3 normal paces** *(or 9 shoe lengths)* | 7 stops (`0, 10, 20, 30, 40, 50, 60°`, +`70°` if space) |

*(Tip: Before starting each radius, quickly measure one `0.9 m` / `1.75 m` / `2.6 m` stride once with your tape so your feet remember the exact step size! Do NOT worry if a stop lands at `9°` or `11°` — keep the rope taut and pause cleanly; post-processing recovers exact angles.)*

#### Steps (Repeat for `R = 5 m`, then `10 m`, then `15 m`)
- **Empty Scene (`15 s`):** Start `REC`, step behind car for `15 s`.
- **Part 1 (`EVENT` → `BRAKE`) — RIGHT Half (`0° → +60°/+70°`):**
  1. Tap `EVENT`, pick up the rope at the `R` knot, walk to **`0°` boresight**, pull rope taut.
  2. Hold sheet-metal reflector at height `h_r`, arm's length, pointed straight back along the rope. Stand still for **10 full seconds** (count `1001..1010`).
  3. Step **RIGHT** along the taut rope by the table step distance (`0.9 m` / `1.75 m` / `2.6 m`). Re-aim reflector straight along rope toward radar. Stand still for **10 seconds**.
  4. Repeat step-and-dwell (`10 s` each) until you reach **`+60°`** (or **`+70°`** if lateral space allows — roughly 6 or 7 steps from `0°`).
  5. Walk back to car → tap `BRAKE`.
- **Part 2 (`EVENT` → `BRAKE`) — LEFT Half (`0° → -60°/-70°`):**
  1. Tap `EVENT`, walk straight back to **`0°` boresight** with rope taut.
  2. Dwell **10 seconds** at `0°` *(gives a fresh boresight reference with zero drift!)*.
  3. Step **LEFT** along the taut rope by the same step distance, dwelling **10 seconds** at each stop (`-10°, -20°, -30°, -40°, -50°, -60°`, plus `-70°` if space allows).
  4. Walk back to car → tap `BRAKE` → **`STOP`**.

---

### Session 3 (`S1B`): Continuous Smooth Azimuth Arc Walks (`R = 5 m`, `10 m`, `15 m`) — *PRIORITY #1*
**Session Tag:** `cr_today_S1B_az_walk_all` *(all 3 radii cleanly separated by `EVENT`/`BRAKE` in one short session!)*

- **Empty Scene (`15 s`):** Start `REC`, step behind car for `15 s`.
- **Part 1 (`EVENT` → `BRAKE`) — Continuous Arc at `R = 5.0 m`:**
  1. Tap `EVENT`, walk to **far LEFT (`~ -65°`)** with the `5 m` knot pulled taut.
  2. Aim reflector along rope at height `h_r`, pause **`3 seconds`**.
  3. Walk **slowly and steadily** (`~20–25 s` total) along the taut arc from **Far Left (`-65°`) → `0°` → Far Right (`+65°`)**, keeping reflector aimed straight back at the radar the entire time.
  4. Pause **`3 seconds`** at Far Right (`+65°`), then walk steadily back **Far Right (`+65°`) → `0°` → Far Left (`-65°`)**.
  5. Pause **`3 seconds`**, walk back to car → tap `BRAKE`.
- **Part 2 (`EVENT` → `BRAKE`) — Continuous Arc at `R = 10.0 m`:**
  - Repeat exact same Left → Right → Left sweep at `10.0 m` knot (`~35–45 s` per direction).
- **Part 3 (`EVENT` → `BRAKE`) — Continuous Arc at `R = 15.0 m`:**
  - Repeat exact same Left → Right → Left sweep at `15.0 m` knot (`~45–60 s` per direction).
- Tap `BRAKE` → **`STOP`**.

---

### Session 4 (`S2A` + `S2B`): Boresight Range Ladder & Continuous Radial Walk — *PRIORITY #2*
**Session Tag:** `cr_today_S2_range_ladder_and_walk`

- **Empty Scene (`15 s`):** Start `REC`, step behind car for `15 s`.
- **Part 1 (`EVENT` → `BRAKE`) — `S2A` Discrete `1 m` Range Ladder:**
  1. Practice/measure **`1.0 m`** step on the ground once before starting.
  2. Tap `EVENT`, walk out to **`3.0 m`** on the `0°` boresight line.
  3. Stand sideways, hold sheet-metal reflector at arm's length at height `h_r` facing straight back at radar. Stand strictly still for **10 full seconds**.
  4. Step straight back by **`1.0 m`** along the boresight line (`4 m`, `5 m`, `6 m`, `7 m`, ...). Dwell **10 full seconds** at every stop until you run out of clear straight space ahead. *(If your lane exceeds `20 m`, you may switch to **`2.0 m`** steps after `20 m` — just note the switch range!)*
  5. At your final max-range stop, after the `10 s` dwell, walk back to car → tap `BRAKE`.
- **Part 2 (`EVENT` → `BRAKE`) — `S2B` Continuous Slow Radial Walk (Out & Back):**
  1. Tap `EVENT`, walk to **`3.0 m`** on boresight, pause **`3 seconds`**.
  2. **Outbound Pass (`3 m → Max Range`):** Walk straight away along boresight at a steady slow pace (`~0.8–1.0 m/s`), holding the reflector out to your side/front at height `h_r` aimed **straight back at the radar** (glance back carefully to stay on boresight & safe).
  3. At **Max Range**, turn to face the vehicle squarely, hold reflector at arm's length facing radar, pause **`5 seconds`**.
  4. **Inbound Pass (`Max Range → 3 m`) *(CLEANEST PASS!)*:** Walk **straight toward the radar** along boresight at a steady slow pace (`~0.8–1.0 m/s`) holding the reflector straight out in front of you at full arm's length and height `h_r`.
  5. Stop at **`3.0 m`**, pause **`3 seconds`**, walk to car → tap `BRAKE` → **`STOP`**.

---

### Session 5 (`T4` — Quick 2-Minute Critical Add-On): Handheld Elevation (`Z`) Check (`S4-Lite`)
*No climbing or ladder needed — just 4 body heights at `5 m` and `10 m` boresight.*  
**Session Tag:** `cr_today_T4_elev_handheld`

- **Empty Scene (`15 s`):** Start `REC`, step behind car for `15 s`.
- **Part 1 (`EVENT` → `BRAKE`) — Elevation Stack at `R = 5.0 m` (`0°` boresight):**
  1. Tap `EVENT`, walk to `5.0 m` boresight.
  2. Hold sheet-metal reflector facing radar at **4 heights in sequence (`10 s` stationary each)** — measure roughly on your body once beforehand:
     - **Low (Shin/Ankle):** `~0.25–0.30 m` (`10 s`)
     - **Radar Level (`h_r`):** exact radar height (`10 s`)
     - **Shoulder / Head:** `~1.4–1.5 m` (`10 s`)
     - **Arms Fully Raised Overhead:** `~2.0–2.1 m` (`10 s`)
  3. Walk back to car → tap `BRAKE`.
- **Part 2 (`EVENT` → `BRAKE`) — Elevation Stack at `R = 10.0 m` (`0°` boresight):**
  - Tap `EVENT`, walk to `10.0 m` boresight, repeat the exact same 4 heights (`10 s` each).
  - Walk back to car → tap `BRAKE` → **`STOP`**.

---

### Session 6 (`T5` — Optional 1-Minute Bonus): Perpendicular Crossing (`S6-Lite`)
*Skip if short on time; takes 60 s and uses your existing `10 m` mark.*  
**Session Tag:** `cr_today_T5_crossing_10m`

- **Empty Scene (`15 s`):** Start `REC`, step behind car for `15 s`.
- **Part 1 (`EVENT` → `BRAKE`) — Lateral Crossing at `Y = 10.0 m`:**
  1. Tap `EVENT`, walk to **`(X = -6 m, Y = 10 m)`** (about `6 m` left of the `10 m` boresight mark), pause `3 s`.
  2. Walk in a straight line **left-to-right** across the `10 m` boresight mark to **`(X = +6 m, Y = 10 m)`** at normal walking speed (`~1.2 m/s`), holding the sheet-metal reflector aimed toward the radar.
  3. Pause `3 s` at `+6 m`, then walk straight back **right-to-left** to `-6 m`.
  4. Pause `3 s`, walk back to car → tap `BRAKE` → **`STOP`**.

---

## 5. Today's Quick Field Note Card (Fill in Phone Notes)

```text
Date: 2026-12-23   Site: ____________________   Engine: [ ] OFF  [ ] IDLE
Radar height h_r: ______ m   | Clear range ahead R_max: ______ m
Reflector used: Sheet-metal a=10cm (14.1cm edge) + Foil a=10cm (Session 1 only)

S1  T1 A/B Check (10m):       session_______________  Notes: __________________
S2a S1A Azimuth Stops (5m):   session_______________  Steps R: ___  Steps L: ___
S2b S1A Azimuth Stops (10m):  session_______________  Steps R: ___  Steps L: ___
S2c S1A Azimuth Stops (15m):  session_______________  Steps R: ___  Steps L: ___
S3  S1B Continuous Arcs:      session_______________  Radii done: 5 / 10 / 15m
S4  S2A+S2B Range Ladder+Wlk: session_______________  Stops: 3m to ___m (step=___m)
S5  T4 Elevation (5m & 10m):  session_______________  4 heights: ___/___/___/___ m
S6  T5 Crossing (10m bonus):  session_______________  Notes: __________________
```
