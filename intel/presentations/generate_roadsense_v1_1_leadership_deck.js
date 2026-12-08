/**
 * RoadSense v1.1 Leadership & ROI Presentation Generator
 *
 * Generates an 11-slide, 100% native vector editable PowerPoint presentation (.pptx)
 * pitching RoadSense v1.1 to Leadership as a zero-CapEx, zero-licensing in-house
 * alternative to commercial ADAS field loggers (Vector ADAS, Intrepid ~INR 15-20L/unit).
 *
 * Design Standards:
 * - 16:9 Widescreen (13.333" x 7.500", SCREEN16x9_FULL) on crisp #FFFFFF canvas.
 * - Minimalist Chrome: Clean titles/subtitles, zero noisy badges/counters, generous margins.
 * - Blank dashed placeholders reserved for all screenshots, hardware photos, and videos.
 * - Executive non-Android language tailored for Leadership and multi-disciplinary R&D teams.
 * - OpenXML-safe metadata ("and" instead of raw "&" in pres.company / pres.title).
 */

import pptxgen from "pptxgenjs";
import path from "path";
import { fileURLToPath } from "url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

export async function generateRoadSenseV11LeadershipPresentation(customOutPath = null) {
    const pres = new pptxgen();

    pres.defineLayout({ name: "SCREEN16x9_FULL", width: 13.333, height: 7.500 });
    pres.layout = "SCREEN16x9_FULL";
    pres.author = "RoadSense Team";
    pres.company = "Bajaj Auto Ltd. - ADAS and Vehicle Perception";
    pres.title = "RoadSense v1.1 - In-House ADAS Field Logger Executive Pitch";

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

    function addSlideHeader(slide, mainTitle, subTitle) {
        slide.background = { color: COLOR_BG };
        slide.addText(mainTitle, {
            x: 0.80, y: 0.45, w: 11.733, h: 0.44,
            fontSize: 21.5, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI",
            valign: "top", margin: 0
        });
        slide.addText(subTitle, {
            x: 0.80, y: 0.93, w: 11.733, h: 0.28,
            fontSize: 11.2, color: COLOR_TEXT_SUBTLE, fontFace: "Segoe UI",
            valign: "top", margin: 0
        });
        slide.addShape(pres.ShapeType.line, {
            x: 0.80, y: 1.32, w: 11.733, h: 0,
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

    function addPlaceholder(slide, x, y, w, h, title, desc, tag = "IMAGE / SCREENSHOT PLACEHOLDER") {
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
            x: x + 0.16, y: y + 0.14, w: w - 0.32, h: h - 0.28,
            align: "center", valign: "middle", margin: 0, wrap: true
        });
    }

    function addFlowArrow(slide, x, y, w = 0.28) {
        slide.addShape(pres.ShapeType.rightArrow, {
            x, y, w, h: 0.22,
            fill: { color: "94A3B8" },
            line: { color: "94A3B8" }
        });
    }

    // =========================================================================
    // SLIDE 01: Title Slide (Executive ROI & Zero-CapEx Pitch)
    // =========================================================================
    {
        const slide = pres.addSlide();
        slide.background = { color: COLOR_BG };

        slide.addShape(pres.ShapeType.rect, {
            x: 0.80, y: 1.25, w: 0.12, h: 4.95,
            fill: { color: COLOR_PRIMARY },
            line: { color: COLOR_PRIMARY }
        });

        slide.addShape(pres.ShapeType.roundRect, {
            x: 1.15, y: 1.25, w: 5.10, h: 0.36,
            fill: { color: "EFF6FF" },
            line: { color: "BFDBFE", width: 1 },
            rectRadius: 0.05
        });
        slide.addText("LEADERSHIP BRIEFING  •  ROADSENSE V1.1  •  2-MONTH BUILD", {
            x: 1.15, y: 1.25, w: 5.10, h: 0.36,
            fontSize: 9.0, bold: true, color: COLOR_PRIMARY, align: "center", fontFace: "Segoe UI",
            valign: "middle", margin: 0
        });

        slide.addText([
            { text: "RoadSense v1.1: Homegrown ADAS Field Logger\n", options: { fontSize: 32, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "End-to-End Synchronized Multi-Sensor Vehicle Acquisition Built From Scratch in 2 Months\n— Turning On-Hand Hardware Into a Complete Two-Wheeler ADAS Logging Rig", options: { fontSize: 14.5, color: COLOR_SECONDARY, fontFace: "Segoe UI" } }
        ], {
            x: 1.15, y: 1.80, w: 11.20, h: 1.45,
            valign: "top", margin: 0, wrap: true
        });

        slide.addShape(pres.ShapeType.line, {
            x: 1.15, y: 3.40, w: 11.383, h: 0,
            line: { color: "E2E8F0", width: 1.2 }
        });

        const heroCards = [
            {
                tag: "ZERO-TO-FIELD IN 2 MONTHS",
                kpi: "Built From On-Hand Gear",
                desc: "Engineered completely in-house using an existing smartphone, TI radar EVM, and CANedge2—no dedicated logger hardware needed.",
                color: COLOR_SUCCESS,
                bg: "F0FDF4"
            },
            {
                tag: "ALL ESSENTIAL ADAS SIGNALS",
                kpi: "5 Synchronized Streams",
                desc: "Captures 20 Hz mmWave Radar, 30 FPS HD Video, 200 Hz IMU, GNSS, and Vehicle CAN on one shared timeline (~1.25 ms accuracy).",
                color: COLOR_PRIMARY,
                bg: "EFF6FF"
            },
            {
                tag: "OPEN OBSERVABILITY STACK",
                kpi: "Free Foxglove + .MCAP",
                desc: "One-click PC pipeline outputs open .mcap files ready for 3D multi-sensor replay in free, open-source Foxglove—no license lock-in.",
                color: COLOR_PURPLE,
                bg: "FAF5FF"
            }
        ];

        heroCards.forEach((c, idx) => {
            const cardX = 1.15 + idx * 3.88;
            addCard(slide, cardX, 3.70, 3.62, 2.50, c.color, c.bg);
            slide.addText([
                { text: c.tag + "\n", options: { fontSize: 8.5, bold: true, color: c.color, fontFace: "Segoe UI" } },
                { text: c.kpi + "\n\n", options: { fontSize: 17.0, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
                { text: c.desc, options: { fontSize: 9.3, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
            ], {
                x: cardX + 0.18, y: 3.86, w: 3.26, h: 2.18,
                valign: "top", margin: 0, wrap: true
            });
        });

        slide.addText("Bajaj Auto Ltd.  •  Built From Scratch Using On-Hand Equipment", {
            x: 1.15, y: 6.85, w: 7.50, h: 0.25,
            fontSize: 8.8, color: "94A3B8", fontFace: "Segoe UI"
        });
        slide.addText("December 2026  •  v1.1 Executive Overview", {
            x: 8.80, y: 6.85, w: 3.733, h: 0.25,
            fontSize: 8.8, color: "94A3B8", align: "right", fontFace: "Segoe UI"
        });
    }

    // =========================================================================
    // SLIDE 02: Operational Challenges vs. What We Built With On-Hand Gear
    // =========================================================================
    {
        const slide = pres.addSlide();
        addSlideHeader(
            slide,
            "Why We Built RoadSense: Solving Two-Wheeler ADAS Logging From Scratch",
            "Overcoming bulky vehicle rigs, siloed clocks, and hardware dependencies using equipment already available in our lab"
        );

        // Left Card: Operational Challenges
        addCard(slide, 0.80, 1.55, 5.65, 3.35, COLOR_ROSE, "FFF1F2");
        slide.addText([
            { text: "CONVENTIONAL FIELD LOGGING CHALLENGES\n\n", options: { fontSize: 10.5, bold: true, color: COLOR_ROSE, fontFace: "Segoe UI" } },
            { text: "• Built for Cars, Hard to Mount on Bikes: ", options: { fontSize: 9.8, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Dedicated ADAS logger boxes (Vector / Intrepid), external cameras, and 12V harnesses are bulky on two-wheelers.\n\n", options: { fontSize: 9.2, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "• Siloed Clocks and Blind Recording: ", options: { fontSize: 9.8, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Separate radar, video, and CAN tools require manual post-ride time alignment—and alignment flaws show up too late.\n\n", options: { fontSize: 9.2, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "• Procurement and License Friction: ", options: { fontSize: 9.8, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Standalone logger quotes (Rs. 15-20L/unit) plus paid seat licenses slow down scaling across multiple bikes and teams.\n\n", options: { fontSize: 9.2, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "• Laptop Dependency on Track: ", options: { fontSize: 9.8, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Test rides often need an engineer riding with a laptop just to verify live sensors.", options: { fontSize: 9.2, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
        ], {
            x: 1.00, y: 1.72, w: 5.25, h: 3.05,
            valign: "top", margin: 0, wrap: true
        });

        // Right Card: RoadSense v1.1
        addCard(slide, 6.88, 1.55, 5.65, 3.35, COLOR_SUCCESS, "F0FDF4");
        slide.addText([
            { text: "ROADSENSE V1.1 (BUILT IN-HOUSE IN 2 MONTHS)\n\n", options: { fontSize: 10.5, bold: true, color: COLOR_SUCCESS, fontFace: "Segoe UI" } },
            { text: "• Compact Two-Wheeler Pocket Rig: ", options: { fontSize: 9.8, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "One smartphone handles HD video, 200 Hz IMU, GPS, display, and recording—paired cleanly with our radar EVM and CANedge2.\n\n", options: { fontSize: 9.2, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "• Synchronized Capture + Live Visual Proof: ", options: { fontSize: 9.8, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "All 5 streams lock onto one timeline (~1.25 ms), with live Camera+Radar overlays confirming alignment on-bike.\n\n", options: { fontSize: 9.2, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "• Free Open Replay (Foxglove + .MCAP): ", options: { fontSize: 9.8, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Exports industry-standard .mcap files so any engineer inspects synchronized video, radar, and CAN in free Foxglove.\n\n", options: { fontSize: 9.2, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "• Ready to Scale Today: ", options: { fontSize: 9.8, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Zero dedicated hardware dependency—turn any compatible phone into an ADAS rig in 2 minutes.", options: { fontSize: 9.2, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
        ], {
            x: 7.08, y: 1.72, w: 5.25, h: 3.05,
            valign: "top", margin: 0, wrap: true
        });

        addPlaceholder(
            slide, 0.80, 5.12, 11.733, 1.90,
            "Commercial ADAS Rig vs. Pocket Two-Wheeler Phone Rig Comparison",
            "Place a photo comparing a bulky trunk/bench commercial ADAS setup (laptop + logger box + cables) against our compact phone + radar mount.",
            "PHOTO PLACEHOLDER"
        );
    }

    // =========================================================================
    // SLIDE 03: Hardware Setup Built Solely With On-Hand Gear
    // =========================================================================
    {
        const slide = pres.addSlide();
        addSlideHeader(
            slide,
            "Zero-CapEx Bill of Materials: Built Solely With Equipment Already on Hand",
            "Every expensive dedicated subsystem was replaced by capabilities already inside a mid-range smartphone and existing lab sensors"
        );

        // Top 3 Hardware Blocks
        const hwBlocks = [
            {
                x: 0.80, w: 3.65, color: COLOR_PRIMARY, bg: "EFF6FF",
                badge: "1. EXISTING RADAR EVM",
                title: "TI AWR1843BOOST (20 Hz)",
                body: "Connected via a single USB cable at 3.125 Mbps. Streams raw point clouds, cluster detections, and tracked vehicle targets."
            },
            {
                x: 4.84, w: 3.65, color: COLOR_SUCCESS, bg: "F0FDF4",
                badge: "2. CENTRAL PHONE LOGGER",
                title: "Samsung M32 Smartphone",
                body: "Acts as HD Video Camera (30 FPS), High-Rate IMU (200 Hz), GPS receiver, real-time display, shared clock, and storage."
            },
            {
                x: 8.88, w: 3.65, color: COLOR_PURPLE, bg: "FAF5FF",
                badge: "3. EXISTING CAN LOGGER",
                title: "CANedge2 (Wi-Fi MDF4)",
                body: "Captures vehicle CAN speed, brake, throttle, and steering. Syncs automatically over Wi-Fi right after each test ride."
            }
        ];

        hwBlocks.forEach(b => {
            addCard(slide, b.x, 1.55, b.w, 1.78, b.color, b.bg);
            slide.addShape(pres.ShapeType.roundRect, {
                x: b.x + 0.16, y: 1.70, w: b.w - 0.32, h: 0.28,
                fill: { color: b.color }, line: { color: b.color }, rectRadius: 0.04
            });
            slide.addText(b.badge, {
                x: b.x + 0.16, y: 1.70, w: b.w - 0.32, h: 0.28,
                fontSize: 8.5, bold: true, color: "FFFFFF", align: "center", valign: "middle", fontFace: "Segoe UI", margin: 0
            });
            slide.addText([
                { text: b.title + "\n\n", options: { fontSize: 12.0, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
                { text: b.body, options: { fontSize: 9.2, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
            ], {
                x: b.x + 0.16, y: 2.08, w: b.w - 0.32, h: 1.15,
                valign: "top", margin: 0, wrap: true
            });
        });

        addFlowArrow(slide, 4.50, 2.33, 0.29);
        addFlowArrow(slide, 8.54, 2.33, 0.29);

        // Bottom Left Photo Placeholder
        addPlaceholder(
            slide, 0.80, 3.55, 6.20, 3.45,
            "On-Bike / Bench Hardware Assembly Photo",
            "Insert a clean photo of the actual test mount showing the phone, TI AWR1843 radar board, USB OTG cable, and CANedge2.",
            "HARDWARE PHOTO PLACEHOLDER"
        );

        // Bottom Right Subsystem Replacement Summary
        addCard(slide, 7.25, 3.55, 5.283, 3.45, COLOR_CARD_BORDER, COLOR_CARD_BG);
        slide.addText([
            { text: "DEDICATED SUBSYSTEMS REPLACED WITHOUT BUYING NEW HARDWARE\n\n", options: { fontSize: 9.5, bold: true, color: COLOR_PRIMARY, fontFace: "Segoe UI" } },
            { text: "• Rugged Logging PC -> ", options: { fontSize: 9.8, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Smartphone multi-stream recorder with auto-flush.\n\n", options: { fontSize: 9.5, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "• Industrial Camera + Frame Grabber -> ", options: { fontSize: 9.8, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Phone HD camera (720p/1080p 30 FPS) with shutter-level timestamps.\n\n", options: { fontSize: 9.5, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "• External IMU + GPS Puck -> ", options: { fontSize: 9.8, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Built-in 200 Hz 6-axis motion sensor and location receiver.\n\n", options: { fontSize: 9.8, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "• Hardware Trigger Sync Box -> ", options: { fontSize: 9.8, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Unified software clock alignment achieving ~1.25 ms precision.", options: { fontSize: 9.5, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
        ], {
            x: 7.45, y: 3.74, w: 4.88, h: 3.10,
            valign: "top", margin: 0, wrap: true
        });
    }

    // =========================================================================
    // SLIDE 04: Capability Comparison Matrix
    // =========================================================================
    {
        const slide = pres.addSlide();
        addSlideHeader(
            slide,
            "Capability Parity: Commercial ADAS Loggers vs. RoadSense v1.1",
            "Delivering all signals required for ADAS development at zero logger CapEx and zero viewer licensing cost"
        );

        const colW = [2.40, 3.20, 3.30, 2.833]; // Sum = 11.733"
        const hdrStyle = { bold: true, fill: { color: "1E293B" }, color: "FFFFFF", fontSize: 9.5, fontFace: "Segoe UI", align: "left", valign: "middle" };
        const cellA = { fill: { color: "FFFFFF" }, color: COLOR_TEXT_MAIN, fontSize: 9.0, fontFace: "Segoe UI", valign: "middle" };
        const cellB = { fill: { color: "F8FAFC" }, color: COLOR_TEXT_MAIN, fontSize: 9.0, fontFace: "Segoe UI", valign: "middle" };
        const winCellA = { fill: { color: "F0FDF4" }, color: COLOR_SUCCESS, bold: true, fontSize: 9.0, fontFace: "Segoe UI", valign: "middle" };
        const winCellB = { fill: { color: "DCFCE7" }, color: COLOR_SUCCESS, bold: true, fontSize: 9.0, fontFace: "Segoe UI", valign: "middle" };

        const rows = [
            [
                { text: "Evaluation Area", options: hdrStyle },
                { text: "Intrepid / Vector ADAS Logger", options: hdrStyle },
                { text: "RoadSense v1.1 (In-House)", options: hdrStyle },
                { text: "Business Impact", options: hdrStyle }
            ],
            [
                { text: "Hardware Quote / Rig Cost", options: { ...cellA, bold: true } },
                { text: "Rs. 15-20 Lakhs quoted (Intrepid standalone) + cabling", options: cellA },
                { text: "Rs. 0 new hardware (existing smartphone + EVMs)", options: winCellA },
                { text: "Immediate ~100% CapEx avoidance per bike", options: cellA }
            ],
            [
                { text: "Analysis and Viewer Software", options: { ...cellB, bold: true } },
                { text: "Proprietary tools with paid per-seat annual licenses", options: cellB },
                { text: "Free, open-source Foxglove dashboard + open .mcap", options: winCellB },
                { text: "Rs. 0 licensing across unlimited engineers", options: cellB }
            ],
            [
                { text: "Core Sensor Capture", options: { ...cellA, bold: true } },
                { text: "External Camera, Radar, IMU, GPS, Vehicle CAN", options: cellA },
                { text: "30 FPS HD Video, 20 Hz Radar, 200 Hz IMU, GPS, CAN", options: winCellA },
                { text: "Full 5-stream coverage for ADAS R&D", options: cellA }
            ],
            [
                { text: "Cross-Sensor Time Sync", options: { ...cellB, bold: true } },
                { text: "Dedicated hardware time-sync controller", options: cellB },
                { text: "Shared monotonic clock (~1.25 ms Cam-IMU GOLD sync)", options: winCellB },
                { text: "Zero manual post-ride alignment needed", options: cellB }
            ],
            [
                { text: "Live Rider Feedback", options: { ...cellA, bold: true } },
                { text: "Requires laptop connection in test vehicle", options: cellA },
                { text: "Real-time Radar BEV, Camera+Radar fusion, HUD lights", options: winCellA },
                { text: "Test riders catch alignment issues live", options: cellA }
            ],
            [
                { text: "Roadside Health Verification", options: { ...cellB, bold: true } },
                { text: "Often checked only after returning to the lab", options: cellB },
                { text: "Instant Post-Drive GOLD Scorecard + MP4 validation", options: winCellB },
                { text: "Prevents wasted track / road sessions", options: cellB }
            ],
            [
                { text: "Two-Wheeler Deployment", options: { ...cellA, bold: true } },
                { text: "Bulky enclosure + 12V distribution box", options: cellA },
                { text: "Lightweight phone mount; deploy to any phone in 2 min", options: winCellA },
                { text: "Ready for multi-bike fleet trials", options: cellA }
            ]
        ];

        slide.addTable(rows, {
            x: 0.80, y: 1.50, w: 11.733, colW,
            rowH: [0.44, 0.68, 0.68, 0.68, 0.68, 0.68, 0.68, 0.68],
            border: { pt: 1, color: COLOR_CARD_BORDER },
            margin: [4, 8, 4, 8]
        });
    }

    // =========================================================================
    // SLIDE 05: 5 Sensor Streams Locked to One Shared Clock
    // =========================================================================
    {
        const slide = pres.addSlide();
        addSlideHeader(
            slide,
            "One Shared Timeline: All 5 Signals Synchronized From Capture",
            "Replacing manual clock stitching with automatic, timestamped alignment inside one portable session package"
        );

        // Left: Clean 5-stream convergence diagram
        const streams = [
            { name: "1. mmWave Radar (TI)", rate: "20 Hz  •  Point cloud + tracked objects", color: COLOR_PRIMARY, bg: "EFF6FF" },
            { name: "2. Road HD Video Camera", rate: "30 FPS  •  1280x720 / 1080p MP4 + shutter time", color: COLOR_SECONDARY, bg: "F0F9FF" },
            { name: "3. High-Rate Motion (IMU)", rate: "200 Hz  •  Accel, gyro, bike pitch/roll/yaw", color: COLOR_SUCCESS, bg: "F0FDF4" },
            { name: "4. GPS / GNSS Receiver", rate: "1 Hz  •  Speed, route coordinates, accuracy", color: COLOR_WARNING, bg: "FFFBEB" },
            { name: "5. Vehicle CAN (CANedge2)", rate: "Auto Wi-Fi  •  Brake, throttle, speed, steering", color: COLOR_PURPLE, bg: "FAF5FF" }
        ];

        streams.forEach((st, i) => {
            const sy = 1.52 + i * 1.12;
            addCard(slide, 0.80, sy, 4.10, 0.94, st.color, st.bg);
            slide.addText([
                { text: st.name + "\n", options: { fontSize: 10.5, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
                { text: st.rate, options: { fontSize: 8.8, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
            ], {
                x: 0.96, y: sy + 0.14, w: 3.78, h: 0.68,
                valign: "top", margin: 0, wrap: true
            });
            addFlowArrow(slide, 4.98, sy + 0.36, 0.30);
        });

        // Center Hub Card
        addCard(slide, 5.36, 1.52, 2.75, 5.42, COLOR_PRIMARY, "EFF6FF");
        slide.addText([
            { text: "SHARED HARDWARE CLOCK\n\n", options: { fontSize: 10.5, bold: true, color: COLOR_PRIMARY, fontFace: "Segoe UI" } },
            { text: "Every radar detection, video shutter, IMU sample, bookmark, and CAN signal shares one nanosecond timeline.\n\n", options: { fontSize: 9.3, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "Measured Sync Accuracy:\n", options: { fontSize: 9.3, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "• Cam-to-IMU: ~1.25 ms mean\n• Radar-to-Cam: ~12 ms mean\n• Motion-aligned CAN clock offset\n\n", options: { fontSize: 9.0, color: COLOR_SUCCESS, bold: true, fontFace: "Segoe UI" } },
            { text: "Output:\n", options: { fontSize: 9.3, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "1 unified session folder + 1 Foxglove .mcap replay file.", options: { fontSize: 9.0, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
        ], {
            x: 5.54, y: 1.72, w: 2.39, h: 5.05,
            valign: "top", margin: 0, wrap: true
        });

        // Right: Validated Benchmark Scorecard
        addCard(slide, 8.35, 1.52, 4.183, 5.42, COLOR_CARD_BORDER, COLOR_CARD_BG);
        slide.addText([
            { text: "VALIDATED ON-DEVICE TELEMETRY (V1.1 BENCH / TEST LOGS)\n\n", options: { fontSize: 9.5, bold: true, color: COLOR_INDIGO, fontFace: "Segoe UI" } },
            { text: "0.00% Sensor Drop Rate\n", options: { fontSize: 15.0, bold: true, color: COLOR_SUCCESS, fontFace: "Segoe UI" } },
            { text: "Zero radar sequence drops and zero IMU buffer drops in verified bench sessions.\n\n", options: { fontSize: 9.0, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "200.0 Hz Continuous IMU\n", options: { fontSize: 15.0, bold: true, color: COLOR_PRIMARY, fontFace: "Segoe UI" } },
            { text: "Consistent 5.0 ms cadence capturing pitch, roll, yaw, and braking dynamics.\n\n", options: { fontSize: 9.0, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "29.7 FPS HD Video (MP4)\n", options: { fontSize: 15.0, bold: true, color: COLOR_SECONDARY, fontFace: "Segoe UI" } },
            { text: "Smooth hardware-encoded video with frame-accurate exposure timestamps.\n\n", options: { fontSize: 9.0, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "GOLD Sync Certification\n", options: { fontSize: 15.0, bold: true, color: COLOR_WARNING, fontFace: "Segoe UI" } },
            { text: "100% of frames aligned within tolerance automatically after every ride.", options: { fontSize: 9.0, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
        ], {
            x: 8.55, y: 1.72, w: 3.78, h: 5.05,
            valign: "top", margin: 0, wrap: true
        });
    }

    // =========================================================================
    // SLIDE 06: Live On-Bike Intelligence (Real-Time Visualizations)
    // =========================================================================
    {
        const slide = pres.addSlide();
        addSlideHeader(
            slide,
            "Live Cockpit Displays: Instant Visual Proof Before Leaving the Test Track",
            "Real-time radar maps, camera-radar overlays, and live telemetry charts eliminate blind recording"
        );

        const views = [
            {
                x: 0.80,
                title: "3D Bird's-Eye Radar Scope",
                desc: "Drop screenshot or short clip of the live BEV Radar tab showing point clouds, tracked targets, and range rings at 20 Hz.",
                tag: "VIDEO / SCREENSHOT PLACEHOLDER"
            },
            {
                x: 4.84,
                title: "Live Camera + Radar Overlay (SBS)",
                desc: "Drop screenshot or short clip of Side-by-Side / Camera Overlay showing radar detections projected onto real vehicles.",
                tag: "VIDEO / SCREENSHOT PLACEHOLDER"
            },
            {
                x: 8.88,
                title: "Live Signal Telemetry Charts",
                desc: "Drop screenshot of the scrolling Signal Chart tab plotting live radar, motion, and system metrics in real time.",
                tag: "SCREENSHOT PLACEHOLDER"
            }
        ];

        views.forEach(v => {
            addPlaceholder(slide, v.x, 1.55, 3.65, 4.15, v.title, v.desc, v.tag);
        });

        addCard(slide, 0.80, 5.92, 11.733, 1.08, COLOR_PRIMARY, "EFF6FF");
        slide.addText([
            { text: "WHY THIS MATTERS FOR LEADERSHIP AND TEST TEAMS\n", options: { fontSize: 9.5, bold: true, color: COLOR_PRIMARY, fontFace: "Segoe UI" } },
            { text: "With traditional blind loggers, misaligned sensors or blocked radar views are discovered hours later back in the office. RoadSense lets the test team visually verify radar targets directly on top of live road video before the bike even leaves the starting line.", options: { fontSize: 9.8, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } }
        ], {
            x: 1.00, y: 6.06, w: 11.33, h: 0.82,
            valign: "top", margin: 0, wrap: true
        });
    }

    // =========================================================================
    // SLIDE 07: Rider-First UX (Readiness, Calibration, Bookmarks)
    // =========================================================================
    {
        const slide = pres.addSlide();
        addSlideHeader(
            slide,
            "Built for Test Riders, Not Engineers: 2-Second Readiness and Field Calibration",
            "Guided traffic-light checks, 30-second tap-to-align calibration, and 1-tap mid-ride event tagging"
        );

        // Left: Two stacked screenshots
        addPlaceholder(
            slide, 0.80, 1.55, 5.65, 2.55,
            "Traffic-Light HUD and Smart Preflight Checklist",
            "Place screenshot showing Green / Yellow / Red sensor status pills and pre-ride battery / storage readiness popup.",
            "SCREENSHOT PLACEHOLDER"
        );
        addPlaceholder(
            slide, 0.80, 4.35, 5.65, 2.65,
            "30-Second Point-and-Tap Camera-Radar Calibration",
            "Place screenshot of Fullscreen Calibration Studio showing range rings, vehicle target alignment, and horizon lock.",
            "SCREENSHOT PLACEHOLDER"
        );

        // Right: Three structured feature cards
        const uxCards = [
            {
                y: 1.55, h: 1.65, color: COLOR_SUCCESS, bg: "F0FDF4",
                title: "1. Traffic-Light Readiness + Smart Preflight",
                body: "One glance shows Green / Yellow / Red status for Radar, GPS, Camera, IMU, Storage, and CANedge2. Blocks a ride automatically if battery (<6%) or free disk space is unsafe."
            },
            {
                y: 3.40, h: 1.65, color: COLOR_PRIMARY, bg: "EFF6FF",
                title: "2. 30-Second Point-and-Tap Calibration",
                body: "No checkerboard rigs or manual matrix math needed: tap a parked vehicle at a known radar distance and lock live tilt. Calibration saves persistently across rides."
            },
            {
                y: 5.25, h: 1.75, color: COLOR_WARNING, bg: "FFFBEB",
                title: "3. 1-Tap Mid-Ride Event Bookmarks + Vehicle Tags",
                body: "Riders tap once during a Cut-In, Near-Miss, or Anomaly to stamp a synced timeline marker—plus attach Bike ID and Mount Notes so analysts find key events in seconds."
            }
        ];

        uxCards.forEach(c => {
            addCard(slide, 6.88, c.y, 5.65, c.h, c.color, c.bg);
            slide.addText([
                { text: c.title + "\n\n", options: { fontSize: 11.2, bold: true, color: c.color, fontFace: "Segoe UI" } },
                { text: c.body, options: { fontSize: 9.5, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
            ], {
                x: 7.08, y: c.y + 0.16, w: 5.25, h: c.h - 0.30,
                valign: "top", margin: 0, wrap: true
            });
        });
    }

    // =========================================================================
    // SLIDE 08: Field-Grade Reliability (v1.1 Protection)
    // =========================================================================
    {
        const slide = pres.addSlide();
        addSlideHeader(
            slide,
            "Built for Real Road Conditions: How v1.1 Protects Every Recording",
            "Addressing the key question—is a smartphone reliable enough for real road testing? Yes, by engineering fail-safes around it"
        );

        const safeguards = [
            {
                x: 0.80, y: 1.55, color: COLOR_SUCCESS, bg: "F0FDF4",
                title: "1. Instant Roadside GOLD Scorecard",
                body: "Immediately on tapping Stop, the phone checks MP4 video playability, dropped frames, and cross-sensor sync—confirming a clean GOLD session before the rider moves on."
            },
            {
                x: 4.35, y: 1.55, color: COLOR_WARNING, bg: "FFFBEB",
                title: "2. Thermal and Low-Battery Auto-Save",
                body: "Monitors phone temperature and battery live. If the phone hits 48 C thermal limit or <=6% battery, RoadSense saves and closes all files gracefully before OS shutdown."
            },
            {
                x: 0.80, y: 4.35, color: COLOR_PRIMARY, bg: "EFF6FF",
                title: "3. Accidental-Exit Guard + Background Lock",
                body: "Pressing Back during recording shows a Stop & Save confirmation dialog, while an active background lock keeps capture running even if the rider switches screens."
            },
            {
                x: 4.35, y: 4.35, color: COLOR_INDIGO, bg: "EEF2FF",
                title: "4. Crash-Safe Video and Back-to-Back Ready",
                body: "Guarantees playable MP4 headers, zero missing timeline stop markers, and instant readiness for the next test run within 150 milliseconds of stopping."
            }
        ];

        safeguards.forEach(s => {
            addCard(slide, s.x, s.y, 3.35, 2.55, s.color, s.bg);
            slide.addText([
                { text: s.title + "\n\n", options: { fontSize: 10.8, bold: true, color: s.color, fontFace: "Segoe UI" } },
                { text: s.body, options: { fontSize: 9.2, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
            ], {
                x: s.x + 0.16, y: s.y + 0.18, w: 3.03, h: 2.20,
                valign: "top", margin: 0, wrap: true
            });
        });

        addPlaceholder(
            slide, 7.95, 1.55, 4.583, 5.35,
            "Post-Drive Summary Scorecard and Exit Lock",
            "Place screenshot of the Post-Drive Summary popup (showing GOLD grade, MP4 Verified, 0 drops) or the Recording Active Back-press dialog.",
            "SCREENSHOT PLACEHOLDER"
        );
    }

    // =========================================================================
    // SLIDE 09: Hands-Free Vehicle CAN & Open Foxglove Ecosystem
    // =========================================================================
    {
        const slide = pres.addSlide();
        addSlideHeader(
            slide,
            "One-Click PC Pipeline and Free Foxglove Replay (Zero Licensing Cost)",
            "From test ride stop to synchronized 3D radar + HD video + vehicle CAN visualization with zero vendor lock-in"
        );

        const steps = [
            {
                x: 0.80, color: COLOR_PURPLE, bg: "FAF5FF",
                num: "STEP 1 • ON BIKE",
                title: "Auto CAN Wi-Fi Sync",
                body: "When recording stops, phone connects to CANedge2 Wi-Fi and pulls matching CAN chunks."
            },
            {
                x: 3.81, color: COLOR_PRIMARY, bg: "EFF6FF",
                num: "STEP 2 • USB TO PC",
                title: "1-Click Web Dashboard",
                body: "Pulls new sessions automatically and skips rides already backed up on D: drive."
            },
            {
                x: 6.82, color: COLOR_SUCCESS, bg: "F0FDF4",
                num: "STEP 3 • AUTO CHECK",
                title: "8-Point Audit + Vision AI",
                body: "Verifies stream health, time-aligns CAN signals, and optionally overlays AI vehicle boxes."
            },
            {
                x: 9.83, color: COLOR_INDIGO, bg: "EEF2FF",
                num: "STEP 4 • TEAM REPLAY",
                title: "Open Foxglove .MCAP",
                body: "Produces 1 portable .mcap file viewed by any engineer in free Foxglove Studio."
            }
        ];

        steps.forEach((st, idx) => {
            addCard(slide, st.x, 1.52, 2.70, 1.75, st.color, st.bg);
            slide.addText([
                { text: st.num + "\n", options: { fontSize: 8.2, bold: true, color: st.color, fontFace: "Segoe UI" } },
                { text: st.title + "\n\n", options: { fontSize: 11.2, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
                { text: st.body, options: { fontSize: 8.8, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
            ], {
                x: st.x + 0.14, y: 1.66, w: 2.42, h: 1.48,
                valign: "top", margin: 0, wrap: true
            });
            if (idx < 3) {
                addFlowArrow(slide, st.x + 2.73, 2.28, 0.25);
            }
        });

        addPlaceholder(
            slide, 0.80, 3.52, 5.65, 3.48,
            "RoadSense PC Web Dashboard Screenshot",
            "Place screenshot of http://localhost:8088 showing one-click Sync, live progress bar, Archive browser, and Health Verdict.",
            "SCREENSHOT PLACEHOLDER"
        );
        addPlaceholder(
            slide, 6.88, 3.52, 5.65, 3.48,
            "Foxglove Studio Open Observability Replay",
            "Place screenshot or short clip of Foxglove displaying synchronized Road Video + 3D Radar targets + CAN plots + Event Bookmarks.",
            "VIDEO / SCREENSHOT PLACEHOLDER"
        );
    }

    // =========================================================================
    // SLIDE 10: 3-Minute Live Demo Plan
    // =========================================================================
    {
        const slide = pres.addSlide();
        addSlideHeader(
            slide,
            "Live System Demonstration: 3-Minute End-to-End Walkthrough",
            "Demonstrating live capture, safety safeguards, and free Foxglove multi-sensor replay in one connected session"
        );

        const demoSteps = [
            {
                x: 0.80, color: COLOR_PRIMARY, bg: "EFF6FF",
                badge: "MINUTE 1  •  LIVE COCKPIT (45s)",
                title: "Sensors Ready and Live Projection",
                bullets: [
                    "Show Traffic-Light readiness pills (all sensors live).",
                    "Open 3D Radar BEV and wave a target to demonstrate 20 Hz tracking.",
                    "Switch to Camera + Radar (SBS) to show live projection onto camera video."
                ]
            },
            {
                x: 4.84, color: COLOR_SUCCESS, bg: "F0FDF4",
                badge: "MINUTE 2  •  CAPTURE AND SAFETY (60s)",
                title: "Record, Tag Event, and Safeguard",
                bullets: [
                    "Tap Record (auto warmup + infinity focus lock).",
                    "Tap an Event Bookmark ('Cut-In') mid-capture.",
                    "Press Back once to show the 'Recording Active' lock, then Stop for instant GOLD Scorecard."
                ]
            },
            {
                x: 8.88, color: COLOR_INDIGO, bg: "EEF2FF",
                badge: "MINUTE 3  •  FOXGLOVE REPLAY (75s)",
                title: "1-Click Sync and Multi-Sensor Scrub",
                bullets: [
                    "Click Sync in the PC Web Dashboard to pull the just-recorded run.",
                    "Show automated 8-point Health Scorecard pass.",
                    "Open the generated .mcap in free Foxglove Studio and scrub video + 3D radar + timeline together."
                ]
            }
        ];

        demoSteps.forEach(d => {
            addCard(slide, d.x, 1.55, 3.65, 3.05, d.color, d.bg);
            slide.addShape(pres.ShapeType.roundRect, {
                x: d.x + 0.16, y: 1.70, w: 3.33, h: 0.28,
                fill: { color: d.color }, line: { color: d.color }, rectRadius: 0.04
            });
            slide.addText(d.badge, {
                x: d.x + 0.16, y: 1.70, w: 3.33, h: 0.28,
                fontSize: 8.2, bold: true, color: "FFFFFF", align: "center", valign: "middle", fontFace: "Segoe UI", margin: 0
            });
            const runs = [
                { text: d.title + "\n\n", options: { fontSize: 11.5, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } }
            ];
            d.bullets.forEach((b, i) => {
                runs.push({ text: "• " + b + (i < d.bullets.length - 1 ? "\n\n" : ""), options: { fontSize: 9.2, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } });
            });
            slide.addText(runs, {
                x: d.x + 0.16, y: 2.10, w: 3.33, h: 2.38,
                valign: "top", margin: 0, wrap: true
            });
        });

        addPlaceholder(
            slide, 0.80, 4.82, 11.733, 2.18,
            "Recorded End-to-End Demo Video Clip (Live Phone Capture -> PC Sync -> Foxglove Replay)",
            "Place a backup screen-recorded video here in case live hardware cannot be brought into the conference room.",
            "DEMO VIDEO PLACEHOLDER"
        );
    }

    // =========================================================================
    // SLIDE 11: 2-Month Impact Summary & Leadership Decision Ask
    // =========================================================================
    {
        const slide = pres.addSlide();
        addSlideHeader(
            slide,
            "2-Month Achievement Summary and Recommended Next Steps",
            "High-confidence ADAS dataset generation with zero dedicated logger procurement and zero recurring tool fees"
        );

        const topMetrics = [
            {
                x: 0.80, color: COLOR_SUCCESS, bg: "F0FDF4",
                kpi: "Rs. 15-20L Saved / Rig",
                sub: "Compared directly against commercial standalone logger quotes (Intrepid) — built purely with on-hand hardware."
            },
            {
                x: 4.84, color: COLOR_PRIMARY, bg: "EFF6FF",
                kpi: "Rs. 0 Analysis Licenses",
                sub: "Open .mcap containers + free Foxglove dashboard empower perception, radar, and vehicle teams with zero seat cost."
            },
            {
                x: 8.88, color: COLOR_INDIGO, bg: "EEF2FF",
                kpi: "100% GOLD Bench Health",
                sub: "Validated v1.1: 20 Hz Radar (0 drops), 200 Hz IMU (0 drops), 30 FPS HD MP4, ~1.25 ms sync, and 0 errors."
            }
        ];

        topMetrics.forEach(m => {
            addCard(slide, m.x, 1.55, 3.65, 1.85, m.color, m.bg);
            slide.addText([
                { text: m.kpi + "\n\n", options: { fontSize: 16.5, bold: true, color: m.color, fontFace: "Segoe UI" } },
                { text: m.sub, options: { fontSize: 9.2, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
            ], {
                x: m.x + 0.18, y: 1.75, w: 3.29, h: 1.50,
                valign: "top", margin: 0, wrap: true
            });
        });

        addCard(slide, 0.80, 3.68, 5.65, 3.30, COLOR_CARD_BORDER, COLOR_CARD_BG);
        slide.addText([
            { text: "STRATEGIC VALUE DELIVERED IN 2 MONTHS\n\n", options: { fontSize: 10.2, bold: true, color: COLOR_PRIMARY, fontFace: "Segoe UI" } },
            { text: "• Zero Procurement Delay: ", options: { fontSize: 9.8, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Team moved from zero logging capability to full 5-sensor road data capture without waiting on vendor purchase orders.\n\n", options: { fontSize: 9.5, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "• Rapid Multi-Bike Scaling: ", options: { fontSize: 9.8, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Any existing compatible Android phone becomes an ADAS rig in minutes—ideal for parallel fleet data collection.\n\n", options: { fontSize: 9.5, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "• Common Team Dataset Standard: ", options: { fontSize: 9.8, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "One open .mcap output works for Perception AI, Radar Tracking, CAN Verification, and Executive Reviews alike.", options: { fontSize: 9.5, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
        ], {
            x: 1.00, y: 3.86, w: 5.25, h: 2.95,
            valign: "top", margin: 0, wrap: true
        });

        addCard(slide, 6.88, 3.68, 5.65, 3.30, COLOR_PRIMARY, "EFF6FF");
        slide.addText([
            { text: "RECOMMENDED NEXT STEPS (LEADERSHIP APPROVAL)\n\n", options: { fontSize: 10.2, bold: true, color: COLOR_PRIMARY, fontFace: "Segoe UI" } },
            { text: "1. Approve v1.1 Pilot Fleet Road Trials: ", options: { fontSize: 9.8, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Deploy RoadSense v1.1 across upcoming two-wheeler test rides with hard-mounted phone + radar brackets.\n\n", options: { fontSize: 9.5, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "2. Standardize Foxglove .MCAP Across ADAS Teams: ", options: { fontSize: 9.8, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Adopt Foxglove Studio + RoadSense .mcap as the shared zero-license review format for FCW/AEB and radar evaluation.\n\n", options: { fontSize: 9.5, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } },
            { text: "3. Next Phase — Automated KPI Extraction: ", options: { fontSize: 9.8, bold: true, color: COLOR_TEXT_MAIN, fontFace: "Segoe UI" } },
            { text: "Build batch scenario/KPI scoring (cut-ins, near-misses, false alerts) directly on top of the logged .mcap archive.", options: { fontSize: 9.5, color: COLOR_TEXT_MUTED, fontFace: "Segoe UI" } }
        ], {
            x: 7.08, y: 3.86, w: 5.25, h: 2.95,
            valign: "top", margin: 0, wrap: true
        });
    }

    const outDeckPath = customOutPath
        ? path.resolve(customOutPath)
        : path.join(__dirname, "decks", "RoadSense_v1_1_Leadership_Pitch.pptx");
    await pres.writeFile({ fileName: outDeckPath });
    console.log(`[RoadSense] Generated 11-slide v1.1 Leadership presentation at: ${outDeckPath}`);
}

if (process.argv[1] && process.argv[1].endsWith("generate_roadsense_v1_1_leadership_deck.js")) {
    const outIdx = process.argv.indexOf("--out");
    const customOut = (outIdx >= 0 && process.argv[outIdx + 1]) ? process.argv[outIdx + 1] : null;
    generateRoadSenseV11LeadershipPresentation(customOut).catch(err => {
        console.error("[RoadSense] Error generating v1.1 Leadership presentation:", err);
        process.exit(1);
    });
}
