#!/usr/bin/env python3
"""
========================================================================================
Pre/Post Refactor 100% Numerical Parity Checker (`verify_refactor_parity.py`)
========================================================================================

WHAT THIS FILE DOES:
  Verifies that refactoring (in Python or C++17 native) produces 100% identical outputs
  against a pre-refactor golden baseline on real recorded radar+CAN+IMU drive logs.

HOW IT WORKS:
  Replays a session frame-by-frame (`--backend python` or `--backend native`), hashes
  all `PointAnnotations`, `zone_grid`, corridor arrays, and periodic occupancy grids
  via SHA-256, and compares every `EgoState`, `TrackOutput`, and `SceneStructureDetection`
  field with `abs_tol=1e-12` (NaN-normalized).
========================================================================================
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from tools.radar_characterization.session_reader import load_raw_session
from tools.radar_perception_core.data_models import EgoHint, PerceptionFrameResult
from tools.radar_perception_core.engine import RadarPerceptionEngine
from tools.radar_perception_core.native_engine import NativeRadarPerceptionEngine, is_native_available
from tools.radar_perception_core.profile import RadarSensorProfile
from tools.radar_perception_core.replay_benchmark import _prescan_source_mcap

FLOAT_ABS_TOL = 1e-12


def _hash_bytes(*chunks: bytes) -> str:
    h = hashlib.sha256()
    for ch in chunks:
        h.update(ch)
    return h.hexdigest()


def _hash_float_array(arr: Optional[np.ndarray]) -> Optional[str]:
    if arr is None:
        return None
    a = np.asarray(arr, dtype=np.float32)
    # Normalize NaN bit patterns and -0.0 -> +0.0 for deterministic hashing
    a = np.where(np.isnan(a), np.float32(np.nan), a)
    a = np.where(a == 0.0, np.float32(0.0), a)
    return _hash_bytes(np.ascontiguousarray(a).tobytes())


def _safe_float(val: float) -> float:
    f = float(val)
    if f == 0.0:
        return 0.0
    return f


def _find_source_mcap(session_dir: str) -> Optional[str]:
    if not os.path.isdir(session_dir):
        return None
    mcaps = sorted(
        os.path.join(session_dir, f)
        for f in os.listdir(session_dir)
        if f.lower().endswith(".mcap") and os.path.isfile(os.path.join(session_dir, f))
    )
    if not mcaps:
        return None
    # Prefer raw/base mcap if multiple exist, otherwise first sorted
    for m in mcaps:
        if "custom" not in os.path.basename(m).lower():
            return m
    return mcaps[0]


def _serialize_frame(res: PerceptionFrameResult) -> Dict[str, Any]:
    ann = res.point_annotations
    ann_hash = _hash_bytes(
        np.ascontiguousarray(ann.range_m, dtype=np.float32).tobytes(),
        np.ascontiguousarray(ann.azimuth_rad, dtype=np.float32).tobytes(),
        np.ascontiguousarray(ann.world_vr_mps, dtype=np.float32).tobytes(),
        np.ascontiguousarray(ann.excess_snr_db, dtype=np.float32).tobytes(),
        np.ascontiguousarray(ann.z_trust_weight, dtype=np.float32).tobytes(),
        np.ascontiguousarray(ann.motion_class, dtype=np.uint8).tobytes(),
        np.ascontiguousarray(ann.multipath_flag, dtype=np.uint8).tobytes(),
        np.ascontiguousarray(ann.assigned_track_id, dtype=np.int32).tobytes(),
        np.ascontiguousarray(ann.clutter_hint, dtype=np.uint8).tobytes(),
        np.ascontiguousarray(ann.scene_zone, dtype=np.uint8).tobytes(),
    )

    ego = res.ego_state
    ego_dict = {
        "vx_right_mps": _safe_float(ego.vx_right_mps),
        "vy_fwd_mps": _safe_float(ego.vy_fwd_mps),
        "yaw_rate_radps": _safe_float(ego.yaw_rate_radps),
        "is_standstill": bool(ego.is_standstill),
        "source_tier": str(ego.source_tier),
        "delta_x_m": _safe_float(ego.delta_x_m),
        "delta_y_m": _safe_float(ego.delta_y_m),
        "delta_yaw_rad": _safe_float(ego.delta_yaw_rad),
        "ransac_inlier_ratio": _safe_float(ego.ransac_inlier_ratio),
    }

    tracks_list: List[Dict[str, Any]] = []
    for t in res.tracks:
        tracks_list.append(
            {
                "tid": int(t.tid),
                "x": _safe_float(t.x),
                "y": _safe_float(t.y),
                "z": _safe_float(t.z),
                "vx": _safe_float(t.vx),
                "vy": _safe_float(t.vy),
                "ax": _safe_float(t.ax),
                "ay": _safe_float(t.ay),
                "major_size": _safe_float(t.major_size),
                "minor_size": _safe_float(t.minor_size),
                "orientation_deg": _safe_float(t.orientation_deg),
                "state": int(t.state),
                "is_stationary": bool(t.is_stationary),
                "existence_prob": _safe_float(t.existence_prob),
                "confidence_pct": int(t.confidence_pct),
                "num_points": int(t.num_points),
                "excess_snr_mean": _safe_float(t.excess_snr_mean),
                "class_hint": str(t.class_hint),
                "age_frames": int(t.age_frames),
                "hits": int(t.hits),
                "misses": int(t.misses),
                "semantic_source": int(t.semantic_source),
                "adas_zone": int(t.adas_zone),
                "class_confidence_pct": int(t.class_confidence_pct),
                "point_indices": [int(i) for i in t.point_indices],
            }
        )

    corridor_dict: Optional[Dict[str, Any]] = None
    if res.road_corridor is not None:
        rc = res.road_corridor
        structs = [
            {
                "label": str(s.label),
                "sid": str(s.sid),
                "cx_m": _safe_float(s.cx_m),
                "cy_m": _safe_float(s.cy_m),
                "l_maj_m": _safe_float(s.l_maj_m),
                "l_min_m": _safe_float(s.l_min_m),
                "angle_rad": _safe_float(s.angle_rad),
                "area_m2": _safe_float(s.area_m2),
                "eig_ratio": _safe_float(s.eig_ratio),
                "min_d_center_m": _safe_float(s.min_d_center_m),
            }
            for s in rc.detected_structures
        ]
        corridor_dict = {
            "drivable_length_m": _safe_float(rc.drivable_length_m),
            "blocked_by": str(rc.blocked_by),
            "zone_grid_hash": _hash_bytes(np.ascontiguousarray(rc.zone_grid, dtype=np.uint8).tobytes()),
            "x_center_hash": _hash_float_array(rc.x_center_m),
            "x_left_wall_hash": _hash_float_array(rc.x_left_wall_m),
            "x_right_wall_hash": _hash_float_array(rc.x_right_wall_m),
            "x_left_free_hash": _hash_float_array(rc.x_left_free_m),
            "x_right_free_hash": _hash_float_array(rc.x_right_free_m),
            "detected_structures": structs,
        }

    grid_dict: Optional[Dict[str, Any]] = None
    if res.occupancy_grid is not None:
        og = res.occupancy_grid
        grid_dict = {
            "grid_hash": _hash_bytes(
                np.ascontiguousarray(og.occ_prob, dtype=np.float32).tobytes(),
                np.ascontiguousarray(og.cell_class, dtype=np.uint8).tobytes(),
            ),
            "left_guardrail_x": _safe_float(og.left_guardrail_x),
            "right_guardrail_x": _safe_float(og.right_guardrail_x),
        }

    return {
        "frame_number": int(res.frame_number),
        "mono_ns": int(res.mono_ns),
        "ego": ego_dict,
        "ann_hash": ann_hash,
        "tracks": tracks_list,
        "corridor": corridor_dict,
        "grid": grid_dict,
    }


def _floats_equal(a: float, b: float, abs_tol: float = FLOAT_ABS_TOL) -> bool:
    if math.isnan(a) and math.isnan(b):
        return True
    if math.isnan(a) or math.isnan(b):
        return False
    return math.isclose(a, b, rel_tol=0.0, abs_tol=abs_tol)


def _compare_values(a: Any, b: Any, path: str, mismatches: List[str], limit: int = 10) -> None:
    if len(mismatches) >= limit:
        return
    if isinstance(a, float) or isinstance(b, float):
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            if not _floats_equal(float(a), float(b)):
                mismatches.append(f"{path}: expected={a!r}, actual={b!r}, diff={abs(float(a)-float(b)):.3e}")
        else:
            mismatches.append(f"{path}: type mismatch expected={a!r} ({type(a).__name__}), actual={b!r} ({type(b).__name__})")
    elif isinstance(a, dict) and isinstance(b, dict):
        if set(a.keys()) != set(b.keys()):
            mismatches.append(f"{path}: keys differ expected={sorted(a.keys())}, actual={sorted(b.keys())}")
            return
        for k in a:
            _compare_values(a[k], b[k], f"{path}.{k}", mismatches, limit)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            mismatches.append(f"{path}: len mismatch expected={len(a)}, actual={len(b)}")
            return
        for i, (va, vb) in enumerate(zip(a, b)):
            _compare_values(va, vb, f"{path}[{i}]", mismatches, limit)
    else:
        if a != b:
            mismatches.append(f"{path}: expected={a!r}, actual={b!r}")


def _run_session(
    session_dir: str,
    backend: str,
    max_frames: int,
    grid_stride: int,
) -> Tuple[Dict[str, Any], float]:
    t0 = time.perf_counter()
    session = load_raw_session(session_dir)
    mcap_path = _find_source_mcap(session_dir)
    wheel_speeds: Optional[List[float]] = None
    if mcap_path is not None:
        wheel_speeds, _ = _prescan_source_mcap(mcap_path, session)

    profile = RadarSensorProfile.load_default()
    if backend == "native":
        if not is_native_available():
            raise RuntimeError("Native radar_perception.dll is not available.")
        engine: Any = NativeRadarPerceptionEngine(profile)
    else:
        engine = RadarPerceptionEngine(profile)

    frames_out: List[Dict[str, Any]] = []
    n_total = len(session.radar_frames)
    if max_frames > 0:
        n_total = min(n_total, max_frames)

    prev_mono_ns = 0
    total_tracks = 0
    total_structs = 0
    total_grids = 0

    for idx in range(n_total):
        rf = session.radar_frames[idx]
        dt_s = 0.05
        if prev_mono_ns > 0 and rf.mono_ns > prev_mono_ns:
            dt_s = float(np.clip((rf.mono_ns - prev_mono_ns) * 1e-9, 0.01, 0.25))
        prev_mono_ns = rf.mono_ns

        pts = rf.points
        xr = pts["x"] if len(pts) > 0 else np.empty(0, dtype=np.float32)
        yr = pts["y"] if len(pts) > 0 else np.empty(0, dtype=np.float32)
        zr = pts["z"] if len(pts) > 0 else np.empty(0, dtype=np.float32)
        vr = pts["doppler"] if len(pts) > 0 else np.empty(0, dtype=np.float32)
        snr = pts["snr_db"] if len(pts) > 0 else np.empty(0, dtype=np.float32)

        ws = float(wheel_speeds[idx]) if (wheel_speeds is not None and idx < len(wheel_speeds)) else float("nan")
        hint = EgoHint(
            can_valid=rf.can_valid,
            can_speed_mps=rf.can_speed_mps,
            can_yaw_rate_radps=rf.can_yaw_rate_radps,
            can_imu_stuck=rf.can_imu_stuck,
            phone_yaw_rate_radps=rf.phone_yaw_rate_radps,
            phone_gyro_norm_radps=rf.phone_gyro_norm_radps,
            gnss_speed_mps=rf.gnss_speed_mps,
            wheel_speed_mps=ws,
        )
        need_grid = grid_stride > 0 and (idx % grid_stride == 0)
        res = engine.process_frame(
            xr,
            yr,
            zr,
            vr,
            snr,
            dt_s=dt_s,
            ego_hint=hint,
            frame_number=rf.frame_number,
            mono_ns=rf.mono_ns,
            build_grid_snapshot=need_grid,
        )
        fr = _serialize_frame(res)
        frames_out.append(fr)
        total_tracks += len(fr["tracks"])
        if fr["corridor"] is not None:
            total_structs += len(fr["corridor"]["detected_structures"])
        if fr["grid"] is not None:
            total_grids += 1

    elapsed = time.perf_counter() - t0
    payload = {
        "meta": {
            "session_dir": session_dir,
            "session_id": session.session_id,
            "backend": backend,
            "max_frames": max_frames,
            "grid_stride": grid_stride,
            "num_frames": len(frames_out),
            "total_tracks": total_tracks,
            "total_structures": total_structs,
            "total_grid_snapshots": total_grids,
            "has_wheel_speeds": wheel_speeds is not None,
        },
        "frames": frames_out,
    }
    return payload, elapsed


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify 100% refactor parity on a real RoadSense session.")
    ap.add_argument(
        "--session",
        default=r"D:\Work\Android_logs\DECEMBER\session_20261210_150621",
        help="Path to raw RoadSense session directory.",
    )
    ap.add_argument("--backend", choices=("python", "native"), default="python")
    ap.add_argument("--max-frames", type=int, default=0, help="0 = process all frames.")
    ap.add_argument("--grid-stride", type=int, default=10, help="Snapshot grid every N frames.")
    ap.add_argument("--dump", help="Path to write gzip JSON baseline.")
    ap.add_argument("--compare", help="Path to gzip JSON baseline to compare against.")
    args = ap.parse_args()

    if not args.dump and not args.compare:
        ap.error("Specify at least one of --dump or --compare.")

    print(f"[Parity] Running backend={args.backend} on {args.session} (max_frames={args.max_frames}, grid_stride={args.grid_stride})...")
    actual, elapsed = _run_session(args.session, args.backend, args.max_frames, args.grid_stride)
    meta = actual["meta"]
    print(
        f"[Parity] Done in {elapsed:.2f}s | frames={meta['num_frames']:,} | "
        f"tracks={meta['total_tracks']:,} | structs={meta['total_structures']:,} | "
        f"grids={meta['total_grid_snapshots']:,} | wheel_speeds={meta['has_wheel_speeds']}"
    )

    if args.dump:
        os.makedirs(os.path.dirname(os.path.abspath(args.dump)), exist_ok=True)
        with gzip.open(args.dump, "wt", encoding="utf-8") as f:
            json.dump(actual, f, allow_nan=True)
        sz_mb = os.path.getsize(args.dump) / (1024.0 * 1024.0)
        print(f"[Parity] Saved baseline to {args.dump} ({sz_mb:.2f} MB)")

    if args.compare:
        with gzip.open(args.compare, "rt", encoding="utf-8") as f:
            expected = json.load(f)
        exp_frames = expected["frames"]
        act_frames = actual["frames"]
        if len(exp_frames) != len(act_frames):
            print(f"[FAIL] Frame count mismatch: expected={len(exp_frames)}, actual={len(act_frames)}")
            return 1

        mismatch_frames = 0
        first_mismatches: List[str] = []
        for idx, (ef, af) in enumerate(zip(exp_frames, act_frames)):
            frame_errs: List[str] = []
            _compare_values(ef, af, f"frame[{idx}](#{ef['frame_number']})", frame_errs, limit=5)
            if frame_errs:
                mismatch_frames += 1
                if len(first_mismatches) < 10:
                    first_mismatches.extend(frame_errs)

        if mismatch_frames == 0:
            print(
                f"[PASS] 100% EXACT MATCH across all {len(act_frames):,} frames "
                f"(tracks={meta['total_tracks']:,}, structs={meta['total_structures']:,}, "
                f"grids={meta['total_grid_snapshots']:,}, abs_tol={FLOAT_ABS_TOL})."
            )
            return 0
        else:
            print(f"[FAIL] {mismatch_frames:,}/{len(act_frames):,} frames differed!")
            for line in first_mismatches[:10]:
                print(f"  - {line}")
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
