# RoadSense v1.1 Leadership Presentation — Placeholder & Speaker Handover Notes

> **Deck:** [RoadSense_v1_1_Leadership_Pitch.pptx](RoadSense_v1_1_Leadership_Pitch.pptx)  
> **Generator Script:** [generate_roadsense_v1_1_leadership_deck.js](../generate_roadsense_v1_1_leadership_deck.js)  
> **Format:** 11 Slides, 16:9 Widescreen (`13.333" x 7.500"`), 100% Native Editable Vector PowerPoint  

---

## Blank Image & Video Placeholders Checklist

Every visual media slot was intentionally created as a clean dashed placeholder so you can drop in your latest screenshots, hardware photos, and screen-recorded clips directly inside PowerPoint:

| Slide | Placeholder Title | Type | Recommended Content to Drop In |
| :---: | :--- | :--- | :--- |
| **02** | Commercial ADAS Rig vs. Pocket Two-Wheeler Phone Rig Comparison | Photo | Side-by-side comparison photo (bulky trunk/bench ADAS rig vs. compact phone + radar two-wheeler mount) |
| **03** | On-Bike / Bench Hardware Assembly Photo | Photo | Clean photo showing Samsung Galaxy M32 + TI AWR1843BOOST + USB OTG cable + CANedge2 |
| **06** | 3D Bird's-Eye Radar Scope | Screenshot or Clip | Live BEV Radar tab showing point clouds, tracked targets, and range rings at 20 Hz |
| **06** | Live Camera + Radar Overlay (SBS) | Screenshot or Clip | Side-by-Side / Camera overlay showing radar detections projected onto vehicles in video |
| **06** | Live Signal Telemetry Charts | Screenshot | Scrolling Chart tab plotting live radar/IMU telemetry waveforms |
| **07** | Traffic-Light HUD and Smart Preflight Checklist | Screenshot | Top HUD status pills (Green/Yellow/Red) + Smart Preflight battery/storage readiness modal |
| **07** | 30-Second Point-and-Tap Camera-Radar Calibration | Screenshot | Fullscreen Calibration Studio showing range rings, vehicle target alignment, and horizon lock |
| **08** | Post-Drive Summary Scorecard and Exit Lock | Screenshot | Post-Drive Summary card showing `GOLD` sync, `MP4 Verified`, `0` drops (or the `Recording Active` Back-press dialog) |
| **09** | RoadSense PC Web Dashboard Screenshot | Screenshot | Web dashboard (`http://localhost:8088`) showing 1-click Sync, progress, Archive browser, and Health Scorecard |
| **09** | Foxglove Studio Open Observability Replay | Video or Screenshot | Foxglove Studio showing synchronized Road Video + 3D Radar targets + CAN plots + Event Bookmarks |
| **10** | Recorded End-to-End Demo Video Clip | Video (Backup) | Optional 2–3 min screen recording (Phone capture -> PC Sync -> Foxglove replay) as conference-room backup |

---

## Quick Speaker Framing Notes for Leadership

- **Core Narrative:** Emphasize **zero dedicated CapEx** (avoiding the **₹15–20 Lakhs/unit** Intrepid standalone logger quotes) and **zero recurring viewer licensing** (free, open-source **Foxglove + open `.mcap`** across all engineering teams).
- **Anticipating Reliability Questions (Slide 08):** Highlight that smartphones aren't treated naively—v1.1 enforces thermal (`48°C`) & low-battery (`<=6%`) graceful auto-save, accidental Back-button lock, crash-safe MP4 closing, and an instant roadside `GOLD` verification card.
- **Anticipating Calibration Questions (Slide 07):** Point out that test riders don't need checkerboard rigs or MATLAB matrices—30 seconds of tapping a parked vehicle + locking the IMU horizon aligns radar to camera persistently.

---

## Regenerating the Clean Base Deck

```powershell
cd intel/presentations
npm run build:v1_1
```
