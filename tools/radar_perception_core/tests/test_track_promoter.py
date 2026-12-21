"""
Unit tests for Stage 2D TrackPromotionGate (Plan #136 Phase A).
"""

from __future__ import annotations

import unittest
import numpy as np

from tools.radar_perception_core.data_models import (
    ADAS_ZONE_ADJACENT_LANE,
    ADAS_ZONE_IN_PATH,
    EgoState,
    RoadCorridorState,
    SceneStructureDetection,
    SEMANTIC_SOURCE_DOGMA_STATIC,
    SEMANTIC_SOURCE_SCENE_PROMOTED,
    TRACK_STATE_CONFIRMED,
    TRACK_STATE_TENTATIVE,
    TrackOutput,
)
from tools.radar_perception_core.profile import RadarSensorProfile
from tools.radar_perception_core.scene.track_promoter import TrackPromotionGate


def _make_corridor() -> RoadCorridorState:
    y_bins = np.arange(1.0, 61.0, 1.0, dtype=np.float32)
    zeros = np.zeros(60, dtype=np.float32)
    nan_arr = np.full(60, np.nan, dtype=np.float32)
    false_arr = np.zeros(60, dtype=bool)
    zone_grid = np.zeros((160, 120), dtype=np.uint8)
    return RoadCorridorState(
        y_bins_m=y_bins,
        x_center_m=zeros,
        x_left_wall_m=nan_arr,
        x_right_wall_m=nan_arr,
        left_solid_mask=false_arr,
        right_solid_mask=false_arr,
        zone_grid=zone_grid,
    )


def _ego_standstill() -> EgoState:
    return EgoState(
        vx_right_mps=0.0,
        vy_fwd_mps=0.0,
        yaw_rate_radps=0.0,
        is_standstill=True,
        source_tier="zupt_locked",
        delta_x_m=0.0,
        delta_y_m=0.0,
        delta_yaw_rad=0.0,
        ransac_inlier_ratio=1.0,
    )


