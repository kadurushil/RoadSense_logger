"""
Automated unit, projection-parity, and synthetic parameter-recovery tests for
tools/radar_characterization (Plan #131, Phase 1).

Runs with either `python -m unittest discover -s tools/radar_characterization/tests -v`
or `pytest tools/radar_characterization/tests/ -v`.
"""

from __future__ import annotations

import json
import math
import os
import struct
import sys
import tempfile
import unittest

import numpy as np

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from tools.radar_characterization.analyzers import (
    analyze_clutter_zoo,
    analyze_ego_motion_and_residuals,
    analyze_multipath_signatures,
    analyze_rcs_and_antenna_pattern,
    analyze_standstill_jitter,
    analyze_z_trust_vs_range,
    audit_onboard_tlv3_failures,
)
from tools.radar_characterization.profile_builder import build_radar_sensor_profile
from tools.radar_characterization.projection import (
    CameraCalib,
    compute_reliable_camera_fov_mask,
    project_radar_points_to_image,
)
from tools.radar_characterization.report_generator import generate_characterization_reports
from tools.radar_characterization.session_reader import (
    POINT_DTYPE,
    TI_MAGIC,
    TRACK_DTYPE,
    AlignedSession,
    RadarFrameRecord,
    VisionFrameRecord,
    VisionTrackRecord,
    decode_ti_packet,
)
from tools.radar_characterization.vision_radar_profiler import profile_vision_matched_sessions


def _build_synthetic_ti_packet(frame_num: int = 42, q_fmt: int = 7) -> bytes:
    """Packs synthetic TLV 1 (12B), TLV 3 (28B), TLV 5 (56B), and TLV 7 (12B) packet."""
    scale = 1 << q_fmt
    # TLV 1: 2 points
    p1 = struct.pack("<hHhhhBB", int(-5.0 * scale), 5120, int(1.5 * scale), int(20.0 * scale), int(0.5 * scale), 3, 1)
    p2 = struct.pack("<hHhhhBB", int(0.0 * scale), 2560, int(-2.0 * scale), int(15.0 * scale), int(-0.25 * scale), 0, 0)
    tlv1_val = struct.pack("<HH", 2, q_fmt) + p1 + p2
    tlv1 = struct.pack("<II", 1, len(tlv1_val)) + tlv1_val

    # TLV 3: 1 confirmed track (28B)
    t1 = struct.pack(
        "<hhhhhhhHHHhBBBBH",
        int(1.5 * scale),
        int(20.0 * scale),
        int(0.0 * scale),
        int(-5.0 * scale),
        int(2.0 * scale),
        int(1.0 * scale),
        900,  # 90.0 deg
        101,
        3,  # Confirmed
        3,
        400,  # 4.00 s TTI
        1,
        0,
        1,
        88,
        0,
    )
    tlv3_val = struct.pack("<HH", 1, q_fmt) + t1
    tlv3 = struct.pack("<II", 3, len(tlv3_val)) + tlv3_val

    # TLV 5: CAN inputs (56B) - 36 km/h = 10.0 m/s, yawRate = 0.05 rad/s, valid = 1
    tlv5_val = struct.pack(
        "<11fIBBbBBB2s",
        36.0,
        0.05,
        0.0,
        0.0,
        0.2,
        0.0,
        0.2,
        0.0,
        15.0,
        0.0,
        0.0,
        123456,
        1,
        0,
        0,
        1,
        0,
        25,
        b"\x00\x00",
    )
    tlv5 = struct.pack("<II", 5, len(tlv5_val)) + tlv5_val

    # TLV 7: Version info (12B) -> DSS 1.2.3, MSS 2.0.1, TRK 3.4.5
    tlv7_val = struct.pack(
        "<III",
        (1 << 24) | (2 << 16) | (3 << 8),
        (2 << 24) | (0 << 16) | (1 << 8),
        (3 << 24) | (4 << 16) | (5 << 8),
    )
    tlv7 = struct.pack("<II", 7, len(tlv7_val)) + tlv7_val

    body = tlv1 + tlv3 + tlv5 + tlv7
    total_len = 40 + len(body)
    hdr = TI_MAGIC + struct.pack("<IIIIIIII", 0x03050000, total_len, 0xA1843, frame_num, 999999, 2, 4, 0)
    return hdr + body


