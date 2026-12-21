"""
========================================================================================
Stage 2B-3: DOGMa / SceneAnalyzer Static-vs-Dynamic Arbitration (`tracking/static_arbitration.py`)
========================================================================================

WHAT THIS FILE DOES:
  Resolves ambiguity between moving Dynamic tracks (`D*`) and confirmed static
  architecture/objects (`WALL`, `BUILDING`, `FOLIAGE_CURB`, `POLE_EXEMPT`, `S*`,
  `HARD_GUARD`, `ROAD_OBJECT`).

HOW IT WORKS:
  - `classify_static_overlap`: Returns `2` (architectural structure / beyond-structure),
    `1` (confirmed road static object / boundary), or `0` (clear open road).
  - `allow_dynamic_birth_on_static`: Blocks new `D*` births on confirmed static
    footprints unless radar Doppler shows strong multi-point physical breakout speed.
  - `should_prune_by_static_dominance`: Stage 6B pruner that removes immature or
    low-speed `D*` tracks once DOGMa/SceneAnalyzer matures over their footprint.

HOW THIS DIFFERS FROM / EXCELS OVER THE OLD ONBOARD TI TLV3 TRACKER:
  - Old tracker: had no static map or scene analyzer, so stationary guardrails, walls,
    and parked cars routinely spawned false "moving" dynamic tracks when Doppler jittered.
  - Custom tracker: cross-checks every dynamic birth and active track against the 20 Hz
    DOGM occupancy grid & 5-class scene structure consensus.

C++ MIRROR: Planned Phase 2 split `src/tracking/static_arbitration.cpp`
TUNING:     `tuning.py -> GtrackTuning`
========================================================================================
"""

from __future__ import annotations

import math
from typing import Optional, Sequence

import numpy as np

from ..data_models import (
    CLUTTER_BUILDING,
    CLUTTER_FOLIAGE,
    CLUTTER_GUARDRAIL,
    CLUTTER_OVERHEAD_SIGN,
    ZONE_BEYOND_STRUCTURE,
    ZONE_ROAD_BOUNDARY,
    RoadCorridorState,
    TrackOutput,
)
from ..tuning import DEFAULT_TUNING, GtrackTuning


def classify_static_overlap(
    px: float,
    py: float,
    road_corridor: Optional[RoadCorridorState],
    static_tracks: Sequence[TrackOutput],
    occ_log_odds: Optional[np.ndarray],
    occ_hits: Optional[np.ndarray],
    occ_cell_class: Optional[np.ndarray],
    tuning: Optional[GtrackTuning] = None,
) -> int:
    """
    Checks DOGMa / SceneAnalyzer / S* consensus at `(px, py)`:
      - `2` = Architectural static structure (`WALL` / `BUILDING` / `FOLIAGE_CURB` / `POLE_EXEMPT` / `BEYOND_STRUCTURE`)
      - `1` = Confirmed road static object (`S*` / `HARD_GUARD` / `ROAD_OBJECT` / `ROAD_BOUNDARY` / mature cell)
      - `0` = Clear open road
    """
    t = tuning or DEFAULT_TUNING.gtrack
    level = 0
    if road_corridor is not None:
        b_ix = int(math.floor((px + 30.0) / 0.5))
        b_iy = int(math.floor(py / 0.5))
        if 0 <= b_iy < road_corridor.zone_grid.shape[0] and 0 <= b_ix < road_corridor.zone_grid.shape[1]:
            z = int(road_corridor.zone_grid[b_iy, b_ix])
            if z == ZONE_BEYOND_STRUCTURE:
                return 2
            if z == ZONE_ROAD_BOUNDARY:
                level = max(level, 1)
            if occ_cell_class is not None:
                cc = int(occ_cell_class[b_iy, b_ix])
                if cc in (CLUTTER_GUARDRAIL, CLUTTER_BUILDING, CLUTTER_FOLIAGE, CLUTTER_OVERHEAD_SIGN):
                    return 2
            if occ_log_odds is not None and occ_hits is not None:
                if float(occ_log_odds[b_iy, b_ix]) >= 3.0 and float(occ_hits[b_iy, b_ix]) >= 3.5:
                    level = max(level, 1)

        for s in road_corridor.detected_structures:
            dx = px - s.cx_m
            dy = py - s.cy_m
            if s.label == "POLE_EXEMPT":
                if (dx * dx + dy * dy) <= (t.arb_pole_radius_m * t.arb_pole_radius_m):
                    return 2
            elif s.label in ("WALL", "BUILDING", "FOLIAGE_CURB"):
                ca, sa = math.cos(s.angle_rad), math.sin(s.angle_rad)
                u = abs(dx * ca + dy * sa)
                v = abs(-dx * sa + dy * ca)
                if u <= (0.5 * s.l_maj_m + t.arb_struct_pad_m) and v <= (0.5 * s.l_min_m + t.arb_struct_pad_m):
                    return 2
            elif s.label in ("HARD_GUARD", "ROAD_OBJECT"):
                ca, sa = math.cos(s.angle_rad), math.sin(s.angle_rad)
                u = abs(dx * ca + dy * sa)
                v = abs(-dx * sa + dy * ca)
                if u <= (0.5 * s.l_maj_m + t.arb_road_obj_pad_m) and v <= (0.5 * s.l_min_m + t.arb_road_obj_pad_m):
                    level = max(level, 1)

    for st in static_tracks:
        if st.hits < t.arb_static_min_hits:
            continue
        r_s = max(0.5 * st.major_size, t.arb_static_min_half_maj_m) + t.arb_road_obj_pad_m
        if math.hypot(px - st.x, py - st.y) <= r_s:
            level = max(level, 1)
            break
    return level


