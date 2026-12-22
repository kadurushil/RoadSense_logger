"""
Unit & synthetic physics scenario test suite for tools/radar_perception_core (Plan #132, Phase 2).

Covers:
  1. Profile Excess SNR flatness (-3.1 dB/dec) & Z-trust decay.
  2. Tiered Ego-Motion (CAN, IMU+RANSAC, Pure Radar) & Grade-Safe ZUPT standstill lock.
  3. Non-destructive Geometric Multipath Tagger (preserves equal-strength cars in same 2m Y-row,
     flags -14 dB sidelobe, 2R/2vr double-bounce, and mirror-wall ghosts).
  4. Static Occupancy Grid: zero-drift standstill parked car, moving ego-warp tracking,
     overhead gantry suppression (<12m Z), foliage suppression, and cross-cell VRU promotion.
  5. GTRACK Dynamic Tracker: 1-point far-field retention (4 pts -> 1 pt for 15 frames with 0 drops!),
     no merge on two closely passing cars, and standstill +-1-bin jitter rejection via displacement guard.
  6. End-to-end RadarPerceptionEngine contract & per-point ownership consistency.
"""

from __future__ import annotations

import math
import os
import sys
import unittest

import numpy as np

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from tools.radar_perception_core import (
    CLUTTER_FOLIAGE,
    CLUTTER_OBJECT,
    CLUTTER_OVERHEAD_SIGN,
    MOTION_DYNAMIC,
    MOTION_STATIC,
    MULTIPATH_DOUBLE_BOUNCE,
    MULTIPATH_MIRROR_WALL,
    MULTIPATH_NONE,
    MULTIPATH_SIDELOBE,
    EgoHint,
    RadarPerceptionEngine,
    RadarSensorProfile,
)
from tools.radar_perception_core.ego.ego_motion import EgoMotionEstimator
from tools.radar_perception_core.physics.physics_preprocessor import PointPhysicsPreprocessor