class TestTrackPromotionGate(unittest.TestCase):
    def test_pole_within_3p5m_and_blocking_wall_promote_while_foliage_and_side_wall_suppress(self) -> None:
        prof = RadarSensorProfile()
        gate = TrackPromotionGate(prof)
        corridor = _make_corridor()
        corridor.detected_structures = [
            SceneStructureDetection("FOLIAGE_CURB", cx_m=-3.0, cy_m=15.0, l_maj_m=6.0, l_min_m=1.5, angle_rad=1.57, area_m2=9.0, eig_ratio=4.0, min_d_center_m=2.5, sid="F1"),
            SceneStructureDetection("WALL", cx_m=-4.0, cy_m=20.0, l_maj_m=12.0, l_min_m=1.0, angle_rad=1.57, area_m2=12.0, eig_ratio=12.0, min_d_center_m=3.5, sid="W1"),
            SceneStructureDetection("POLE_EXEMPT", cx_m=3.1, cy_m=18.0, l_maj_m=0.8, l_min_m=0.8, angle_rad=0.0, area_m2=0.5, eig_ratio=1.0, min_d_center_m=3.1, sid=""),
            SceneStructureDetection("POLE_EXEMPT", cx_m=5.0, cy_m=18.0, l_maj_m=0.8, l_min_m=0.8, angle_rad=0.0, area_m2=0.5, eig_ratio=1.0, min_d_center_m=5.0, sid=""),
            SceneStructureDetection("WALL", cx_m=0.2, cy_m=24.0, l_maj_m=5.0, l_min_m=1.0, angle_rad=0.0, area_m2=5.0, eig_ratio=5.0, min_d_center_m=0.2, sid="W2"),
        ]

        ego = _ego_standstill()
        zr = np.empty(0, dtype=np.float32)

        # First 3 frames: temporal hysteresis suppresses emission (no 1-frame blips)
        for _ in range(3):
            out = gate.apply([], [], corridor, zr, None, ego)
            self.assertEqual(len(out), 0)

        # Frame 4: hits == 4 -> POLE (<=3.5m) and blocking WALL (<=2.2m) promote!
        out = gate.apply([], [], corridor, zr, None, ego)
        classes = sorted(t.class_hint for t in out)
        self.assertEqual(classes, ["POLE", "WALL_BARRIER"])

        pole = next(t for t in out if t.class_hint == "POLE")
        self.assertAlmostEqual(pole.x, 3.1, places=3)
        self.assertEqual(pole.adas_zone, ADAS_ZONE_ADJACENT_LANE)
        self.assertEqual(pole.semantic_source, SEMANTIC_SOURCE_SCENE_PROMOTED)
        self.assertGreaterEqual(pole.tid, 20001)

        wall_b = next(t for t in out if t.class_hint == "WALL_BARRIER")
        self.assertAlmostEqual(wall_b.y, 24.0, places=3)
        self.assertEqual(wall_b.adas_zone, ADAS_ZONE_IN_PATH)

    def test_static_car_enrichment_tentative_filter_and_dynamic_dominance(self) -> None:
        prof = RadarSensorProfile()
        gate = TrackPromotionGate(prof)
        corridor = _make_corridor()
        ego = _ego_standstill()
        zr = np.empty(0, dtype=np.float32)

        s_car = TrackOutput(
            tid=10001, x=0.4, y=22.0, vx=0.0, vy=0.0, ax=0.0, ay=0.0,
            major_size=4.1, minor_size=1.8, orientation_deg=0.0,
            state=TRACK_STATE_CONFIRMED, is_stationary=True, existence_prob=0.92,
            confidence_pct=88, num_points=6, excess_snr_mean=5.0,
            class_hint="STATIC_OBSTACLE", age_frames=8, hits=8, misses=0,
        )
        d_tent = TrackOutput(
            tid=1, x=-1.0, y=10.0, vx=0.0, vy=5.0, ax=0.0, ay=0.0,
            major_size=2.0, minor_size=1.2, orientation_deg=0.0,
            state=TRACK_STATE_TENTATIVE, is_stationary=False, existence_prob=0.4,
            confidence_pct=40, num_points=2, excess_snr_mean=3.0,
            class_hint="VEHICLE", age_frames=1, hits=1, misses=0,
        )
        out = gate.apply([d_tent], [s_car], corridor, zr, None, ego)
        # Tentative dynamic track is excluded (Option A), parked vehicle is kept & enriched
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].tid, 10001)
        self.assertEqual(out[0].class_hint, "PARKED_VEHICLE")
        self.assertEqual(out[0].adas_zone, ADAS_ZONE_IN_PATH)
        self.assertEqual(out[0].semantic_source, SEMANTIC_SOURCE_DOGMA_STATIC)

    def test_wall_veto_and_hard_guard_1to1_consolidation(self) -> None:
        prof = RadarSensorProfile()
        gate = TrackPromotionGate(prof)
        corridor = _make_corridor()
        corridor.detected_structures = [
            SceneStructureDetection("WALL", cx_m=-3.5, cy_m=30.0, l_maj_m=8.0, l_min_m=1.0, angle_rad=1.57, area_m2=8.0, eig_ratio=8.0, min_d_center_m=3.5, sid="W4395"),
            SceneStructureDetection("HARD_GUARD", cx_m=-1.2, cy_m=24.0, l_maj_m=5.5, l_min_m=2.5, angle_rad=1.57, area_m2=13.7, eig_ratio=2.2, min_d_center_m=0.5, sid=""),
        ]
        ego = _ego_standstill()
        zr = np.empty(0, dtype=np.float32)

        s_wall = TrackOutput(
            tid=15165, x=-3.4, y=30.0, vx=0.0, vy=0.0, ax=0.0, ay=0.0,
            major_size=1.2, minor_size=0.8, orientation_deg=0.0,
            state=TRACK_STATE_CONFIRMED, is_stationary=True, existence_prob=0.85,
            confidence_pct=77, num_points=3, excess_snr_mean=2.0,
            class_hint="STATIC_OBSTACLE", age_frames=5, hits=5, misses=0,
        )
        s_frag1 = TrackOutput(
            tid=14802, x=-1.4, y=22.5, vx=0.0, vy=0.0, ax=0.0, ay=0.0,
            major_size=1.1, minor_size=0.7, orientation_deg=0.0,
            state=TRACK_STATE_CONFIRMED, is_stationary=True, existence_prob=0.85,
            confidence_pct=77, num_points=3, excess_snr_mean=1.5,
            class_hint="STATIC_OBSTACLE", age_frames=6, hits=6, misses=0,
        )
        s_frag2 = TrackOutput(
            tid=14829, x=-1.0, y=25.5, vx=0.0, vy=0.0, ax=0.0, ay=0.0,
            major_size=1.0, minor_size=1.0, orientation_deg=0.0,
            state=TRACK_STATE_CONFIRMED, is_stationary=True, existence_prob=0.85,
            confidence_pct=77, num_points=3, excess_snr_mean=1.5,
            class_hint="STATIC_OBSTACLE", age_frames=4, hits=4, misses=0,
        )
        out = gate.apply([], [s_wall, s_frag1, s_frag2], corridor, zr, None, ego)
        # s_wall is vetoed by W4395 WALL; s_frag1 + s_frag2 consolidate into 1 object (14802)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].tid, 14802)
        self.assertEqual(out[0].class_hint, "STATIC_HAZARD")  # snr=1.5 < 3.0 -> not PARKED_VEHICLE
        self.assertAlmostEqual(out[0].major_size, 5.5, places=2)


if __name__ == "__main__":
    unittest.main()
