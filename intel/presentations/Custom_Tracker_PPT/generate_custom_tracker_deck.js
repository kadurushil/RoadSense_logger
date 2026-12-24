/**
 * RoadSense Custom Tracker, DOGMa & Scene Classification Presentation Generator
 *
 * Generates an 11-slide, 100% native vector + verified-Matplotlib PowerPoint presentation (.pptx)
 * matching the established RoadSense Update 4 crisp white (#FFFFFF) executive visual style.
 *
 * Design Standards:
 * - 16:9 Modern Widescreen (13.333" x 7.500", SCREEN16x9_FULL) on crisp #FFFFFF canvas.
 * - Minimalist Chrome: Zero top-left category tags, zero pill badges, zero footers, zero slide numbers.
 * - Zero AI-generated images; 100% deterministic Matplotlib diagrams/charts + verified PIL crops.
 * - Zero SVG / bitmap equations: Reserved clean dashed slots + copy-pasteable Alt+= OMML LaTeX in Handover Notes.
 * - Empty dashed placeholders reserved cleanly for real Foxglove & Android BEV screenshots.
 * - OpenXML-safe metadata ("and" instead of raw "&" in pres.company / pres.title).
 */

import pptxgen from "pptxgenjs";
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

export async function generateCustomTrackerPresentation(customOutPath = null) {
    const pres = new pptxgen();

    pres.defineLayout({ name: "SCREEN16x9_FULL", width: 13.333, height: 7.500 });
    pres.layout = "SCREEN16x9_FULL";
    pres.author = "RoadSense Core Engineering Team";
    pres.company = "Bajaj Auto Ltd. - Advanced Perception and Telemetry";
    pres.title = "RoadSense: Custom Dual-Path Tracker, DOGMa Occupancy Grid and Scene Classification";

    // Exact RoadSense Update 4 Palette
    const COLOR_BG = "FFFFFF";
    const COLOR_CARD_BG = "F8FAFC";
    const COLOR_CARD_BORDER = "CBD5E1";
    const COLOR_PRIMARY = "1D4ED8";
    const COLOR_SECONDARY = "0284C7";
    const COLOR_SUCCESS = "15803D";
    const COLOR_WARNING = "D97706";
    const COLOR_TEXT_MAIN = "0F172A";
    const COLOR_TEXT_MUTED = "334155";
    const COLOR_TEXT_SUBTLE = "64748B";
    const COLOR_PURPLE = "7E22CE";
    const COLOR_INDIGO = "4338CA";
    const COLOR_ROSE = "BE123C";

    const ASSETS_DIR = path.join(__dirname, "assets");
    function assetPath(filename) {
        const full = path.join(ASSETS_DIR, filename);
        if (!fs.existsSync(full)) {
            throw new Error(`Required visual asset missing: ${full}`);
        }
        return full;
    }

    function addSlideHeader(slide, mainTitle, subTitle) {
        slide.background = { color: COLOR_BG };
        slide.addText(mainTitle, {
            x: 0.80, y: 0.48, w: 11.733, h: 0.44,
            fontSize: 21.0, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI",
            valign: "top", margin: 0
        });
        slide.addText(subTitle, {
            x: 0.80, y: 0.96, w: 11.733, h: 0.28,
            fontSize: 11.0, color: COLOR_TEXT_SUBTLE, fontFace: "Segoe UI",
            valign: "top", margin: 0
        });
        slide.addShape(pres.ShapeType.line, {
            x: 0.80, y: 1.36, w: 11.733, h: 0,
            line: { color: "E2E8F0", width: 1.2 }
        });
    }

    function addCard(slide, x, y, w, h, borderColor = COLOR_CARD_BORDER, fillColor = COLOR_CARD_BG) {
        slide.addShape(pres.ShapeType.roundRect, {
            x, y, w, h,
            fill: { color: fillColor },
            line: { color: borderColor, width: 1.2 },
            rectRadius: 0.06
        });
    }

    function addPlaceholder(slide, x, y, w, h, title, desc, tag = "SCREENSHOT PLACEHOLDER") {
        slide.addShape(pres.ShapeType.roundRect, {
            x, y, w, h,
            fill: { color: "F1F5F9" },
            line: { color: COLOR_PRIMARY, width: 1.5, dashType: "dash" },
            rectRadius: 0.06
        });
        slide.addText([
            { text: `[ ${tag.toUpperCase()} ]\n\n`, options: { fontSize: 9.0, bold: true, color: COLOR_PRIMARY, fontFace: "Segoe UI" } },
            { text: title + "\n\n", options: { fontSize: 11.5, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: desc, options: { fontSize: 8.8, color: COLOR_TEXT_SUBTLE, fontFace: "Segoe UI" } }
        ], {
            x: x + 0.18, y: y + 0.18, w: w - 0.36, h: h - 0.36,
            align: "center", valign: "middle", margin: 0, wrap: true
        });
    }

    function addEquationSlot(slide, x, y, w, h, label = "Native Equation Slot (Alt + =)") {
        slide.addShape(pres.ShapeType.roundRect, {
            x, y, w, h,
            fill: { color: "FFFFFF" },
            line: { color: "93C5FD", width: 1.2, dashType: "dash" },
            rectRadius: 0.04
        });
        slide.addText(`[ ${label} ]`, {
            x: x + 0.08, y: y + 0.04, w: w - 0.16, h: h - 0.08,
            fontSize: 8.2, color: "2563EB", align: "center", valign: "middle", fontFace: "Consolas", margin: 0, wrap: true
        });
    }

    // =========================================================================
    // SLIDE 01: Title Slide (Executive Technical Review)
    // =========================================================================
    {
        const slide = pres.addSlide();
        slide.background = { color: COLOR_BG };

        slide.addShape(pres.ShapeType.rect, {
            x: 0.80, y: 1.32, w: 0.12, h: 4.78,
            fill: { color: COLOR_PRIMARY },
            line: { color: COLOR_PRIMARY }
        });

        slide.addShape(pres.ShapeType.roundRect, {
            x: 1.15, y: 1.32, w: 5.55, h: 0.36,
            fill: { color: "EFF6FF" },
            line: { color: "BFDBFE", width: 1 },
            rectRadius: 0.05
        });
        slide.addText("ROADSENSE PERCEPTION  •  DECEMBER 2026  •  C++17 & ANDROID NDK", {
            x: 1.15, y: 1.32, w: 5.55, h: 0.36,
            fontSize: 8.8, bold: true, color: COLOR_PRIMARY, align: "center", fontFace: "Segoe UI",
            valign: "middle", margin: 0
        });

        slide.addText([
            { text: "Next-Gen Custom Radar Perception\n", options: { fontSize: 33, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Dual-Path Tracking, 7-Layer DOGMa Occupancy Grid and Weak-Supervision Scene Classifiers", options: { fontSize: 15.0, color: COLOR_SECONDARY, fontFace: "Segoe UI" } }
        ], {
            x: 1.15, y: 1.88, w: 11.20, h: 1.30,
            valign: "top", margin: 0, wrap: true
        });

        slide.addShape(pres.ShapeType.line, {
            x: 1.15, y: 3.34, w: 11.383, h: 0,
            line: { color: "E2E8F0", width: 1.2 }
        });

        const heroCards = [
            {
                tag: "1. DUAL-PATH CUSTOM TRACKER",
                title: "Static & Dynamic Separation",
                desc: "Replaces legacy onboard TLV 3 blindness with 4-tier ego kinematics, physics preprocessing, parallel DOGMa + 6D IMM-EKF paths, and cross-path arbitration.",
                color: COLOR_PRIMARY,
                bg: "F0F9FF"
            },
            {
                tag: "2. 7-LAYER DOGMA OCCUPANCY GRID",
                title: "Intuitive Road World Model",
                desc: "Rolling 120 x 160 (0.5 m) grid combining log-odds belief, ray carving, metal vs. foliage texture, and curved drivable free-space corridors.",
                color: COLOR_PURPLE,
                bg: "FAF5FF"
            },
            {
                tag: "3. WEAK-SUPERVISION CLASSIFIERS",
                title: "Interpretable JSON Rulebook",
                desc: "Calibrated from EVENT->BRAKE drive bookmarks (no manual point clicking) into 6 structural classes + ADAS object contract running at 0.245 ms/frame.",
                color: COLOR_SUCCESS,
                bg: "F0FDF4"
            }
        ];

        heroCards.forEach((c, idx) => {
            const cardX = 1.15 + idx * 3.88;
            addCard(slide, cardX, 3.64, 3.62, 2.46, c.color, c.bg);
            slide.addText([
                { text: c.tag + "\n", options: { fontSize: 8.4, bold: true, color: c.color, fontFace: "Segoe UI" } },
                { text: c.title + "\n\n", options: { fontSize: 12.5, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
                { text: c.desc, options: { fontSize: 9.2, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
            ], {
                x: cardX + 0.18, y: 3.80, w: 3.26, h: 2.18,
                valign: "top", margin: 0, wrap: true
            });
        });

        slide.addText("Bajaj Auto Ltd.  •  Advanced Perception and Telemetry  (27 Drives / 586k Frames Characterized)", {
            x: 1.15, y: 6.85, w: 8.60, h: 0.25,
            fontSize: 8.5, color: "94A3B8", fontFace: "Segoe UI"
        });
        slide.addText("December 2026  •  Technical Deep-Dive", {
            x: 9.00, y: 6.85, w: 3.533, h: 0.25,
            fontSize: 8.5, color: "94A3B8", align: "right", fontFace: "Segoe UI"
        });
    }

    // =========================================================================
    // SLIDE 02: Data-Driven Radar Sensor Characterization (Panels 1 & 2)
    // =========================================================================
    {
        const slide = pres.addSlide();
        addSlideHeader(
            slide,
            "Empirical Radar Characterization: Physics-First Calibration",
            "Measured from 27 drives (586,539 frames), 12 Vision MCAPs and Dec 23 handheld corner-reflector tests (radar_sensor_profile.json)"
        );

        // Verified crop of Panels 1 & 2 (2250 x 796 -> aspect 2.827 -> 11.733 x 4.15)
        slide.addImage({
            path: assetPath("slide02_corner_reflector_panels12.png"),
            x: 0.80, y: 1.50, w: 11.733, h: 4.15
        });

        const bottomCards = [
            {
                title: "1. Constant-Target Range Law & DSP Quirks",
                color: COLOR_PRIMARY, bg: "F0F9FF",
                body: "Corner reflector P90 follows -33.1 dB/dec (near ideal -40 dB/dec R^-4); fleet slope (-4.35 dB/dec) is flatter due to DSP Range-CFAR. Confirmed z_sign = -1.0 and 0.65 m/s static Doppler floor."
            },
            {
                title: "2. Azimuth Roll-Off & -15° / -20° Audit",
                color: COLOR_WARNING, bg: "FFFBEB",
                body: "27-drive Fleet LUT rolls off smoothly (-6.7 dB at -15°, -9.0 dB at -20°). Dec 23 left-side spikes are test-site dwell & reflector aiming bias (60.6k pts at -20° static object), NOT an antenna lobe."
            },
            {
                title: "3. Vision-Locked Class x Range Priors",
                color: COLOR_SUCCESS, bg: "F0FDF4",
                body: "12 YOLO26 Vision sessions profiled cars (2-5 pts, 2.3-2.7 m), 2-wheelers (2-3 pts, 1.5 m), and trucks (4-6 pts, 3.1-5.8 m) — proving why 2D Polar DBSCAN beats 3D Z-clustering."
            }
        ];

        bottomCards.forEach((c, idx) => {
            const cx = 0.80 + idx * 3.98;
            addCard(slide, cx, 5.78, 3.77, 1.38, c.color, c.bg);
            slide.addText([
                { text: c.title + "\n", options: { fontSize: 9.8, bold: true, color: c.color, fontFace: "Segoe UI" } },
                { text: c.body, options: { fontSize: 8.5, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
            ], {
                x: cx + 0.14, y: 5.88, w: 3.49, h: 1.20,
                valign: "top", margin: 0, wrap: true
            });
        });
    }

    // =========================================================================
    // SLIDE 03: Custom Tracker vs. Legacy Onboard & 5-Stage Pipeline
    // =========================================================================
    {
        const slide = pres.addSlide();
        addSlideHeader(
            slide,
            "Custom Dual-Path Architecture vs. Legacy Onboard TLV 3 Tracker",
            "How our 5-stage pipeline separates stationary world structure from moving traffic in parallel every 50 ms frame"
        );

        slide.addImage({
            path: assetPath("slide03_dual_path_pipeline.png"),
            x: 0.80, y: 1.48, w: 11.733, h: 3.05
        });

        const compRows = [
            [
                { text: "Capability", options: { bold: true, color: "FFFFFF", fill: { color: COLOR_TEXT_MAIN }, fontSize: 9.2 } },
                { text: "Legacy Onboard TI TLV 3 Tracker", options: { bold: true, color: "FFFFFF", fill: { color: "64748B" }, fontSize: 9.2 } },
                { text: "RoadSense Custom Dual-Path + DOGMa", options: { bold: true, color: "FFFFFF", fill: { color: COLOR_PRIMARY }, fontSize: 9.2 } }
            ],
            [
                { text: "Standstill Vehicles", options: { bold: true, color: COLOR_TEXT_MAIN } },
                { text: "Nearly blind at red lights (0.03–0.11 trks/fr); discards zero-Doppler points to avoid walls", options: { color: COLOR_ROSE } },
                { text: "Full standstill tracking (1.89–2.39 trks/fr) via DOGMa + ±2.2 m HARD_GUARD shield", options: { bold: true, color: COLOR_SUCCESS } }
            ],
            [
                { text: "Ego-Motion Source", options: { bold: true, color: COLOR_TEXT_MAIN } },
                { text: "Relies on >=200 ms IIR-lagged CAN echo (can freeze or smear stationary clutter)", options: { color: COLOR_TEXT_MUTED } },
                { text: "4-Tier fallback: Direct VCU Wheel Speed -> 200 Hz Phone IMU -> Radar RANSAC -> ZUPT", options: { color: COLOR_TEXT_MAIN } }
            ],
            [
                { text: "Walls, Trees & Ghosts", options: { bold: true, color: COLOR_TEXT_MAIN } },
                { text: "No world map; roadside walls, corners & foliage spawn drifting ghost boxes", options: { color: COLOR_TEXT_MUTED } },
                { text: "7-layer DOGMa + 6-class SceneAnalyzer + 6 geometric multipath tags (non-destructive)", options: { color: COLOR_TEXT_MAIN } }
            ],
            [
                { text: "Downstream Output", options: { bold: true, color: COLOR_TEXT_MAIN } },
                { text: "Generic unclassified point tracks; locked on radar DSP with no road corridor", options: { color: COLOR_TEXT_MUTED } },
                { text: "6 ADAS semantic classes + curved drivable_length_m; shared C++17 (0.245 ms/fr)", options: { bold: true, color: COLOR_PRIMARY } }
            ]
        ];

        slide.addTable(compRows, {
            x: 0.80, y: 4.68, w: 11.733,
            colW: [2.333, 4.55, 4.85],
            border: { pt: 0.7, color: COLOR_CARD_BORDER },
            fontFace: "Segoe UI", fontSize: 8.6,
            valign: "middle", margin: [4, 7, 4, 7],
            autoPage: false
        });
    }

    // =========================================================================
    // SLIDE 04: Modular Architecture & Dynamic vs. Static Separation
    // =========================================================================
    {
        const slide = pres.addSlide();
        addSlideHeader(
            slide,
            "Modular Codebase & Static vs. Dynamic Arbitration",
            "Clean 1:1 module mapping (Python reference and C++17 core) with strict single-owner separation between moving and static paths"
        );

        slide.addImage({
            path: assetPath("slide04_module_overview.png"),
            x: 0.80, y: 1.52, w: 7.35, h: 5.02
        });

        const sepCards = [
            {
                title: "1. 3-Way Point Routing (Stage 1)",
                color: COLOR_SECONDARY, bg: "F0F9FF",
                body: "Ego-compensated world_vr splits every point into STATIC (<=0.62 m/s), DYNAMIC, or JITTER_AMBIGUOUS. Multipath ghosts (sidelobe, double-bounce, wake, BPM) are tagged and routed safely away from dynamic track birth."
            },
            {
                title: "2. Dynamic-First OBB Carve-Out",
                color: COLOR_WARNING, bg: "FFFBEB",
                body: "Before updating DOGMa each frame, predicted boxes of confirmed moving D* vehicles suppress static grid writes inside their footprints — so braking or slowing cars never smear ghost walls into the static map."
            },
            {
                title: "3. Stage 6B Static Dominance Veto",
                color: COLOR_ROSE, bg: "FFF1F2",
                body: "Once DOGMa confirms a WALL, BUILDING, or FOLIAGE_CURB, any lingering low-speed D* track sitting on that structure is pruned immediately — cutting false static-only D* frames by -97.7% on 20261216."
            }
        ];

        sepCards.forEach((c, idx) => {
            const cy = 1.54 + idx * 1.72;
            addCard(slide, 8.35, cy, 4.18, 1.56, c.color, c.bg);
            slide.addText([
                { text: c.title + "\n\n", options: { fontSize: 10.5, bold: true, color: c.color, fontFace: "Segoe UI" } },
                { text: c.body, options: { fontSize: 8.6, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
            ], {
                x: 8.50, y: cy + 0.12, w: 3.88, h: 1.34,
                valign: "top", margin: 0, wrap: true
            });
        });

        slide.addText("Source layout mirrors intel/Custom_tracker_Overview.svg across tools/radar_perception_core/ and app/src/main/cpp/radar_perception_core/.", {
            x: 0.80, y: 6.72, w: 11.733, h: 0.28,
            fontSize: 8.3, italic: true, color: COLOR_TEXT_SUBTLE, fontFace: "Segoe UI"
        });
    }

    // =========================================================================
    // SLIDE 05: DOGMa Occupancy Grid Intuition — The 7 Transparent Sheets
    // =========================================================================
    {
        const slide = pres.addSlide();
        addSlideHeader(
            slide,
            "DOGMa Occupancy Grid: The 7 Stacked Transparent Sheets",
            "An intuitive way to picture our 120 x 160 (0.5 m) rolling road grid — why a single 'occupied / free' map is not enough"
        );

        slide.addImage({
            path: assetPath("slide05_dogma_7_layers_stack.png"),
            x: 0.80, y: 1.52, w: 6.45, h: 5.13
        });

        addCard(slide, 7.45, 1.52, 5.08, 2.36, COLOR_PURPLE, "FAF5FF");
        slide.addText([
            { text: "Why 7 Sheets Instead of 1?\n\n", options: { fontSize: 11.2, bold: true, color: COLOR_PURPLE, fontFace: "Segoe UI" } },
            { text: "• A parked car, a brick wall, a swaying bush, and an overhead highway sign all have ", options: { fontSize: 8.8, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "zero speed", options: { fontSize: 8.8, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: " — occupancy alone cannot tell them apart.\n", options: { fontSize: 8.8, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "• Sheets 1–2 track ", options: { fontSize: 8.8, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "presence & persistence", options: { fontSize: 8.8, bold: true, color: COLOR_PRIMARY, fontFace: "Segoe UI" } },
            { text: "; Sheets 3–5 track ", options: { fontSize: 8.8, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "metal shine, brightness flicker & leaf wiggle", options: { fontSize: 8.8, bold: true, color: COLOR_SUCCESS, fontFace: "Segoe UI" } },
            { text: "; Sheets 6–7 track ", options: { fontSize: 8.8, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "range-trusted height", options: { fontSize: 8.8, bold: true, color: COLOR_ROSE, fontFace: "Segoe UI" } },
            { text: " (safe to drive under >= 3.85 m).\n", options: { fontSize: 8.8, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "• Every 50 ms, all 7 sheets bilinearly warp backward with ego motion so stationary walls stay locked in world space.", options: { fontSize: 8.8, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
        ], {
            x: 7.62, y: 1.64, w: 4.74, h: 2.12,
            valign: "top", margin: 0, wrap: true
        });

        addPlaceholder(
            slide, 7.45, 4.06, 5.08, 2.98,
            "Real Foxglove DOGMa BEV Capture",
            "Insert a real Foxglove /radar/custom_occupancy_grid screenshot (colored by class_id) showing walls (red), buildings (purple), foliage (green), and static objects (amber).",
            "FOXGLOVE SCREENSHOT PLACEHOLDER"
        );
    }

    // =========================================================================
    // SLIDE 06: How Log-Odds, Ray Carving & Curved Road Corridors Work
    // =========================================================================
    {
        const slide = pres.addSlide();
        addSlideHeader(
            slide,
            "How Log-Odds, Free-Space Ray Carving & Curved Corridors Work",
            "Turning 7 raw sensor sheets into clean screen Opacity + Color and a real-time drivable road boundary"
        );

        // Top-Left: Log-Odds Scorecard visual
        slide.addImage({
            path: assetPath("slide06_log_odds_scorecard.png"),
            x: 0.80, y: 1.50, w: 6.45, h: 3.07
        });

        // Bottom-Left: Native Equation Slots + Output Mapping
        addCard(slide, 0.80, 4.72, 6.45, 2.38, COLOR_PRIMARY, "F8FAFC");
        slide.addText([
            { text: "From 7 Layers to Screen Output (Opacity + Color)\n", options: { fontSize: 10.6, bold: true, color: COLOR_PRIMARY, fontFace: "Segoe UI" } },
            { text: "• Opacity (Sheet 1): ", options: { fontSize: 8.7, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Cells with occ_prob < 55% stay transparent; >= 88% (log_odds >= 2.0, hits >= 2.2) become solid.\n", options: { fontSize: 8.7, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "• Color (Sheets 2–7): ", options: { fontSize: 8.7, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Height >= 3.85 m -> OVERHEAD; flicker + leaf wiggle -> FOLIAGE; SceneAnalyzer stamps WALL / BUILDING / OBJECT.", options: { fontSize: 8.7, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
        ], {
            x: 0.96, y: 4.82, w: 6.13, h: 1.18,
            valign: "top", margin: 0, wrap: true
        });
        addEquationSlot(slide, 0.96, 6.08, 3.00, 0.86, "Eq 1 (Alt+=): Log-Odds Hit Update");
        addEquationSlot(slide, 4.09, 6.08, 3.00, 0.86, "Eq 2 (Alt+=): Sigmoid Probability");

        // Right Column: Curved Corridor + Placeholder
        addCard(slide, 7.45, 1.50, 5.08, 2.52, COLOR_INDIGO, "EEF2FF");
        slide.addText([
            { text: "Curved Road Corridor & Alley Safety\n\n", options: { fontSize: 11.0, bold: true, color: COLOR_INDIGO, fontFace: "Segoe UI" } },
            { text: "• Curvature Centerline x_c(y): ", options: { fontSize: 8.7, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Predicts road bend from yaw rate & ego speed so walls on curves aren't misread as dead-ahead hazards.\n", options: { fontSize: 8.7, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "• Row-by-Row Shadow Casting: ", options: { fontSize: 8.7, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Marks cells strictly behind solid walls as ZONE_BEYOND_STRUCTURE (kills behind-wall echoes) while keeping side alleys & intersections immediately open.\n", options: { fontSize: 8.7, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "• Stage 2C Free-Space: ", options: { fontSize: 8.7, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Publishes smoothed asymmetric widths [2.2–10 m] and 20 Hz drivable_length_m.", options: { fontSize: 8.7, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
        ], {
            x: 7.62, y: 1.62, w: 4.74, h: 2.30,
            valign: "top", margin: 0, wrap: true
        });

        addPlaceholder(
            slide, 7.45, 4.18, 5.08, 2.92,
            "Curved Road Corridor & Side-Alley Screenshot",
            "Insert Foxglove screenshot showing the smooth purple /radar/road_corridor ribbon following a curved road or opening cleanly at a building corner / side alley.",
            "FOXGLOVE SCREENSHOT PLACEHOLDER"
        );
    }

    // =========================================================================
    // SLIDE 07: Scene Classifiers (1/3) — Weak-Supervision Training
    // =========================================================================
    {
        const slide = pres.addSlide();
        addSlideHeader(
            slide,
            "Scene Classifiers: Training via Region-Level Weak Supervision",
            "How we calibrated 40 physics thresholds without hand-labeling 500,000 radar points — and verified 11/11 urban scenarios"
        );

        slide.addImage({
            path: assetPath("slide07_weak_supervision_flow.png"),
            x: 0.80, y: 1.48, w: 11.733, h: 2.30
        });

        // Bottom-Left: 6 Physics Features + Scorecard
        addCard(slide, 0.80, 3.96, 5.72, 3.14, COLOR_PURPLE, "FAF5FF");
        slide.addText([
            { text: "The 6 Cluster Physics Descriptors (Not a Black-Box NN)\n\n", options: { fontSize: 10.8, bold: true, color: COLOR_PURPLE, fontFace: "Segoe UI" } },
            { text: "1. Geometry (2x2 PCA): ", options: { fontSize: 8.8, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Length (L_maj), width (L_min), area, elongation ratio.\n", options: { fontSize: 8.8, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "2. Persistence: ", options: { fontSize: 8.8, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Mean hits/cell & log_odds (walls >= 3.2 vs. sparse trees ~1.6).\n", options: { fontSize: 8.8, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "3. Behind-Object Ray Shadow: ", options: { fontSize: 8.8, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Free-space ratio behind a corner (<= 25% = solid building).\n", options: { fontSize: 8.8, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "4. SNR Texture & Peak Contrast: ", options: { fontSize: 8.8, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Mean excess SNR, flicker variance, +2.8 dB local pole contrast.\n", options: { fontSize: 8.8, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "5. Road Alignment & 6. Curb Patchiness: ", options: { fontSize: 8.8, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Blocks perpendicular pedestrian wakes (>=55°) from wall labels.\n\n", options: { fontSize: 8.8, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "Automated Regression Gate: ", options: { fontSize: 8.8, bold: true, color: COLOR_SUCCESS, fontFace: "Segoe UI" } },
            { text: "calibrate_scene_priors.py scores 11/11 PASS across 20261216 (W1–W11) + cross-val 20261209 (alley & pole ID 7082).", options: { fontSize: 8.8, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } }
        ], {
            x: 0.98, y: 4.10, w: 5.36, h: 2.88,
            valign: "top", margin: 0, wrap: true
        });

        // Bottom-Right: Real Scenario Bookmark Screenshot Placeholder
        addPlaceholder(
            slide, 6.81, 3.96, 5.72, 3.14,
            "Bookmarked Scenario Window (Camera + Foxglove BEV)",
            "Insert paired Camera + Foxglove BEV screenshot from a weak-supervision window (e.g., W2: Left Concrete Wall + Right Dense Foliage + Front Perpendicular Wall).",
            "CAMERA + FOXGLOVE SCREENSHOT PLACEHOLDER"
        );
    }

    // =========================================================================
    // SLIDE 08: Scene Classifiers (2/3) — Actual JSON Rulebook & 6 Classes
    // =========================================================================
    {
        const slide = pres.addSlide();
        addSlideHeader(
            slide,
            "Inside the Classifier: Actual JSON Rulebook & 6-Class Decision Flow",
            "How reports/phase2_benchmarks/scene_structure_profile.json (132c-v2) turns DOGMa clusters into 6 disjoint structural classes"
        );

        // Left: Styled Actual JSON Excerpt Card
        addCard(slide, 0.80, 1.50, 5.45, 5.60, COLOR_TEXT_MAIN, "0F172A");
        slide.addText("scene_structure_profile.json  (actual active profile)", {
            x: 0.98, y: 1.62, w: 5.10, h: 0.28,
            fontSize: 9.2, bold: true, color: "38BDF8", fontFace: "Consolas", margin: 0
        });
        slide.addShape(pres.ShapeType.line, {
            x: 0.96, y: 1.94, w: 5.13, h: 0,
            line: { color: "334155", width: 0.8 }
        });

        const jsonTextRuns = [
            { text: "{\n", options: { color: "94A3B8" } },
            { text: "  \"version\": \"132c-v2\",\n", options: { color: "E2E8F0" } },
            { text: "  \"hard_inner_gate_m\": 2.2,         ", options: { color: "FBBF24", bold: true } },
            { text: "// Safety shield\n", options: { color: "64748B" } },
            { text: "  \"corridor_min/max_half_width\": 2.2..10.0,\n\n", options: { color: "CBD5E1" } },

            { text: "  \"bldg_min_l_min_m\": 2.4,          ", options: { color: "C084FC" } },
            { text: "// Deep mass\n", options: { color: "64748B" } },
            { text: "  \"bldg_min_area_m2\": 8.5,\n", options: { color: "C084FC" } },
            { text: "  \"corner_max_behind_free_frac\": 0.25,\n\n", options: { color: "C084FC" } },

            { text: "  \"wall_min_l_maj_m\": 5.5,          ", options: { color: "FB7185" } },
            { text: "// Long barrier\n", options: { color: "64748B" } },
            { text: "  \"wall_min_eig_ratio\": 4.5,\n", options: { color: "FB7185" } },
            { text: "  \"wake_guard_min_angle_deg\": 55.0,\n\n", options: { color: "FB7185" } },

            { text: "  \"foliage_min_log_odds\": 1.2,      ", options: { color: "4ADE80" } },
            { text: "// Sparse trees\n", options: { color: "64748B" } },
            { text: "  \"foliage_max_solid_hits\": 3.1,    ", options: { color: "4ADE80", bold: true } },
            { text: "// Wall guard!\n", options: { color: "64748B" } },
            { text: "  \"foliage_max_excess_snr_db\": 4.5,\n", options: { color: "4ADE80" } },
            { text: "  \"foliage_ccl_dy/dx_rad\": 4 / 3,\n\n", options: { color: "4ADE80" } },

            { text: "  \"pole_near_snr_min_db\": 6.8,      ", options: { color: "38BDF8" } },
            { text: "// < 12 m\n", options: { color: "64748B" } },
            { text: "  \"pole_mid_snr_min_db\": 7.5,       ", options: { color: "38BDF8" } },
            { text: "// >= 12 m\n", options: { color: "64748B" } },
            { text: "  \"pole_local_contrast_min_db\": 2.8 ", options: { color: "38BDF8", bold: true } },
            { text: "// vs wall\n", options: { color: "64748B" } },
            { text: "}", options: { color: "94A3B8" } }
        ];

        slide.addText(jsonTextRuns, {
            x: 0.98, y: 2.04, w: 5.12, h: 4.55,
            fontSize: 8.6, fontFace: "Consolas", valign: "top", margin: 0, wrap: true
        });

        slide.addText("* Note: Production JSON has zero comments (RFC 8259); full 40-param guide is in our Handout.", {
            x: 0.98, y: 6.72, w: 5.12, h: 0.28,
            fontSize: 7.6, italic: true, color: "94A3B8", fontFace: "Segoe UI", margin: 0
        });

        // Right Top: 6-Class Priority Table
        const clsRows = [
            [
                { text: "Class", options: { bold: true, color: "FFFFFF", fill: { color: COLOR_TEXT_MAIN }, fontSize: 8.8 } },
                { text: "Key Trigger (from JSON)", options: { bold: true, color: "FFFFFF", fill: { color: COLOR_PRIMARY }, fontSize: 8.8 } },
                { text: "Downstream Action", options: { bold: true, color: "FFFFFF", fill: { color: COLOR_SECONDARY }, fontSize: 8.8 } }
            ],
            [
                { text: "HARD_GUARD", options: { bold: true, color: COLOR_ROSE } },
                { text: "Inside ±2.2 m curved path", options: { color: COLOR_TEXT_MAIN } },
                { text: "Protected collision hazard (never dropped)", options: { bold: true, color: COLOR_TEXT_MAIN } }
            ],
            [
                { text: "BUILDING", options: { bold: true, color: COLOR_PURPLE } },
                { text: "Area >=8.5 m² or shadowed corner", options: { color: COLOR_TEXT_MUTED } },
                { text: "Carves corridor; hides behind-wall ghosts", options: { color: COLOR_TEXT_MUTED } }
            ],
            [
                { text: "WALL", options: { bold: true, color: COLOR_WARNING } },
                { text: "Length >=5.5 m, eig_ratio >=4.5", options: { color: COLOR_TEXT_MUTED } },
                { text: "Carves corridor; suppressed if >2.2 m", options: { color: COLOR_TEXT_MUTED } }
            ],
            [
                { text: "POLE_EXEMPT", options: { bold: true, color: COLOR_SECONDARY } },
                { text: "Compact, +2.8 dB above wall", options: { color: COLOR_TEXT_MUTED } },
                { text: "Rescued from wall; promoted <=3.5 m", options: { color: COLOR_TEXT_MAIN } }
            ],
            [
                { text: "FOLIAGE_CURB", options: { bold: true, color: COLOR_SUCCESS } },
                { text: "Outer, hits <=3.1, SNR <=4.5 dB", options: { color: COLOR_TEXT_MUTED } },
                { text: "Carves boundary; 100% hidden from ADAS", options: { color: COLOR_TEXT_MUTED } }
            ],
            [
                { text: "ROAD_OBJECT", options: { bold: true, color: COLOR_INDIGO } },
                { text: "Remaining road/shoulder cluster", options: { color: COLOR_TEXT_MUTED } },
                { text: "Kept as parked car or static hazard", options: { color: COLOR_TEXT_MAIN } }
            ]
        ];

        slide.addTable(clsRows, {
            x: 6.45, y: 1.50, w: 6.083,
            colW: [1.45, 2.283, 2.35],
            rowH: [0.36, 0.38, 0.38, 0.38, 0.38, 0.38, 0.38],
            border: { pt: 0.7, color: COLOR_CARD_BORDER },
            fontFace: "Segoe UI", fontSize: 8.4,
            valign: "middle", margin: [4, 5, 4, 5],
            autoPage: false
        });

        // Right Bottom: Two Safety Design Principles
        addCard(slide, 6.45, 4.44, 6.083, 2.66, COLOR_SUCCESS, "F0FDF4");
        slide.addText([
            { text: "Two Safety-First Design Rules Built Into the JSON\n\n", options: { fontSize: 10.8, bold: true, color: COLOR_SUCCESS, fontFace: "Segoe UI" } },
            { text: "1. Asymmetric Foliage Safety Rule (foliage_max_solid_hits = 3.1): ", options: { fontSize: 8.9, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Dense trees called WALL is safe; a solid brick wall called FOLIAGE is forbidden. Solid masonry (3.3–5.5 hits/cell) can never downgrade to foliage.\n\n", options: { fontSize: 8.9, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "2. Range-Adaptive Pole Rescue: ", options: { fontSize: 8.9, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Relaxes log_odds (5.2 -> 3.8) beyond 12 m while demanding +2.8 dB local contrast so roadside light poles are caught early at 15–25 m without fragmenting walls or parked cars.", options: { fontSize: 8.9, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
        ], {
            x: 6.62, y: 4.58, w: 5.74, h: 2.40,
            valign: "top", margin: 0, wrap: true
        });
    }

    // =========================================================================
    // SLIDE 09: Stage 2D TrackPromotionGate — ADAS Contract vs. Legacy Onboard
    // (No bug-fix self-comparisons — strictly compared against Legacy Onboard!)
    // =========================================================================
    {
        const slide = pres.addSlide();
        addSlideHeader(
            slide,
            "Stage 2D Promotion Gate: ADAS-Ready Perception Contract",
            "What downstream FCW / AEB / BSD controllers receive from our Custom Tracker vs. the Legacy Onboard TLV 3 tracker"
        );

        // Top-Left: Onboard vs Stage 2D Contract table
        const contractRows = [
            [
                { text: "Contract Dimension", options: { bold: true, color: "FFFFFF", fill: { color: COLOR_TEXT_MAIN }, fontSize: 8.8 } },
                { text: "Legacy Onboard TLV 3", options: { bold: true, color: "FFFFFF", fill: { color: "64748B" }, fontSize: 8.8 } },
                { text: "Custom Stage 2D Output", options: { bold: true, color: "FFFFFF", fill: { color: COLOR_INDIGO }, fontSize: 8.8 } }
            ],
            [
                { text: "Semantic Classes", options: { bold: true, color: COLOR_TEXT_MAIN } },
                { text: "None (raw boxes only)", options: { color: COLOR_TEXT_MUTED } },
                { text: "VEHICLE, VRU, PARKED_VEH, HAZARD, POLE, WALL_BARRIER", options: { bold: true, color: COLOR_PRIMARY } }
            ],
            [
                { text: "Roadside Clutter", options: { bold: true, color: COLOR_TEXT_MAIN } },
                { text: "Leaks directly into FCW", options: { color: COLOR_ROSE } },
                { text: "Foliage & parallel walls stay in /road_corridor only", options: { bold: true, color: COLOR_SUCCESS } }
            ],
            [
                { text: "Footprint Ownership", options: { bold: true, color: COLOR_TEXT_MAIN } },
                { text: "Fragmented multi-boxes", options: { color: COLOR_TEXT_MUTED } },
                { text: "1:1 consolidated & zero-overlap OBB deduplication", options: { color: COLOR_TEXT_MAIN } }
            ],
            [
                { text: "Curved Path Zones", options: { bold: true, color: COLOR_TEXT_MAIN } },
                { text: "None (flat X-offset only)", options: { color: COLOR_TEXT_MUTED } },
                { text: "IN_PATH (<=1.8 m), ADJACENT (<=4.2 m), OUTER", options: { color: COLOR_TEXT_MAIN } }
            ]
        ];

        slide.addTable(contractRows, {
            x: 0.80, y: 1.50, w: 6.15,
            colW: [1.65, 1.85, 2.65],
            rowH: [0.38, 0.52, 0.48, 0.44, 0.44],
            border: { pt: 0.7, color: COLOR_CARD_BORDER },
            fontFace: "Segoe UI", fontSize: 8.5,
            valign: "middle", margin: [4, 6, 4, 6],
            autoPage: false
        });

        // Bottom-Left: 4-step Stage 2D Promotion Logic
        addCard(slide, 0.80, 4.02, 6.15, 3.08, COLOR_INDIGO, "EEF2FF");
        slide.addText([
            { text: "How Stage 2D Assembles /radar/custom_tracks\n\n", options: { fontSize: 10.8, bold: true, color: COLOR_INDIGO, fontFace: "Segoe UI" } },
            { text: "1. Wall & Foliage Veto: ", options: { fontSize: 8.9, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Drops any static S* track overlapping FOLIAGE_CURB or non-blocking parallel WALL/BUILDING (> 2.2 m).\n\n", options: { fontSize: 8.9, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "2. 1:1 Structure Consolidation: ", options: { fontSize: 8.9, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Merges multiple S* fragments inside the same HARD_GUARD or ROAD_OBJECT into one persistent ID.\n\n", options: { fontSize: 8.9, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "3. Strict Object Promotion: ", options: { fontSize: 8.9, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Metallic size gate (2.8–9.5 m, SNR >= 3 dB) -> PARKED_VEHICLE; persistent poles <= 3.5 m -> P20001+; path-blocking walls <= 2.2 m -> W20001+.\n\n", options: { fontSize: 8.9, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "4. Confirmed/Coasted Only: ", options: { fontSize: 8.9, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Tentative noise is strictly hidden; every emitted track carries semantic_source, class_confidence_pct, and adas_zone.", options: { fontSize: 8.9, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
        ], {
            x: 0.96, y: 4.16, w: 5.83, h: 2.84,
            valign: "top", margin: 0, wrap: true
        });

        // Right: Foxglove Side-by-Side Placeholder
        addPlaceholder(
            slide, 7.15, 1.50, 5.38, 5.60,
            "Foxglove A/B Comparison:\nLegacy Onboard vs. Custom Stage 2D",
            "Insert side-by-side or split-pane Foxglove 3D screenshot showing cluttered Legacy Onboard /radar/tracks vs. clean semantic /radar/custom_tracks + /radar/sceneanalyzer polygons.",
            "FOXGLOVE A/B SCREENSHOT PLACEHOLDER"
        );
    }

    // =========================================================================
    // SLIDE 10: Quantitative Evidence & Honest Pitfalls (20261209 & 20261218)
    // =========================================================================
    {
        const slide = pres.addSlide();
        addSlideHeader(
            slide,
            "Quantitative Benchmarks: Onboard vs. Custom vs. YOLO26 Vision",
            "Head-to-head proof across 20261209 (28,176 fr) and fresh 3-way eval on 20261218_143022 (36,022 fr) — wins and pitfalls"
        );

        // Left Half: Compact Multi-Drive Proof Table
        const benchRows = [
            [
                { text: "Vision-Grounded Metric", options: { bold: true, color: "FFFFFF", fill: { color: COLOR_TEXT_MAIN }, fontSize: 8.3 } },
                { text: "Onboard\nTLV 3", options: { bold: true, color: "FFFFFF", fill: { color: "64748B" }, align: "right", fontSize: 8.3 } },
                { text: "Custom\nDual-Path", options: { bold: true, color: "FFFFFF", fill: { color: COLOR_PRIMARY }, align: "right", fontSize: 8.3 } },
                { text: "Delta", options: { bold: true, color: "FFFFFF", fill: { color: COLOR_SUCCESS }, align: "right", fontSize: 8.3 } }
            ],
            [
                { text: "20261218: Standstill Trks/Fr", options: { bold: true, color: COLOR_TEXT_MAIN } },
                { text: "0.112", options: { align: "right", color: COLOR_TEXT_MUTED } },
                { text: "1.889", options: { align: "right", bold: true, color: COLOR_PRIMARY } },
                { text: "16.9x", options: { align: "right", bold: true, color: COLOR_SUCCESS } }
            ],
            [
                { text: "20261218: Stationary Recall", options: { bold: true, color: COLOR_TEXT_MAIN } },
                { text: "26.18%", options: { align: "right", color: COLOR_TEXT_MUTED } },
                { text: "48.27%", options: { align: "right", bold: true, color: COLOR_PRIMARY } },
                { text: "+22.1 pts", options: { align: "right", bold: true, color: COLOR_SUCCESS } }
            ],
            [
                { text: "20261218: Overall Recall", options: { bold: true, color: COLOR_TEXT_MAIN } },
                { text: "51.92%", options: { align: "right", color: COLOR_TEXT_MUTED } },
                { text: "55.68%", options: { align: "right", bold: true, color: COLOR_PRIMARY } },
                { text: "+3.8 pts", options: { align: "right", bold: true, color: COLOR_SUCCESS } }
            ],
            [
                { text: "20261218: Dynamic FP Rate", options: { bold: true, color: COLOR_TEXT_MAIN } },
                { text: "71.21%", options: { align: "right", color: COLOR_TEXT_MUTED } },
                { text: "66.29%", options: { align: "right", bold: true, color: COLOR_PRIMARY } },
                { text: "-4.9 pts", options: { align: "right", bold: true, color: COLOR_SUCCESS } }
            ],
            [
                { text: "20261209: Standstill Trks/Fr", options: { color: COLOR_TEXT_MAIN } },
                { text: "0.028", options: { align: "right", color: COLOR_TEXT_MUTED } },
                { text: "2.391", options: { align: "right", bold: true, color: COLOR_PRIMARY } },
                { text: "85.4x", options: { align: "right", bold: true, color: COLOR_SUCCESS } }
            ],
            [
                { text: "20261209: 40–70 m Recall", options: { color: COLOR_TEXT_MAIN } },
                { text: "38.05%", options: { align: "right", color: COLOR_TEXT_MUTED } },
                { text: "53.84%", options: { align: "right", bold: true, color: COLOR_PRIMARY } },
                { text: "+15.8 pts", options: { align: "right", bold: true, color: COLOR_SUCCESS } }
            ],
            [
                { text: "20261216: Static-Only D* Fr", options: { color: COLOR_TEXT_MAIN } },
                { text: "15,959*", options: { align: "right", color: COLOR_TEXT_MUTED } },
                { text: "362", options: { align: "right", bold: true, color: COLOR_PRIMARY } },
                { text: "-97.7%", options: { align: "right", bold: true, color: COLOR_SUCCESS } }
            ]
        ];

        slide.addTable(benchRows, {
            x: 0.80, y: 1.50, w: 5.72,
            colW: [2.42, 1.05, 1.15, 1.10],
            rowH: [0.42, 0.35, 0.35, 0.35, 0.35, 0.35, 0.35, 0.35],
            border: { pt: 0.7, color: COLOR_CARD_BORDER },
            fontFace: "Segoe UI", fontSize: 8.3,
            valign: "middle", margin: [3.5, 4.5, 3.5, 4.5],
            autoPage: false
        });

        slide.addText("* 20261216 (43,150 fr): Static-only D* clutter before vs. after Stage 6B DOGMa dominance veto.", {
            x: 0.80, y: 4.45, w: 5.72, h: 0.28,
            fontSize: 7.4, italic: true, color: COLOR_TEXT_SUBTLE, fontFace: "Segoe UI", margin: 0
        });

        // Bottom-Left: Key Confidence Takeaways
        addCard(slide, 0.80, 4.86, 5.72, 2.24, COLOR_SUCCESS, "F0FDF4");
        slide.addText([
            { text: "Why This Builds Strong Confidence\n\n", options: { fontSize: 10.4, bold: true, color: COLOR_SUCCESS, fontFace: "Segoe UI" } },
            { text: "• Zero Red-Light Blindness: ", options: { fontSize: 8.7, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "17x–85x stronger standstill vehicle visibility across both drives (+22.1 pts stationary Vision recall on 20261218).\n\n", options: { fontSize: 8.7, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "• 30% Fewer Phantom Dynamic Tracks: ", options: { fontSize: 8.7, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "35,340 vs. 50,489 in-FOV dynamic tracks on 20261218 while raising overall Vision recall (+3.8 pts).", options: { fontSize: 8.7, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
        ], {
            x: 0.96, y: 4.98, w: 5.40, h: 2.02,
            valign: "top", margin: 0, wrap: true
        });

        // Right Top: Fresh 20261218 Matplotlib Bar Chart
        slide.addImage({
            path: assetPath("slide10_benchmark_20261218.png"),
            x: 6.81, y: 1.50, w: 5.72, h: 3.20
        });

        // Right Bottom: Honest Pitfalls & Known Trade-offs
        addCard(slide, 6.81, 4.86, 5.72, 2.24, COLOR_WARNING, "FFFBEB");
        slide.addText([
            { text: "Honest Pitfalls Observed on 20261218 (Active Tuning)\n\n", options: { fontSize: 10.2, bold: true, color: COLOR_WARNING, fontFace: "Segoe UI" } },
            { text: "• Moving Recall (-4.3 pts: 63.3% -> 58.9%): ", options: { fontSize: 8.5, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Strict 4-hit + 0.60 m displacement + 6B wall-veto cut dynamic ghosts by 30%, but delay fast/brief cut-ins by ~150–250 ms.\n", options: { fontSize: 8.5, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "• Short-Track Churn (56.8% vs. 45.3%): ", options: { fontSize: 8.5, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Passing roadside poles/hazards (S*) have shorter lifespans (8 vs. 11 fr); needs mild coasting hysteresis.\n", options: { fontSize: 8.5, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "• Low-Speed (<20 km/h) Grid Blur: ", options: { fontSize: 8.5, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Sub-cell bilinear warping leaves cosmetic tails in DOGMa (track centroids remain stable).", options: { fontSize: 8.5, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
        ], {
            x: 6.97, y: 4.96, w: 5.40, h: 2.06,
            valign: "top", margin: 0, wrap: true
        });
    }

    // =========================================================================
    // SLIDE 11: Real-Time C++17 Core, Live Android BEV & Next Steps
    // =========================================================================
    {
        const slide = pres.addSlide();
        addSlideHeader(
            slide,
            "Real-Time C++17 Engine, Live Android BEV & Phase 3 Roadmap",
            "One shared zero-heap C++17 perception core running on PC replay and live on Android NDK without touching raw logs"
        );

        // Left: Live Android App Screenshot Placeholder
        addPlaceholder(
            slide, 0.80, 1.52, 5.65, 5.58,
            "RoadSense Android App:\nLive OpenGL BEV (Src:Dual + DOGMa ON + Struct ON)",
            "Insert live on-device phone screenshot showing real-time semantic class boxes (Cyan VEH, Orange PRK, Yellow POLE), DOGMa occupancy cells, and smooth purple road corridor.",
            "ANDROID LIVE BEV SCREENSHOT PLACEHOLDER"
        );

        // Right Top: 3 KPI Cards
        const kpis = [
            { val: "0.245 ms", lbl: "PC C++17 Mean/Fr\n(16.3x vs. Python)", color: COLOR_PRIMARY, bg: "F0F9FF" },
            { val: "0.365 ms", lbl: "20261218 P50 Latency\n(36,022 fr in 18.8 s)", color: COLOR_SUCCESS, bg: "F0FDF4" },
            { val: "0 Allocs", lbl: "Fixed 1.35 MB Buffer\nZero GC / Bug #29 Safe", color: COLOR_PURPLE, bg: "FAF5FF" }
        ];

        kpis.forEach((k, idx) => {
            const kx = 6.65 + idx * 2.01;
            addCard(slide, kx, 1.52, 1.87, 1.24, k.color, k.bg);
            slide.addText(k.val, {
                x: kx + 0.08, y: 1.64, w: 1.71, h: 0.44,
                fontSize: 15.5, bold: true, color: k.color, fontFace: "Segoe UI",
                align: "center", valign: "middle", margin: 0
            });
            slide.addText(k.lbl, {
                x: kx + 0.08, y: 2.10, w: 1.71, h: 0.54,
                fontSize: 7.9, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI",
                align: "center", valign: "top", margin: 0, wrap: true
            });
        });

        // Right Middle: Android & MCAP Isolation Card
        addCard(slide, 6.65, 2.94, 5.88, 2.02, COLOR_SECONDARY, "F8FAFC");
        slide.addText([
            { text: "Production Isolation & 3-Way Foxglove Replay\n\n", options: { fontSize: 10.6, bold: true, color: COLOR_SECONDARY, fontFace: "Segoe UI" } },
            { text: "• Sacred Raw Logging: ", options: { fontSize: 8.7, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "3.125 Mbps UART reader (URGENT_AUDIO) writes raw radar_frames.bin untouched; custom worker runs asynchronously with thermal auto-guard.\n", options: { fontSize: 8.7, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "• Compact Live Sidecar: ", options: { fontSize: 8.7, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Phone logs custom_perception_live.bin (no grid flash bloat); PC pull injects /custom_tracks_live + PC /custom_tracks + Onboard /tracks into one MCAP.", options: { fontSize: 8.7, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
        ], {
            x: 6.82, y: 3.06, w: 5.54, h: 1.82,
            valign: "top", margin: 0, wrap: true
        });

        // Right Bottom: Phase 3 Roadmap Card
        addCard(slide, 6.65, 5.14, 5.88, 1.96, COLOR_INDIGO, "EEF2FF");
        slide.addText([
            { text: "Next Milestones (Phase 3 Execution)\n\n", options: { fontSize: 10.6, bold: true, color: COLOR_INDIGO, fontFace: "Segoe UI" } },
            { text: "1. Close Moving-Recall & Churn Gap: ", options: { fontSize: 8.7, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Fast-path 3-hit birth for clean in-road cut-ins & mild S* coasting hysteresis on 20261218.\n", options: { fontSize: 8.7, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "2. ADAS Function Integration: ", options: { fontSize: 8.7, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Feed Stage 2D semantic contract + curved drivable_length_m directly into FCW / AEB / BSD prototypes.\n", options: { fontSize: 8.7, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "3. Optional Stage B Tiny ML Classifier: ", options: { fontSize: 8.7, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Use our 6-feature physics dataset to train a lightweight tree/MLP if future scenes demand it.", options: { fontSize: 8.7, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
        ], {
            x: 6.82, y: 5.26, w: 5.54, h: 1.76,
            valign: "top", margin: 0, wrap: true
        });
    }

    const outPath = customOutPath || path.join(__dirname, "RoadSense_Custom_Tracker_DOGMa_Presentation.pptx");
    await pres.writeFile({ fileName: outPath });
    console.log(`[OK] Presentation generated successfully: ${outPath}`);
    return outPath;
}

// Direct CLI execution guard (Windows-safe)
const isDirectRun =
    process.argv[1] &&
    import.meta.url === `file:///${process.argv[1].replace(/\\/g, "/")}`;

if (isDirectRun) {
    generateCustomTrackerPresentation().catch((err) => {
        console.error("[ERROR] Failed to generate presentation:", err);
        process.exit(1);
    });
}