def allow_dynamic_birth_on_static(
    overlap_level: int,
    cluster_size: int,
    mean_world_vr: float,
    excess_snr_db: float,
    tuning: Optional[GtrackTuning] = None,
) -> bool:
    """Blocks D* birth on confirmed static structures unless strong multi-point breakout occurs."""
    t = tuning or DEFAULT_TUNING.gtrack
    if overlap_level == 2:
        return (
            cluster_size >= t.arb_birth_ov2_min_pts
            and abs(mean_world_vr) >= t.arb_birth_ov2_min_wvr_mps
            and excess_snr_db >= t.arb_birth_ov2_min_snr_db
        )
    if overlap_level == 1:
        return cluster_size >= t.arb_birth_ov1_min_pts and abs(mean_world_vr) >= t.arb_birth_ov1_min_wvr_mps
    return True


def should_prune_by_static_dominance(
    overlap_level: int,
    world_spd: float,
    hits: int,
    age: int,
    max_world_disp_m: float,
    is_promoted_crossing: bool,
    tuning: Optional[GtrackTuning] = None,
) -> bool:
    """Stage 6B pruner: removes ambiguous D* tracks overlapping confirmed static footprints."""
    t = tuning or DEFAULT_TUNING.gtrack
    if overlap_level == 2:
        return (
            world_spd < t.arb_prune_ov2_min_spd_mps
            or (hits <= t.arb_prune_ov2_early_hits and world_spd < t.arb_prune_ov2_early_spd_mps)
            or is_promoted_crossing
            or (age >= t.arb_prune_ov2_stall_age and max_world_disp_m < t.arb_prune_ov2_stall_disp_m)
        )
    if overlap_level == 1:
        if is_promoted_crossing:
            return world_spd < t.arb_prune_ov1_promo_spd_mps and hits >= t.arb_prune_ov1_promo_hits
        return (
            world_spd < t.arb_prune_ov1_min_spd_mps
            or (hits <= t.arb_prune_ov1_early_hits and world_spd < t.arb_prune_ov1_early_spd_mps)
            or (age >= t.arb_prune_ov1_stall_age and max_world_disp_m < t.arb_prune_ov1_stall_disp_m)
        )
    return False
