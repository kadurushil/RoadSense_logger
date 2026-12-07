import os
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from scripts.analyze_debug_perf import analyze_log


SAMPLE_LOG = """===========================================================================
RoadSense Session Diagnostic Flight Recorder Log
Session Directory: session_test_a
Attached At: 2026-12-07 14:34:43.655
App Build: v1.0 (code=1, type=release, commit=abc1234, built=2026-12-07 12:00:00 IST)
===========================================================================

--- PRE-SESSION BREADCRUMBS DUMP (App boot to session start) ---
[2026-12-07 14:30:00.000] [INFO ] [AppLogger] (DefaultDispatcher-worker-1) Attached session flight recorder: /tmp/session_old_prev/session_debug.log
[2026-12-07 14:34:32.301] [WARN ] [UiPerf] (UiFrameMetricsProfiler) [SLOW_FRAME_33MS] total=900.00ms | anim=10.00ms | layout=800.00ms | draw=40.00ms | sync=1.00ms | gpu=20.00ms | unk=25.00ms | swap=3.00ms | input=0.00ms | drops=0 | suppressed=2
[2026-12-07 14:34:32.302] [DEBUG] [UiPerf] (UiFrameMetricsProfiler) [WINDOW_5S] frames=5 | jank=5 (100.0%) | slow33=5 (100.0%) | p50=90.00ms | p95=900.00ms | max=900.00ms | animP50=1.00ms | animP95=10.00ms | drawP50=2.00ms | drawP95=40.00ms | layoutP95=800.00ms | syncP95=1.00ms | gpuP95=20.00ms | unkP95=25.00ms | swapP95=3.00ms
[2026-12-07 14:34:43.655] [INFO ] [AppLogger] (DefaultDispatcher-worker-1) Attached session flight recorder: /tmp/session_test_a/session_debug.log
[2026-12-07 14:34:48.655] [DEBUG] [UiPerf] (UiFrameMetricsProfiler) [WINDOW_5S] frames=100 | jank=10 (10.0%) | slow33=1 (1.0%) | p50=12.00ms | p95=18.00ms | max=35.00ms | animP50=0.20ms | animP95=1.50ms | drawP50=2.00ms | drawP95=4.00ms | layoutP95=0.30ms | syncP95=0.40ms | gpuP95=6.00ms | unkP95=0.80ms | swapP95=3.00ms
[2026-12-07 14:34:53.655] [DEBUG] [UiPerf] (UiFrameMetricsProfiler) [WINDOW_5S] frames=100 | jank=20 (20.0%) | slow33=2 (2.0%) | p50=14.00ms | p95=22.00ms | max=42.00ms | animP50=0.30ms | animP95=2.50ms | drawP50=2.50ms | drawP95=5.00ms | layoutP95=0.40ms | syncP95=0.50ms | gpuP95=8.00ms | unkP95=1.00ms | swapP95=3.20ms
[2026-12-07 14:34:54.100] [WARN ] [UiPerf] (UiFrameMetricsProfiler) [SLOW_FRAME_33MS] total=42.00ms | anim=18.00ms | layout=0.20ms | draw=10.00ms | sync=0.30ms | gpu=8.00ms | unk=1.00ms | swap=3.00ms | input=0.01ms | drops=1 | suppressed=3
[2026-12-07 14:34:54.200] [WARN ] [DisplayPacer] (main) [BLOAT_TRIM] seq=#100 | qDepth=2 | totalDrops=1
[2026-12-07 14:34:54.500] [INFO ] [RadarSession] (DefaultDispatcher-worker-1) Radar Session Telemetry: framesRecorded=200, salvagedFrames=0, droppedFrames=0, sequenceGaps=0, queuePeakDepth=1/2048 (0%), diskQueuePeak=2, chunksDropped=0, bookmarks=0
[2026-12-07 14:34:54.600] [INFO ] [SessionManager] (SessionAudit-Worker) Cross-sensor audit (session_test_a, 75ms): Sync Grade: GOLD
"""


class AnalyzeDebugPerfTests(unittest.TestCase):
    def test_separates_pre_and_active_phases_and_aggregates_metrics(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            log_path = os.path.join(tmpdir, "session_debug.log")
            with open(log_path, "w", encoding="utf-8") as f:
                f.write(SAMPLE_LOG)

            active = analyze_log(tmpdir, phase_scope="active", min_window_frames=25)
            self.assertEqual(active.session_id, "session_test_a")
            self.assertEqual(active.build_type, "release")
            self.assertEqual(active.build_commit, "abc1234")
            self.assertEqual(active.window_count, 2)
            self.assertEqual(active.total_ui_frames, 200)
            self.assertAlmostEqual(active.steady_jank_pct, 15.0, places=2)
            self.assertAlmostEqual(active.steady_slow33_pct, 1.5, places=2)
            self.assertAlmostEqual(active.p50_median_ms, 13.0, places=2)
            self.assertAlmostEqual(active.p95_median_ms, 20.0, places=2)
            # Pre-session 900ms boot spike must be excluded in active scope
            self.assertAlmostEqual(active.max_frame_ms, 42.0, places=2)
            self.assertEqual(active.slow_spike_logs, 1)
            self.assertEqual(active.slow_spike_total_incl_suppressed, 4)
            self.assertEqual(active.slow_spike_stage_counts.get("anim"), 4)
            self.assertEqual(active.pacer_bloat_trims, 1)
            self.assertEqual(active.radar_frames, 200)
            self.assertEqual(active.audit_ms, 75)
            self.assertEqual(active.error_count, 0)

            pre = analyze_log(tmpdir, phase_scope="pre", min_window_frames=25)
            self.assertEqual(pre.window_count, 1)
            self.assertEqual(pre.slow_spike_logs, 1)
            self.assertAlmostEqual(pre.max_frame_ms, 900.0, places=2)
            self.assertEqual(pre.slow_spike_stage_counts.get("layout"), 3)


if __name__ == "__main__":
    unittest.main()