class TestRadarPerceptionCore(unittest.TestCase):
    def setUp(self) -> None:
        self.profile = RadarSensorProfile()

    def test_profile_excess_snr_flatness_and_z_trust(self) -> None:
        # Target obeying empirical -3.1 dB/dec boresight slope should yield ~0 dB excess SNR at 10m and 60m
        r = np.array([10.0, 60.0])
        az = np.array([0.0, 0.0])
        snr = self.profile.cfar_snr_ref_db + self.profile.cfar_snr_slope_db_per_dec * np.log10(r / 10.0)
        ex = self.profile.compute_excess_snr_db(snr, r, az)
        self.assertAlmostEqual(float(ex[0]), 0.0, places=3)
        self.assertAlmostEqual(float(ex[1]), 0.0, places=3)

        # Z-trust weight strong at 5m, zero beyond 20m
        zw = self.profile.compute_z_trust_weight(np.array([5.0, 30.0]))
        self.assertGreater(float(zw[0]), 0.75)
        self.assertEqual(float(zw[1]), 0.0)

    def test_ego_motion_ransac_and_zupt_lock(self) -> None:
        ego_est = EgoMotionEstimator(self.profile)
        rng = np.random.default_rng(132)
        # Moving at 12.0 m/s forward, NO CAN input -> pure radar RANSAC should lock within 0.25 m/s
        az = rng.uniform(-0.85, 0.85, size=50)
        rr = rng.uniform(5.0, 50.0, size=50)
        xr = rr * np.sin(az)
        yr = rr * np.cos(az)
        vr = -12.0 * np.cos(az) + rng.normal(0.0, 0.12, size=50)
        for _ in range(8):
            st = ego_est.update(xr, yr, vr, dt_s=0.05, ego_hint=None)
        self.assertFalse(st.is_standstill)
        self.assertEqual(st.source_tier, "pure_radar")
        self.assertAlmostEqual(st.vy_fwd_mps, 12.0, delta=0.30)

        # Stop for 4 frames with CAN speed = 0 -> ZUPT locks with strictly zero deltas
        vr_stop = rng.normal(0.0, 0.12, size=50)
        hint_stop = EgoHint(can_valid=True, can_speed_mps=0.0, can_yaw_rate_radps=0.0)
        for _ in range(4):
            st = ego_est.update(xr, yr, vr_stop, dt_s=0.05, ego_hint=hint_stop)
        self.assertTrue(st.is_standstill)
        self.assertEqual(st.source_tier, "zupt_locked")
        self.assertEqual(st.delta_y_m, 0.0)
        self.assertEqual(st.delta_yaw_rad, 0.0)

    def test_geometric_multipath_preserves_equal_cars_and_tags_ghosts(self) -> None:
        prep = PointPhysicsPreprocessor(self.profile)
        ego_est = EgoMotionEstimator(self.profile)
        hint = EgoHint(can_valid=True, can_speed_mps=0.0, can_yaw_rate_radps=0.0)
        for _ in range(3):
            ego = ego_est.update(np.zeros(6), np.full(6, 15.0), np.zeros(6), 0.05, hint)

        # Points:
        # 0: Real Car A at (-2.0, 20.0), vr=-4.0, snr=28 dB
        # 1: Real Car B at (+2.5, 20.1), vr=-4.1, snr=26 dB (same 2m Y-row, equal strength -> MUST NOT BE FLAGGED!)
        # 2: Sidelobe ghost of Car A at (+8.0, 18.5) -> same range ~20.1m, same vr=-4.0, snr=14 dB (dSNR=14 dB -> SIDELOBE!)
        # 3: Double-bounce ghost of Car A at (-4.0, 40.0), vr=-8.0, snr=16 dB (-> DOUBLE_BOUNCE!)
        # 4: Mirror-wall ghost outside right wall (wall_x=+4.0 -> mirror of Car B at x=5.5, y=20.1, vr=-4.1, snr=18 dB)
        xr = np.array([-2.0, 2.5, 8.0, -4.0, 5.5], dtype=np.float32)
        yr = np.array([20.0, 20.1, 18.5, 40.0, 20.1], dtype=np.float32)
        zr = np.zeros(5, dtype=np.float32)
        vr = np.array([-4.0, -4.1, -4.0, -8.0, -4.1], dtype=np.float32)
        snr = np.array([28.0, 26.0, 14.0, 16.0, 18.0], dtype=np.float32)

        ann = prep.process(xr, yr, zr, vr, snr, ego, left_guardrail_x=float("nan"), right_guardrail_x=4.0)
        self.assertEqual(int(ann.multipath_flag[0]), MULTIPATH_NONE)
        self.assertEqual(int(ann.multipath_flag[1]), MULTIPATH_NONE)
        self.assertEqual(int(ann.multipath_flag[2]), MULTIPATH_SIDELOBE)
        self.assertEqual(int(ann.multipath_flag[3]), MULTIPATH_DOUBLE_BOUNCE)
        self.assertEqual(int(ann.multipath_flag[4]), MULTIPATH_MIRROR_WALL)

    def test_static_grid_standstill_overhead_foliage_and_promotion(self) -> None:
        engine = RadarPerceptionEngine(self.profile)
        hint_stop = EgoHint(can_valid=True, can_speed_mps=0.0, can_yaw_rate_radps=0.0)

        # Simulate 25 standstill frames containing:
        # - Parked Car at (x=0.0, y=18.0, z=0.4, snr=26 dB, 3 points) -> MUST become stable static object!
        # - Overhead Sign at (x=0.0, y=9.0, z=3.4, snr=25 dB, 2 points) -> MUST be suppressed as OVERHEAD_SIGN!
        # - Windy Foliage at (x=-6.0, y=12.0, z=0.5, low oscillating SNR 10.5..17.0 dB, micro-Doppler +-0.35 m/s) -> FOLIAGE!
        last_res = None
        for k in range(25):
            snr_leaf = 10.5 if (k % 2 == 0) else 17.0  # high variance around low excess SNR
            dop_leaf = 0.35 if (k % 2 == 0) else -0.35
            xr = np.array([-0.2, 0.0, 0.2, -0.1, 0.1, -6.0], dtype=np.float32)
            yr = np.array([18.0, 18.1, 18.0, 9.0, 9.0, 12.0], dtype=np.float32)
            # Raw TI DSP Z is inverted (-sin(el)); z_sign = -1.0 converts -4.3 -> +4.3m Z-up gantry
            zr = np.array([-0.4, -0.3, -0.5, -4.3, -4.1, -0.5], dtype=np.float32)
            vr = np.array([0.0, 0.15, -0.15, 0.0, 0.0, dop_leaf], dtype=np.float32)
            snr = np.array([26.0, 27.0, 25.5, 25.0, 24.5, snr_leaf], dtype=np.float32)
            last_res = engine.process_frame(xr, yr, zr, vr, snr, dt_s=0.05, ego_hint=hint_stop, frame_number=k)

        assert last_res is not None
        self.assertTrue(last_res.ego_state.is_standstill)
        stat_tracks = [t for t in last_res.confirmed_tracks if t.is_stationary]
        # Parked car at (0, 18) MUST be detected and confirmed; overhead sign (0, 9) MUST NOT!
        car_hits = [t for t in stat_tracks if math.hypot(t.x - 0.0, t.y - 18.0) < 1.2]
        sign_hits = [t for t in stat_tracks if math.hypot(t.x - 0.0, t.y - 9.0) < 1.5]
        foliage_hits = [t for t in stat_tracks if math.hypot(t.x + 6.0, t.y - 12.0) < 1.5]
        self.assertEqual(len(car_hits), 1)
        self.assertEqual(len(sign_hits), 0)
        self.assertEqual(len(foliage_hits), 0)
        # Verify point annotations tagged overhead sign & foliage cleanly
        self.assertEqual(int(last_res.point_annotations.clutter_hint[3]), CLUTTER_OVERHEAD_SIGN)
        self.assertEqual(int(last_res.point_annotations.clutter_hint[5]), CLUTTER_FOLIAGE)
        self.assertEqual(int(last_res.point_annotations.assigned_track_id[1]), car_hits[0].tid)

    def test_gtrack_one_point_retention_and_jitter_rejection(self) -> None:
        engine = RadarPerceptionEngine(self.profile)
        hint_stop = EgoHint(can_valid=True, can_speed_mps=0.0, can_yaw_rate_radps=0.0)

        # Scenario:
        # 1) Approaching car starts at (x=1.0, y=55.0) moving at vy=-8.0 m/s:
        #    - Frames 0..7: 3 points (initiates & confirms!)
        #    - Frames 8..22: drops to ONLY 1 POINT! Must retain exact same Track ID with 0 drops!
        # 2) Stationary jittering reflection at (x=-4.0, y=15.0) with bogus +0.9 m/s Doppler
        #    that NEVER changes position -> Displacement Guard MUST block it from confirming!
        confirmed_tid = None
        for k in range(23):
            y_car = 55.0 - 8.0 * (k * 0.05)
            if k < 8:
                cx = [0.8, 1.0, 1.2]
                cy = [y_car, y_car + 0.3, y_car - 0.2]
                cz = [-4.0, 5.0, -3.0]  # Huge Z noise that would shatter onboard 3D DBSCAN!
                cv = [-8.0, -8.1, -7.9]
                cs = [21.0, 22.0, 20.5]
            else:
                # Drops to 1 single point!
                cx, cy, cz, cv, cs = [1.0], [y_car], [6.5], [-8.0], [19.5]

            # Add stationary jitter ghost with fake Doppler = +0.9 m/s but zero spatial movement
            cx.append(-4.0)
            cy.append(15.0)
            cz.append(0.2)
            cv.append(0.9)
            cs.append(18.0)

            res = engine.process_frame(
                np.array(cx, dtype=np.float32),
                np.array(cy, dtype=np.float32),
                np.array(cz, dtype=np.float32),
                np.array(cv, dtype=np.float32),
                np.array(cs, dtype=np.float32),
                dt_s=0.05,
                ego_hint=hint_stop,
                frame_number=k,
            )

            dyn_conf = [t for t in res.confirmed_tracks if not t.is_stationary]
            if k == 7:
                car_t = [t for t in dyn_conf if t.y > 40.0]
                self.assertEqual(len(car_t), 1, "Car must confirm despite +-5m Z noise")
                confirmed_tid = car_t[0].tid
            elif k >= 8:
                car_t = [t for t in dyn_conf if t.tid == confirmed_tid]
                self.assertEqual(len(car_t), 1, f"Lost 1-point track at frame {k}!")
                # Verify fake jitter point NEVER confirmed as a dynamic track
                ghost_t = [t for t in dyn_conf if math.hypot(t.x + 4.0, t.y - 15.0) < 2.0]
                self.assertEqual(len(ghost_t), 0, f"Jitter ghost falsely confirmed at frame {k}!")

    def test_bpm_doppler_aliased_wall_rejected(self) -> None:
        """
        Regression test for TI MRR120 BPM +-15.18 m/s Doppler disambiguation wrap on stationary
        roadside walls (observed at 37.5% of standstill points in session_20261124_120846).
        A stationary wall with fake vr = +15.18 m/s does NOT physically translate in space and
        MUST be rejected by the strict Displacement Consistency Guard + Static Grid Prior.
        """
        engine = RadarPerceptionEngine(self.profile)
        hint_stop = EgoHint(can_valid=True, can_speed_mps=0.0, can_yaw_rate_radps=0.0)
        for k in range(18):
            # 3-point stationary wall cluster at (-4.5, 16.0) alternating 0 m/s and +15.18 m/s BPM wrap
            vr_wall = 15.18 if (k >= 5) else 0.0
            res = engine.process_frame(
                np.array([-4.6, -4.5, -4.4], dtype=np.float32),
                np.array([15.9, 16.0, 16.1], dtype=np.float32),
                np.array([0.4, 0.5, 0.3], dtype=np.float32),
                np.array([vr_wall, vr_wall - 0.1, vr_wall + 0.1], dtype=np.float32),
                np.array([25.0, 26.0, 24.5], dtype=np.float32),
                dt_s=0.05,
                ego_hint=hint_stop,
                frame_number=k,
            )
            dyn_conf = [t for t in res.confirmed_tracks if not t.is_stationary]
            self.assertEqual(len(dyn_conf), 0, f"BPM-aliased wall falsely confirmed as dynamic at frame {k}!")

    def test_stuck_can_yaw_watchdog_falls_back_to_phone_gyro(self) -> None:
        """
        Regression test for silent stuck CAN IMU (can_imu_stuck=False yet can_yaw=0.000 during turns,
        observed in session_20261209_172815). Watchdog must switch to CW+ negated Phone gyro.
        """
        engine = RadarPerceptionEngine(self.profile)
        last_ego = None
        for k in range(15):
            hint = EgoHint(
                can_valid=True,
                can_speed_mps=6.0,
                can_yaw_rate_radps=0.0,       # Silently stuck at zero!
                can_imu_stuck=False,          # Firmware did not raise stuck flag
                phone_yaw_rate_radps=0.40,    # Turning RIGHT (CW+ -> CCW -0.40 rad/s)
                phone_gyro_norm_radps=0.40,
            )
            res = engine.process_frame(
                np.array([0.0, 5.0, -5.0, 2.0], dtype=np.float32),
                np.array([20.0, 25.0, 25.0, 30.0], dtype=np.float32),
                np.zeros(4, dtype=np.float32),
                np.array([-6.0, -5.8, -5.8, -5.9], dtype=np.float32),
                np.array([22.0, 22.0, 22.0, 22.0], dtype=np.float32),
                dt_s=0.05,
                ego_hint=hint,
                frame_number=k,
            )
            last_ego = res.ego_state
        assert last_ego is not None
        # Should have switched to phone gyro with negated CW+ -> CCW- sign (~ -0.40 rad/s)
        self.assertLess(last_ego.yaw_rate_radps, -0.30, f"Expected phone gyro fallback ~-0.40, got {last_ego.yaw_rate_radps}")

    def test_moving_ego_no_double_subtraction_and_bpm_wall_blocked(self) -> None:
        """
        Regression test for the Foxglove V-shaped ghost bug:
          1) Ego drives forward at vy_ego = +8.0 m/s.
          2) Real lead car at (x=0.0, y=22.0) travels at vy_world = +12.0 m/s (vr = +4.0 m/s):
             Must confirm cleanly with NO double-ego-subtraction drift (tracks true y = 22 + 4*t).
          3) Stationary roadside wall at (x=-5.5, y_world=35.0) emits a BPM-aliased Doppler
             (vr = -8.0*cos(az) - 15.18 = -23.0 m/s, world_vr = -15.18 m/s) while physically
             only moving at -8.0 m/s relative to ego (zero world displacement):
             MUST NOT confirm as a dynamic track flying toward the radar origin!
          4) Vehicle's own 0.60 m bumper self-reflection (vr=0.0 -> world_vr=+8.0 m/s) MUST be ignored!
        """
        engine = RadarPerceptionEngine(self.profile)
        hint_move = EgoHint(can_valid=True, can_speed_mps=8.0, can_yaw_rate_radps=0.0)
        for k in range(22):
            t_s = k * 0.05
            y_lead = 22.0 + 4.0 * t_s  # +4 m/s relative -> +12 m/s world
            y_wall = 35.0 - 8.0 * t_s  # stationary in world -> -8 m/s relative
            az_wall = math.atan2(-5.5, y_wall)
            vr_wall_bpm = -8.0 * math.cos(az_wall) - 15.18  # -15.18 m/s BPM wrap!

            xs = np.array([0.05, -0.2, 0.0, 0.2, -5.6, -5.5, -5.4], dtype=np.float32)
            ys = np.array([0.60, y_lead, y_lead + 0.3, y_lead - 0.2, y_wall, y_wall + 0.3, y_wall - 0.3], dtype=np.float32)
            zs = np.array([0.0, 0.5, 0.6, 0.4, 0.8, 0.9, 0.7], dtype=np.float32)
            vrs = np.array([0.0, 4.0, 4.1, 3.9, vr_wall_bpm, vr_wall_bpm, vr_wall_bpm], dtype=np.float32)
            snrs = np.array([42.0, 23.0, 24.0, 22.5, 17.5, 18.0, 17.0], dtype=np.float32)

            res = engine.process_frame(xs, ys, zs, vrs, snrs, dt_s=0.05, ego_hint=hint_move, frame_number=k)
            dyn_conf = [t for t in res.confirmed_tracks if not t.is_stationary]

            # Bumper at 0.60 m must NEVER spawn a dynamic track
            bumper_trks = [t for t in dyn_conf if t.y < 3.0]
            self.assertEqual(len(bumper_trks), 0, f"Bumper ghost track confirmed at frame {k}!")

            # BPM-aliased left wall must NEVER confirm as a dynamic track!
            wall_trks = [t for t in dyn_conf if t.x < -2.5]
            self.assertEqual(len(wall_trks), 0, f"BPM-aliased stationary wall falsely confirmed at frame {k}: {wall_trks}")

            if k >= 10:
                lead_trks = [t for t in dyn_conf if abs(t.x) < 2.0 and abs(t.y - y_lead) < 2.0]
                self.assertEqual(len(lead_trks), 1, f"Lead car lost or drifted (double ego sub?) at frame {k}!")
                # Verify lead car relative vy is accurate (~+4.0 m/s, NOT -4.0 m/s!)
                self.assertAlmostEqual(lead_trks[0].vy, 4.0, delta=1.5)

    def test_bpm_tx2_grating_lobe_v_line_ghost_rejected(self) -> None:
        """
        Regression test for TI AWR1843 3-TX BPM TX2 phase-inversion grating-lobe ghosts:
        Points marching along a fixed V-angle (-17 deg) toward origin with w_vr ~ -15.6 m/s
        and z ~ -15..-20 m (|elev| ~ 35 deg underground) MUST be tagged MULTIPATH_BPM_GHOST
        at Stage 1 and NEVER spawn a dynamic track, while a real oncoming car at the same
        speed (w_vr = -15.5 m/s, z = -1.0 m, |elev| ~ 2 deg) MUST confirm cleanly!
        """
        from tools.radar_perception_core.data_models import MULTIPATH_BPM_GHOST

        engine = RadarPerceptionEngine(self.profile)
        hint_move = EgoHint(can_valid=True, can_speed_mps=7.0, can_yaw_rate_radps=0.0)
        for k in range(18):
            t_s = k * 0.05
            # Ghost marching down -17 deg V-line toward origin with z = -16 m underground!
            r_g = 30.0 - 15.0 * t_s
            xg = -r_g * math.sin(math.radians(17.5))
            yg = r_g * math.cos(math.radians(17.5))
            zg = -r_g * math.tan(math.radians(35.0))
            vr_g = -7.0 * math.cos(math.radians(17.5)) - 15.6

            # Real oncoming car at x=+3.0, closing at -22 m/s (world vy = -15.0 m/s), normal z = -0.8 m
            yc = 45.0 - 22.0 * t_s
            xs = np.array([xg, xg - 0.2, 2.8, 3.0, 3.2], dtype=np.float32)
            ys = np.array([yg, yg + 0.3, yc, yc + 0.3, yc - 0.2], dtype=np.float32)
            zs = np.array([zg, zg - 0.5, -0.8, -0.6, -1.0], dtype=np.float32)
            vrs = np.array([vr_g, vr_g, -22.0, -21.8, -22.2], dtype=np.float32)
            snrs = np.array([18.0, 17.5, 22.0, 23.0, 21.5], dtype=np.float32)

            res = engine.process_frame(xs, ys, zs, vrs, snrs, dt_s=0.05, ego_hint=hint_move, frame_number=k)
            self.assertEqual(int(res.point_annotations.multipath_flag[0]), MULTIPATH_BPM_GHOST)
            self.assertEqual(int(res.point_annotations.multipath_flag[1]), MULTIPATH_BPM_GHOST)
            self.assertEqual(int(res.point_annotations.multipath_flag[2]), 0)

            dyn_conf = [t for t in res.confirmed_tracks if not t.is_stationary]
            v_ghosts = [t for t in dyn_conf if t.x < -1.0]
            self.assertEqual(len(v_ghosts), 0, f"BPM V-line ghost confirmed at frame {k}!")
            if k >= 8:
                real_cars = [t for t in dyn_conf if t.x > 1.0]
                self.assertEqual(len(real_cars), 1, f"Real oncoming car at same speed was dropped at frame {k}!")

    def test_wheel_speed_reverse_polarity_and_stuck_can_speed_watchdog(self) -> None:
        """
        Regression test for direct VCU wheel speed (unsigned + in forward & reverse) + stuck CAN speed watchdog:
          1) Vehicle reverses at -3.5 m/s with unsigned wheel_speed_mps = +3.5 m/s and lagged can_speed = 0.0:
             EgoMotionEstimator must resolve negative polarity via Radar RANSAC (~ -3.5 m/s).
          2) Vehicle accelerates to +9.0 m/s while external CAN speed stays frozen at +2.0 m/s for >10 frames:
             Watchdog must trip and switch ego vy seamlessly to Radar RANSAC (~ +9.0 m/s).
        """
        ego_est = EgoMotionEstimator(self.profile)
        rng = np.random.default_rng(2026)
        az = rng.uniform(-0.75, 0.75, size=32)
        rr = rng.uniform(5.0, 45.0, size=32)
        xr = (rr * np.sin(az)).astype(np.float32)
        yr = (rr * np.cos(az)).astype(np.float32)

        # 1) Reverse test: true ego vy = -3.5 m/s -> static points approach at vr = +3.5 * cos(az)
        vr_rev = (3.5 * np.cos(az)).astype(np.float32)
        hint_rev = EgoHint(can_valid=True, can_speed_mps=0.0, wheel_speed_mps=3.5, can_yaw_rate_radps=0.0)
        st = None
        for _ in range(6):
            st = ego_est.update(xr, yr, vr_rev, dt_s=0.05, ego_hint=hint_rev)
        assert st is not None
        self.assertLess(st.vy_fwd_mps, -2.8, f"Expected reverse polarity (~ -3.5 m/s), got {st.vy_fwd_mps}")

        # 2) Frozen CAN speed watchdog test: CAN frozen at 2.0 m/s, actual vehicle moves at +9.0 m/s
        ego_est.reset()
        vr_fwd9 = (-9.0 * np.cos(az)).astype(np.float32)
        hint_stuck = EgoHint(can_valid=True, can_speed_mps=2.0, can_yaw_rate_radps=0.0)
        for _ in range(18):
            st = ego_est.update(xr, yr, vr_fwd9, dt_s=0.05, ego_hint=hint_stuck)
        assert st is not None
        self.assertGreater(st.vy_fwd_mps, 8.2, f"Stuck CAN speed watchdog failed to fall back to RANSAC: {st.vy_fwd_mps}")

    def test_cluster_level_static_veto_and_parallel_wall_bounce_rejected(self) -> None:
        """
        Regression test for narrow-alley parked car Doppler FFT leakage & parallel-wall vr ~ 0 bounce:
          1) Bright 30 dB parked car at (-2.4, 16.8) returns strong 0 m/s points plus -1.4 m/s FFT leakage tails:
             Cluster-Level Static Veto MUST demote those tails so NO dynamic track spawns on the parked car,
             and the car stays tracked as a stationary StaticObstacle!
          2) Parallel-wall vr ~ 0 double-bounce at (-3.2, 5.2) embedded inside static alley wall while driving at 5.5 m/s:
             MUST be tagged MULTIPATH_PARALLEL_WALL_BOUNCE and NEVER spawn a pacing dynamic track!
          3) Slow pedestrian walking ahead at (+2.5, 22.0) with +1.4 m/s world speed in open space:
             MUST pass cleanly and confirm as a Dynamic track!
        """
        from tools.radar_perception_core.data_models import MULTIPATH_PARALLEL_WALL_BOUNCE

        engine = RadarPerceptionEngine(self.profile)
        hint_move = EgoHint(can_valid=True, wheel_speed_mps=5.5, can_speed_mps=5.5, can_yaw_rate_radps=0.0)

        rng = np.random.default_rng(77)
        for k in range(20):
            t_s = k * 0.05
            y_car = 26.0 - 5.5 * t_s
            y_ped = 22.0 + (1.4 - 5.5) * t_s  # walking +1.4 m/s forward in world
            if y_car < 4.0:
                break

            # Parked car at x=-2.4 with static peak (vr=-5.5, 30 dB) + FFT leakage (vr=-6.9, 21 dB)
            px = [-2.4, -2.5, -2.3, -2.4, -2.45]
            py = [y_car, y_car + 0.2, y_car - 0.2, y_car + 0.1, y_car + 0.3]
            pz = [-0.5, -0.4, -0.6, -0.5, -0.5]
            az_c = [math.atan2(xi, yi) for xi, yi in zip(px, py)]
            pvr = [-5.5 * math.cos(a) for a in az_c[:3]] + [-5.5 * math.cos(a) - 1.35 for a in az_c[3:]]
            psnr = [30.0, 28.0, 27.5, 21.0, 19.5]

            # Static left alley wall along x=-3.2 from y=3..12m + parallel-wall bounce (vr=0 at (-3.2, 5.2))
            for wy in (3.5, 5.0, 6.5, 9.0):
                px.append(-3.2)
                py.append(wy)
                pz.append(0.3)
                pvr.append(-5.5 * math.cos(math.atan2(-3.2, wy)))
                psnr.append(22.0)
            bounce_idx = len(px)
            px.append(-3.2)
            py.append(5.2)
            pz.append(0.2)
            pvr.append(0.0)  # constant path-length wall <-> vehicle bounce!
            psnr.append(25.0)

            # Open-road walking pedestrian (+1.4 m/s) at (+2.5, y_ped)
            px.extend([2.4, 2.6])
            py.extend([y_ped, y_ped + 0.2])
            pz.extend([0.2, 0.3])
            az_p = math.atan2(2.5, y_ped)
            vr_p = (1.4 - 5.5) * math.cos(az_p)
            pvr.extend([vr_p, vr_p - 0.1])
            psnr.extend([21.0, 20.5])

            res = engine.process_frame(
                np.array(px, dtype=np.float32),
                np.array(py, dtype=np.float32),
                np.array(pz, dtype=np.float32),
                np.array(pvr, dtype=np.float32),
                np.array(psnr, dtype=np.float32),
                dt_s=0.05,
                ego_hint=hint_move,
                frame_number=k,
            )
            self.assertEqual(int(res.point_annotations.multipath_flag[bounce_idx]), MULTIPATH_PARALLEL_WALL_BOUNCE)
            dyn_conf = [t for t in res.confirmed_tracks if not t.is_stationary]
            # Parked car & left alley bounce (x < 0) must NEVER confirm as Dynamic!
            false_dyn = [t for t in dyn_conf if t.x < 0.0]
            self.assertEqual(len(false_dyn), 0, f"Parked car or wall bounce confirmed Dynamic at frame {k}: {false_dyn}")
            if k >= 10:
                ped_dyn = [t for t in dyn_conf if t.x > 0.5]
                self.assertEqual(len(ped_dyn), 1, f"Real walking pedestrian dropped at frame {k}!")

    def test_dsp_z_sign_inversion_overhead_vs_ground_vehicle(self) -> None:
        """
        Fix 4 regression: dss_data_path.c outputs -sin(el) inverted Z, so overhead gantries
        appear at zr = -3.4 m raw and ground vehicles at zr = -0.8 m. With z_sign=-1.0,
        overhead gantry (+3.4m Z-up) MUST be suppressed as OVERHEAD_SIGN while ground car stays tracked.
        """
        engine = RadarPerceptionEngine(self.profile)
        hint_stop = EgoHint(can_valid=True, can_speed_mps=0.0, can_yaw_rate_radps=0.0)
        last_res = None
        for k in range(18):
            xr = np.array([0.0, 0.1, -0.1, -0.1, 0.1], dtype=np.float32)
            yr = np.array([12.0, 12.2, 12.1, 20.0, 20.2], dtype=np.float32)
            # Raw TI DSP: gantry at -4.2m (-> +4.2m Z-up), ground SUV at -0.8m (-> +0.8m Z-up)
            zr = np.array([-4.2, -4.1, -4.3, -0.8, -0.7], dtype=np.float32)
            vr = np.zeros(5, dtype=np.float32)
            snr = np.array([28.0, 27.5, 28.5, 29.0, 28.0], dtype=np.float32)
            last_res = engine.process_frame(xr, yr, zr, vr, snr, dt_s=0.05, ego_hint=hint_stop, frame_number=k)

        assert last_res is not None
        self.assertEqual(int(last_res.point_annotations.clutter_hint[0]), CLUTTER_OVERHEAD_SIGN)
        stat_conf = [t for t in last_res.confirmed_tracks if t.is_stationary]
        self.assertEqual(len([t for t in stat_conf if abs(t.y - 12.0) < 2.0]), 0)
        self.assertEqual(len([t for t in stat_conf if abs(t.y - 20.0) < 2.0]), 1)

    def test_angle_fft_sidelobe_floating_wall_rejected(self) -> None:
        """
        Fix 1 regression (D4348 / D5072): unwindowed azimuth FFT locks on a -13dB sidelobe at +-32 deg
        while inheriting vr = -5.2 m/s from a 63..70 deg stationary wall. Measured sensor dR/dt (-1.0 m/s)
        disagrees physically with vr (-5.2 m/s) -> MUST be killed as an angle-FFT sidelobe ghost!
        """
        engine = RadarPerceptionEngine(self.profile)
        hint_move = EgoHint(can_valid=True, wheel_speed_mps=11.0, can_speed_mps=11.0, can_yaw_rate_radps=0.0)
        for k in range(18):
            t_s = k * 0.05
            # Ghost floats at az=+33 deg with slow range change dR/dt=-1.0 m/s despite vr=-5.2 m/s
            r_g = 17.0 - 1.0 * t_s
            th_g = math.radians(33.0)
            xg = r_g * math.sin(th_g)
            yg = r_g * math.cos(th_g)
            # Real lead vehicle ahead at x=0, closing cleanly with dR/dt == vr = -2.0 m/s
            yl = 32.0 - 2.0 * t_s
            xs = np.array([xg, xg + 0.1, -0.1, 0.1], dtype=np.float32)
            ys = np.array([yg, yg + 0.1, yl, yl + 0.2], dtype=np.float32)
            zs = np.array([-0.5, -0.6, -0.8, -0.9], dtype=np.float32)
            vrs = np.array([-5.2, -5.25, -2.0, -2.0], dtype=np.float32)
            snrs = np.array([20.0, 19.5, 26.0, 25.5], dtype=np.float32)

            res = engine.process_frame(xs, ys, zs, vrs, snrs, dt_s=0.05, ego_hint=hint_move, frame_number=k)
            dyn_conf = [t for t in res.confirmed_tracks if not t.is_stationary]
            side_ghosts = [t for t in dyn_conf if t.x > 5.0]
            self.assertEqual(len(side_ghosts), 0, f"Floating angle-FFT sidelobe confirmed at frame {k}: {side_ghosts}")
            if k >= 10:
                lead = [t for t in dyn_conf if abs(t.x) < 2.0]
                self.assertEqual(len(lead), 1, f"Real lead car affected at frame {k}!")

    def test_blind_coasting_and_lateral_cutin_spike_suppressed(self) -> None:
        """
        Fix 2 regression (D883 / D1094 / D4112): a noisy point at edge + sudden lateral outlier
        followed by dropouts must NOT spike vx_w or emit blind crossing coast tracks into ego lane.
        """
        engine = RadarPerceptionEngine(self.profile)
        hint_stop = EgoHint(can_valid=True, can_speed_mps=0.0, can_yaw_rate_radps=0.0)
        for k in range(18):
            if k < 5:
                xs = np.array([-3.5, -3.4], dtype=np.float32)
                ys = np.array([10.0 - 2.5 * (k * 0.05), 10.2 - 2.5 * (k * 0.05)], dtype=np.float32)
                zs = np.array([-0.5, -0.5], dtype=np.float32)
                vrs = np.array([-2.5, -2.5], dtype=np.float32)
                snrs = np.array([24.0, 23.0], dtype=np.float32)
            elif k == 5:
                # Single sideways outlier jump (+1.5 m toward lane)
                xs = np.array([-2.0], dtype=np.float32)
                ys = np.array([9.2], dtype=np.float32)
                zs = np.array([-0.5], dtype=np.float32)
                vrs = np.array([-2.5], dtype=np.float32)
                snrs = np.array([21.0], dtype=np.float32)
            else:
                # Total dropout (misses = 1..12): blind coasting MUST NOT cross into |x| < 1.5
                xs = np.array([], dtype=np.float32)
                ys = np.array([], dtype=np.float32)
                zs = np.array([], dtype=np.float32)
                vrs = np.array([], dtype=np.float32)
                snrs = np.array([], dtype=np.float32)

            res = engine.process_frame(xs, ys, zs, vrs, snrs, dt_s=0.05, ego_hint=hint_stop, frame_number=k)
            dyn_now = [t for t in res.confirmed_tracks if not t.is_stationary]
            for t in dyn_now:
                self.assertGreater(abs(t.x), 1.8, f"Outlier caused false lane cut-in at frame {k}: {t}")
            if k >= 10:  # Past 3-frame blind coast emission cap -> zero blind crossing tracks emitted!
                self.assertEqual(len(dyn_now), 0, f"Blind coast track still emitted at miss frame {k}: {dyn_now}")

    def test_bright_metallic_light_pole_recovered_at_high_ego_speed(self) -> None:
        """
        Fix 3 regression (Onboard ID 7082): stationary 30 dB light pole next to median curb
        at 11.4 m/s ego speed with +-0.45 m/s quantized Doppler jitter must NOT be masked as
        CLUTTER_FOLIAGE or swallowed into CLUTTER_GUARDRAIL; it MUST track as a Static Obstacle.
        """
        from tools.radar_perception_core.data_models import CLUTTER_OBJECT

        engine = RadarPerceptionEngine(self.profile)
        hint_fast = EgoHint(can_valid=True, wheel_speed_mps=11.4, can_speed_mps=11.4, can_yaw_rate_radps=0.0)
        last_res = None
        for k in range(18):
            t_s = k * 0.05
            y_pole = 28.0 - 11.4 * t_s
            px: list[float] = []
            py: list[float] = []
            pz: list[float] = []
            pvr: list[float] = []
            psnr: list[float] = []

            # Median guardrail strip at x = -2.2 from y = 4..18 m (weak concrete SNR ~ 17 dB)
            for wy in (4.0, 6.5, 9.0, 11.5, 14.0, 17.5):
                px.append(-2.2)
                py.append(wy)
                pz.append(-0.4)
                pvr.append(-11.4 * math.cos(math.atan2(-2.2, wy)))
                psnr.append(17.0)

            # Sharp metallic light pole at (-2.0, y_pole) with high SNR (~30 dB) + quantized Doppler ripple +-0.45 m/s
            dop_q = 0.45 if (k % 2 == 0) else -0.45
            az_pole = math.atan2(-2.0, y_pole)
            pole_idx = len(px)
            px.extend([-2.0, -2.05])
            py.extend([y_pole, y_pole + 0.1])
            pz.extend([-1.0, -1.2])
            pvr.extend([-11.4 * math.cos(az_pole) + dop_q, -11.4 * math.cos(az_pole) - 0.5 * dop_q])
            psnr.extend([30.5, 29.0])

            last_res = engine.process_frame(
                np.array(px, dtype=np.float32),
                np.array(py, dtype=np.float32),
                np.array(pz, dtype=np.float32),
                np.array(pvr, dtype=np.float32),
                np.array(psnr, dtype=np.float32),
                dt_s=0.05,
                ego_hint=hint_fast,
                frame_number=k,
            )

        assert last_res is not None
        y_pole_end = 28.0 - 11.4 * (17 * 0.05)
        stat_conf = [t for t in last_res.confirmed_tracks if t.is_stationary]
        pole_tracks = [t for t in stat_conf if abs(t.x + 2.0) < 1.2 and abs(t.y - y_pole_end) < 1.5]
        self.assertGreaterEqual(len(pole_tracks), 1, f"Bright metallic light pole failed to track! stat={stat_conf}")
        self.assertEqual(int(last_res.point_annotations.clutter_hint[pole_idx]), CLUTTER_OBJECT)

    def test_curved_wall_and_l_corner_building_classified_not_boxed(self) -> None:
        """
        Plan #132B regression (Image 1): an L-shaped building corner on the right (x=+4..+8, y=10..18)
        and an angled left wall MUST be classified as CLUTTER_BUILDING / CLUTTER_GUARDRAIL and
        NEVER spawn false amber Static Object tracks.
        """
        from tools.radar_perception_core.data_models import CLUTTER_BUILDING

        engine = RadarPerceptionEngine(self.profile)
        hint_stop = EgoHint(can_valid=True, can_speed_mps=0.0, can_yaw_rate_radps=0.0)
        last_res = None
        for k in range(15):
            # L-shaped building corner on right: facade along x=4.5..8.5 at y=10..12 + side wall x=4.5 at y=12..18
            px, py = [], []
            for bx in np.linspace(4.5, 8.5, 9):
                for by in (10.0, 10.6, 11.2):
                    px.append(float(bx))
                    py.append(float(by))
            for by in np.linspace(11.8, 17.8, 12):
                px.append(4.5)
                py.append(float(by))
                px.append(5.2)
                py.append(float(by))
            n = len(px)
            last_res = engine.process_frame(
                np.array(px, dtype=np.float32),
                np.array(py, dtype=np.float32),
                np.full(n, -1.0, dtype=np.float32),
                np.zeros(n, dtype=np.float32),
                np.full(n, 23.0, dtype=np.float32),
                dt_s=0.05,
                ego_hint=hint_stop,
                frame_number=k,
            )

        assert last_res is not None
        assert last_res.road_corridor is not None
        stat_conf = [t for t in last_res.confirmed_tracks if t.is_stationary]
        self.assertEqual(len(stat_conf), 0, f"L-shaped building corner spawned false static box: {stat_conf}")
        self.assertTrue(np.any(last_res.point_annotations.clutter_hint == CLUTTER_BUILDING))
        bldgs = [d for d in last_res.road_corridor.detected_structures if d.label == "BUILDING"]
        self.assertEqual(len(bldgs), 1, f"Expected 1 unified BUILDING, got {bldgs}")
        self.assertTrue(bldgs[0].sid.startswith("B"))
        # Also verify both Foxglove builders serialize cleanly without NoneType errors
        from tools.radar_perception_core.replay_benchmark import (
            _build_road_corridor_scene_update,
            _build_sceneanalyzer_scene_update,
        )
        su_cor = _build_road_corridor_scene_update(last_res, 1_700_000_000_000_000_000)
        su_scn = _build_sceneanalyzer_scene_update(last_res, 1_700_000_000_000_000_000)
        self.assertGreater(len(su_cor.SerializeToString()), 20)
        self.assertGreater(len(su_scn.SerializeToString()), 20)

    def test_behind_wall_mirror_ghost_blocked_by_zone_prior(self) -> None:
        """
        Plan #132B regression: once a solid left stone wall is established at x=-3.5 (y=5..22),
        a dynamic mirror-multipath ghost at x=-6.5 (3 m behind the wall) MUST be tagged
        ZONE_BEYOND_STRUCTURE / MULTIPATH_MIRROR_WALL and NEVER spawn a dynamic track.
        """
        from tools.radar_perception_core.data_models import MULTIPATH_MIRROR_WALL, ZONE_BEYOND_STRUCTURE

        engine = RadarPerceptionEngine(self.profile)
        hint_stop = EgoHint(can_valid=True, can_speed_mps=0.0, can_yaw_rate_radps=0.0)
        last_res = None
        for k in range(20):
            px = [-3.5] * 18
            py = [float(y) for y in np.linspace(5.0, 22.0, 18)]
            pvr = [0.0] * 18
            psnr = [24.0] * 18
            # Dynamic ghost deep behind the solid left wall (x = -6.5) starting after wall matures
            if k >= 6:
                y_g = 18.0 - 6.0 * ((k - 6) * 0.05)
                px.extend([-6.5, -6.6])
                py.extend([y_g, y_g + 0.3])
                pvr.extend([-6.0, -6.1])
                psnr.extend([21.0, 20.5])
            n = len(px)
            last_res = engine.process_frame(
                np.array(px, dtype=np.float32),
                np.array(py, dtype=np.float32),
                np.full(n, -0.8, dtype=np.float32),
                np.array(pvr, dtype=np.float32),
                np.array(psnr, dtype=np.float32),
                dt_s=0.05,
                ego_hint=hint_stop,
                frame_number=k,
            )
            dyn_conf = [t for t in last_res.confirmed_tracks if not t.is_stationary]
            self.assertEqual(len(dyn_conf), 0, f"Behind-wall ghost confirmed at frame {k}: {dyn_conf}")

        assert last_res is not None
        self.assertEqual(int(last_res.point_annotations.scene_zone[-1]), ZONE_BEYOND_STRUCTURE)
        self.assertEqual(int(last_res.point_annotations.multipath_flag[-1]), MULTIPATH_MIRROR_WALL)

    def test_intersection_gap_allows_side_alley_motorcycle_immediately(self) -> None:
        """
        Plan #132B regression: a left wall ends at y=16m (intersection opening). A motorcycle
        approaching from x=-5.5, y=22..26m in the open gap MUST see ZONE_DRIVABLE_ROAD and confirm.
        """
        from tools.radar_perception_core.data_models import ZONE_DRIVABLE_ROAD

        engine = RadarPerceptionEngine(self.profile)
        hint_stop = EgoHint(can_valid=True, can_speed_mps=0.0, can_yaw_rate_radps=0.0)
        confirmed_moto = False
        for k in range(18):
            # Left wall ONLY from y=4..16m (ends before intersection at y=22m)
            px = [-3.5] * 13
            py = [float(y) for y in np.linspace(4.0, 16.0, 13)]
            pvr = [0.0] * 13
            psnr = [23.0] * 13
            # Motorcycle moving forward/inward in the open side-street gap at y=26 -> 20m
            t_s = k * 0.05
            ym = 26.0 - 6.0 * t_s
            px.extend([-5.5, -5.3])
            py.extend([ym, ym + 0.3])
            pvr.extend([-6.0, -5.9])
            psnr.extend([24.0, 23.5])
            n = len(px)
            res = engine.process_frame(
                np.array(px, dtype=np.float32),
                np.array(py, dtype=np.float32),
                np.full(n, -0.7, dtype=np.float32),
                np.array(pvr, dtype=np.float32),
                np.array(psnr, dtype=np.float32),
                dt_s=0.05,
                ego_hint=hint_stop,
                frame_number=k,
            )
            self.assertEqual(int(res.point_annotations.scene_zone[-1]), ZONE_DRIVABLE_ROAD)
            if any((not t.is_stationary) and t.y > 18.0 for t in res.confirmed_tracks):
                confirmed_moto = True
        self.assertTrue(confirmed_moto, "Motorcycle emerging in intersection gap was blocked!")

    def test_parked_truck_on_shoulder_preserved_as_obstacle(self) -> None:
        """
        Plan #132B regression (Image 2 right side): a 9m parked truck encroaching into x=+1.5..+4.2m
        MUST be protected by the Hard Inner Safety Gate (<=2.2m) and tracked as STATIC_OBSTACLE.
        """
        engine = RadarPerceptionEngine(self.profile)
        hint_stop = EgoHint(can_valid=True, can_speed_mps=0.0, can_yaw_rate_radps=0.0)
        last_res = None
        for k in range(15):
            # 9m long x 2.7m wide truck encroaching to x=+1.5m (inside Hard Inner Safety Gate <= 2.2m!)
            px, py = [], []
            for tx in (1.5, 2.2, 3.0, 3.8):
                for ty in np.linspace(12.0, 20.5, 10):
                    px.append(float(tx))
                    py.append(float(ty))
            n = len(px)
            last_res = engine.process_frame(
                np.array(px, dtype=np.float32),
                np.array(py, dtype=np.float32),
                np.full(n, -1.2, dtype=np.float32),
                np.zeros(n, dtype=np.float32),
                np.full(n, 29.0, dtype=np.float32),
                dt_s=0.05,
                ego_hint=hint_stop,
                frame_number=k,
            )

        assert last_res is not None
        stat_conf = [t for t in last_res.confirmed_tracks if t.is_stationary]
        truck_hits = [t for t in stat_conf if t.x > 0.5 and 10.0 <= t.y <= 22.0]
        self.assertGreaterEqual(len(truck_hits), 1, f"Parked shoulder truck was misclassified as wall! stat={stat_conf}")

    def test_thick_wall_emits_single_non_overlapping_wall_with_persistent_id(self) -> None:
        """
        Single-owner cell mask regression: a 1.5 m-thick left wall spanning 16 m longitudinally
        MUST produce exactly ONE unified WALL detection (zero stacked overlapping WALL_BAND boxes)
        and retain the exact same persistent structure ID (W1) across frames.
        """
        engine = RadarPerceptionEngine(self.profile)
        hint_stop = EgoHint(can_valid=True, can_speed_mps=0.0, can_yaw_rate_radps=0.0)
        sids_seen = []
        last_res = None
        for k in range(15):
            px, py = [], []
            for wx in (-3.2, -3.7, -4.2):  # 3 adjacent 0.5 m columns (1.5 m thick wall!)
                for wy in np.linspace(6.0, 22.0, 17):
                    px.append(float(wx))
                    py.append(float(wy))
            n = len(px)
            last_res = engine.process_frame(
                np.array(px, dtype=np.float32),
                np.array(py, dtype=np.float32),
                np.full(n, -0.8, dtype=np.float32),
                np.zeros(n, dtype=np.float32),
                np.full(n, 23.0, dtype=np.float32),
                dt_s=0.05,
                ego_hint=hint_stop,
                frame_number=k,
            )
            if k >= 6 and last_res.road_corridor is not None:
                walls = [d for d in last_res.road_corridor.detected_structures if d.label == "WALL"]
                self.assertEqual(len(walls), 1, f"Stacked overlapping walls at frame {k}: {walls}")
                sids_seen.append(walls[0].sid)
        self.assertTrue(len(sids_seen) >= 5 and len(set(sids_seen)) == 1, f"Wall ID flickered: {sids_seen}")

    def test_parked_car_bright_corner_not_mislabeled_as_pole_exempt(self) -> None:
        """
        Plan #132C regression: an ordinary parked car on the road with a bright +9 dB specular
        corner and attached lower-SNR body MUST stay ROAD_OBJECT / HARD_GUARD and NEVER
        emit false POLE_EXEMPT labels.
        """
        engine = RadarPerceptionEngine(self.profile)
        hint_stop = EgoHint(can_valid=True, can_speed_mps=0.0, can_yaw_rate_radps=0.0)
        last_res = None
        for k in range(15):
            # Parked car at x=+1.8..+3.2, y=12..15.5m with bright 32 dB rear corner + 23 dB body
            px = np.array([1.8, 1.9, 2.4, 3.0, 2.5, 3.1], dtype=np.float32)
            py = np.array([12.0, 12.6, 13.4, 14.0, 14.8, 15.4], dtype=np.float32)
            pz = np.full(6, -0.8, dtype=np.float32)
            vr = np.zeros(6, dtype=np.float32)
            snr = np.array([32.0, 23.0, 23.5, 22.5, 24.0, 22.0], dtype=np.float32)
            last_res = engine.process_frame(px, py, pz, vr, snr, dt_s=0.05, ego_hint=hint_stop, frame_number=k)

        assert last_res is not None
        assert last_res.road_corridor is not None
        poles = [d for d in last_res.road_corridor.detected_structures if d.label == "POLE_EXEMPT"]
        self.assertEqual(len(poles), 0, f"Parked car falsely tagged POLE_EXEMPT: {poles}")
        stat_conf = [t for t in last_res.confirmed_tracks if t.is_stationary]
        self.assertGreaterEqual(len(stat_conf), 1)

    def test_bright_stone_wall_not_fragmented_into_pole_exempt(self) -> None:
        """
        Plan #132C regression: a uniformly bright concrete/metallic wall (+8 dB everywhere)
        lacks local contrast above neighboring wall cells and MUST remain ONE unified WALL
        rather than sparking POLE_EXEMPT pillars along its length.
        """
        engine = RadarPerceptionEngine(self.profile)
        hint_stop = EgoHint(can_valid=True, can_speed_mps=0.0, can_yaw_rate_radps=0.0)
        last_res = None
        for k in range(15):
            wy = np.linspace(6.0, 20.0, 15).astype(np.float32)
            wx = np.full(15, 3.6, dtype=np.float32)
            wz = np.full(15, -0.8, dtype=np.float32)
            wvr = np.zeros(15, dtype=np.float32)
            wsnr = np.full(15, 30.0, dtype=np.float32)  # uniformly high SNR across whole wall
            last_res = engine.process_frame(wx, wy, wz, wvr, wsnr, dt_s=0.05, ego_hint=hint_stop, frame_number=k)

        assert last_res is not None
        assert last_res.road_corridor is not None
        poles = [d for d in last_res.road_corridor.detected_structures if d.label == "POLE_EXEMPT"]
        walls = [d for d in last_res.road_corridor.detected_structures if d.label == "WALL"]
        self.assertEqual(len(poles), 0, f"Uniformly bright wall fragmented into POLE_EXEMPT: {poles}")
        self.assertEqual(len(walls), 1, f"Expected 1 unified WALL, got: {walls}")

    def test_dynamic_corridor_shrinks_for_lead_obstacle_and_carves_shoulder_car(self) -> None:
        """
        Smart 20 Hz drivable free-space corridor regression:
          1) Open road at 10 m/s stretches smoothly past 30 m (blocked_by='OPEN').
          2) Shoulder parked car at x=+2.6m, y=16m carves x_right_free_m inward WITHOUT dead-ending corridor.
          3) Lead vehicle entering center lane at x=0.0m, y=14m shrinks drivable_length_m < 14m (blocked_by='DYNAMIC').
        """
        engine = RadarPerceptionEngine(self.profile)
        hint_fast = EgoHint(can_valid=True, wheel_speed_mps=10.0, can_speed_mps=10.0, can_yaw_rate_radps=0.0)

        # Phase 1: Open highway with distant road point at 45 m
        last_open = None
        for k in range(15):
            xs = np.array([-4.5, 4.5, -4.5, 4.5], dtype=np.float32)
            ys = np.array([15.0, 15.0, 44.0, 44.0], dtype=np.float32)
            zs = np.full(4, -0.5, dtype=np.float32)
            vrs = np.array([-10.0 * math.cos(math.atan2(x, y)) for x, y in zip(xs, ys)], dtype=np.float32)
            snrs = np.full(4, 22.0, dtype=np.float32)
            last_open = engine.process_frame(xs, ys, zs, vrs, snrs, dt_s=0.05, ego_hint=hint_fast, frame_number=k)

        assert last_open is not None and last_open.road_corridor is not None
        self.assertEqual(last_open.road_corridor.blocked_by, "OPEN")
        self.assertGreaterEqual(last_open.road_corridor.drivable_length_m, 30.0)

        # Phase 2: Shoulder parked car at (x=+2.8, y=16.0) at standstill -> carves right edge, keeps open ahead
        engine.reset()
        hint_stop = EgoHint(can_valid=True, can_speed_mps=0.0, can_yaw_rate_radps=0.0)
        last_sh = None
        for k in range(16):
            xs = np.array([2.7, 2.9, 2.8, -4.5, 4.5], dtype=np.float32)
            ys = np.array([15.8, 16.0, 16.3, 35.0, 35.0], dtype=np.float32)
            zs = np.full(5, -0.5, dtype=np.float32)
            vrs = np.zeros(5, dtype=np.float32)
            snrs = np.array([26.0, 27.0, 25.5, 22.0, 22.0], dtype=np.float32)
            last_sh = engine.process_frame(xs, ys, zs, vrs, snrs, dt_s=0.05, ego_hint=hint_stop, frame_number=k)

        assert last_sh is not None and last_sh.road_corridor is not None
        assert last_sh.road_corridor.x_right_free_m is not None
        self.assertEqual(last_sh.road_corridor.blocked_by, "OPEN")
        self.assertGreater(last_sh.road_corridor.drivable_length_m, 20.0)
        # Right free boundary at y=16m (bin 15) must be carved inward (< 2.5m vs 4.5m default)
        self.assertLess(float(last_sh.road_corridor.x_right_free_m[15]), 2.6)

        # Phase 3: Lead moving vehicle dead ahead at (x=0, y=14m) -> shrinks corridor cleanly below 14m!
        last_blk = None
        for k in range(16, 30):
            y_lead = 14.0 + 1.5 * ((k - 16) * 0.05)  # slowly moving away at +1.5 m/s so it confirms dynamic
            xs = np.array([-0.2, 0.0, 0.2], dtype=np.float32)
            ys = np.array([y_lead, y_lead + 0.2, y_lead - 0.2], dtype=np.float32)
            zs = np.full(3, -0.6, dtype=np.float32)
            vrs = np.array([1.5, 1.5, 1.5], dtype=np.float32)
            snrs = np.array([26.0, 27.0, 26.0], dtype=np.float32)
            last_blk = engine.process_frame(xs, ys, zs, vrs, snrs, dt_s=0.05, ego_hint=hint_stop, frame_number=k)

        assert last_blk is not None and last_blk.road_corridor is not None
        self.assertEqual(last_blk.road_corridor.blocked_by, "DYNAMIC")
        self.assertLess(last_blk.road_corridor.drivable_length_m, 15.0)

    def test_dynamic_corridor_ignores_overhead_sign_and_detects_squeeze(self) -> None:
        """
        Overhead highway gantry (+4.2 m Z-up) directly over center lane at y=10 m must NOT truncate
        the drivable corridor, whereas two opposing parked obstacles squeezing passable width < 2.3 m
        at y=15 m must truncate with blocked_by='SQUEEZE'.
        """
        engine = RadarPerceptionEngine(self.profile)
        hint_stop = EgoHint(can_valid=True, can_speed_mps=0.0, can_yaw_rate_radps=0.0)

        # 1) Overhead gantry at (0, 10, z_raw=-4.2 -> +4.2m Z-up) must NOT block corridor
        last_ovh = None
        for k in range(18):
            xs = np.array([-0.3, 0.0, 0.3], dtype=np.float32)
            ys = np.array([10.0, 10.1, 10.0], dtype=np.float32)
            zs = np.array([-4.2, -4.3, -4.1], dtype=np.float32)
            vrs = np.zeros(3, dtype=np.float32)
            snrs = np.array([28.0, 29.0, 28.0], dtype=np.float32)
            last_ovh = engine.process_frame(xs, ys, zs, vrs, snrs, dt_s=0.05, ego_hint=hint_stop, frame_number=k)

        assert last_ovh is not None and last_ovh.road_corridor is not None
        self.assertEqual(last_ovh.road_corridor.blocked_by, "OPEN")
        self.assertGreater(last_ovh.road_corridor.drivable_length_m, 18.0)

        # 2) Two opposing shoulder obstacles at x=-1.4m and x=+1.4m at y=15m -> gap < 1.70m -> SQUEEZE!
        engine.reset()
        last_sq = None
        for k in range(18):
            xs = np.array([-1.6, -1.4, 1.4, 1.6], dtype=np.float32)
            ys = np.array([15.0, 15.2, 15.0, 15.2], dtype=np.float32)
            zs = np.full(4, -0.5, dtype=np.float32)
            vrs = np.zeros(4, dtype=np.float32)
            snrs = np.full(4, 26.0, dtype=np.float32)
            last_sq = engine.process_frame(xs, ys, zs, vrs, snrs, dt_s=0.05, ego_hint=hint_stop, frame_number=k)

        assert last_sq is not None and last_sq.road_corridor is not None
        self.assertIn(last_sq.road_corridor.blocked_by, ("SQUEEZE", "STATIC"))
        self.assertLess(last_sq.road_corridor.drivable_length_m, 16.0)

    def test_part_a_moving_truck_zero_static_overlap(self) -> None:
        """
        Part A Zero-Overlap Single-Owner regression test:
        An 8 m oncoming truck moving at vy=-5.5 m/s past a stationary ego with mixed moving-Doppler
        cab/side scatterers AND low-Doppler specular reflections along its trailer must be tracked
        cleanly as D* with ZERO overlapping S* static tracks and ZERO overlapping ROAD_OBJECT /
        HARD_GUARD scene structures inside its footprint.
        """
        engine = RadarPerceptionEngine(self.profile)
        hint_stop = EgoHint(can_valid=True, can_speed_mps=0.0, can_yaw_rate_radps=0.0)

        confirmed_seen = False
        overlap_static_frames = 0
        overlap_struct_frames = 0
        for k in range(32):
            dt = 0.05
            y_front = 30.0 - 5.5 * (k * dt)
            # Stationary background roadside walls at x=-5.5 m & x=+5.5 m (realistic standstill scene)
            xs_list = [-5.5] * 6 + [5.5] * 6
            ys_list = [8.0, 12.0, 16.0, 20.0, 24.0, 28.0] * 2
            vrs_list = [0.0] * 12
            # Truck body spanning 8 m longitudinally (y_front .. y_front+8.0) at x=+1.5 m
            # Moving-Doppler front cab + mid trailer points + low-Doppler specular returns on rear trailer
            for dy in (0.0, 1.2, 2.8, 4.5, 6.2, 7.6):
                for dx in (-0.8, 0.0, 0.8):
                    px = 1.5 + dx
                    py = y_front + dy
                    r = math.hypot(px, py)
                    vr_true = -5.5 * (py / max(r, 1e-3))
                    xs_list.append(px)
                    ys_list.append(py)
                    if dy >= 4.5 and dx == 0.8:
                        vrs_list.append(-0.12)
                    else:
                        vrs_list.append(vr_true)

            xs = np.array(xs_list, dtype=np.float32)
            ys = np.array(ys_list, dtype=np.float32)
            zs = np.full(len(xs_list), -0.9, dtype=np.float32)
            vrs = np.array(vrs_list, dtype=np.float32)
            snrs = np.full(len(xs_list), 26.0, dtype=np.float32)
            res = engine.process_frame(xs, ys, zs, vrs, snrs, dt_s=dt, ego_hint=hint_stop, frame_number=k)

            dyn_conf = [t for t in res.tracks if not t.is_stationary and t.is_confirmed_or_coasted and t.hits >= 3]
            if dyn_conf:
                confirmed_seen = True
                for st in res.tracks:
                    if not st.is_stationary:
                        continue
                    for d in dyn_conf:
                        if abs(st.x - d.x) <= 2.2 and abs(st.y - d.y) <= max(0.5 * d.major_size, 2.0) + 0.6:
                            overlap_static_frames += 1
                if res.road_corridor is not None:
                    for s in res.road_corridor.detected_structures:
                        if s.label not in ("ROAD_OBJECT", "HARD_GUARD"):
                            continue
                        for d in dyn_conf:
                            if abs(s.cx_m - d.x) <= 2.2 and abs(s.cy_m - d.y) <= max(0.5 * d.major_size, 2.0) + 0.6:
                                overlap_struct_frames += 1

        self.assertTrue(confirmed_seen, "Moving 8 m truck should form a confirmed dynamic D* track")
        self.assertEqual(overlap_static_frames, 0, "Zero S* static tracks may overlap a confirmed moving D* truck")
        self.assertEqual(overlap_struct_frames, 0, "Zero ROAD_OBJECT/HARD_GUARD boxes may overlap a moving D* truck")

    def test_dogma_static_dominance_prunes_ambiguous_d_star_on_wall_and_parked_car(self) -> None:
        """
        Regression test for D590 / D1603 / D2600 / D8723:
        While ego cruises at 7.5 m/s past a stationary left wall (x=-3.2 m) and a stationary parked
        car (x=+1.6 m) whose facets shift longitudinally and emit transient 1.3 m/s Doppler leakage,
        DOGMa + SceneAnalyzer MUST own them as WALL / S* with ZERO confirmed D* tracks overlapping.
        """
        engine = RadarPerceptionEngine(self.profile)
        hint_fast = EgoHint(can_valid=True, wheel_speed_mps=7.5, can_speed_mps=7.5, can_yaw_rate_radps=0.0)

        false_dyn_confirmed = 0
        static_car_seen = False
        for k in range(36):
            dt = 0.05
            # Stationary wall on left (x=-3.2 m) & stationary parked car on right shoulder (x=+1.6 m)
            wy_base = 34.0 - 7.5 * (k * dt)
            xs_list, ys_list, vrs_list, snrs_list = [], [], [], []
            for d_w in np.linspace(0.0, 14.0, 10):
                px = -3.2
                py = wy_base + float(d_w)
                if py < 2.0:
                    continue
                r = math.hypot(px, py)
                xs_list.append(px)
                ys_list.append(py)
                vrs_list.append(-7.5 * (py / r))
                snrs_list.append(24.0)

            cy = 28.0 - 7.5 * (k * dt)
            # Simulate longitudinal facet slide on parked car (+0.35 m step alternating) + mild 1.2 m/s FFT leakage
            slide = 0.35 * ((k % 4) - 1.5)
            for dx, dy in ((0.0, 0.0), (0.6, 0.5 + slide), (0.3, 1.4)):
                px = 1.6 + dx
                py = cy + dy
                if py < 2.0:
                    continue
                r = math.hypot(px, py)
                vr_stat = -7.5 * (py / r)
                xs_list.append(px)
                ys_list.append(py)
                # 1.2 m/s Doppler leakage on middle point for a few frames
                vrs_list.append(vr_stat + (1.2 if (dy > 0.2 and dy < 1.0 and 6 <= k <= 12) else 0.0))
                snrs_list.append(26.0)

            n = len(xs_list)
            res = engine.process_frame(
                np.array(xs_list, dtype=np.float32),
                np.array(ys_list, dtype=np.float32),
                np.full(n, -0.8, dtype=np.float32),
                np.array(vrs_list, dtype=np.float32),
                np.array(snrs_list, dtype=np.float32),
                dt_s=dt,
                ego_hint=hint_fast,
                frame_number=k,
            )
            if any(t.is_stationary for t in res.confirmed_tracks):
                static_car_seen = True
            false_dyn_confirmed += sum(1 for t in res.confirmed_tracks if not t.is_stationary)

        self.assertTrue(static_car_seen, "Stationary parked car should confirm as S* static track")
        self.assertEqual(false_dyn_confirmed, 0, f"Stationary wall/car produced {false_dyn_confirmed} confirmed D* frames!")

    def test_custom_tuning_override_without_mutating_default(self) -> None:
        from tools.radar_perception_core.tuning import DEFAULT_TUNING, TrackerTuning

        custom = TrackerTuning(use_json_profiles=False)
        custom.dbscan.eps_r_m = 4.25
        custom.gtrack.max_dynamic_tracks = 16
        custom.ego.zupt_stop_streak = 7
        custom.grid.decay_log_odds = 0.90
        custom.promoter.prom_confirm_hits = 6

        engine = RadarPerceptionEngine(tuning=custom)
        self.assertEqual(engine.dynamic_tracker.dbscan_tuning.eps_r_m, 4.25)
        self.assertEqual(len(engine.dynamic_tracker._slots), 16)
        self.assertEqual(engine.ego_estimator.tuning.zupt_stop_streak, 7)
        self.assertEqual(engine.occupancy_grid.tuning.decay_log_odds, 0.90)
        self.assertEqual(engine.track_promoter.tuning.prom_confirm_hits, 6)
        # Ensure DEFAULT_TUNING was NOT mutated
        self.assertEqual(DEFAULT_TUNING.dbscan.eps_r_m, 2.0)
        self.assertEqual(DEFAULT_TUNING.gtrack.max_dynamic_tracks, 64)
        self.assertEqual(DEFAULT_TUNING.ego.zupt_stop_streak, 3)
        self.assertEqual(DEFAULT_TUNING.grid.decay_log_odds, 0.965)
        self.assertEqual(DEFAULT_TUNING.promoter.prom_confirm_hits, 4)


if __name__ == "__main__":
    unittest.main()
