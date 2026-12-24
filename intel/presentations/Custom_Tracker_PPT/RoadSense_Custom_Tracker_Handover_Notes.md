# RoadSense Custom Tracker, DOGMa & Scene Classification — Slide-by-Slide Handover Notes

> **Deck File:** `intel/presentations/Custom_Tracker_PPT/RoadSense_Custom_Tracker_DOGMa_Presentation.pptx`  
> **Companion Handout & JSON Parameter Guide:** `intel/presentations/Custom_Tracker_PPT/Classifier_and_Profile_Parameters_Handout.md`  
> **Generator Scripts:**  
> - Visuals: `intel/presentations/Custom_Tracker_PPT/generate_custom_tracker_visuals.py`  
> - Slides: `intel/presentations/Custom_Tracker_PPT/generate_custom_tracker_deck.js`  
> **Last Updated:** 2026-12-23

---

## 1. Native PowerPoint Equations (`Alt + =` / OMML)

Per RoadSense presentation standards, **zero bitmap or SVG equations** were embedded in the `.pptx`. Insert the two native PowerPoint equations on **Slide 06** directly into the two dashed blue equation slots by clicking inside the slide, pressing **`Alt + =`**, ensuring `{LaTeX}` mode is active, and pasting:

### Slide 06 — Eq 1 (Log-Odds Hit Update)
```latex
\Delta L_k = \text{clip}(1.45 + 0.14 \cdot \text{excess\_snr}_k,\; 0.75,\; 2.80)
```
*(Press Space/Enter to render natively in Cambria Math, then drag cleanly over the left dashed box and delete the dashed slot.)*

### Slide 06 — Eq 2 (Occupancy Probability from Log-Odds)
```latex
p_{\text{occ}} = \frac{1}{1 + e^{-\text{log\_odds}}}
```
*(Drag cleanly over the right dashed box and delete the dashed slot.)*

---

## 2. Screenshot Placeholders Checklist (5 Real Captures to Drop In)

| Slide | Placeholder Label | Recommended Real Capture to Insert |
| :---: | :--- | :--- |
| **05** | `FOXGLOVE SCREENSHOT PLACEHOLDER` | Real Foxglove `/radar/custom_occupancy_grid` BEV view colored by `class_id` showing walls (red), buildings (purple), foliage (green), and static objects (amber). |
| **06** | `FOXGLOVE SCREENSHOT PLACEHOLDER` | Foxglove capture on a curved road or building corner / side alley showing the smooth purple `/radar/road_corridor` ribbon and clean behind-wall ghost rejection. |
| **07** | `CAMERA + FOXGLOVE SCREENSHOT PLACEHOLDER` | Paired Camera + Foxglove BEV screenshot from a bookmarked `EVENT -> BRAKE` window (e.g., `session_20261216_165154` Window W2: Left Wall + Right Foliage + Front Wall). |
| **09** | `FOXGLOVE A/B SCREENSHOT PLACEHOLDER` | Side-by-side Foxglove 3D view comparing raw Legacy Onboard `/radar/tracks` vs. clean semantic `/radar/custom_tracks` + `/radar/sceneanalyzer` polygons. |
| **11** | `ANDROID LIVE BEV SCREENSHOT PLACEHOLDER` | Live Android phone screenshot (`Src:Dual` + `DOGMa ON` + `Struct ON`) showing real-time semantic boxes and corridor ribbon running on-device. |

---

## 3. Slide-by-Slide Speaker Notes & Talking Points

- **Slide 01 (Title):** Set context — we moved from a closed DSP point tracker to an interpretable, real-time dual-path perception engine running identically on PC and Android (`0.245 ms/frame`).
- **Slide 02 (Sensor Characterization):** Walk through Panels 1 & 2 from `vision_locked_corner_reflector_analysis.png`. Explicitly call out why the Dec 23 left-side `-15° / -20°` spikes are a test-site dwell & reflector aiming artifact (verified against `60,662` static points at `-20°` in `121519` and our smooth 27-drive Fleet LUT).
- **Slide 03 (Custom vs. Onboard & 5 Stages):** Explain why one tracker cannot solve urban clutter alone, trace the 5 stages L→R, and highlight the 4 core deltas in the bottom table (standstill visibility, direct VCU wheel speed, DOGMa world map, ADAS semantic contract).
- **Slide 04 (Modular Codebase & Separation):** Show how clean the module architecture is (`ego/`, `physics/`, `grid/`, `tracking/`, `scene/`) and emphasize the two bidirectional protections: **Dynamic OBB Carve-Out** (braking cars never smear DOGMa) and **Stage 6B Veto** (`-97.7%` false moving tracks on static clutter).
- **Slide 05 (DOGMa 7 Layers):** Use the "7 stacked transparent sheets" analogy — simple, memorable, zero heavy math. Point out that occupancy alone cannot distinguish a parked car from a swaying tree or overhead bridge.
- **Slide 06 (Log-Odds & Curved Corridors):** Explain log-odds as a fast `[-3, +8]` scorecard (`+` hit scaled by excess SNR, `-0.14` ray carving). Highlight row-by-row `ZONE_BEYOND_STRUCTURE` so side alleys stay open for emerging bikes/pedestrians.
- **Slide 07 (Weak-Supervision Training):** Emphasize how we avoided labeling 500,000 radar points manually — driver `EVENT -> BRAKE` bookmarks + spatial boxes + 6 physical features + automated `11/11` scorecard.
- **Slide 08 (Actual JSON Rulebook):** Show the real `scene_structure_profile.json` (`132c-v2`). Highlight the **Asymmetric Foliage Rule** (`foliage_max_solid_hits = 3.1`) and **Range-Adaptive Pole Rescue** (`+2.8 dB` local contrast). Refer anyone wanting every parameter definition to `Classifier_and_Profile_Parameters_Handout.md`.
- **Slide 09 (Stage 2D ADAS Contract):** Frame strictly vs. Legacy Onboard TLV 3 — downstream FCW/AEB/BSD gets 6 semantic classes, 1:1 consolidated boxes, curved path zones (`IN_PATH / ADJACENT / OUTER`), and zero wall/foliage leak.
- **Slide 10 (Quantitative Benchmarks & Pitfalls):** Walk through both `20261209` and fresh `20261218_143022` (`36,022` fr). Celebrate `16.9×–85.4×` standstill awareness, `+22.1 pts` stationary recall, and `-30%` dynamic phantom volume — then **proactively address** the `-4.3 pts` moving recall trade-off and `S*` churn so the team sees full engineering rigor.
- **Slide 11 (C++17 Core & Roadmap):** Highlight `0.245 ms/fr` (`0` heap allocs, `Bug #29` UART safe), unified 3-way Foxglove replay, and our 3 concrete Phase 3 actions.

---

## 4. How to Regenerate the Deck

```powershell
# 1. Regenerate Matplotlib charts / diagrams (if data changes)
& "C:\Users\rakadu1.AHEAD\.conda\envs\roadsense-mcap\python.exe" intel\presentations\Custom_Tracker_PPT\generate_custom_tracker_visuals.py

# 2. Rebuild the native vector PPTX
node intel\presentations\Custom_Tracker_PPT\generate_custom_tracker_deck.js
```
