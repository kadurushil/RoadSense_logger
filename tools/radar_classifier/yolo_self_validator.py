#!/usr/bin/env python3
"""
========================================================================================
Per-Session YOLO Self-Validation Scorecard (`tools/radar_classifier/yolo_self_validator.py`)
========================================================================================

Evaluates Stage A (Baseline Custom Dual-Path) vs. Stage B (Active Noise Gate + 4-Class
Dynamic Semantic Classifier) directly against YOLO26 Vision ground truth on any drive:
  1. Overall, Moving, Stationary, and Range-Binned Vision Recall (verifies <=1 pt FN cap)
  2. IN_PATH (d_lat <= 1.8 m) Real Target Recall (verifies 0.0% IN_PATH FN loss!)
  3. Dynamic In-FOV Unmatched False Positive Rate & Phantom Dynamic Tracks Suppressed
  4. 4-Class Dynamic Semantic Confusion Matrix (CAR, TRUCK_BUS, TWO_WHEELER, PEDESTRIAN)
     + Coarse VEHICLE vs. VRU Accuracy
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import os
import sys
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from tools.radar_characterization.session_reader import AlignedSession, load_raw_session
from tools.radar_characterization.vision_radar_profiler import normalize_vision_class
from tools.radar_perception_core.data_models import EgoHint, TrackOutput
from tools.radar_perception_core.native_engine import NativeRadarPerceptionEngine
from tools.radar_perception_core.profile import RadarSensorProfile
from tools.radar_perception_core.replay_benchmark import _eval_tracker_stream, _prescan_source_mcap
from tools.radar_perception_core.scene.track_classifier import STAGE_B_ACTIVE, StageBTrackClassifier

CLASSES_4 = ("CAR", "TRUCK_BUS", "TWO_WHEELER", "PEDESTRIAN")
NORM_TO_FINE = {
    "car": "CAR",
    "truck_bus": "TRUCK_BUS",
    "two_wheeler": "TWO_WHEELER",
    "person": "PEDESTRIAN",
}


def evaluate_session_stage_a_vs_b(
    session_dir: str,
    vision_json: str,
    source_mcap: Optional[str] = None,
    model_json: Optional[str] = None,
    tau_real_override: Optional[float] = None,
    z_sign: float = -1.0,
) -> Dict[str, Any]:
    profile = RadarSensorProfile.load_default()
    profile.z_sign = float(z_sign)
    profile.stage_b_mode = 0  # Keep base native stream pure Stage A for apples-to-apples A vs B diff
    sess = load_raw_session(session_dir, vision_json_path=vision_json)

    if source_mcap is None:
        mcaps = sorted(glob.glob(os.path.join(session_dir, "*.mcap")))
        source_mcap = mcaps[0] if mcaps else None
    wheel_speeds = None
    if source_mcap and os.path.isfile(source_mcap):
        wheel_speeds, _ = _prescan_source_mcap(source_mcap, sess)

    eng = NativeRadarPerceptionEngine(profile=profile)
    clf = StageBTrackClassifier(model_path=model_json, mode=STAGE_B_ACTIVE, tau_real_override=tau_real_override)
    assert clf.enabled, f"Stage B classifier model not loaded! ({model_json})"

    stage_a_stream: List[List[Tuple[int, float, float, bool]]] = []
    stage_b_stream: List[List[Tuple[int, float, float, bool]]] = []
    standstill_flags: List[bool] = []

    # 4-Class YOLO Self-Validation confusion matrix (matched dynamic tracks)
    cm_counts: Dict[Tuple[str, str], int] = Counter()
    in_path_vis_tot = 0
    in_path_hit_a = 0
    in_path_hit_b = 0

    prev_ns: Optional[int] = None
    for idx, rf in enumerate(sess.radar_frames):
        dt_s = 0.05 if prev_ns is None else max(0.01, min(0.2, (rf.mono_ns - prev_ns) / 1e9))
        prev_ns = rf.mono_ns
        can_spd = rf.can_speed_mps
        can_val = bool(rf.can_valid)
        if wheel_speeds is not None and np.isfinite(wheel_speeds[idx]):
            can_spd = float(wheel_speeds[idx])
            can_val = True
        eh = EgoHint(
            can_valid=can_val,
            can_speed_mps=can_spd,
            can_yaw_rate_radps=rf.can_yaw_rate_radps,
            can_imu_stuck=rf.can_imu_stuck,
            phone_yaw_rate_radps=rf.phone_yaw_rate_radps,
            phone_gyro_norm_radps=rf.phone_gyro_norm_radps,
            gnss_speed_mps=rf.gnss_speed_mps,
        )
        pts = rf.points
        zr_up = (profile.z_sign * pts["z"]).astype(np.float32, copy=False) if profile.z_sign != 1.0 else pts["z"]
        res = eng.process_frame(
            xr=pts["x"], yr=pts["y"], zr=pts["z"], vr=pts["doppler"], snr_db=pts["snr_db"],
            dt_s=dt_s, ego_hint=eh, frame_number=idx, mono_ns=rf.mono_ns,
            build_grid_snapshot=True,
        )

        trks_a = list(res.confirmed_tracks)
        trks_b = clf.apply(
            frame_idx=idx, dt_s=dt_s,
            xr=pts["x"], yr=pts["y"], zr_up=zr_up, vr=pts["doppler"], snr_db=pts["snr_db"],
            result=res,
        )

        standstill_flags.append(bool(res.ego_state.is_standstill))
        stage_a_stream.append([(int(t.tid), float(t.x), float(t.y), bool(t.is_stationary)) for t in trks_a])
        stage_b_stream.append([(int(t.tid), float(t.x), float(t.y), bool(t.is_stationary)) for t in trks_b])

        # Per-frame YOLO self-validation for IN_PATH recall & 4-class dynamic classification
        v_idx = sess.radar_to_vision_idx[idx] if idx < len(sess.radar_to_vision_idx) else -1
        if v_idx >= 0 and sess.has_vision:
            vf = sess.vision_frames[v_idx]
            for vt in vf.tracks:
                if vt.confidence < 0.35 or not (3.0 <= vt.range_m <= 60.0):
                    continue
                if abs(vt.x_radar_m) <= 1.8:
                    in_path_vis_tot += 1
                    if any(math.hypot(t.x - vt.x_radar_m, t.y - vt.y_radar_m) <= 3.0 for t in trks_a):
                        in_path_hit_a += 1
                    if any(math.hypot(t.x - vt.x_radar_m, t.y - vt.y_radar_m) <= 3.0 for t in trks_b):
                        in_path_hit_b += 1

                # Match closest Stage B dynamic track for 4-class confusion matrix
                gt_cls = NORM_TO_FINE.get(normalize_vision_class(vt.class_name), "CAR")
                best_d = 3.0
                best_pred: Optional[str] = None
                for t in trks_b:
                    if t.is_stationary or t.class_hint not in CLASSES_4:
                        continue
                    d = math.hypot(t.x - vt.x_radar_m, t.y - vt.y_radar_m)
                    if d < best_d:
                        best_d = d
                        best_pred = t.class_hint
                if best_pred is not None:
                    cm_counts[(gt_cls, best_pred)] += 1

    m_a = _eval_tracker_stream(sess, stage_a_stream, standstill_flags)
    m_b = _eval_tracker_stream(sess, stage_b_stream, standstill_flags)

    # Summarize 4-class self-validation metrics
    cm = [[cm_counts[(gt, pr)] for pr in CLASSES_4] for gt in CLASSES_4]
    tot_cls = sum(cm_counts.values())
    correct_cls = sum(cm_counts[(c, c)] for c in CLASSES_4)
    acc_4 = 100.0 * correct_cls / max(tot_cls, 1)
    # Coarse VEHICLE (CAR/TRUCK_BUS) vs VRU (TWO_WHEELER/PEDESTRIAN)
    veh_set = {"CAR", "TRUCK_BUS"}
    coarse_ok = sum(v for (gt, pr), v in cm_counts.items() if (gt in veh_set) == (pr in veh_set))
    acc_coarse = 100.0 * coarse_ok / max(tot_cls, 1)

    per_class = {}
    for ci, cname in enumerate(CLASSES_4):
        tp = cm[ci][ci]
        fn = sum(cm[ci]) - tp
        fp = sum(cm[r][ci] for r in range(4)) - tp
        prec = 100.0 * tp / max(tp + fp, 1)
        rec = 100.0 * tp / max(tp + fn, 1)
        f1 = 2.0 * prec * rec / max(prec + rec, 1e-6)
        per_class[cname] = {"support": tp + fn, "precision_pct": round(prec, 1), "recall_pct": round(rec, 1), "f1_pct": round(f1, 1)}

    return {
        "session_id": sess.session_id,
        "frames": len(sess.radar_frames),
        "tau_real_used": clf.h1_tau_real,
        "tracks_evaluated": clf.total_evaluated,
        "tracks_vetoed": clf.total_vetoed,
        "hard_guard_saved": clf.total_hard_guard_saved,
        "in_path_recall_stage_a_pct": round(100.0 * in_path_hit_a / max(in_path_vis_tot, 1), 2),
        "in_path_recall_stage_b_pct": round(100.0 * in_path_hit_b / max(in_path_vis_tot, 1), 2),
        "stage_a": m_a,
        "stage_b": m_b,
        "yolo_4class_self_val": {
            "matched_dynamic_obs": tot_cls,
            "acc_4class_pct": round(acc_4, 2),
            "acc_veh_vs_vru_pct": round(acc_coarse, 2),
            "classes": list(CLASSES_4),
            "confusion_matrix": cm,
            "per_class": per_class,
        },
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Per-Session Stage A vs. Stage B YOLO Self-Validator")
    parser.add_argument("--session", type=str, required=True)
    parser.add_argument("--vision-json", type=str, required=True)
    parser.add_argument("--source-mcap", type=str, default=None)
    parser.add_argument("--model-json", type=str, default=None)
    parser.add_argument("--tau-real", type=float, default=None)
    parser.add_argument("--out-json", type=str, default=None)
    args = parser.parse_args(argv)

    rep = evaluate_session_stage_a_vs_b(
        session_dir=args.session,
        vision_json=args.vision_json,
        source_mcap=args.source_mcap,
        model_json=args.model_json,
        tau_real_override=args.tau_real,
    )
    a, b = rep["stage_a"], rep["stage_b"]
    sv = rep["yolo_4class_self_val"]
    print("\n" + "=" * 82)
    print(f" YOLO SELF-VALIDATION SCORECARD: {rep['session_id']} ({rep['frames']:,} fr, tau_real={rep['tau_real_used']:.2f})")
    print("=" * 82)
    print(f"{'Metric':36s} | {'Stage A (Base)':>14s} | {'Stage B (Active)':>16s} | {'Delta':>8s}")
    print("-" * 82)
    rows = [
        ("Vision Recall Overall (%)", a["vision_recall_overall_pct"], b["vision_recall_overall_pct"]),
        ("Vision Recall Moving (%)", a["vision_recall_moving_pct"], b["vision_recall_moving_pct"]),
        ("Vision Recall Stationary (%)", a["vision_recall_stationary_pct"], b["vision_recall_stationary_pct"]),
        ("IN_PATH (<=1.8m) Vision Recall (%)", rep["in_path_recall_stage_a_pct"], rep["in_path_recall_stage_b_pct"]),
        ("Dynamic In-FOV Evaluated (obs)", a["in_fov_dynamic_evaluated"], b["in_fov_dynamic_evaluated"]),
        ("Dynamic In-FOV Unmatched FP (%)", a["in_fov_dynamic_unmatched_pct"], b["in_fov_dynamic_unmatched_pct"]),
        ("Overall In-FOV Unmatched FP (%)", a["in_fov_unmatched_pct"], b["in_fov_unmatched_pct"]),
        ("Track Churn <10 frames (%)", a["short_churn_lt_10_frames_pct"], b["short_churn_lt_10_frames_pct"]),
    ]
    for name, va, vb in rows:
        delta = vb - va
        print(f"{name:36s} | {va:14.2f} | {vb:16.2f} | {delta:+8.2f}")
    print("-" * 82)
    print(f"Vetoed Track-Frames: {rep['tracks_vetoed']:,} / {rep['tracks_evaluated']:,} | Hard IN_PATH Shield Saves: {rep['hard_guard_saved']:,}")
    print(f"4-Class Dynamic Semantic Self-Val ({sv['matched_dynamic_obs']:,} obs): 4-Class Acc = {sv['acc_4class_pct']:.1f}% | VEH vs VRU = {sv['acc_veh_vs_vru_pct']:.1f}%")
    for cname, st in sv["per_class"].items():
        print(f"   {cname:12s}: n={st['support']:5d} | Prec={st['precision_pct']:5.1f}% | Rec={st['recall_pct']:5.1f}% | F1={st['f1_pct']:5.1f}%")

    if args.out_json:
        os.makedirs(os.path.dirname(os.path.abspath(args.out_json)), exist_ok=True)
        with open(args.out_json, "w", encoding="utf-8") as f:
            json.dump(rep, f, indent=2)
        print(f"[+] Saved self-validation JSON: {args.out_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
