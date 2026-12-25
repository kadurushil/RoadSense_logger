#!/usr/bin/env python3
"""
========================================================================================
6-Stage Recall Miss-Attribution Audit (`tools/radar_classifier/miss_attribution_audit.py`)
========================================================================================

Attributes EVERY SINGLE YOLO26 Vision observation (3-70 m, conf >= 0.35) into a
mutually exclusive, 100%-exhaustive waterfall across every perception stage:
  0. HIT_CONFIRMED
  1. VETOED_BY_STAGE_B
  2. ZERO_RAW_POINTS (hardware / occlusion / depth ceiling)
  3a. ONLY_1_RAW_POINT
  3b. ONLY_2_RAW_POINTS
  -- For >= 3 raw TLV 1 points (the true upstream tracker recall gap): --
  4A. HAS_TENTATIVE_DYN_TRACK   (min_hits confirmation latency)
  4B. SCENE_WALL_OR_BEYOND_VETO (ZONE_BOUNDARY/BEYOND or WALL/BUILDING/FOLIAGE overlap)
  4C. MULTIPATH_OR_CLUTTER_TAG  (majority points flagged multipath or non-OBJECT clutter)
  4D. DYN_PTS_UNCLUSTERED       (>=2 clean dynamic pts, no dynamic track formed)
  4E. STATIC_LOW_DOGMA_OCC      (static/slow pts, DOGMa max occ_prob < 0.55)
  4F. STATIC_HIGH_OCC_NO_TRACK  (static pts, DOGMa occ_prob >= 0.55, not promoted to S*)
  4G. SPLIT_STATIC_DYN_JITTER   (points fragmented across static/dynamic/jitter buckets)

Also cross-tabulates every cause by:
  - Moving vs. Stationary
  - IN_PATH (|x| <= 1.8m) vs. Off-Path
  - Range bin (0-20m, 20-40m, 40-70m)
  - YOLO class (person, car, truck, bus, motorcycle)
  - "Onboard TLV3 HIT while Custom MISSED" smoking-gun breakdown!
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import os
import sys
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Sequence

import numpy as np

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from tools.radar_characterization.session_reader import load_raw_session
from tools.radar_perception_core.data_models import (
    CLUTTER_OBJECT,
    EgoHint,
    MOTION_DYNAMIC,
    MOTION_JITTER_AMBIGUOUS,
    MOTION_STATIC,
    TRACK_STATE_TENTATIVE,
    ZONE_DRIVABLE_ROAD,
)
from tools.radar_perception_core.native_engine import NativeRadarPerceptionEngine
from tools.radar_perception_core.profile import RadarSensorProfile
from tools.radar_perception_core.replay_benchmark import _prescan_source_mcap


ORDERED_BUCKETS = [
    "0_HIT_CONFIRMED",
    "1_VETOED_BY_STAGE_B",
    "2_ZERO_RAW_POINTS",
    "3a_ONLY_1_RAW_POINT",
    "3b_ONLY_2_RAW_POINTS",
    "4A_HAS_TENTATIVE_DYN_TRACK",
    "4B_SCENE_WALL_OR_BEYOND_VETO",
    "4C_MULTIPATH_OR_CLUTTER_TAG",
    "4D_DYN_PTS_UNCLUSTERED",
    "4E_STATIC_LOW_DOGMA_OCC",
    "4F_STATIC_HIGH_OCC_NO_TRACK",
    "4G_SPLIT_STATIC_DYN_JITTER",
]


def run_audit(session_dir: str, vision_json: str, z_sign: float = -1.0) -> Dict[str, Any]:
    sess = load_raw_session(session_dir, vision_json_path=vision_json)
    mcaps = sorted(glob.glob(os.path.join(session_dir, "*.mcap")))
    source_mcap = mcaps[0] if mcaps else None
    wheel_speeds = None
    if source_mcap and os.path.isfile(source_mcap):
        wheel_speeds, _ = _prescan_source_mcap(source_mcap, sess)

    prof_a = RadarSensorProfile.load_default()
    prof_a.z_sign = float(z_sign)
    prof_a.stage_b_mode = 0

    prof_b = RadarSensorProfile.load_default()
    prof_b.z_sign = float(z_sign)
    prof_b.stage_b_mode = 2

    eng_a = NativeRadarPerceptionEngine(profile=prof_a)
    eng_b = NativeRadarPerceptionEngine(profile=prof_b)

    counts_all: Counter = Counter()
    counts_mov: Counter = Counter()
    counts_stat: Counter = Counter()
    counts_inpath: Counter = Counter()
    counts_onboard_caught: Counter = Counter()
    counts_by_range: Dict[str, Counter] = defaultdict(Counter)
    counts_by_cls: Dict[str, Counter] = defaultdict(Counter)

    # Extra diagnostics for >=3-pt misses
    tentative_hits_hist: Counter = Counter()
    wall_struct_label_hist: Counter = Counter()
    clutter_hint_hist: Counter = Counter()
    multipath_flag_hist: Counter = Counter()
    static_missed_moving_v_world: List[float] = []
    dyn_unclustered_snr: List[float] = []
    dyn_unclustered_npts: List[int] = []
    high_occ_cell_class_hist: Counter = Counter()
    # Check how many >=3pt misses had a track slightly outside gate (nearest track dist)
    nearest_track_dists_ge3: List[float] = []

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

            v_idx = sess.radar_to_vision_idx[idx] if idx < len(sess.radar_to_vision_idx) else -1
            need_grid = (v_idx >= 0 and sess.has_vision and len(sess.vision_frames[v_idx].tracks) > 0)

            res_a = eng_a.process_frame(xr, yr, zr, vr, snr, dt_s=dt_s, ego_hint=eh, frame_number=rf.frame_number, mono_ns=rf.mono_ns, build_grid_snapshot=False)
            res_b = eng_b.process_frame(xr, yr, zr, vr, snr, dt_s=dt_s, ego_hint=eh, frame_number=rf.frame_number, mono_ns=rf.mono_ns, build_grid_snapshot=need_grid)

            if not need_grid:
                continue

            vf = sess.vision_frames[v_idx]
            valid_v = [vt for vt in vf.tracks if vt.confidence >= 0.35 and 3.0 <= vt.range_m <= 70.0]
            if not valid_v:
                continue

            # Pre-extract track arrays
            conf_b = res_b.confirmed_tracks
            conf_a = res_a.confirmed_tracks
            tent_b = [t for t in res_b.tracks if t.state == TRACK_STATE_TENTATIVE]

            cb_x = np.array([t.x for t in conf_b], dtype=np.float64) if conf_b else np.empty(0)
            cb_y = np.array([t.y for t in conf_b], dtype=np.float64) if conf_b else np.empty(0)
            ca_x = np.array([t.x for t in conf_a], dtype=np.float64) if conf_a else np.empty(0)
            ca_y = np.array([t.y for t in conf_a], dtype=np.float64) if conf_a else np.empty(0)
            tb_x = np.array([t.x for t in tent_b], dtype=np.float64) if tent_b else np.empty(0)
            tb_y = np.array([t.y for t in tent_b], dtype=np.float64) if tent_b else np.empty(0)

            ob_x_l, ob_y_l = [], []
            if len(rf.tracks) > 0:
                for tr in rf.tracks:
                    if int(tr["state"]) in (3, 4):
                        ob_x_l.append(float(tr["x"]))
                        ob_y_l.append(float(tr["y"]))
            ob_x = np.array(ob_x_l, dtype=np.float64) if ob_x_l else np.empty(0)
            ob_y = np.array(ob_y_l, dtype=np.float64) if ob_y_l else np.empty(0)

            px = xr.astype(np.float64)
            py = yr.astype(np.float64)
            ann = res_b.point_annotations
            snap = res_b.occupancy_grid
            structs = res_b.road_corridor.detected_structures if (res_b.road_corridor is not None) else []

            for vt in valid_v:
                vx_m = float(vt.x_radar_m)
                vy_m = float(vt.y_radar_m)
                vr_m = float(vt.range_m)
                max_dlon = max(4.5, 0.20 * vr_m + 0.004 * vr_m * vr_m)
                max_dlat = max(2.5, 0.14 * vr_m)
                r_bin = "0-20m" if vr_m < 20.0 else ("20-40m" if vr_m < 40.0 else "40-70m")
                is_inpath = abs(vx_m) <= 1.8

                hit_ob = bool(len(ob_x) and np.any((np.abs(ob_y - vy_m) <= max_dlon) & (np.abs(ob_x - vx_m) <= max_dlat)))
                hit_b = bool(len(cb_x) and np.any((np.abs(cb_y - vy_m) <= max_dlon) & (np.abs(cb_x - vx_m) <= max_dlat)))

                if hit_b:
                    cause = "0_HIT_CONFIRMED"
                else:
                    hit_a = bool(len(ca_x) and np.any((np.abs(ca_y - vy_m) <= max_dlon) & (np.abs(ca_x - vx_m) <= max_dlat)))
                    if hit_a:
                        cause = "1_VETOED_BY_STAGE_B"
                    else:
                        in_gate = (np.abs(py - vy_m) <= max_dlon) & (np.abs(px - vx_m) <= max_dlat) if len(px) else np.empty(0, dtype=bool)
                        n_pts = int(np.sum(in_gate))
                        if n_pts == 0:
                            cause = "2_ZERO_RAW_POINTS"
                        elif n_pts == 1:
                            cause = "3a_ONLY_1_RAW_POINT"
                        elif n_pts == 2:
                            cause = "3b_ONLY_2_RAW_POINTS"
                        else:
                            # >= 3 raw points present! Diagnose exact stage drop
                            if len(cb_x):
                                d_near = float(np.min(np.hypot(cb_x - vx_m, cb_y - vy_m)))
                                nearest_track_dists_ge3.append(d_near)

                            # 4A: Tentative dynamic track already exists in gate?
                            tent_hits_idx = np.where((np.abs(tb_y - vy_m) <= max_dlon) & (np.abs(tb_x - vx_m) <= max_dlat))[0] if len(tb_x) else np.empty(0, dtype=np.int64)
                            if len(tent_hits_idx) > 0:
                                cause = "4A_HAS_TENTATIVE_DYN_TRACK"
                                best_h = max(int(tent_b[ti].hits) for ti in tent_hits_idx)
                                tentative_hits_hist[best_h] += 1
                            else:
                                mc = ann.motion_class[in_gate]
                                mp = ann.multipath_flag[in_gate]
                                ch = ann.clutter_hint[in_gate]
                                zn = ann.scene_zone[in_gate] if ann.scene_zone.size == len(px) else np.zeros(n_pts, dtype=np.uint8)
                                ex_snr = ann.excess_snr_db[in_gate]
                                wvr = ann.world_vr_mps[in_gate]

                                n_non_road = int(np.sum(zn != ZONE_DRIVABLE_ROAD))
                                # Also check if inside a WALL / BUILDING / FOLIAGE_CURB structure OBB
                                cover_struct = None
                                for st in structs:
                                    if st.label in ("WALL", "BUILDING", "FOLIAGE_CURB"):
                                        if abs(st.cx_m - vx_m) <= (0.5 * st.l_maj_m + 1.5) and abs(st.cy_m - vy_m) <= (0.5 * st.l_maj_m + 1.5):
                                            # Quick rotated OBB check
                                            dx_s = vx_m - st.cx_m
                                            dy_s = vy_m - st.cy_m
                                            ca_s = math.cos(st.angle_rad)
                                            sa_s = math.sin(st.angle_rad)
                                            u = dx_s * ca_s + dy_s * sa_s
                                            v = -dx_s * sa_s + dy_s * ca_s
                                            if abs(u) <= 0.5 * st.l_maj_m + 1.2 and abs(v) <= 0.5 * st.l_min_m + 1.2:
                                                cover_struct = st.label
                                                break

                                n_mp_or_clut = int(np.sum((mp > 0) | (ch != CLUTTER_OBJECT)))
                                n_dyn_clean = int(np.sum((mc == MOTION_DYNAMIC) & (mp == 0) & (ch == CLUTTER_OBJECT)))
                                n_stat = int(np.sum(mc == MOTION_STATIC))
                                n_jit = int(np.sum(mc == MOTION_JITTER_AMBIGUOUS))

                                if n_non_road >= 0.5 * n_pts or cover_struct is not None:
                                    cause = "4B_SCENE_WALL_OR_BEYOND_VETO"
                                    wall_struct_label_hist[cover_struct or "ZONE_NON_ROAD"] += 1
                                elif n_mp_or_clut >= 0.5 * n_pts:
                                    cause = "4C_MULTIPATH_OR_CLUTTER_TAG"
                                    for c_val in ch[ch != CLUTTER_OBJECT]:
                                        clutter_hint_hist[int(c_val)] += 1
                                    for m_val in mp[mp > 0]:
                                        multipath_flag_hist[int(m_val)] += 1
                                elif n_dyn_clean >= 2:
                                    cause = "4D_DYN_PTS_UNCLUSTERED"
                                    dyn_unclustered_snr.append(float(np.mean(ex_snr[mc == MOTION_DYNAMIC])))
                                    dyn_unclustered_npts.append(n_dyn_clean)
                                elif n_stat >= 0.5 * n_pts:
                                    # Check max DOGMa occupancy probability in a +-1.5m box around (vx_m, vy_m)
                                    max_occ = 0.0
                                    dom_ccls = 0
                                    if snap is not None and snap.occ_prob.size > 0:
                                        ix0 = max(0, int((vx_m - 1.5 - snap.x_min_m) / snap.cell_size_m))
                                        ix1 = min(snap.nx - 1, int((vx_m + 1.5 - snap.x_min_m) / snap.cell_size_m))
                                        iy0 = max(0, int((vy_m - 2.0 - snap.y_min_m) / snap.cell_size_m))
                                        iy1 = min(snap.ny - 1, int((vy_m + 2.0 - snap.y_min_m) / snap.cell_size_m))
                                        if ix1 >= ix0 and iy1 >= iy0:
                                            patch = snap.occ_prob[iy0 : iy1 + 1, ix0 : ix1 + 1]
                                            flat_k = int(np.argmax(patch))
                                            max_occ = float(patch.ravel()[flat_k])
                                            dom_ccls = int(snap.cell_class[iy0 : iy1 + 1, ix0 : ix1 + 1].ravel()[flat_k])
                                    if vt.is_moving:
                                        static_missed_moving_v_world.append(float(np.median(np.abs(wvr))))
                                    if max_occ >= 0.55:
                                        cause = "4F_STATIC_HIGH_OCC_NO_TRACK"
                                        high_occ_cell_class_hist[dom_ccls] += 1
                                    else:
                                        cause = "4E_STATIC_LOW_DOGMA_OCC"
                                else:
                                    cause = "4G_SPLIT_STATIC_DYN_JITTER"

                counts_all[cause] += 1
                if vt.is_moving:
                    counts_mov[cause] += 1
                else:
                    counts_stat[cause] += 1
                if is_inpath:
                    counts_inpath[cause] += 1
                if hit_ob and cause != "0_HIT_CONFIRMED":
                    counts_onboard_caught[cause] += 1
                counts_by_range[r_bin][cause] += 1
                counts_by_cls[vt.class_name][cause] += 1
    finally:
        eng_a.close()
        eng_b.close()

    tot = sum(counts_all.values())
    tot_mov = sum(counts_mov.values())
    tot_stat = sum(counts_stat.values())
    tot_inp = sum(counts_inpath.values())
    tot_ob_only = sum(counts_onboard_caught.values())

    return {
        "session_id": sess.session_id,
        "total_vision_obs": tot,
        "moving_vision_obs": tot_mov,
        "stationary_vision_obs": tot_stat,
        "in_path_vision_obs": tot_inp,
        "onboard_hit_custom_miss_obs": tot_ob_only,
        "counts_all": {k: counts_all[k] for k in ORDERED_BUCKETS},
        "counts_mov": {k: counts_mov[k] for k in ORDERED_BUCKETS},
        "counts_stat": {k: counts_stat[k] for k in ORDERED_BUCKETS},
        "counts_inpath": {k: counts_inpath[k] for k in ORDERED_BUCKETS},
        "counts_onboard_caught": {k: counts_onboard_caught[k] for k in ORDERED_BUCKETS},
        "counts_by_range": {r: {k: counts_by_range[r][k] for k in ORDERED_BUCKETS} for r in ("0-20m", "20-40m", "40-70m")},
        "counts_by_cls": {c: {k: counts_by_cls[c][k] for k in ORDERED_BUCKETS} for c in sorted(counts_by_cls.keys())},
        "diagnostics": {
            "tentative_hits_hist": dict(tentative_hits_hist),
            "wall_struct_label_hist": dict(wall_struct_label_hist),
            "clutter_hint_hist": dict(clutter_hint_hist),
            "multipath_flag_hist": dict(multipath_flag_hist),
            "high_occ_cell_class_hist": dict(high_occ_cell_class_hist),
            "static_missed_moving_median_abs_wvr_mps": round(float(np.median(static_missed_moving_v_world)), 3) if static_missed_moving_v_world else None,
            "dyn_unclustered_median_ex_snr_db": round(float(np.median(dyn_unclustered_snr)), 2) if dyn_unclustered_snr else None,
            "dyn_unclustered_median_npts": round(float(np.median(dyn_unclustered_npts)), 1) if dyn_unclustered_npts else None,
            "ge3_miss_nearest_track_p25_p50_m": (
                [round(float(np.percentile(nearest_track_dists_ge3, 25)), 2), round(float(np.percentile(nearest_track_dists_ge3, 50)), 2)]
                if nearest_track_dists_ge3
                else None
            ),
        },
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="6-Stage Recall Miss-Attribution Audit")
    parser.add_argument("--session", required=True)
    parser.add_argument("--vision-json", required=True)
    parser.add_argument("--out-json", required=True)
    args = parser.parse_args(argv)

    rep = run_audit(args.session, args.vision_json)
    os.makedirs(os.path.dirname(os.path.abspath(args.out_json)), exist_ok=True)
    with open(args.out_json, "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=2)

    tot = rep["total_vision_obs"]
    tm = rep["moving_vision_obs"]
    ts = rep["stationary_vision_obs"]
    ti = rep["in_path_vision_obs"]
    tob = rep["onboard_hit_custom_miss_obs"]

    print(f"\n=== 6-STAGE MISS-ATTRIBUTION AUDIT: {rep['session_id']} (N={tot:,} YOLO obs) ===")
    print(f"{'Stage / Root Cause':32s} | {'ALL %':>7s} | {'MOV %':>7s} | {'STAT %':>7s} | {'INPATH%':>7s} | {'OB-Hit Misses':>13s}")
    print("-" * 88)
    for k in ORDERED_BUCKETS:
        ca = rep["counts_all"][k]
        cm = rep["counts_mov"][k]
        cs = rep["counts_stat"][k]
        ci = rep["counts_inpath"][k]
        co = rep["counts_onboard_caught"][k]
        print(
            f"{k:32s} | {100*ca/max(tot,1):6.2f}% | {100*cm/max(tm,1):6.2f}% | "
            f"{100*cs/max(ts,1):6.2f}% | {100*ci/max(ti,1):6.2f}% | {co:6,} ({100*co/max(tob,1):4.1f}%)"
        )
    print("-" * 88)
    print("Diagnostics:", json.dumps(rep["diagnostics"], indent=2))
    print(f"[+] Saved audit JSON: {args.out_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
