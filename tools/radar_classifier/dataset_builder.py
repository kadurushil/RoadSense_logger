#!/usr/bin/env python3
"""
========================================================================================
Phase 0: Occlusion-Aware & FOV-Aware Vision Auto-Labeling Dataset Builder
(`tools/radar_classifier/dataset_builder.py`)
========================================================================================

Replays all Vision-matched RoadSense sessions through `NativeRadarPerceptionEngine`,
extracts the 45 track-level features (`FEATURE_NAMES`) per frame, and auto-labels every
track using YOLO26 Vision tracks as the automated offline Teacher under our strict
4-Bucket Protocol:
  1. Verified Road Users (`CAR`, `TRUCK_BUS`, `TWO_WHEELER`, `PEDESTRIAN`)
  2. Verified Static Infrastructure (`WALL_BUILDING`, `FOLIAGE`, `POLE`)
  3. Clean Hard-Negative Ghosts (`HARD_NOISE_GHOST` — unoccluded in-FOV, R<=40m, 0 near-miss YOLO)
  4. Masked Ambiguous (`IGNORE` — out-of-FOV, border, R>40m unmatched, or behind closer YOLO box)
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import os
import sys
import time
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from tools.radar_characterization.projection import (
    CameraCalib,
    compute_reliable_camera_fov_mask,
    project_radar_points_to_image,
)
from tools.radar_characterization.session_reader import (
    AlignedSession,
    VisionTrackRecord,
    discover_sessions_and_vision,
    load_raw_session,
)
from tools.radar_characterization.vision_radar_profiler import normalize_vision_class
from tools.radar_classifier.feature_extractor import FEATURE_NAMES, NUM_FEATURES, TrackFeatureExtractor
from tools.radar_perception_core.data_models import (
    EgoHint,
    SEMANTIC_SOURCE_SCENE_PROMOTED,
    ZONE_DRIVABLE_ROAD,
    TrackOutput,
)
from tools.radar_perception_core.native_engine import NativeRadarPerceptionEngine
from tools.radar_perception_core.profile import RadarSensorProfile
from tools.radar_perception_core.replay_benchmark import _prescan_source_mcap

LABEL_NAMES: Tuple[str, ...] = (
    "IGNORE",            # 0
    "HARD_NOISE_GHOST",  # 1
    "CAR",               # 2
    "TRUCK_BUS",         # 3
    "TWO_WHEELER",       # 4
    "PEDESTRIAN",        # 5
    "STATIC_STRUCT",     # 6 (WALL_BARRIER / POLE / DOGMa-confirmed structure)
)
LABEL_TO_ID = {name: i for i, name in enumerate(LABEL_NAMES)}

# Strict session-grouped split (ZERO frame-level leakage!)
VAL_SESSIONS = {
    "session_20261209_172815",
    "session_20261216_165154",
    "session_20261217_170854",
}
HOLDOUT_1218 = {"session_20261218_143022"}
HOLDOUT_1224 = {"session_20261224_114349", "session_20261224_113828"}


def _session_split(session_id: str) -> str:
    if session_id in VAL_SESSIONS:
        return "VAL"
    if session_id in HOLDOUT_1218:
        return "HOLDOUT_1218"
    if session_id in HOLDOUT_1224 or "20261224" in session_id or "DSP_Z_FIX" in session_id:
        return "HOLDOUT_1224"
    return "TRAIN"


def _find_session_mcap(raw_dir: str) -> Optional[str]:
    if not raw_dir or not os.path.isdir(raw_dir):
        return None
    mcaps = sorted(glob.glob(os.path.join(raw_dir, "*.mcap")))
    return mcaps[0] if mcaps else None


def _evaluate_track_vision_match(
    trks: Sequence[TrackOutput],
    v_tracks: Sequence[VisionTrackRecord],
    calib: CameraCalib,
) -> Tuple[List[Optional[str]], np.ndarray, np.ndarray, np.ndarray]:
    """
    Matches every radar track in one frame to YOLO26 Vision tracks with strict:
      - Interior camera FOV check (`in_clean_fov`: 5% border margin)
      - Positive match (`matched_cls`: 2D tri-anchor frustum + quadratic IPM range gate)
      - Near-miss guard (`near_miss`: expanded +25% box & +-6m range -> prevents false NOISE!)
      - Ray-occluder guard (`occluded`: projected pixel falls behind a closer YOLO box!)
    """
    n = len(trks)
    matched_cls: List[Optional[str]] = [None] * n
    in_clean_fov = np.zeros(n, dtype=bool)
    near_miss = np.zeros(n, dtype=bool)
    occluded = np.zeros(n, dtype=bool)
    if n == 0:
        return matched_cls, in_clean_fov, near_miss, occluded

    tx = np.array([t.x for t in trks], dtype=np.float64)
    ty = np.array([t.y for t in trks], dtype=np.float64)
    tr = np.hypot(tx, ty)

    fov_base = compute_reliable_camera_fov_mask(tx, ty, calib)
    u_g, v_g, _, ok_g = project_radar_points_to_image(tx, ty, -calib.radar_height_m, calib)
    u_m, v_m, _, ok_m = project_radar_points_to_image(tx, ty, 0.0, calib)
    u_u, v_u, _, ok_u = project_radar_points_to_image(tx, ty, 0.55, calib)

    # Interior 5% image border guard so partial-edge objects are never called NOISE
    margin_u = 0.05 * calib.width
    u_ref = np.where(ok_m, u_m, np.where(ok_g, u_g, u_u))
    ok_any = ok_g | ok_m | ok_u
    in_clean_fov = fov_base & ok_any & (u_ref >= margin_u) & (u_ref <= (calib.width - margin_u))

    if not v_tracks:
        return matched_cls, in_clean_fov, near_miss, occluded

    best_score = np.full(n, np.inf, dtype=np.float64)
    for vt in v_tracks:
        if vt.confidence < 0.30:
            continue
        x1, y1, x2, y2 = vt.bbox_2d
        bw = max(x2 - x1, 1.0)
        bh = max(y2 - y1, 1.0)
        v_rng = max(vt.range_m, 2.0)

        # Standard positive match box
        pad_x = max(bw * 0.16, 16.0)
        pad_y = 14.0
        bx1, bx2 = x1 - pad_x, x2 + pad_x
        by1, by2 = y1 - pad_y, y2 + pad_y

        hit_g = ok_g & (u_g >= bx1) & (u_g <= bx2) & (v_g >= by1) & (v_g <= by2)
        hit_m = ok_m & (u_m >= bx1) & (u_m <= bx2) & (v_m >= by1) & (v_m <= by2)
        hit_u = ok_u & (u_u >= bx1) & (u_u <= bx2) & (v_u >= by1) & (v_u <= by2)
        in_box = hit_g | hit_m | hit_u

        # Expanded near-miss / occluder box
        epad_x = max(bw * 0.28, 28.0)
        epad_y = max(bh * 0.12, 20.0)
        ex1, ex2 = x1 - epad_x, x2 + epad_x
        ey1, ey2 = y1 - epad_y, y2 + epad_y
        in_exp = (
            (ok_g & (u_g >= ex1) & (u_g <= ex2) & (v_g >= ey1) & (v_g <= ey2))
            | (ok_m & (u_m >= ex1) & (u_m <= ex2) & (v_m >= ey1) & (v_m <= ey2))
            | (ok_u & (u_u >= ex1) & (u_u <= ex2) & (v_u >= ey1) & (v_u <= ey2))
        )

        dr = np.abs(tr - v_rng)
        max_dr = max(4.0, 0.16 * v_rng + 0.0025 * (v_rng * v_rng))
        d_lat = np.abs(tx - vt.x_radar_m)
        max_dlat = max(2.4, 0.16 * v_rng)

        # Ray-occlusion check: a closer YOLO object sits directly in front of the radar track
        occ_m = in_exp & (tr > v_rng + 1.5)
        occluded |= occ_m

        # Near-miss check (prevents slight IPM depth error from creating fake NOISE labels)
        nm_m = in_exp & (dr <= max(6.0, max_dr * 1.4))
        near_miss |= nm_m

        # High-confidence positive match
        if vt.confidence < 0.35:
            continue
        ok_pos = in_box & (dr <= max_dr) & ((v_rng > 25.0) | (d_lat <= max_dlat))
        if not np.any(ok_pos):
            continue

        u_best = np.where(hit_m, u_m, np.where(hit_g, u_g, u_u))
        cx_box = 0.5 * (x1 + x2)
        score = (dr / max_dr) + 0.35 * (np.abs(u_best - cx_box) / max(bw, 10.0))
        norm_cls = normalize_vision_class(vt.class_name)
        for idx in np.flatnonzero(ok_pos):
            if score[idx] < best_score[idx]:
                best_score[idx] = score[idx]
                matched_cls[idx] = norm_cls

    return matched_cls, in_clean_fov, near_miss, occluded


def process_session(
    sess: AlignedSession,
    raw_dir: str,
    profile: RadarSensorProfile,
) -> Dict[str, Any]:
    """Replays one session, extracts 45-feature rows, and computes track-level Vision labels."""
    mcap_path = _find_session_mcap(raw_dir)
    wheel_speeds: Optional[List[float]] = None
    if mcap_path:
        try:
            wheel_speeds, _ = _prescan_source_mcap(mcap_path, sess)
        except Exception as exc:
            print(f"    [!] Wheel-speed prescan skipped for {sess.session_id}: {exc}")

    eng = NativeRadarPerceptionEngine(profile=profile)
    extractor = TrackFeatureExtractor()

    # Pass 1: Replay & collect per-row features + per-track Vision match evidence
    feat_chunks: List[np.ndarray] = []
    meta_tids: List[int] = []
    meta_frames: List[int] = []
    meta_is_stat: List[int] = []
    meta_in_fov: List[int] = []
    meta_range: List[float] = []

    # Track-level evidence accumulators
    trk_cls_votes: Dict[int, Counter] = defaultdict(Counter)
    trk_clean_fov_frames: Dict[int, int] = defaultdict(int)
    trk_matched_frames: Dict[int, int] = defaultdict(int)
    trk_nearmiss_frames: Dict[int, int] = defaultdict(int)
    trk_occluded_frames: Dict[int, int] = defaultdict(int)
    trk_min_range: Dict[int, float] = {}
    trk_is_stat: Dict[int, bool] = {}
    trk_class_hints: Dict[int, Counter] = defaultdict(Counter)
    trk_sem_src: Dict[int, Counter] = defaultdict(Counter)
    trk_zones: Dict[int, Counter] = defaultdict(Counter)
    trk_sample_xy: Dict[int, Tuple[int, float, float, float]] = {}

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

        trks, feats = extractor.extract_frame(
            frame_idx=idx, dt_s=dt_s,
            xr=pts["x"], yr=pts["y"], zr_up=zr_up, vr=pts["doppler"], snr_db=pts["snr_db"],
            result=res,
        )
        if not trks:
            continue

        v_idx = sess.radar_to_vision_idx[idx] if idx < len(sess.radar_to_vision_idx) else -1
        if v_idx >= 0 and sess.has_vision:
            v_tracks = sess.vision_frames[v_idx].tracks
            m_cls, clean_fov, nm, occ = _evaluate_track_vision_match(trks, v_tracks, sess.calib)
        else:
            m_cls = [None] * len(trks)
            clean_fov = np.zeros(len(trks), dtype=bool)
            nm = np.zeros(len(trks), dtype=bool)
            occ = np.zeros(len(trks), dtype=bool)

        feat_chunks.append(feats)
        for ti, t in enumerate(trks):
            tid = int(t.tid)
            r_m = math.hypot(t.x, t.y)
            meta_tids.append(tid)
            meta_frames.append(idx)
            meta_is_stat.append(1 if t.is_stationary else 0)
            meta_in_fov.append(1 if clean_fov[ti] else 0)
            meta_range.append(r_m)

            trk_is_stat[tid] = bool(t.is_stationary)
            trk_class_hints[tid][t.class_hint] += 1
            trk_sem_src[tid][t.semantic_source] += 1
            trk_zones[tid][int(feats[ti, FEATURE_NAMES.index("scene_zone")])] += 1
            if tid not in trk_min_range or r_m < trk_min_range[tid]:
                trk_min_range[tid] = r_m
            if tid not in trk_sample_xy:
                trk_sample_xy[tid] = (idx, float(t.x), float(t.y), float(t.excess_snr_mean))

            if clean_fov[ti]:
                trk_clean_fov_frames[tid] += 1
                if m_cls[ti] is not None:
                    trk_matched_frames[tid] += 1
                    trk_cls_votes[tid][m_cls[ti]] += 1
                if nm[ti]:
                    trk_nearmiss_frames[tid] += 1
                if occ[ti]:
                    trk_occluded_frames[tid] += 1

    # Pass 2: Assign strict 4-Bucket Track-Level Ground Truth Labels
    tid_to_label: Dict[int, int] = {}
    sample_ghosts: List[Dict[str, Any]] = []
    sample_positives: List[Dict[str, Any]] = []

    cls_map = {
        "car": LABEL_TO_ID["CAR"],
        "truck_bus": LABEL_TO_ID["TRUCK_BUS"],
        "two_wheeler": LABEL_TO_ID["TWO_WHEELER"],
        "person": LABEL_TO_ID["PEDESTRIAN"],
    }

    for tid in trk_is_stat:
        cf = trk_clean_fov_frames.get(tid, 0)
        mf = trk_matched_frames.get(tid, 0)
        nmf = trk_nearmiss_frames.get(tid, 0)
        occf = trk_occluded_frames.get(tid, 0)
        min_r = trk_min_range.get(tid, 99.0)
        is_stat = trk_is_stat[tid]
        dom_hint = trk_class_hints[tid].most_common(1)[0][0]
        dom_src = trk_sem_src[tid].most_common(1)[0][0]
        dom_zone = trk_zones[tid].most_common(1)[0][0]

        lbl = LABEL_TO_ID["IGNORE"]

        # Bucket 1: Verified YOLO Road-User Positive
        if mf >= 2 and cf > 0 and (mf / cf) >= 0.35:
            maj_cls = trk_cls_votes[tid].most_common(1)[0][0]
            lbl = cls_map.get(maj_cls, LABEL_TO_ID["CAR"])
            if len(sample_positives) < 5:
                f0, sx, sy, ssnr = trk_sample_xy[tid]
                sample_positives.append({
                    "session": sess.session_id, "tid": tid, "label": LABEL_NAMES[lbl],
                    "frame": f0, "x": round(sx, 2), "y": round(sy, 2), "snr": round(ssnr, 1),
                    "matched": mf, "fov_fr": cf,
                })

        # Bucket 2: Verified Static Infrastructure (POLE / WALL_BARRIER / Scene-Promoted)
        elif mf == 0 and (dom_hint in ("POLE", "WALL_BARRIER") or dom_src == SEMANTIC_SOURCE_SCENE_PROMOTED):
            lbl = LABEL_TO_ID["STATIC_STRUCT"]

        # Bucket 3: Clean Hard-Negative Ghost / Noise (zero YOLO matches, zero near-misses, zero occlusions!)
        elif mf == 0 and nmf == 0 and occf == 0 and cf >= 2:
            if (not is_stat) and min_r <= 40.0:
                lbl = LABEL_TO_ID["HARD_NOISE_GHOST"]
            elif is_stat and min_r <= 30.0 and dom_zone == ZONE_DRIVABLE_ROAD and dom_hint == "STATIC_HAZARD":
                lbl = LABEL_TO_ID["HARD_NOISE_GHOST"]

            if lbl == LABEL_TO_ID["HARD_NOISE_GHOST"] and len(sample_ghosts) < 6:
                f0, sx, sy, ssnr = trk_sample_xy[tid]
                sample_ghosts.append({
                    "session": sess.session_id, "tid": tid, "is_stat": is_stat,
                    "frame": f0, "x": round(sx, 2), "y": round(sy, 2), "snr": round(ssnr, 1),
                    "fov_fr": cf,
                })

        tid_to_label[tid] = lbl

    if not feat_chunks:
        return {
            "X": np.empty((0, NUM_FEATURES), dtype=np.float32),
            "y": np.empty(0, dtype=np.int8),
            "tids": np.empty(0, dtype=np.int32),
            "frames": np.empty(0, dtype=np.int32),
            "is_stat": np.empty(0, dtype=np.int8),
            "in_fov": np.empty(0, dtype=np.int8),
            "counts": {},
            "track_counts": {},
            "sample_ghosts": [],
            "sample_positives": [],
        }

    X = np.vstack(feat_chunks)
    y = np.array([tid_to_label[tid] for tid in meta_tids], dtype=np.int8)
    row_counts = {LABEL_NAMES[k]: int(v) for k, v in Counter(y.tolist()).items()}
    trk_counts = {LABEL_NAMES[k]: int(v) for k, v in Counter(tid_to_label.values()).items()}

    return {
        "X": X,
        "y": y,
        "tids": np.asarray(meta_tids, dtype=np.int32),
        "frames": np.asarray(meta_frames, dtype=np.int32),
        "is_stat": np.asarray(meta_is_stat, dtype=np.int8),
        "in_fov": np.asarray(meta_in_fov, dtype=np.int8),
        "counts": row_counts,
        "track_counts": trk_counts,
        "sample_ghosts": sample_ghosts,
        "sample_positives": sample_positives,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Stage B Phase 0 Vision-Supervised Track Dataset Builder")
    parser.add_argument("--out-dir", type=str, default=os.path.join(REPO_ROOT, "reports", "stage_b_dataset"))
    parser.add_argument("--max-frames", type=int, default=None, help="Optional per-session frame cap for fast dry-run")
    args = parser.parse_args(argv)

    os.makedirs(args.out_dir, exist_ok=True)
    t0 = time.time()

    entries = discover_sessions_and_vision(
        [os.path.join(REPO_ROOT, "logs"), r"D:\Work\Android_logs"],
        vision_dir=os.path.join(REPO_ROOT, "tools", "vision", "output", "json"),
        mcap_dir=os.path.join(REPO_ROOT, "tools", "vision", "output", "mcap"),
    )
    vis_entries = [e for e in entries if e["raw_dir"] and e["vision_json"] and os.path.getsize(e["vision_json"]) > 1024]
    print(f"[+] Building Stage B Track Dataset across {len(vis_entries)} Vision-matched raw sessions...")

    profile = RadarSensorProfile.load_default()
    profile.stage_b_mode = 0  # Capture pure Stage A tracks for clean Stage B dataset labeling
    all_X: List[np.ndarray] = []
    all_y: List[np.ndarray] = []
    all_sid_idx: List[np.ndarray] = []
    all_split_idx: List[np.ndarray] = []
    all_tids: List[np.ndarray] = []
    all_frames: List[np.ndarray] = []
    all_is_stat: List[np.ndarray] = []
    all_in_fov: List[np.ndarray] = []

    session_ids: List[str] = []
    split_names = ("TRAIN", "VAL", "HOLDOUT_1218", "HOLDOUT_1224")
    split_to_id = {s: i for i, s in enumerate(split_names)}
    per_session_summary: List[Dict[str, Any]] = []
    sample_ghosts: List[Dict[str, Any]] = []
    sample_positives: List[Dict[str, Any]] = []

    for s_idx, ent in enumerate(vis_entries):
        sid = ent["session_id"]
        split = _session_split(sid)
        ts = time.perf_counter()
        sess = load_raw_session(ent["raw_dir"], vision_json_path=ent["vision_json"], max_frames=args.max_frames)
        res = process_session(sess, ent["raw_dir"], profile)
        elapsed_s = time.perf_counter() - ts

        n_rows = res["X"].shape[0]
        session_ids.append(sid)
        all_X.append(res["X"])
        all_y.append(res["y"])
        all_sid_idx.append(np.full(n_rows, s_idx, dtype=np.int16))
        all_split_idx.append(np.full(n_rows, split_to_id[split], dtype=np.int8))
        all_tids.append(res["tids"])
        all_frames.append(res["frames"])
        all_is_stat.append(res["is_stat"])
        all_in_fov.append(res["in_fov"])

        per_session_summary.append({
            "session_id": sid,
            "split": split,
            "radar_frames": len(sess.radar_frames),
            "vision_synced": int(sum(i >= 0 for i in sess.radar_to_vision_idx)),
            "rows": n_rows,
            "row_counts": res["counts"],
            "track_counts": res["track_counts"],
            "elapsed_s": round(elapsed_s, 1),
        })
        sample_ghosts.extend(res["sample_ghosts"][:3])
        sample_positives.extend(res["sample_positives"][:2])

        rc = res["counts"]
        print(
            f"  [{split:12s}] {sid}: {len(sess.radar_frames):5d} fr -> {n_rows:6d} rows "
            f"(NOISE={rc.get('HARD_NOISE_GHOST',0):5d}, CAR={rc.get('CAR',0):5d}, TRK={rc.get('TRUCK_BUS',0):4d}, "
            f"2W={rc.get('TWO_WHEELER',0):4d}, PED={rc.get('PEDESTRIAN',0):4d}, IGN={rc.get('IGNORE',0):5d}) [{elapsed_s:.1f}s]",
            flush=True,
        )

    X_all = np.vstack(all_X)
    y_all = np.concatenate(all_y)
    sid_all = np.concatenate(all_sid_idx)
    split_all = np.concatenate(all_split_idx)
    tid_all = np.concatenate(all_tids)
    frame_all = np.concatenate(all_frames)
    stat_all = np.concatenate(all_is_stat)
    fov_all = np.concatenate(all_in_fov)

    npz_path = os.path.join(args.out_dir, "track_features_v1.npz")
    np.savez_compressed(
        npz_path,
        X=X_all,
        y=y_all,
        session_idx=sid_all,
        split_idx=split_all,
        tid=tid_all,
        frame=frame_all,
        is_stat=stat_all,
        in_fov=fov_all,
    )

    meta = {
        "feature_names": list(FEATURE_NAMES),
        "label_names": list(LABEL_NAMES),
        "split_names": list(split_names),
        "session_ids": session_ids,
        "total_rows": int(X_all.shape[0]),
        "total_labeled_rows": int(np.sum(y_all != 0)),
        "per_session": per_session_summary,
        "sample_ghosts": sample_ghosts[:20],
        "sample_positives": sample_positives[:20],
    }
    meta_path = os.path.join(args.out_dir, "dataset_meta.json")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)

    # Write Markdown audit report
    md_lines = [
        "# Stage B Phase 0 — Vision Auto-Labeled Track Dataset Audit",
        "",
        f"- **Sessions Processed:** `{len(session_ids)}` | **Total Track-Frames:** `{X_all.shape[0]:,}` | **Features:** `{NUM_FEATURES}`",
        f"- **Non-Ignored Labeled Rows:** `{int(np.sum(y_all != 0)):,}` (`{100.0 * np.mean(y_all != 0):.1f}%`)",
        f"- **Build Time:** `{time.time() - t0:.1f} s`",
        "",
        "## 1. Split & Class Breakdown (Track-Frame Rows)",
        "",
        "| Split | Total Rows | HARD_NOISE_GHOST | CAR | TRUCK_BUS | TWO_WHEELER | PEDESTRIAN | STATIC_STRUCT | IGNORE |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for sp_id, sp_name in enumerate(split_names):
        m = split_all == sp_id
        c = Counter(y_all[m].tolist())
        md_lines.append(
            f"| `{sp_name}` | {int(m.sum()):,} | {c[1]:,} | {c[2]:,} | {c[3]:,} | {c[4]:,} | {c[5]:,} | {c[6]:,} | {c[0]:,} |"
        )

    md_lines += [
        "",
        "## 2. Per-Session Inventory",
        "",
        "| Session | Split | Frames | Rows | NOISE | CAR | TRUCK | 2W | PED | STRUCT | IGNORE |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for s in per_session_summary:
        rc = s["row_counts"]
        md_lines.append(
            f"| `{s['session_id']}` | `{s['split']}` | {s['radar_frames']:,} | {s['rows']:,} | "
            f"{rc.get('HARD_NOISE_GHOST',0):,} | {rc.get('CAR',0):,} | {rc.get('TRUCK_BUS',0):,} | "
            f"{rc.get('TWO_WHEELER',0):,} | {rc.get('PEDESTRIAN',0):,} | {rc.get('STATIC_STRUCT',0):,} | {rc.get('IGNORE',0):,} |"
        )

    md_lines += [
        "",
        "## 3. Sample Auto-Labeled `HARD_NOISE_GHOST` Tracks (For Foxglove Spot-Check)",
        "",
        "| Session | Track ID | Static? | First Frame | X (m) | Y (m) | SNR (dB) | In-FOV Frames |",
        "|---|---:|:---:|---:|---:|---:|---:|---:|",
    ]
    for g in sample_ghosts[:20]:
        md_lines.append(
            f"| `{g['session']}` | `{g['tid']}` | `{'S*' if g['is_stat'] else 'D*'}` | {g['frame']} | {g['x']:+.2f} | {g['y']:.2f} | {g['snr']:+.1f} | {g['fov_fr']} |"
        )

    md_path = os.path.join(args.out_dir, "dataset_audit_report.md")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(md_lines) + "\n")

    print(f"\n[OK] Stage B Phase 0 Dataset saved ({time.time() - t0:.1f}s):")
    print(f"     NPZ   : {npz_path} ({os.path.getsize(npz_path)/1e6:.1f} MB)")
    print(f"     Meta  : {meta_path}")
    print(f"     Audit : {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