class TestRadarCharacterization(unittest.TestCase):
    def test_decode_ti_packet_parity(self) -> None:
        pkt = _build_synthetic_ti_packet(frame_num=77, q_fmt=7)
        rec, ver = decode_ti_packet(pkt, mono_ns=1_000_000_000, wall_ms=1700000000000)
        self.assertIsNotNone(rec)
        assert rec is not None
        self.assertEqual(rec.frame_number, 77)
        self.assertEqual(len(rec.points), 2)
        self.assertAlmostEqual(float(rec.points["x"][0]), 1.5, places=3)
        self.assertAlmostEqual(float(rec.points["y"][0]), 20.0, places=3)
        self.assertAlmostEqual(float(rec.points["doppler"][0]), -5.0, places=3)
        self.assertAlmostEqual(float(rec.points["snr_db"][0]), (5120.0 / 512.0) * 6.0206, places=3)
        self.assertEqual(int(rec.points["cluster_id"][0]), 3)
        self.assertEqual(int(rec.points["is_outlier"][0]), 1)

        self.assertEqual(len(rec.tracks), 1)
        self.assertEqual(int(rec.tracks["tid"][0]), 101)
        self.assertAlmostEqual(float(rec.tracks["vy"][0]), -5.0, places=3)
        self.assertAlmostEqual(float(rec.tracks["orientation_deg"][0]), 90.0, places=2)

        self.assertTrue(rec.can_valid)
        self.assertAlmostEqual(rec.can_speed_mps, 10.0, places=4)
        self.assertAlmostEqual(rec.can_yaw_rate_radps, 0.05, places=4)
        self.assertEqual(ver, ("1.2.3", "2.0.1", "3.4.5"))

    def test_projection_parity_with_spatial_projection_engine(self) -> None:
        calib = CameraCalib(
            lateral_offset_m=0.0,
            setback_m=0.30,
            height_offset_m=0.50,
            radar_height_m=0.95,
            pitch_deg=0.0,
            yaw_deg=0.0,
            roll_deg=0.0,
            width=1280,
            height=720,
            fx=900.0,
            fy=900.0,
            cx=640.0,
            cy=360.0,
            hfov_deg=70.0,
        )
        # Point at (x=0, y=10.3, h=0.50 above radar == camera height) -> exact optical center (640, 360)
        u, v, d, ok = project_radar_points_to_image(np.array([0.0, 2.0]), np.array([10.3, 10.3]), 0.50, calib)
        self.assertTrue(bool(ok[0]))
        self.assertAlmostEqual(float(u[0]), 640.0, places=4)
        self.assertAlmostEqual(float(v[0]), 360.0, places=4)
        self.assertAlmostEqual(float(d[0]), 10.0, places=4)
        # Point 2 m to the right at zCam = 10 m -> u = 640 + 900 * (2/10) = 820
        self.assertAlmostEqual(float(u[1]), 820.0, places=4)

        # Reliable HFOV check: half_hfov = 35 - 4 = 31 deg; atan2(10, 10) = 45 deg -> outside
        fov_mask = compute_reliable_camera_fov_mask(np.array([0.0, 10.0]), np.array([15.0, 10.0]), calib)
        self.assertTrue(bool(fov_mask[0]))
        self.assertFalse(bool(fov_mask[1]))

    def test_synthetic_parameter_recovery_and_vision_matching(self) -> None:
        rng = np.random.default_rng(7)
        calib = CameraCalib(pitch_deg=0.0, setback_m=0.0, height_offset_m=0.5, radar_height_m=0.95, fx=900.0, fy=900.0)

        frames = []
        v_frames = []
        # 40 standstill frames + 30 moving frames
        for f_idx in range(70):
            is_ss = f_idx < 40
            v_ego = 0.0 if is_ss else 10.0

            # Build points across ranges 8..65 m (keep 22..28 m clear for clean Car A / Truck B row test)
            n_bg = 60
            r_vals = np.concatenate([rng.uniform(8.0, 21.0, size=25), rng.uniform(29.0, 65.0, size=35)])
            az_deg = rng.uniform(-55.0, 55.0, size=n_bg)
            az_rad = np.radians(az_deg)
            x_bg = r_vals * np.sin(az_rad)
            y_bg = r_vals * np.cos(az_rad)
            z_bg = rng.normal(0.0, 0.20 + 0.10 * r_vals)
            # Known standstill jitter sigma = 0.12 m/s
            vr_bg = -v_ego * np.cos(az_rad) + rng.normal(0.0, 0.12, size=n_bg)
            snr_bg = 70.0 - 40.0 * np.log10(r_vals) - 12.0 * (az_rad ** 2) + rng.normal(0.0, 1.0, size=n_bg)

            # Add 4 persistent static reflectors for standstill cell jitter tracking
            sx = np.array([0.0, 3.0, -4.0, 1.5]) + rng.normal(0.0, 0.06, size=4)
            sy = np.array([12.0, 18.0, 22.0, 30.0]) + rng.normal(0.0, 0.08, size=4)
            sz = np.zeros(4)
            sr = np.hypot(sx, sy)
            saz = np.arctan2(sx, sy)
            svr = -v_ego * np.cos(saz) + rng.normal(0.0, 0.11, size=4)
            ssnr = 72.0 - 40.0 * np.log10(sr) - 12.0 * (saz ** 2) + rng.normal(0.0, 0.8, size=4)

            # Add 2 Vision-confirmed objects at SAME 2m Y-row (y=25m) to test row-filter collision & Z-shattering
            # Car A at x=-1.5, y=25.0 (3 points with large Z scatter -> shatters 3D DBSCAN!)
            # Truck B at x=+4.0, y=25.2 (3 points)
            ox = np.array([-1.5, -1.3, -1.7, 4.0, 4.2, 3.8])
            oy = np.array([25.0, 25.3, 24.8, 25.2, 25.5, 25.0])
            oz = np.array([-2.0, 2.5, -1.8, 0.2, 0.4, -0.1])  # dz > 3.0m on Car A!
            ovr = np.full(6, -v_ego) + rng.normal(0.0, 0.05, size=6)
            osnr = np.array([28.0, 27.5, 29.0, 34.0, 35.0, 33.0])

            all_x = np.concatenate([x_bg, sx, ox])
            all_y = np.concatenate([y_bg, sy, oy])
            all_z = np.concatenate([z_bg, sz, oz])
            all_v = np.concatenate([vr_bg, svr, ovr])
            all_s = np.concatenate([snr_bg, ssnr, osnr])

            pts = np.empty(all_x.size, dtype=POINT_DTYPE)
            pts["x"] = all_x.astype(np.float32)
            pts["y"] = all_y.astype(np.float32)
            pts["z"] = all_z.astype(np.float32)
            pts["doppler"] = all_v.astype(np.float32)
            pts["snr_db"] = all_s.astype(np.float32)
            pts["cluster_id"] = 0
            pts["is_outlier"] = 0

            frames.append(
                RadarFrameRecord(
                    frame_number=f_idx,
                    mono_ns=f_idx * 50_000_000,
                    wall_ms=1700000000000 + f_idx * 50,
                    points=pts,
                    tracks=np.empty(0, dtype=TRACK_DTYPE),
                    can_valid=True,
                    can_speed_mps=v_ego,
                    can_yaw_rate_radps=0.0,
                    phone_yaw_rate_radps=0.0,
                )
            )

            # Project exact boxes for Car A (-1.5, 25) and Truck B (4.0, 25.2)
            u_a, v_a, _, _ = project_radar_points_to_image(np.array([-1.5]), np.array([25.0]), 0.0, calib)
            u_b, v_b, _, _ = project_radar_points_to_image(np.array([4.0]), np.array([25.2]), 0.0, calib)
            v_frames.append(
                VisionFrameRecord(
                    frame_index=f_idx,
                    mono_ns=f_idx * 50_000_000,
                    utc_ns=0,
                    tracks=[
                        VisionTrackRecord(
                            track_id=10,
                            class_name="car",
                            confidence=0.92,
                            bbox_2d=(float(u_a[0] - 45), float(v_a[0] - 50), float(u_a[0] + 45), float(v_a[0] + 50)),
                            range_m=25.04,
                            x_radar_m=-1.5,
                            y_radar_m=25.0,
                            length_m=4.5,
                            width_m=1.8,
                            height_m=1.5,
                            is_moving=False,
                            speed_mps=0.0,
                        ),
                        VisionTrackRecord(
                            track_id=20,
                            class_name="truck",
                            confidence=0.88,
                            bbox_2d=(float(u_b[0] - 55), float(v_b[0] - 70), float(u_b[0] + 55), float(v_b[0] + 60)),
                            range_m=25.51,
                            x_radar_m=4.0,
                            y_radar_m=25.2,
                            length_m=8.0,
                            width_m=2.5,
                            height_m=3.2,
                            is_moving=False,
                            speed_mps=0.0,
                        ),
                    ],
                )
            )

        sess = AlignedSession(
            session_id="session_synthetic_test",
            source_kind="raw_bin",
            source_path="synthetic",
            radar_frames=frames,
            calib=calib,
            vision_frames=v_frames,
            radar_to_vision_idx=list(range(len(frames))),
            dss_version="1.0.1",
            mss_version="1.0.1",
            tracking_version="2.2.0",
        )

        vis_sum = profile_vision_matched_sessions([sess])
        self.assertGreater(vis_sum.matched_points_by_class.get("car", 0), 150)
        self.assertGreater(vis_sum.matched_points_by_class.get("truck_bus", 0), 150)
        self.assertGreater(vis_sum.same_obj_3d_shattered_pairs, 50)
        self.assertGreater(vis_sum.row_filter_false_deletions, 30)

        z_res = analyze_z_trust_vs_range([sess], vision_summary=vis_sum)
        self.assertAlmostEqual(z_res["fit_sigma_z_per_meter"], 0.10, delta=0.035)

        jit_res = analyze_standstill_jitter([sess])
        self.assertEqual(jit_res["standstill_segments"], 1)
        self.assertGreater(jit_res["pct_gt_onboard_0p05_mps"], 40.0)
        self.assertAlmostEqual(jit_res["cell_sigma_vr_mps"]["p50"], 0.11, delta=0.05)

        rcs_res = analyze_rcs_and_antenna_pattern([sess])
        self.assertAlmostEqual(rcs_res["fit_k_az_db_per_rad2"], 12.0, delta=3.5)

        ego_res = analyze_ego_motion_and_residuals([sess])
        self.assertLess(ego_res["ransac_vs_can_moving_err_mps"]["p50"], 0.35)

        clut_res = analyze_clutter_zoo(vis_sum)
        mp_res = analyze_multipath_signatures([sess], vision_summary=vis_sum)
        tlv3_res = audit_onboard_tlv3_failures([sess])

        profile = build_radar_sensor_profile(
            [sess], z_res, jit_res, rcs_res, clut_res, mp_res, ego_res, vision_summary=vis_sum
        )
        self.assertEqual(profile["firmware_binding"]["dss_version"], "1.0.1")
        self.assertEqual(len(profile["antenna_rcs_model"]["two_way_gain_lut_db"]), 25)
        self.assertFalse(profile["z_trust_model"]["use_z_in_dbscan"])

        with tempfile.TemporaryDirectory() as tmpdir:
            outs = generate_characterization_reports(
                tmpdir, [sess], z_res, jit_res, rcs_res, clut_res, mp_res, ego_res, tlv3_res, profile, vis_sum
            )
            for p in outs.values():
                self.assertTrue(os.path.isfile(p), f"Missing output file: {p}")
            with open(outs["profile_json"], "r", encoding="utf-8") as f:
                reloaded = json.load(f)
            self.assertEqual(reloaded["schema_version"], "1.0")


if __name__ == "__main__":
    unittest.main()
