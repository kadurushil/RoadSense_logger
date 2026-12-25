#!/usr/bin/env python3
"""
========================================================================================
4-Way Smoke-Test Benchmark: Vision vs. Onboard vs. CUSTOM_LIVE vs. CUSTOM_NEW_STAGE_B
(`tools/radar_classifier/compare_live_vs_stage_b.py`)
========================================================================================

Programmatically evaluates:
  1. ONBOARD_TLV3      : Hardware TI AWR1843 firmware tracker (`/radar/tracks`)
  2. CUSTOM_LIVE       : Phone live tracker from `radar/custom_perception_live.bin`
                         recorded before Stage B (`/radar/custom_tracks_live`)
  3. CUSTOM_STAGE_A    : Latest C++17 engine with Stage B OFF (baseline)
  4. CUSTOM_NEW_STAGE_B: Latest C++17 engine with Stage B ACTIVE (`/radar/custom_tracks`)

All evaluated frame-for-frame against YOLO26 Vision ground truth on the exact same session,
including overall/moving/stationary/range-binned recall, IN_PATH (<=1.8m) recall,
Dynamic & Overall In-FOV unmatched (FP) rate, standstill clutter, track churn,
spatial MAE, and 4-class dynamic semantic confusion matrix.
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import os
import sys
from collections import Counter
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from tools.radar_characterization.session_reader import load_raw_session
from tools.radar_characterization.vision_radar_profiler import normalize_vision_class
from tools.radar_perception_core.data_models import EgoHint
from tools.radar_perception_core.native_engine import NativeRadarPerceptionEngine
from tools.radar_perception_core.profile import RadarSensorProfile
from tools.radar_perception_core.replay_benchmark import _eval_tracker_stream, _prescan_source_mcap
from tools.radar_perception_core.sidecar_reader import read_live_sidecar, sidecar_path_for_session

CLASSES_4 = ("CAR", "TRUCK_BUS", "TWO_WHEELER", "PEDESTRIAN")
NORM_TO_FINE = {
    "car": "CAR",
    "truck_bus": "TRUCK_BUS",
    "two_wheeler": "TWO_WHEELER",
    "person": "PEDESTRIAN",
}


def run_4way_benchmark(
    session_dir: str,
    vision_json: str,
    source_mcap: Optional[str] = None,
    z_sign: float = -1.0,
) -> Dict[str, Any]:
    sess = load_raw_session(session_dir, vision_json_path=vision_json)
    n_total = len(sess.radar_frames)

    if source_mcap is None:
        mcaps = sorted(glob.glob(os.path.join(session_dir, "*.mcap")))
        source_mcap = mcaps[0] if mcaps else None
    wheel_speeds = None
    if source_mcap and os.path.isfile(source_mcap):
        wheel_speeds, _ = _prescan_source_mcap(source_mcap, sess)

    # Load CUSTOM_LIVE sidecar recorded on device
    sc_path = sidecar_path_for_session(session_dir)
    live_hdr, live_frames = read_live_sidecar(sc_path)
    live_by_seq = {int(lf.radar_frame_seq): lf for lf in live_frames}
    live_mono = np.array([int(lf.host_mono_ns) for lf in live_frames], dtype=np.int64) if live_frames else np.empty(0, dtype=np.int64)

    # Two C++17 native engines: Stage A (OFF) and Stage B (ACTIVE, exact match to MCAP /radar/custom_tracks)
    prof_a = RadarSensorProfile.load_default()
    prof_a.z_sign = float(z_sign)
    prof_a.stage_b_mode = 0

    prof_b = RadarSensorProfile.load_default()
    prof_b.z_sign = float(z_sign)
    prof_b.stage_b_mode = 2

    eng_a = NativeRadarPerceptionEngine(profile=prof_a)
    eng_b = NativeRadarPerceptionEngine(profile=prof_b)

    onboard_stream: List[List[Tuple[int, float, float, bool]]] = []
    live_stream: List[List[Tuple[int, float, float, bool]]] = []
    stage_a_stream: List[List[Tuple[int, float, float, bool]]] = []
    stage_b_stream: List[List[Tuple[int, float, float, bool]]] = []
    standstill_flags: List[bool] = []

    live_matched_frames = 0
    in_path_vis_tot = 0
    in_path_hits = {"onboard": 0, "live": 0, "stage_a": 0, "stage_b": 0}
    cm_counts: Dict[Tuple[str, str], int] = Counter()
    stage_b_class_counts: Counter = Counter()
    live_class_counts: Counter = Counter()

    prev_ns: Optional[int] = None
    try:
        for idx, rf in enumerate(sess.radar_frames):
            dt_s = 0.05 if prev_ns is None else max(0.01, min(0.25, (rf.mono_ns - prev_ns) * 1e-9))
            prev_ns = rf.mono_ns

            ws = float(wheel_speeds[idx]) if (wheel_speeds is not None and idx < len(wheel_speeds) and math.isfinite(wheel_speeds[idx])) else float("nan")
            eh = EgoHint(
                can_valid=bool(rf.can_valid),
                can_speed_mps=float(rf.can_speed_mps),
                can_yaw_rate_radps=float(rf.can_yaw_rate_radps),
                can_imu_stuck=bool(rf.can_imu_stuck),
                phone_yaw_rate_radps=float(rf.phone_yaw_rate_radps),
                phone_gyro_norm_radps=float(rf.phone_gyro_norm_radps),
                gnss_speed_mps=float(rf.gnss_speed_mps),
                wheel_speed_mps=ws,
            )

            pts = rf.points
            xr = pts["x"] if len(pts) > 0 else np.empty(0, dtype=np.float32)
            yr = pts["y"] if len(pts) > 0 else np.empty(0, dtype=np.float32)
            zr = pts["z"] if len(pts) > 0 else np.empty(0, dtype=np.float32)
            vr = pts["doppler"] if len(pts) > 0 else np.empty(0, dtype=np.float32)
            snr = pts["snr_db"] if len(pts) > 0 else np.empty(0, dtype=np.float32)

            res_a = eng_a.process_frame(xr, yr, zr, vr, snr, dt_s=dt_s, ego_hint=eh, frame_number=rf.frame_number, mono_ns=rf.mono_ns, build_grid_snapshot=False)
            res_b = eng_b.process_frame(xr, yr, zr, vr, snr, dt_s=dt_s, ego_hint=eh, frame_number=rf.frame_number, mono_ns=rf.mono_ns, build_grid_snapshot=False)

            standstill_flags.append(bool(res_b.ego_state.is_standstill))

            # 1. Onboard TLV 3
            ob_trks: List[Tuple[int, float, float, bool]] = []
            if len(rf.tracks) > 0:
                for tr in rf.tracks:
                    if int(tr["state"]) in (3, 4):
                        ob_trks.append((int(tr["tid"]), float(tr["x"]), float(tr["y"]), bool(tr["is_stationary"] != 0)))
            onboard_stream.append(ob_trks)

            # 2. CUSTOM_LIVE sidecar
            lf = live_by_seq.get(int(rf.frame_number))
            if lf is None and live_mono.size > 0:
                pos = int(np.searchsorted(live_mono, rf.mono_ns))
                best_i = -1
                best_dt = 30_000_000
                for cand in (pos - 1, pos):
                    if 0 <= cand < len(live_frames):
                        dt_ns = abs(int(live_mono[cand]) - int(rf.mono_ns))
                        if dt_ns < best_dt:
                            best_dt = dt_ns
                            best_i = cand
                if best_i >= 0:
                    lf = live_frames[best_i]
            if lf is not None:
                live_matched_frames += 1
                lv_trks = [(int(t.tid), float(t.x), float(t.y), bool(t.is_stationary)) for t in lf.tracks if t.is_confirmed_or_coasted]
                for t in lf.tracks:
                    if t.is_confirmed_or_coasted:
                        live_class_counts[t.class_hint] += 1
            else:
                lv_trks = []
            live_stream.append(lv_trks)

            # 3. CUSTOM_STAGE_A & 4. CUSTOM_NEW_STAGE_B
            sa_trks = [(int(t.tid), float(t.x), float(t.y), bool(t.is_stationary)) for t in res_a.confirmed_tracks]
            sb_trks = [(int(t.tid), float(t.x), float(t.y), bool(t.is_stationary)) for t in res_b.confirmed_tracks]
            stage_a_stream.append(sa_trks)
            stage_b_stream.append(sb_trks)
            for t in res_b.confirmed_tracks:
                stage_b_class_counts[t.class_hint] += 1

            # Per-frame IN_PATH recall & 4-class dynamic semantic confusion matrix
            v_idx = sess.radar_to_vision_idx[idx] if idx < len(sess.radar_to_vision_idx) else -1
            if v_idx >= 0 and sess.has_vision:
                vf = sess.vision_frames[v_idx]
                for vt in vf.tracks:
                    if vt.confidence < 0.35 or not (3.0 <= vt.range_m <= 60.0):
                        continue
                    if abs(vt.x_radar_m) <= 1.8:
                        in_path_vis_tot += 1
                        if any(math.hypot(x - vt.x_radar_m, y - vt.y_radar_m) <= 3.0 for _, x, y, _ in ob_trks):
                            in_path_hits["onboard"] += 1
                        if any(math.hypot(x - vt.x_radar_m, y - vt.y_radar_m) <= 3.0 for _, x, y, _ in lv_trks):
                            in_path_hits["live"] += 1
                        if any(math.hypot(x - vt.x_radar_m, y - vt.y_radar_m) <= 3.0 for _, x, y, _ in sa_trks):
                            in_path_hits["stage_a"] += 1
                        if any(math.hypot(x - vt.x_radar_m, y - vt.y_radar_m) <= 3.0 for _, x, y, _ in sb_trks):
                            in_path_hits["stage_b"] += 1

                    gt_cls = NORM_TO_FINE.get(normalize_vision_class(vt.class_name), "CAR")
                    best_d = 3.0
                    best_pred = None
                    for t in res_b.confirmed_tracks:
                        if t.is_stationary or t.class_hint not in CLASSES_4:
                            continue
                        d = math.hypot(t.x - vt.x_radar_m, t.y - vt.y_radar_m)
                        if d < best_d:
                            best_d = d
                            best_pred = t.class_hint
                    if best_pred is not None:
                        cm_counts[(gt_cls, best_pred)] += 1
    finally:
        eng_a.close()
        eng_b.close()

    m_ob = _eval_tracker_stream(sess, onboard_stream, standstill_flags)
    m_lv = _eval_tracker_stream(sess, live_stream, standstill_flags)
    m_sa = _eval_tracker_stream(sess, stage_a_stream, standstill_flags)
    m_sb = _eval_tracker_stream(sess, stage_b_stream, standstill_flags)

    for key, m in (("onboard", m_ob), ("live", m_lv), ("stage_a", m_sa), ("stage_b", m_sb)):
        m["in_path_vision_recall_pct"] = round(100.0 * in_path_hits[key] / max(in_path_vis_tot, 1), 2)

    cm = [[cm_counts[(gt, pr)] for pr in CLASSES_4] for gt in CLASSES_4]
    tot_cls = sum(cm_counts.values())
    correct_cls = sum(cm_counts[(c, c)] for c in CLASSES_4)
    veh_set = {"CAR", "TRUCK_BUS"}
    coarse_ok = sum(v for (gt, pr), v in cm_counts.items() if (gt in veh_set) == (pr in veh_set))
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
        "frames_total": n_total,
        "live_sidecar_abi": live_hdr.abi_version if live_hdr else None,
        "live_sidecar_frames_aligned": live_matched_frames,
        "in_path_vision_obs": in_path_vis_tot,
        "onboard_tlv3": m_ob,
        "custom_live": m_lv,
        "custom_stage_a": m_sa,
        "custom_new_stage_b": m_sb,
        "live_class_distribution": dict(live_class_counts),
        "stage_b_class_distribution": dict(stage_b_class_counts),
        "stage_b_yolo_4class_self_val": {
            "matched_dynamic_obs": tot_cls,
            "acc_4class_pct": round(100.0 * correct_cls / max(tot_cls, 1), 2),
            "acc_veh_vs_vru_pct": round(100.0 * coarse_ok / max(tot_cls, 1), 2),
            "classes": list(CLASSES_4),
            "confusion_matrix": cm,
            "per_class": per_class,
        },
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="4-Way Vision vs Onboard vs CUSTOM_LIVE vs CUSTOM_NEW_STAGE_B Benchmark")
    parser.add_argument("--session", required=True)
    parser.add_argument("--vision-json", required=True)
    parser.add_argument("--out-json", required=True)
    parser.add_argument("--out-md", required=True)
    args = parser.parse_args(argv)

    rep = run_4way_benchmark(args.session, args.vision_json)
    os.makedirs(os.path.dirname(os.path.abspath(args.out_json)), exist_ok=True)
    with open(args.out_json, "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=2)

    ob = rep["onboard_tlv3"]
    lv = rep["custom_live"]
    sa = rep["custom_stage_a"]
    sb = rep["custom_new_stage_b"]
    sv = rep["stage_b_yolo_4class_self_val"]

    rows = [
        ("Overall Vision Recall (%)", "vision_recall_overall_pct"),
        ("IN_PATH (<=1.8m) Vision Recall (%)", "in_path_vision_recall_pct"),
        ("Moving Vision Recall (%)", "vision_recall_moving_pct"),
        ("Stationary Vision Recall (%)", "vision_recall_stationary_pct"),
        ("Vision Recall 0–20 m (%)", ("vision_recall_by_range_pct", "0-20m")),
        ("Vision Recall 20–40 m (%)", ("vision_recall_by_range_pct", "20-40m")),
        ("Vision Recall 40–70 m (%)", ("vision_recall_by_range_pct", "40-70m")),
        ("In-FOV Dynamic Tracks Evaluated", "in_fov_dynamic_evaluated"),
        ("In-FOV Dynamic Unmatched FP (%)", "in_fov_dynamic_unmatched_pct"),
        ("In-FOV Overall Unmatched FP (%)", "in_fov_unmatched_pct"),
        ("Standstill Mean Tracks / Frame", "standstill_mean_tracks"),
        ("Moving Mean Tracks / Frame", "moving_mean_tracks"),
        ("Short Track Churn <10 fr (%)", "short_churn_lt_10_frames_pct"),
        ("Median Track Lifespan (frames)", "median_lifespan_frames"),
        ("Longitudinal MAE <35m (m)", "lon_mae_lt35m"),
        ("Lateral MAE <35m (m)", "lat_mae_lt35m"),
    ]

    def _get(d: Dict[str, Any], k: Any) -> float:
        if isinstance(k, tuple):
            return float(d[k[0]][k[1]])
        return float(d[k])

    md_lines = [
        f"# 4-Way Benchmark: `{rep['session_id']}` (Vision vs. Onboard vs. `CUSTOM_LIVE` vs. `CUSTOM_NEW_STAGE_B`)",
        "",
        f"- **Frames Evaluated:** `{rep['frames_total']:,}` (`CUSTOM_LIVE` aligned: `{rep['live_sidecar_frames_aligned']:,}` frames, ABI `{rep['live_sidecar_abi']}`)",
        f"- **Comparison MCAP:** `reports/phase2_benchmarks/session_20261218_143022_live_vs_stage_b.mcap`",
        "  - `/radar/custom_tracks_live` = `CUSTOM_LIVE` (Dec 18 phone live tracker before Stage B)",
        "  - `/radar/custom_tracks` = `CUSTOM_NEW_STAGE_B` (New C++17 engine with Stage B `tau_real=0.15` + 4-class dynamic classifier)",
        "  - `/radar/tracks` = `ONBOARD_TLV3` (TI AWR1843 firmware tracker)",
        "  - `/vision/geo_tracks` + `/vision/2d_boxes` = YOLO26 Vision reference",
        "",
        "## 1. Side-by-Side Quantitative Scorecard",
        "",
        "| Metric | ONBOARD TLV3 | CUSTOM_LIVE (Dec 18) | CUSTOM_STAGE_A (Base) | CUSTOM_NEW_STAGE_B | Delta (NEW vs LIVE) | Delta (NEW vs Stage A) |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for label, key in rows:
        v_ob, v_lv, v_sa, v_sb = _get(ob, key), _get(lv, key), _get(sa, key), _get(sb, key)
        d_lv = v_sb - v_lv
        d_sa = v_sb - v_sa
        if key == "in_fov_dynamic_evaluated":
            md_lines.append(f"| {label} | `{int(v_ob):,}` | `{int(v_lv):,}` | `{int(v_sa):,}` | **`{int(v_sb):,}`** | `{int(d_lv):+,}` | `{int(d_sa):+,}` |")
        else:
            md_lines.append(f"| {label} | `{v_ob:.2f}` | `{v_lv:.2f}` | `{v_sa:.2f}` | **`{v_sb:.2f}`** | `{d_lv:+.2f}` | `{d_sa:+.2f}` |")

    md_lines += [
        "",
        "## 2. Stage B Radar-Only 4-Class Dynamic Semantic Self-Validation (vs. YOLO26)",
        "",
        f"- **Matched Dynamic Observations:** `{sv['matched_dynamic_obs']:,}`",
        f"- **`VEHICLE` vs. `VRU` Accuracy:** **`{sv['acc_veh_vs_vru_pct']:.2f}%`**",
        f"- **Exact 4-Class Accuracy:** **`{sv['acc_4class_pct']:.2f}%`**",
        "",
        "| Radar Dynamic Class | Vision Support | Precision | Recall | F1 |",
        "|---|---:|---:|---:|---:|",
    ]
    for cname in CLASSES_4:
        st = sv["per_class"][cname]
        md_lines.append(f"| `{cname}` | `{st['support']:,}` | `{st['precision_pct']:.1f}%` | `{st['recall_pct']:.1f}%` | `{st['f1_pct']:.1f}%` |")

    md_lines += [
        "",
        "## 3. Track Class Distribution (`CUSTOM_LIVE` vs. `CUSTOM_NEW_STAGE_B`)",
        "",
        f"- **`CUSTOM_LIVE` (Dec 18):** `{rep['live_class_distribution']}`",
        f"- **`CUSTOM_NEW_STAGE_B`:** `{rep['stage_b_class_distribution']}`",
        "",
    ]

    with open(args.out_md, "w", encoding="utf-8") as f:
        f.write("\n".join(md_lines))

    print("\n".join(md_lines))
    print(f"\n[+] Saved JSON: {args.out_json}")
    print(f"[+] Saved MD:   {args.out_md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
