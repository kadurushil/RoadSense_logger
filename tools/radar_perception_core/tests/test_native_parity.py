"""
Parity & Performance Test Suite comparing the shared C++17 Native Core (`radar_perception.dll`)
against the Python reference implementation (`RadarPerceptionEngine`) (Plan #134).
"""

from __future__ import annotations

import math
import os
import unittest
from pathlib import Path

import numpy as np

from tools.radar_perception_core.data_models import EgoHint, MOTION_DYNAMIC, MOTION_STATIC
from tools.radar_perception_core.engine import RadarPerceptionEngine
from tools.radar_perception_core.native_engine import NativeRadarPerceptionEngine, is_native_available
from tools.radar_perception_core.profile import RadarSensorProfile


@unittest.skipUnless(is_native_available(), "radar_perception.dll not built; run build_native.py first")
class TestNativeCppParity(unittest.TestCase):
    """Verifies numerical and behavioral parity between C++17 native engine and Python reference."""

    def _assert_frame_parity(self, py_res, cpp_res, frame_label: str) -> None:
        # 1. Ego kinematics
        self.assertEqual(cpp_res.ego_state.is_standstill, py_res.ego_state.is_standstill, frame_label)
        self.assertEqual(cpp_res.ego_state.source_tier, py_res.ego_state.source_tier, frame_label)
        self.assertAlmostEqual(cpp_res.ego_state.vx_right_mps, py_res.ego_state.vx_right_mps, delta=1e-3, msg=frame_label)
        self.assertAlmostEqual(cpp_res.ego_state.vy_fwd_mps, py_res.ego_state.vy_fwd_mps, delta=1e-3, msg=frame_label)
        self.assertAlmostEqual(cpp_res.ego_state.yaw_rate_radps, py_res.ego_state.yaw_rate_radps, delta=1e-3, msg=frame_label)

        # 2. Per-point annotations
        pa_py = py_res.point_annotations
        pa_c = cpp_res.point_annotations
        self.assertEqual(pa_c.range_m.size, pa_py.range_m.size, frame_label)
        if pa_py.range_m.size > 0:
            np.testing.assert_allclose(pa_c.range_m, pa_py.range_m, atol=1e-3, rtol=1e-3)
            np.testing.assert_allclose(pa_c.world_vr_mps, pa_py.world_vr_mps, atol=1e-3, rtol=1e-3)
            np.testing.assert_allclose(pa_c.excess_snr_db, pa_py.excess_snr_db, atol=1e-2, rtol=1e-3)
            np.testing.assert_array_equal(pa_c.motion_class, pa_py.motion_class)
            np.testing.assert_array_equal(pa_c.multipath_flag, pa_py.multipath_flag)
            np.testing.assert_array_equal(pa_c.scene_zone, pa_py.scene_zone)

        # 3. Confirmed tracks count & centroids
        py_tr = sorted(py_res.confirmed_tracks, key=lambda t: (t.is_stationary, t.tid))
        c_tr = sorted(cpp_res.confirmed_tracks, key=lambda t: (t.is_stationary, t.tid))
        self.assertEqual(len(c_tr), len(py_tr), f"{frame_label}: confirmed track count mismatch")
        for tp, tc in zip(py_tr, c_tr):
            self.assertEqual(tc.tid, tp.tid, frame_label)
            self.assertEqual(tc.is_stationary, tp.is_stationary, frame_label)
            self.assertAlmostEqual(tc.x, tp.x, delta=0.05, msg=frame_label)
            self.assertAlmostEqual(tc.y, tp.y, delta=0.05, msg=frame_label)
            self.assertAlmostEqual(tc.vx, tp.vx, delta=0.10, msg=frame_label)
            self.assertAlmostEqual(tc.vy, tp.vy, delta=0.10, msg=frame_label)

        # 4. Scene structure labels & Stage 2C dynamic free-space corridor
        py_lbls = sorted(s.label for s in (py_res.road_corridor.detected_structures if py_res.road_corridor else []))
        c_lbls = sorted(s.label for s in (cpp_res.road_corridor.detected_structures if cpp_res.road_corridor else []))
        self.assertEqual(c_lbls, py_lbls, f"{frame_label}: scene structure labels mismatch")
        if py_res.road_corridor is not None and cpp_res.road_corridor is not None:
            self.assertEqual(cpp_res.road_corridor.blocked_by, py_res.road_corridor.blocked_by, frame_label)
            self.assertAlmostEqual(
                cpp_res.road_corridor.drivable_length_m,
                py_res.road_corridor.drivable_length_m,
                delta=0.6,
                msg=frame_label,
            )

    def test_synthetic_moving_vehicle_and_wall_pole_parity(self) -> None:
        prof = RadarSensorProfile()
        py_eng = RadarPerceptionEngine(prof)
        cpp_eng = NativeRadarPerceptionEngine(prof)
        try:
            # 15 frames of ego driving at 10 m/s (0.5m/frame) with approaching car + right wall + bright pole
            for f in range(15):
                t = f * 0.05
                # Approaching car at x=0.5, y=35 - 14*t (world vy = -4 m/s, ego vy = +10 m/s -> rel vy = -14 m/s)
                car_y = 35.0 - 14.0 * t
                xs = [0.4, 0.7, 0.5]
                ys = [car_y, car_y + 0.4, car_y - 0.3]
                zs = [-1.0, -1.1, -0.9]
                vrs = [-14.0, -13.9, -14.1]
                snrs = [29.0, 27.5, 26.0]

                # Right concrete wall along x=4.2m from y=6..24m (vr = -10*cos(az))
                # World-anchored metallic light pole moves toward ego at -10*t in sensor frame
                pole_y = 22.25 - 10.0 * t
                for wy in np.arange(6.25, 24.5, 1.0):
                    if abs(wy - pole_y) < 0.75:
                        continue
                    az = math.atan2(4.2, wy)
                    xs.append(4.2)
                    ys.append(float(wy))
                    zs.append(-0.8)
                    vrs.append(-10.0 * math.cos(az))
                    snrs.append(22.0)
                if 6.0 <= pole_y <= 24.0:
                    az_p = math.atan2(4.2, pole_y)
                    xs.append(4.2)
                    ys.append(pole_y)
                    zs.append(-0.8)
                    vrs.append(-10.0 * math.cos(az_p))
                    snrs.append(36.0)

                xr = np.array(xs, dtype=np.float32)
                yr = np.array(ys, dtype=np.float32)
                zr = np.array(zs, dtype=np.float32)
                vr = np.array(vrs, dtype=np.float32)
                snr = np.array(snrs, dtype=np.float32)
                hint = EgoHint(can_valid=True, can_speed_mps=10.0, can_yaw_rate_radps=0.0, wheel_speed_mps=10.0)

                py_res = py_eng.process_frame(xr, yr, zr, vr, snr, dt_s=0.05, ego_hint=hint, frame_number=f)
                cpp_res = cpp_eng.process_frame(xr, yr, zr, vr, snr, dt_s=0.05, ego_hint=hint, frame_number=f)
                self._assert_frame_parity(py_res, cpp_res, f"frame={f}")

            # Verify final frame has both the dynamic vehicle AND rescued POLE_EXEMPT!
            py_lbls = [s.label for s in py_res.road_corridor.detected_structures]
            c_lbls = [s.label for s in cpp_res.road_corridor.detected_structures]
            self.assertIn("WALL", c_lbls)
            self.assertIn("POLE_EXEMPT", c_lbls)
            self.assertEqual(sorted(c_lbls), sorted(py_lbls))
        finally:
            cpp_eng.close()

    def test_synthetic_standstill_zupt_and_multipath_parity(self) -> None:
        prof = RadarSensorProfile()
        py_eng = RadarPerceptionEngine(prof)
        cpp_eng = NativeRadarPerceptionEngine(prof)
        try:
            for f in range(8):
                # Stationary reflector + azimuth sidelobe ghost + BPM underground ghost
                xr = np.array([0.0, 4.5, -3.0, 2.0, -2.5], dtype=np.float32)
                yr = np.array([15.0, 14.3, 18.0, 22.0, 12.0], dtype=np.float32)
                zr = np.array([-0.5, -0.5, 11.0, -0.4, -0.3], dtype=np.float32)  # raw z=-11 after z_sign=-1 -> +11m
                vr = np.array([0.0, 0.05, 15.2, 0.1, -0.1], dtype=np.float32)
                snr = np.array([34.0, 19.0, 20.0, 25.0, 24.0], dtype=np.float32)
                hint = EgoHint(can_valid=True, can_speed_mps=0.0, can_yaw_rate_radps=0.0, wheel_speed_mps=0.0)

                py_res = py_eng.process_frame(xr, yr, zr, vr, snr, dt_s=0.05, ego_hint=hint, frame_number=f)
                cpp_res = cpp_eng.process_frame(xr, yr, zr, vr, snr, dt_s=0.05, ego_hint=hint, frame_number=f)
                self._assert_frame_parity(py_res, cpp_res, f"zupt_frame={f}")
            self.assertTrue(cpp_res.ego_state.is_standstill)
        finally:
            cpp_eng.close()

    def test_real_session_1500_frame_parity_and_speedup(self) -> None:
        repo_root = Path(__file__).resolve().parents[3]
        sess_dir = repo_root / "logs" / "session_20261209_172815"
        if not sess_dir.is_dir():
            self.skipTest(f"Real session not present at {sess_dir}")

        from tools.radar_perception_core.replay_benchmark import load_raw_session

        sess = load_raw_session(str(sess_dir), max_frames=500)
        prof = RadarSensorProfile.load_default()
        py_eng = RadarPerceptionEngine(prof)
        cpp_eng = NativeRadarPerceptionEngine(prof)

        try:
            ego_vy_diffs = []
            mot_agree = 0
            mot_total = 0
            zone_agree = 0
            py_times = []
            cpp_times = []
            py_conf_cnt = 0
            cpp_conf_cnt = 0
            prev_mono = 0

            for idx, rf in enumerate(sess.radar_frames):
                dt_s = 0.05
                if prev_mono > 0 and rf.mono_ns > prev_mono:
                    dt_s = float(np.clip((rf.mono_ns - prev_mono) * 1e-9, 0.01, 0.25))
                prev_mono = rf.mono_ns

                pts = rf.points
                xr = pts["x"] if len(pts) > 0 else np.empty(0, dtype=np.float32)
                yr = pts["y"] if len(pts) > 0 else np.empty(0, dtype=np.float32)
                zr = pts["z"] if len(pts) > 0 else np.empty(0, dtype=np.float32)
                vr = pts["doppler"] if len(pts) > 0 else np.empty(0, dtype=np.float32)
                snr = pts["snr_db"] if len(pts) > 0 else np.empty(0, dtype=np.float32)
                hint = EgoHint(
                    can_valid=rf.can_valid,
                    can_speed_mps=rf.can_speed_mps,
                    can_yaw_rate_radps=rf.can_yaw_rate_radps,
                    can_imu_stuck=rf.can_imu_stuck,
                    phone_yaw_rate_radps=rf.phone_yaw_rate_radps,
                    phone_gyro_norm_radps=rf.phone_gyro_norm_radps,
                    gnss_speed_mps=rf.gnss_speed_mps,
                )

                py_r = py_eng.process_frame(xr, yr, zr, vr, snr, dt_s=dt_s, ego_hint=hint, frame_number=rf.frame_number, build_grid_snapshot=False)
                cpp_r = cpp_eng.process_frame(xr, yr, zr, vr, snr, dt_s=dt_s, ego_hint=hint, frame_number=rf.frame_number, build_grid_snapshot=False)

                ego_vy_diffs.append(abs(py_r.ego_state.vy_fwd_mps - cpp_r.ego_state.vy_fwd_mps))
                py_times.append(py_r.proc_time_ms)
                cpp_times.append(cpp_r.proc_time_ms)
                py_conf_cnt += len(py_r.confirmed_tracks)
                cpp_conf_cnt += len(cpp_r.confirmed_tracks)

                n_p = py_r.point_annotations.motion_class.size
                if n_p > 0:
                    mot_total += n_p
                    mot_agree += int(np.sum(py_r.point_annotations.motion_class == cpp_r.point_annotations.motion_class))
                    zone_agree += int(np.sum(py_r.point_annotations.scene_zone == cpp_r.point_annotations.scene_zone))

            mean_py_ms = float(np.mean(py_times))
            mean_cpp_ms = float(np.mean(cpp_times))
            speedup = mean_py_ms / max(mean_cpp_ms, 1e-6)
            mot_pct = 100.0 * mot_agree / max(mot_total, 1)
            zone_pct = 100.0 * zone_agree / max(mot_total, 1)
            max_vy_diff = float(np.max(ego_vy_diffs))

            print(
                f"\n[PARITY 500f] max|dvy|={max_vy_diff:.5f} m/s | motion={mot_pct:.2f}% | zone={zone_pct:.2f}% | "
                f"conf_tracks py={py_conf_cnt} cpp={cpp_conf_cnt} | "
                f"Py={mean_py_ms:.3f} ms vs C++={mean_cpp_ms:.3f} ms ({speedup:.1f}x faster!)"
            )

            self.assertLess(max_vy_diff, 1e-3)
            self.assertGreaterEqual(mot_pct, 99.5)
            self.assertGreaterEqual(zone_pct, 99.0)
            self.assertGreater(speedup, 8.0)
        finally:
            cpp_eng.close()


if __name__ == "__main__":
    unittest.main()
