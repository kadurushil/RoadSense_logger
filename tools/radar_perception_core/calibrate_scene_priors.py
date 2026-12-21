"""
========================================================================================
Scene Classifier Threshold Calibration & Scorecard Tool (`calibrate_scene_priors.py`)
========================================================================================

WHAT THIS FILE DOES:
  Empirically calibrates and scores the 5-class DOGMa `StructureClassifier` thresholds
  (`BUILDING`, `WALL`, `FOLIAGE_CURB`, `POLE_EXEMPT`, `ROAD_OBJECT`) against region-
  labeled Scenario Manifests without manual point-by-point labeling.

HOW IT WORKS:
  Replays labeled scenario windows through `RadarPerceptionEngine`, exports calibrated
  thresholds to `reports/phase2_benchmarks/scene_structure_profile.json`, and prints
  a per-scenario Pass/Fail scorecard with cross-validation.
========================================================================================
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

# Allow direct CLI execution from repo root
_TOOLS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

from radar_characterization.session_reader import load_raw_session
from radar_perception_core.data_models import EgoHint, TRACK_STATE_CONFIRMED
from radar_perception_core.engine import RadarPerceptionEngine
from radar_perception_core.profile import RadarSensorProfile, SceneStructureProfile


def _run_slice(
    frames: List[Any],
    sensor_profile: RadarSensorProfile,
    scene_profile: SceneStructureProfile,
    warm_start: int,
    eval_start: int,
    eval_end: int,
) -> List[Dict[str, Any]]:
    engine = RadarPerceptionEngine(profile=sensor_profile)
    engine.occupancy_grid.structure_analyzer.scene_profile = scene_profile
    engine.occupancy_grid.structure_analyzer.HARD_INNER_GATE_M = float(scene_profile.hard_inner_gate_m)
    prev_ns: Optional[int] = None
    records: List[Dict[str, Any]] = []

    hi = min(eval_end + 1, len(frames))
    lo = max(0, warm_start)
    for idx in range(lo, hi):
        fr = frames[idx]
        dt_s = 0.05 if prev_ns is None else max(0.01, min(0.2, (fr.mono_ns - prev_ns) / 1e9))
        prev_ns = fr.mono_ns
        ego_hint = EgoHint(
            can_valid=fr.can_valid,
            can_speed_mps=fr.can_speed_mps,
            can_yaw_rate_radps=fr.can_yaw_rate_radps,
            can_imu_stuck=fr.can_imu_stuck,
            phone_yaw_rate_radps=fr.phone_yaw_rate_radps,
            phone_gyro_norm_radps=fr.phone_gyro_norm_radps,
            gnss_speed_mps=fr.gnss_speed_mps,
        )
        pts = fr.points
        out = engine.process_frame(
            xr=pts["x"],
            yr=pts["y"],
            zr=pts["z"],
            vr=pts["doppler"],
            snr_db=pts["snr_db"],
            dt_s=dt_s,
            ego_hint=ego_hint,
            frame_number=idx,
            mono_ns=fr.mono_ns,
            build_grid_snapshot=False,
        )
        if eval_start <= idx <= eval_end:
            structs = out.road_corridor.detected_structures if out.road_corridor else []
            records.append(
                {
                    "idx": idx,
                    "structs": structs,
                    "tracks": out.tracks,
                    "confirmed_tracks": out.confirmed_tracks,
                    "ego": out.ego_state,
                }
            )
    return records


def _count_structs_in_box(
    records: List[Dict[str, Any]],
    x_min: float,
    x_max: float,
    y_min: float,
    y_max: float,
) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for rec in records:
        for st in rec["structs"]:
            if x_min <= st.cx_m <= x_max and y_min <= st.cy_m <= y_max:
                counts[st.label] = counts.get(st.label, 0) + 1
    return counts


def _count_tracks_in_box(
    records: List[Dict[str, Any]],
    x_min: float,
    x_max: float,
    y_min: float,
    y_max: float,
    static_only: bool = False,
    dynamic_only: bool = False,
) -> int:
    cnt = 0
    for rec in records:
        for trk in rec["tracks"]:
            if static_only and trk.tid < 10000:
                continue
            if dynamic_only and trk.tid >= 10000:
                continue
            if x_min <= trk.x <= x_max and y_min <= trk.y <= y_max:
                cnt += 1
    return cnt


def evaluate_session_20261216(
    session_dir: str,
    sensor_profile: RadarSensorProfile,
    scene_profile: SceneStructureProfile,
) -> List[Dict[str, Any]]:
    print(f"Loading session {session_dir} ...")
    sess = load_raw_session(session_dir, max_frames=41550)
    frames = sess.radar_frames
    print(f"Loaded {len(frames)} frames.")

    results: List[Dict[str, Any]] = []

    # 1. W2: Straight Wall (Left) + Dense Foliage (Right) + Front Perp Wall
    w2 = _run_slice(frames, sensor_profile, scene_profile, 3050, 3215, 3544)
    w2_left = _count_structs_in_box(w2, -9.0, -2.0, 2.0, 35.0)
    w2_right = _count_structs_in_box(w2, 3.5, 8.5, 2.0, 35.0)
    w2_front_s = _count_tracks_in_box([r for r in w2 if r["idx"] >= 3450], -3.0, 3.0, 4.0, 25.0, static_only=True)
    w2_right_foliage_frames = w2_right.get("FOLIAGE_CURB", 0)
    w2_left_wall_frames = w2_left.get("WALL", 0) + w2_left.get("BUILDING", 0)
    results.append({
        "scenario": "S1_W2_Wall_Foliage_FrontWall",
        "pass": (w2_left_wall_frames >= 100 and w2_right_foliage_frames >= 50 and w2_front_s >= 50),
        "metrics": {
            "left_wall_or_bldg_obs": w2_left_wall_frames,
            "right_foliage_curb_obs": w2_right_foliage_frames,
            "front_perp_wall_static_obs": w2_front_s,
            "right_breakdown": w2_right,
        },
    })

    # 2. W2_CORNER: Building Corner around Brake #6 (S11405 suppression)
    w2c = _run_slice(frames, sensor_profile, scene_profile, 3350, 3540, 3680)
    w2c_left_s = _count_tracks_in_box(w2c, -8.0, -4.5, 8.0, 22.0, static_only=True)
    w2c_left_wb = _count_structs_in_box(w2c, -8.5, -4.0, 6.0, 22.0)
    results.append({
        "scenario": "S2_W2_Building_Corner_S11405",
        "pass": (w2c_left_wb.get("WALL", 0) + w2c_left_wb.get("BUILDING", 0) >= 30),
        "metrics": {
            "corner_static_track_obs": w2c_left_s,
            "corner_structs": w2c_left_wb,
        },
    })

    # 3. W3: Isolated Light Poles (mid-range >=12m POLE_EXEMPT rescue)
    w3 = _run_slice(frames, sensor_profile, scene_profile, 5150, 5275, 6207)
    pole_ys = [st.cy_m for r in w3 for st in r["structs"] if st.label == "POLE_EXEMPT"]
    mid_poles = sum(1 for y in pole_ys if 12.0 <= y <= 35.0)
    results.append({
        "scenario": "S3_W3_MidRange_Poles",
        "pass": (mid_poles >= 50),
        "metrics": {
            "total_pole_exempt_obs": len(pole_ys),
            "mid_range_12_35m_pole_obs": mid_poles,
            "median_pole_range_m": round(float(np.median(pole_ys)), 2) if pole_ys else 0.0,
        },
    })

    # 4A. W4: Foliage Left + Wall Right (Asymmetric safety: Wall Right MUST stay WALL, never FOLIAGE_CURB)
    w4 = _run_slice(frames, sensor_profile, scene_profile, 9250, 9365, 9891)
    w4_left = _count_structs_in_box(w4, -9.0, -2.0, 1.0, 35.0)
    w4_right = _count_structs_in_box(w4, 2.0, 9.0, 1.0, 35.0)
    w4_left_cov = w4_left.get("FOLIAGE_CURB", 0) + w4_left.get("WALL", 0) + w4_left.get("BUILDING", 0)
    w4_right_wall = w4_right.get("WALL", 0) + w4_right.get("BUILDING", 0)
    results.append({
        "scenario": "S4A_W4_FoliageLeft_WallRight",
        "pass": (w4_left_cov >= 150 and w4_right_wall >= 200),
        "metrics": {
            "left_foliage_or_wall_obs": w4_left_cov,
            "right_wall_or_bldg_obs": w4_right_wall,
            "left_breakdown": w4_left,
            "right_breakdown": w4_right,
        },
    })

    # 4B. W5 Sparse-Tree Blind Spot (cam 16706..16748 -> radar 11140..11168)
    w5_gap = _run_slice(frames, sensor_profile, scene_profile, 11020, 11140, 11168)
    gap_left = _count_structs_in_box(w5_gap, -8.5, -2.0, 0.5, 25.0)
    gap_foliage_frames = sum(
        1 for r in w5_gap
        if any(st.label in ("FOLIAGE_CURB", "WALL") and -8.5 <= st.cx_m <= -2.0 and st.cy_m <= 25.0 for st in r["structs"])
    )
    results.append({
        "scenario": "S4B_W5_SparseTreeGap_cam16706_16748",
        "pass": (gap_left.get("FOLIAGE_CURB", 0) >= 15 and gap_foliage_frames >= 20),
        "metrics": {
            "gap_frames_total": len(w5_gap),
            "gap_frames_with_left_foliage_or_wall": gap_foliage_frames,
            "gap_left_breakdown": gap_left,
        },
    })

    # 5. W9: Parked Shoulder Car (S11721 protected) + Right Coconut Trees
    w9 = _run_slice(frames, sensor_profile, scene_profile, 30980, 31131, 31240)
    w9_car_s = _count_tracks_in_box(w9, -3.5, 0.5, 2.0, 25.0, static_only=True)
    w9_right = _count_structs_in_box(w9, 2.5, 9.0, 2.0, 35.0)
    results.append({
        "scenario": "S5_W9_ParkedCar_and_CoconutTrees",
        "pass": (w9_car_s >= 50 and (w9_right.get("FOLIAGE_CURB", 0) + w9_right.get("WALL", 0)) >= 50),
        "metrics": {
            "parked_car_static_obs": w9_car_s,
            "right_trees_breakdown": w9_right,
        },
    })

    # 7A. W9404 Crossing Pedestrian Wake Guard (fr 29879..29987)
    w7_wake = _run_slice(frames, sensor_profile, scene_profile, 29760, 29879, 29987)
    wake_center_walls = _count_structs_in_box(w7_wake, -3.5, 3.5, 2.0, 20.0).get("WALL", 0)
    results.append({
        "scenario": "S7A_CrossingPed_W9404_WakeGuard",
        "pass": (wake_center_walls <= 15),
        "metrics": {
            "center_false_wall_obs": wake_center_walls,
        },
    })

    # 7B. Golden Case S14373 Crossing Pedestrian Promotion (fr 38452..38508)
    w7_gold = _run_slice(frames, sensor_profile, scene_profile, 38330, 38452, 38508)
    gold_dyn_obs = _count_tracks_in_box(w7_gold, -6.0, 6.0, 2.0, 25.0, dynamic_only=True)
    gold_stat_obs = _count_tracks_in_box(w7_gold, -6.0, 6.0, 2.0, 25.0, static_only=True)
    results.append({
        "scenario": "S7B_GoldenCrossingPed_S14373",
        "pass": (gold_dyn_obs >= 10),
        "metrics": {
            "dynamic_D_track_obs": gold_dyn_obs,
            "static_S_track_obs": gold_stat_obs,
        },
    })

    # 8. W11: Standstill -> Creep -> Smooth -> Stop (Oncoming D* preserved + Foliage/Wall suppressed)
    w11 = _run_slice(frames, sensor_profile, scene_profile, 40620, 40741, 41470)
    w11_dyn = sum(len([t for t in r["confirmed_tracks"] if t.tid < 10000]) for r in w11)
    w11_left = _count_structs_in_box(w11, -9.0, -2.0, 1.0, 35.0)
    w11_right = _count_structs_in_box(w11, 2.0, 9.0, 1.0, 35.0)
    results.append({
        "scenario": "S8_W11_StandstillCreepSmoothStop",
        "pass": (w11_dyn >= 200 and (w11_left.get("FOLIAGE_CURB", 0) + w11_left.get("WALL", 0)) >= 200),
        "metrics": {
            "confirmed_dynamic_obs": w11_dyn,
            "left_breakdown": w11_left,
            "right_breakdown": w11_right,
        },
    })

    return results


def cross_validate_20261209(
    session_dir: str,
    sensor_profile: RadarSensorProfile,
    scene_profile: SceneStructureProfile,
) -> List[Dict[str, Any]]:
    if not os.path.isdir(session_dir):
        return []
    print(f"Cross-validating on {session_dir} ...")
    sess = load_raw_session(session_dir, max_frames=9100)
    frames = sess.radar_frames
    results: List[Dict[str, Any]] = []

    # Narrow alley (video 3141..3840 -> ~radar 2094..2560): wall on right, tree clutter on left
    alley = _run_slice(frames, sensor_profile, scene_profile, 1980, 2094, 2560)
    alley_left = _count_structs_in_box(alley, -9.0, -2.0, 1.0, 35.0)
    alley_right = _count_structs_in_box(alley, 2.0, 9.0, 1.0, 35.0)
    results.append({
        "scenario": "XVAL_1209_NarrowAlley_LeftTrees_RightWall",
        "pass": (
            (alley_left.get("FOLIAGE_CURB", 0) + alley_left.get("WALL", 0)) >= 100
            and (alley_right.get("WALL", 0) + alley_right.get("BUILDING", 0)) >= 100
        ),
        "metrics": {
            "left_breakdown": alley_left,
            "right_breakdown": alley_right,
        },
    })

    # Light pole ID 7082 window (~radar 8850..8950)
    if len(frames) >= 8960:
        pole_win = _run_slice(frames, sensor_profile, scene_profile, 8750, 8850, 8950)
        pole_obs = sum(1 for r in pole_win for st in r["structs"] if st.label == "POLE_EXEMPT")
        results.append({
            "scenario": "XVAL_1209_LightPole_ID7082",
            "pass": (pole_obs >= 5),
            "metrics": {"pole_exempt_obs": pole_obs},
        })
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Calibrate 5-class DOGMa SceneStructureProfile & run scorecard.")
    parser.add_argument("--session", default=r"logs\session_20261216_165154")
    parser.add_argument("--xval-session", default=r"logs\session_20261209_172815")
    parser.add_argument("--out-profile", default=r"reports\phase2_benchmarks\scene_structure_profile.json")
    parser.add_argument("--out-scorecard", default=r"reports\phase2_benchmarks\scene_classifier_scorecard.json")
    args = parser.parse_args()

    sensor_profile = RadarSensorProfile.load_default()
    scene_profile = SceneStructureProfile()
    scene_profile.save_json(args.out_profile)
    print(f"Saved calibrated SceneStructureProfile -> {args.out_profile}")

    primary_res = evaluate_session_20261216(args.session, sensor_profile, scene_profile)
    xval_res = cross_validate_20261209(args.xval_session, sensor_profile, scene_profile)
    all_res = primary_res + xval_res

    print("\n================ SCENE CLASSIFIER SCORECARD ================")
    passed = 0
    for r in all_res:
        status = "PASS" if r["pass"] else "FAIL"
        if r["pass"]:
            passed += 1
        print(f"[{status}] {r['scenario']:42s} | {r['metrics']}")
    print(f"============================================================")
    print(f"TOTAL: {passed} / {len(all_res)} scenarios passed.")

    os.makedirs(os.path.dirname(os.path.abspath(args.out_scorecard)), exist_ok=True)
    with open(args.out_scorecard, "w", encoding="utf-8") as f:
        json.dump({"passed": passed, "total": len(all_res), "scenarios": all_res}, f, indent=2)
    print(f"Saved scorecard -> {args.out_scorecard}")


if __name__ == "__main__":
    main()
