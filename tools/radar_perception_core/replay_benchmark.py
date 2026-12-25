#!/usr/bin/env python3
"""
========================================================================================
Head-to-Head Replay Benchmark & Foxglove MCAP Exporter (`replay_benchmark.py`)
========================================================================================

WHAT THIS FILE DOES:
  Replays recorded RoadSense drives through the Custom Dual-Path Tracker (`python` or
  `native` C++17) and benchmarks it head-to-head against Onboard TI TLV 3 tracks using
  Vision ground truth (Recall by range, In-FOV False Positives, Churn, MAE, P50/P95 ms).
  Optionally exports `/radar/custom_*` channels into a copy of `*_with_vision.mcap`.

HOW IT DIFFERS FROM THE OLD ONBOARD TLV3 TRACKER (METRICS BENCHMARKED):
  Measures standstill stationary clutter, 0-70 m moving & stationary Vision recall,
  short-lived track churn (<10 frames), and median track lifespan side-by-side.
========================================================================================
"""

from __future__ import annotations

import argparse
import bisect
import copy
import json
import math
import os
import struct
import sys
import time
from collections import defaultdict
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

_PC_OWNERSHIP_DTYPE = np.dtype(
    [
        ("x", "<f4"),
        ("y", "<f4"),
        ("z", "<f4"),
        ("world_vr", "<f4"),
        ("excess_snr", "<f4"),
        ("track_id", "<i4"),
        ("clutter_hint", "<u1"),
        ("motion_class", "<u1"),
        ("multipath_flag", "<u1"),
        ("scene_zone", "<u1"),
    ]
)

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from tools.radar_characterization.projection import compute_reliable_camera_fov_mask
from tools.radar_characterization.session_reader import AlignedSession, load_raw_session
from tools.radar_perception_core.engine import RadarPerceptionEngine
from tools.radar_perception_core.native_engine import NativeRadarPerceptionEngine, is_native_available
from tools.radar_perception_core.profile import RadarSensorProfile
from tools.radar_perception_core.data_models import EgoHint, PerceptionFrameResult, TrackOutput


def _eval_tracker_stream(
    session: AlignedSession,
    frame_tracks: Sequence[List[Tuple[int, float, float, bool]]],
    standstill_flags: Sequence[bool],
) -> Dict[str, Any]:
    """
    Scores a per-frame list of confirmed tracks `[(tid, x_radar, y_radar, is_stationary), ...]`
    on identical metrics for apples-to-apples Custom vs. Onboard TLV 3 comparison.
    """
    ss_frames = 0
    ss_stat_sum = 0
    ss_tot_sum = 0
    mv_frames = 0
    mv_stat_sum = 0
    mv_tot_sum = 0

    tid_lifespan: Dict[int, int] = defaultdict(int)

    vis_all: Dict[str, int] = defaultdict(int)
    hit_all: Dict[str, int] = defaultdict(int)
    vis_stat = 0
    hit_stat = 0
    vis_mov = 0
    hit_mov = 0

    in_fov_total = 0
    in_fov_unmatched = 0
    in_fov_dyn_total = 0
    in_fov_dyn_unmatched = 0
    lon_errs: List[float] = []
    lat_errs: List[float] = []

    for rf, v_idx, trks, is_ss in zip(session.radar_frames, session.radar_to_vision_idx, frame_tracks, standstill_flags):
        n_tot = len(trks)
        n_stat = sum(1 for t in trks if t[3])
        if is_ss:
            ss_frames += 1
            ss_tot_sum += n_tot
            ss_stat_sum += n_stat
        else:
            mv_frames += 1
            mv_tot_sum += n_tot
            mv_stat_sum += n_stat

        for t in trks:
            tid_lifespan[t[0]] += 1

        if v_idx >= 0 and session.has_vision:
            vf = session.vision_frames[v_idx]
            valid_v = [vt for vt in vf.tracks if vt.confidence >= 0.35 and 3.0 <= vt.range_m <= 70.0]
            tx = np.array([t[1] for t in trks], dtype=np.float64) if n_tot > 0 else np.empty(0)
            ty = np.array([t[2] for t in trks], dtype=np.float64) if n_tot > 0 else np.empty(0)
            t_matched = np.zeros(n_tot, dtype=bool)

            for vt in valid_v:
                b = "0-20m" if vt.range_m < 20.0 else ("20-40m" if vt.range_m < 40.0 else "40-70m")
                vis_all[b] += 1
                if vt.is_moving:
                    vis_mov += 1
                else:
                    vis_stat += 1

                if n_tot > 0:
                    d_lat = np.abs(tx - vt.x_radar_m)
                    d_lon = np.abs(ty - vt.y_radar_m)
                    max_dlon = max(4.5, 0.20 * vt.range_m + 0.004 * vt.range_m * vt.range_m)
                    max_dlat = max(2.5, 0.14 * vt.range_m)
                    hits = (d_lon <= max_dlon) & (d_lat <= max_dlat)
                    if np.any(hits):
                        hit_all[b] += 1
                        if vt.is_moving:
                            hit_mov += 1
                        else:
                            hit_stat += 1
                        best_k = int(np.argmin(np.where(hits, d_lon + d_lat, np.inf)))
                        t_matched[best_k] = True
                        if vt.range_m <= 35.0:
                            lon_errs.append(float(d_lon[best_k]))
                            lat_errs.append(float(d_lat[best_k]))

            if n_tot > 0:
                in_fov = compute_reliable_camera_fov_mask(tx, ty, session.calib, min_y_m=4.0, max_y_m=50.0)
                is_dyn = np.array([not t[3] for t in trks], dtype=bool)
                in_fov_total += int(np.sum(in_fov))
                in_fov_unmatched += int(np.sum(in_fov & (~t_matched)))
                in_fov_dyn_total += int(np.sum(in_fov & is_dyn))
                in_fov_dyn_unmatched += int(np.sum(in_fov & is_dyn & (~t_matched)))

    ls = np.array(list(tid_lifespan.values()), dtype=np.float64) if tid_lifespan else np.empty(0)
    recall_bins = {
        b: round(100.0 * hit_all[b] / max(vis_all[b], 1), 2) if vis_all[b] > 0 else None
        for b in ("0-20m", "20-40m", "40-70m")
    }
    tot_v = sum(vis_all.values())
    tot_h = sum(hit_all.values())

    return {
        "standstill_frames": ss_frames,
        "standstill_mean_tracks": round(ss_tot_sum / max(ss_frames, 1), 3),
        "standstill_mean_stationary_tracks": round(ss_stat_sum / max(ss_frames, 1), 3),
        "moving_mean_tracks": round(mv_tot_sum / max(mv_frames, 1), 3),
        "moving_mean_stationary_tracks": round(mv_stat_sum / max(mv_frames, 1), 3),
        "vision_recall_overall_pct": round(100.0 * tot_h / max(tot_v, 1), 2) if tot_v > 0 else None,
        "vision_recall_moving_pct": round(100.0 * hit_mov / max(vis_mov, 1), 2) if vis_mov > 0 else None,
        "vision_recall_stationary_pct": round(100.0 * hit_stat / max(vis_stat, 1), 2) if vis_stat > 0 else None,
        "vision_recall_by_range_pct": recall_bins,
        "in_fov_tracks_evaluated": in_fov_total,
        "in_fov_unmatched_pct": round(100.0 * in_fov_unmatched / max(in_fov_total, 1), 2) if in_fov_total > 0 else None,
        "in_fov_dynamic_evaluated": in_fov_dyn_total,
        "in_fov_dynamic_unmatched_pct": round(100.0 * in_fov_dyn_unmatched / max(in_fov_dyn_total, 1), 2) if in_fov_dyn_total > 0 else None,
        "unique_tracks": int(ls.size),
        "median_lifespan_frames": round(float(np.median(ls)), 1) if ls.size > 0 else 0.0,
        "short_churn_lt_10_frames_pct": round(100.0 * float(np.mean(ls < 10.0)), 2) if ls.size > 0 else 0.0,
        "lon_mae_lt35m": round(float(np.mean(lon_errs)), 3) if lon_errs else None,
        "lat_mae_lt35m": round(float(np.mean(lat_errs)), 3) if lat_errs else None,
    }


def _prescan_source_mcap(
    source_mcap_path: str,
    session: AlignedSession,
) -> Tuple[Optional[List[float]], List[int]]:
    """
    Single-pass pre-scan of source MCAP extracting BOTH:
      1. Direct VCU CAN wheel speed (/can/VCU_Vehicle_Info3, fallback Info1) aligned per radar frame
      2. Exact UTC log_time array of /radar/points for zero-re-scan MCAP export.
    Only decodes CAN protobuf messages (skips decoding /radar/points payloads).
    """
    from mcap.reader import make_reader
    from mcap_protobuf.decoder import DecoderFactory

    if not session.radar_frames:
        return None, []

    t_radar_ns: List[int] = []
    v3_times: List[int] = []
    v3_vals: List[float] = []
    v1_times: List[int] = []
    v1_vals: List[float] = []

    with open(source_mcap_path, "rb") as f:
        r = make_reader(f)
        summary = r.get_summary()
        if summary is None:
            return None, []
        topics_present = {ch.topic for ch in summary.channels.values()}
        scan_topics: List[str] = []
        if "/radar/points" in topics_present:
            scan_topics.append("/radar/points")
        can_topics: List[str] = []
        if "/can/VCU_Vehicle_Info3" in topics_present:
            can_topics.append("/can/VCU_Vehicle_Info3")
        if "/can/VCU_Vehicle_Info1" in topics_present:
            can_topics.append("/can/VCU_Vehicle_Info1")
        scan_topics.extend(can_topics)
        if not scan_topics:
            return None, []

        dec_factory = DecoderFactory()
        can_decoders: Dict[int, Any] = {}
        for cid, ch in summary.channels.items():
            if ch.topic in can_topics:
                schema = summary.schemas.get(ch.schema_id)
                if schema is not None:
                    dec = dec_factory.decoder_for(ch.message_encoding, schema)
                    if dec is not None:
                        can_decoders[cid] = dec

        for _, ch, msg in r.iter_messages(topics=scan_topics):
            t_ns = int(msg.log_time)
            if ch.topic == "/radar/points":
                t_radar_ns.append(t_ns)
            elif ch.id in can_decoders:
                proto = can_decoders[ch.id](msg.data)
                if ch.topic == "/can/VCU_Vehicle_Info3":
                    kph = getattr(proto, "ETS_VCU_trueWheel_Speed_kph", float("nan"))
                    if math.isfinite(kph):
                        v3_times.append(t_ns)
                        v3_vals.append(float(kph) / 3.6)
                elif ch.topic == "/can/VCU_Vehicle_Info1":
                    kph = getattr(proto, "ETS_VCU_VehSpeed_Act_kmph", float("nan"))
                    if math.isfinite(kph):
                        v1_times.append(t_ns)
                        v1_vals.append(float(kph) / 3.6)

    if not t_radar_ns or (not v3_times and not v1_times):
        return None, t_radar_ns

    def _nearest(times: List[int], vals: List[float], target_ns: int, max_dt_ns: int = 500_000_000) -> float:
        if not times:
            return float("nan")
        idx = bisect.bisect_left(times, target_ns)
        best_v = float("nan")
        best_dt = max_dt_ns + 1
        for cand in (idx - 1, idx):
            if 0 <= cand < len(times):
                dt = abs(times[cand] - target_ns)
                if dt < best_dt:
                    best_dt = dt
                    best_v = vals[cand]
        return best_v

    n_rf = len(session.radar_frames)
    t_r0 = t_radar_ns[0]
    m_r0 = session.radar_frames[0].mono_ns
    exact_1to1 = len(t_radar_ns) == n_rf

    aligned: List[float] = []
    matched_v3 = 0
    matched_v1 = 0
    for i, rf in enumerate(session.radar_frames):
        q_ns = t_radar_ns[i] if exact_1to1 else (t_r0 + (rf.mono_ns - m_r0))
        ws = _nearest(v3_times, v3_vals, q_ns)
        if math.isfinite(ws):
            matched_v3 += 1
        else:
            ws = _nearest(v1_times, v1_vals, q_ns)
            if math.isfinite(ws):
                matched_v1 += 1
        aligned.append(ws)

    print(
        f"[+] Direct VCU CAN wheel speed aligned: VCU_Info3={matched_v3:,}/{n_rf:,}, "
        f"VCU_Info1 fallback={matched_v1:,}/{n_rf:,}"
    )
    return aligned, t_radar_ns


def _load_direct_wheel_speeds_from_mcap(
    source_mcap_path: str,
    session: AlignedSession,
) -> Optional[List[float]]:
    """Backward-compatible wrapper returning direct VCU CAN wheel speeds from single-pass prescan."""
    ws, _ = _prescan_source_mcap(source_mcap_path, session)
    return ws


def replay_session(
    session: AlignedSession,
    profile: RadarSensorProfile,
    keep_grid_stride: int = 0,
    wheel_speeds_mps: Optional[Sequence[float]] = None,
    backend: str = "auto",
) -> Tuple[List[PerceptionFrameResult], Dict[str, Any]]:
    """Replays an AlignedSession through RadarPerceptionEngine (C++17 native or Python) and scores against Onboard TLV 3."""
    use_native = (backend == "native") or (backend == "auto" and is_native_available())
    if use_native:
        engine = NativeRadarPerceptionEngine(profile)
        backend_label = "C++17 native (radar_perception.dll)"
    else:
        engine = RadarPerceptionEngine(profile)
        backend_label = "Python reference"
    print(f"[+] Perception backend: {backend_label}")
    results: List[PerceptionFrameResult] = []

    custom_tracks_eval: List[List[Tuple[int, float, float, bool]]] = []
    onboard_tracks_eval: List[List[Tuple[int, float, float, bool]]] = []
    ss_flags: List[bool] = []
    latencies_ms: List[float] = []

    prev_mono_ns = 0
    n_total = len(session.radar_frames)
    t_loop0 = time.perf_counter()
    z_check_samples: List[np.ndarray] = []
    z_checked = False
    for idx, rf in enumerate(session.radar_frames):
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

        if not z_checked and len(zr) > 0:
            z_check_samples.append((zr * profile.z_sign).astype(np.float32, copy=False))
            if len(z_check_samples) >= 200 or idx == n_total - 1:
                z_cat = np.concatenate(z_check_samples)
                med_z = float(np.median(z_cat))
                if med_z < -0.45:
                    print(
                        f"[WARN] Z-sign polarity check: median(z_up) = {med_z:+.2f} m with z_sign={profile.z_sign:+.1f}. "
                        "If this log was recorded on fixed-DSP firmware, rerun with --z-sign 1.0!"
                    )
                z_checked = True
                z_check_samples.clear()

        ws = float(wheel_speeds_mps[idx]) if (wheel_speeds_mps is not None and idx < len(wheel_speeds_mps)) else float("nan")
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
        need_grid = keep_grid_stride > 0 and (idx % keep_grid_stride == 0)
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
        if keep_grid_stride <= 0:
            res.road_corridor = None
        elif res.road_corridor is not None:
            # Release 19.2 KB zone_grid per frame after engine step; retain 20 Hz corridor & structure vectors
            res.road_corridor.zone_grid = np.empty((0, 0), dtype=np.uint8)
        results.append(res)
        latencies_ms.append(res.proc_time_ms)
        ss_flags.append(res.ego_state.is_standstill)

        c_list = [(t.tid, t.x, t.y, t.is_stationary) for t in res.confirmed_tracks]
        custom_tracks_eval.append(c_list)

        ob_list: List[Tuple[int, float, float, bool]] = []
        if len(rf.tracks) > 0:
            for tr in rf.tracks:
                if int(tr["state"]) in (3, 4):
                    ob_list.append((int(tr["tid"]), float(tr["x"]), float(tr["y"]), bool(tr["is_stationary"] != 0)))
        onboard_tracks_eval.append(ob_list)

        if n_total >= 5000 and (idx + 1) % 5000 == 0:
            el = time.perf_counter() - t_loop0
            fps = (idx + 1) / max(el, 1e-6)
            eta = (n_total - idx - 1) / max(fps, 1e-6)
            print(f"    [Replay] {idx + 1:,}/{n_total:,} ({100.0 * (idx + 1) / n_total:.1f}%) | {fps:.0f} fr/s | elapsed {el:.1f}s | ETA {eta:.1f}s")

    custom_metrics = _eval_tracker_stream(session, custom_tracks_eval, ss_flags)
    onboard_metrics = _eval_tracker_stream(session, onboard_tracks_eval, ss_flags)

    lat_arr = np.asarray(latencies_ms, dtype=np.float64)
    scorecard = {
        "session_id": session.session_id,
        "frames_replayed": len(results),
        "custom_latency_p50_ms": round(float(np.percentile(lat_arr, 50)), 3) if lat_arr.size else 0.0,
        "custom_latency_p95_ms": round(float(np.percentile(lat_arr, 95)), 3) if lat_arr.size else 0.0,
        "onboard_tlv3": onboard_metrics,
        "custom_dual_path": custom_metrics,
    }
    return results, scorecard


def _build_custom_tracks_scene_update(res: PerceptionFrameResult, utc_ns: int):
    """Builds atomic foxglove.SceneUpdate (static ID -> Bug #13 zero ghost tracks) in radar_link FLU."""
    from foxglove_schemas_protobuf.SceneUpdate_pb2 import SceneUpdate

    sec = utc_ns // 1_000_000_000
    nano = utc_ns % 1_000_000_000
    su = SceneUpdate()
    ent = su.entities.add()
    ent.id = "custom_radar_tracks"
    ent.frame_id = "radar_link"
    ent.timestamp.seconds = sec
    ent.timestamp.nanos = nano
    ent.lifetime.seconds = 0
    ent.lifetime.nanos = 150_000_000

    for t in res.confirmed_tracks:
        # Convert Radar ISO (+x right, +y fwd) -> ROS FLU (+x fwd, +y left, +z up)
        x_flu = float(t.y)
        y_flu = float(-t.x)
        cube = ent.cubes.add()
        cube.pose.position.x = x_flu
        cube.pose.position.y = y_flu
        cube.pose.position.z = 0.0
        yaw_flu = math.radians(-t.orientation_deg)
        cube.pose.orientation.z = math.sin(0.5 * yaw_flu)
        cube.pose.orientation.w = math.cos(0.5 * yaw_flu)
        cube.size.x = max(0.8, float(t.major_size))
        cube.size.y = max(0.7, float(t.minor_size))
        if t.class_hint == "POLE":
            cube.size.z = 2.6
            cube.color.r, cube.color.g, cube.color.b, cube.color.a = 1.0, 0.90, 0.12, 0.82
            prefix = "P" if t.tid >= 20001 else "S"
        elif t.class_hint == "WALL_BARRIER":
            cube.size.z = 1.8
            cube.color.r, cube.color.g, cube.color.b, cube.color.a = 0.95, 0.18, 0.26, 0.72
            prefix = "W" if t.tid >= 20001 else "S"
        elif t.class_hint == "PARKED_VEHICLE":
            cube.size.z = 1.5
            cube.color.r, cube.color.g, cube.color.b, cube.color.a = 1.0, 0.45, 0.08, 0.75
            prefix = "S"
        elif t.is_stationary:
            # Amber for world-locked Static Hazards
            cube.size.z = 1.2
            cube.color.r, cube.color.g, cube.color.b, cube.color.a = 1.0, 0.72, 0.08, 0.65
            prefix = "S"
        elif t.class_hint == "TRUCK_BUS":
            # Deep Royal Blue for Heavy Vehicles (Trucks / Buses)
            cube.size.z = 2.4
            cube.color.r, cube.color.g, cube.color.b, cube.color.a = 0.05, 0.45, 0.98, 0.78
            prefix = "D"
        elif t.class_hint in ("CAR", "VEHICLE"):
            # Bright Cyan for Cars / 4-Wheelers
            cube.size.z = 1.4
            cube.color.r, cube.color.g, cube.color.b, cube.color.a = 0.00, 0.85, 1.00, 0.74
            prefix = "D"
        elif t.class_hint == "TWO_WHEELER":
            # Vivid Purple for Motorcycles / Two-Wheelers
            cube.size.z = 1.45
            cube.color.r, cube.color.g, cube.color.b, cube.color.a = 0.82, 0.30, 0.98, 0.78
            prefix = "D"
        elif t.class_hint in ("PEDESTRIAN", "VRU"):
            # Hot Pink / Magenta for Pedestrians / VRUs
            cube.size.z = 1.65
            cube.color.r, cube.color.g, cube.color.b, cube.color.a = 1.00, 0.22, 0.65, 0.82
            prefix = "D"
        else:
            # Fallback Cyan for Dynamic tracks
            cube.size.z = 1.4
            cube.color.r, cube.color.g, cube.color.b, cube.color.a = 0.00, 0.90, 1.00, 0.72
            prefix = "D"

        spd = math.hypot(t.vx, t.vy)
        if (not t.is_stationary) and spd > 0.35:
            arrow = ent.arrows.add()
            arrow.pose.position.x = x_flu
            arrow.pose.position.y = y_flu
            arrow.pose.position.z = 0.5 * cube.size.z
            v_yaw = math.atan2(-float(t.vx), float(t.vy))
            arrow.pose.orientation.z = math.sin(0.5 * v_yaw)
            arrow.pose.orientation.w = math.cos(0.5 * v_yaw)
            arrow.shaft_length = min(6.0, spd * 0.5)
            arrow.shaft_diameter = 0.14
            arrow.head_length = 0.35
            arrow.head_diameter = 0.30
            arrow.color.r, arrow.color.g, arrow.color.b, arrow.color.a = (
                cube.color.r,
                cube.color.g,
                cube.color.b,
                0.95,
            )

        txt = ent.texts.add()
        txt.pose.position.x = x_flu
        txt.pose.position.y = y_flu
        txt.pose.position.z = max(1.15, 0.5 * cube.size.z + 0.55)
        txt.billboard = True
        txt.font_size = 0.55
        txt.scale_invariant = False
        zone_tag = " [PATH]" if t.adas_zone == 0 else (" [ADJ]" if t.adas_zone == 1 else "")
        preal_tag = f" R:{t.p_real_pct}%" if (not t.is_stationary and hasattr(t, "p_real_pct") and t.p_real_pct < 100) else ""
        txt.text = f"{prefix}{t.tid} {t.class_hint}{zone_tag} {spd:.1f}m/s ({t.confidence_pct}%{preal_tag})"
        txt.color.r, txt.color.g, txt.color.b, txt.color.a = 1.0, 1.0, 1.0, 0.95

    return su


def _build_occupancy_grid_msg(res: PerceptionFrameResult, utc_ns: int):
    """Builds foxglove.Grid in radar_link FLU (column=+X fwd 0..80m, row=+Y left -30..+30m)."""
    from foxglove_schemas_protobuf.Grid_pb2 import Grid
    from foxglove_schemas_protobuf.PackedElementField_pb2 import PackedElementField

    snap = res.occupancy_grid
    assert snap is not None
    sec = utc_ns // 1_000_000_000
    nano = utc_ns % 1_000_000_000

    grid = Grid()
    grid.timestamp.seconds = sec
    grid.timestamp.nanos = nano
    grid.frame_id = "radar_link"
    grid.pose.position.x = snap.y_min_m
    grid.pose.position.y = -30.0
    grid.pose.position.z = -0.35
    grid.pose.orientation.w = 1.0
    grid.column_count = snap.ny  # 160 columns along +X fwd
    grid.cell_size.x = snap.cell_size_m
    grid.cell_size.y = snap.cell_size_m
    grid.cell_stride = 2
    grid.row_stride = snap.ny * 2

    f0 = grid.fields.add()
    f0.name = "occupancy"
    f0.offset = 0
    f0.type = PackedElementField.NumericType.UINT8
    f1 = grid.fields.add()
    f1.name = "class_id"
    f1.offset = 1
    f1.type = PackedElementField.NumericType.UINT8

    # Map (ny=160, nx=120) -> (rows=nx=120 along +Y left, cols=ny=160 along +X fwd)
    # Row 0 is y_ros = -30 (x_radar = +30 -> ix = nx-1), row nx-1 is y_ros = +30 (x_radar = -30 -> ix = 0)
    # Encode ONLY positive occupancy evidence (occ_prob > 0.55 -> 1..255; empty/unobserved -> 0)
    # so empty space does not paint Foxglove bright green!
    pos_occ = np.clip((snap.occ_prob - 0.55) / 0.45, 0.0, 1.0)
    occ_u8 = (pos_occ * 255.0).astype(np.uint8)[:, ::-1].T   # (nx, ny)
    cls_u8 = snap.cell_class[:, ::-1].T.astype(np.uint8)     # (nx, ny)
    interleaved = np.empty((snap.nx, snap.ny, 2), dtype=np.uint8)
    interleaved[:, :, 0] = occ_u8
    interleaved[:, :, 1] = cls_u8
    grid.data = interleaved.tobytes()
    return grid


def _build_point_ownership_pc(rf_pts: np.ndarray, res: PerceptionFrameResult, utc_ns: int, z_sign: float = -1.0):
    """Builds foxglove.PointCloud with per-point track ownership, motion class, and multipath flag."""
    from foxglove_schemas_protobuf.PackedElementField_pb2 import PackedElementField
    from foxglove_schemas_protobuf.PointCloud_pb2 import PointCloud

    sec = utc_ns // 1_000_000_000
    nano = utc_ns % 1_000_000_000
    pc = PointCloud()
    pc.timestamp.seconds = sec
    pc.timestamp.nanos = nano
    pc.frame_id = "radar_link"
    pc.point_stride = 28
    field_specs = [
        ("x", 0, PackedElementField.NumericType.FLOAT32),
        ("y", 4, PackedElementField.NumericType.FLOAT32),
        ("z", 8, PackedElementField.NumericType.FLOAT32),
        ("world_vr", 12, PackedElementField.NumericType.FLOAT32),
        ("excess_snr", 16, PackedElementField.NumericType.FLOAT32),
        ("track_id", 20, PackedElementField.NumericType.INT32),
        ("clutter_hint", 24, PackedElementField.NumericType.UINT8),
        ("motion_class", 25, PackedElementField.NumericType.UINT8),
        ("multipath_flag", 26, PackedElementField.NumericType.UINT8),
        ("scene_zone", 27, PackedElementField.NumericType.UINT8),
    ]
    for name, off, ftype in field_specs:
        pf = pc.fields.add()
        pf.name = name
        pf.offset = off
        pf.type = ftype

    n = len(rf_pts)
    if n > 0:
        ann = res.point_annotations
        arr = np.empty(n, dtype=_PC_OWNERSHIP_DTYPE)
        arr["x"] = rf_pts["y"]                    # ROS +X fwd
        arr["y"] = -rf_pts["x"]                   # ROS +Y left
        arr["z"] = rf_pts["z"] * z_sign           # ROS +Z up (flipped from inverted TI DSP -sin(el))
        arr["world_vr"] = ann.world_vr_mps
        arr["excess_snr"] = ann.excess_snr_db
        arr["track_id"] = ann.assigned_track_id
        arr["clutter_hint"] = ann.clutter_hint
        arr["motion_class"] = ann.motion_class
        arr["multipath_flag"] = ann.multipath_flag
        arr["scene_zone"] = ann.scene_zone if ann.scene_zone.size == n else 0
        pc.data = arr.tobytes()
    return pc


def _build_road_corridor_scene_update(res: PerceptionFrameResult, utc_ns: int):
    """
    Builds 20 Hz foxglove.SceneUpdate on /radar/road_corridor:
      - Smooth curved drivable free-space ribbon dynamically truncated at `rc.drivable_length_m`
        (exact fractional interpolation at the front tip -> zero 2m stepping) and laterally carved
        around shoulder obstacles (`rc.x_left_free_m`, `rc.x_right_free_m`).
      - Dynamic safety color tint (emerald open -> amber caution -> orange-red tight blockage) +
        front stop-bar and tip readout (`FREE XX.Xm [OPEN|DYN|STATIC|WALL|SQUEEZE]`).
    """
    from foxglove_schemas_protobuf.LinePrimitive_pb2 import LinePrimitive
    from foxglove_schemas_protobuf.SceneUpdate_pb2 import SceneUpdate

    sec = utc_ns // 1_000_000_000
    nano = utc_ns % 1_000_000_000
    su = SceneUpdate()
    ent = su.entities.add()
    ent.id = "radar_road_corridor"
    ent.frame_id = "radar_link"
    ent.timestamp.seconds = sec
    ent.timestamp.nanos = nano
    ent.lifetime.seconds = 0
    ent.lifetime.nanos = 150_000_000

    rc = res.road_corridor
    if rc is None or len(rc.y_bins_m) < 3:
        return su

    n_b = len(rc.y_bins_m)
    y_bins = rc.y_bins_m.astype(np.float64)
    if rc.x_left_free_m is not None and rc.x_right_free_m is not None:
        xl_arr = rc.x_left_free_m.astype(np.float64)
        xr_arr = rc.x_right_free_m.astype(np.float64)
    else:
        left_offs = [
            float(rc.x_left_wall_m[b_i] - rc.x_center_m[b_i])
            for b_i in range(1, min(48, n_b))
            if math.isfinite(float(rc.x_left_wall_m[b_i]))
        ]
        right_offs = [
            float(rc.x_right_wall_m[b_i] - rc.x_center_m[b_i])
            for b_i in range(1, min(48, n_b))
            if math.isfinite(float(rc.x_right_wall_m[b_i]))
        ]
        avg_l = float(np.clip(np.mean(left_offs), -9.5, -2.1)) if len(left_offs) >= 2 else -4.5
        avg_r = float(np.clip(np.mean(right_offs), 2.1, 9.5)) if len(right_offs) >= 2 else 4.5
        xl_arr = rc.x_center_m.astype(np.float64) + avg_l
        xr_arr = rc.x_center_m.astype(np.float64) + avg_r

    max_y = float(np.clip(rc.drivable_length_m, 2.5, float(y_bins[-1])))
    # Build smooth longitudinal sample stations from y=2.0 m up to exact `max_y`
    y_samples: List[float] = [2.0]
    y_cur = 3.5
    while y_cur < max_y - 0.25:
        y_samples.append(y_cur)
        y_cur += 1.5
    y_samples.append(max_y)

    xl_s = np.interp(y_samples, y_bins, xl_arr)
    xr_s = np.interp(y_samples, y_bins, xr_arr)
    xc_s = np.interp(y_samples, y_bins, rc.x_center_m.astype(np.float64))

    # Dynamic color coding based on available drivable distance and blocker type
    is_blocked = rc.blocked_by != "OPEN"
    if (not is_blocked) or max_y >= 22.0:
        rib_rgba = (0.10, 0.85, 0.35, 0.18)
        rail_rgba = (0.20, 0.92, 0.45, 0.58)
        bar_rgba = (0.25, 0.95, 0.50, 0.70)
    elif max_y >= 10.0:
        rib_rgba = (0.76, 0.80, 0.12, 0.20)
        rail_rgba = (0.95, 0.80, 0.15, 0.65)
        bar_rgba = (1.00, 0.75, 0.10, 0.88)
    else:
        rib_rgba = (0.95, 0.42, 0.10, 0.24)
        rail_rgba = (1.00, 0.45, 0.12, 0.75)
        bar_rgba = (1.00, 0.24, 0.12, 0.95)

    # 1. Translucent carved drivable-road ribbon (TriangleListPrimitive)
    tri = ent.triangles.add()
    tri.pose.orientation.w = 1.0
    tri.color.r, tri.color.g, tri.color.b, tri.color.a = rib_rgba

    left_rail_pts: List[Tuple[float, float]] = []
    right_rail_pts: List[Tuple[float, float]] = []
    for k in range(len(y_samples) - 1):
        y0, y1 = float(y_samples[k]), float(y_samples[k + 1])
        xl0, xr0 = float(xl_s[k]), float(xr_s[k])
        xl1, xr1 = float(xl_s[k + 1]), float(xr_s[k + 1])
        if k == 0:
            left_rail_pts.append((y0, -xl0))
            right_rail_pts.append((y0, -xr0))
        left_rail_pts.append((y1, -xl1))
        right_rail_pts.append((y1, -xr1))
        # Radar ISO (x right, y fwd) -> ROS FLU (x=y, y=-x, z=-0.30)
        p00 = (y0, -xl0, -0.30)
        p01 = (y0, -xr0, -0.30)
        p10 = (y1, -xl1, -0.30)
        p11 = (y1, -xr1, -0.30)
        for px, py, pz in (p00, p01, p11, p00, p11, p10):
            pt = tri.points.add()
            pt.x, pt.y, pt.z = px, py, pz

    # 2. Smooth side corridor boundary rails
    for rail in (left_rail_pts, right_rail_pts):
        if len(rail) >= 2:
            ln = ent.lines.add()
            ln.type = LinePrimitive.Type.LINE_STRIP
            ln.pose.orientation.w = 1.0
            ln.thickness = 0.14
            ln.scale_invariant = False
            ln.color.r, ln.color.g, ln.color.b, ln.color.a = rail_rgba
            for rx_flu, ry_flu in rail:
                pt = ln.points.add()
                pt.x, pt.y, pt.z = rx_flu, ry_flu, -0.25

    # 3. Front free-space horizon / stop-bar across tip of drivable corridor
    tip_bar = ent.lines.add()
    tip_bar.type = LinePrimitive.Type.LINE_STRIP
    tip_bar.pose.orientation.w = 1.0
    tip_bar.thickness = 0.24 if is_blocked else 0.14
    tip_bar.scale_invariant = False
    tip_bar.color.r, tip_bar.color.g, tip_bar.color.b, tip_bar.color.a = bar_rgba
    for ry_flu in (float(-xl_s[-1]), float(-xr_s[-1])):
        pt = tip_bar.points.add()
        pt.x, pt.y, pt.z = max_y, ry_flu, -0.22

    # 4. Compact tip HUD label showing live drivable free distance & cause
    txt = ent.texts.add()
    txt.pose.position.x = max_y
    txt.pose.position.y = float(-xc_s[-1])
    txt.pose.position.z = 0.35
    txt.billboard = True
    txt.font_size = 0.50
    txt.scale_invariant = False
    txt.text = f"FREE {max_y:.1f}m [{rc.blocked_by}]"
    txt.color.r, txt.color.g, txt.color.b, txt.color.a = 1.0, 1.0, 1.0, 0.92

    return su


def _build_sceneanalyzer_scene_update(res: PerceptionFrameResult, utc_ns: int):
    """
    Builds foxglove.SceneUpdate on /radar/sceneanalyzer (Plan #132B):
      Visualizes every PCA-classified structural shape evaluated by SceneStructureAnalyzer:
        - BUILDING (Purple translucent oriented cuboid + size/area label)
        - WALL / WALL_BAND (Crimson oriented cuboid + length/eig_ratio label)
        - FOLIAGE_CURB (Forest-green oriented cuboid + F* persistent ID)
        - HARD_GUARD (Bright Amber-Gold cuboid protected inside <=2.2 m safety corridor)
        - ROAD_OBJECT (Emerald translucent cuboid for >=4-cell road obstacles kept)
        - POLE_EXEMPT (Gold pillar for bright metallic poles rescued off wall bands)
    """
    from foxglove_schemas_protobuf.SceneUpdate_pb2 import SceneUpdate

    sec = utc_ns // 1_000_000_000
    nano = utc_ns % 1_000_000_000
    su = SceneUpdate()
    ent = su.entities.add()
    ent.id = "scene_analyzer_shapes"
    ent.frame_id = "radar_link"
    ent.timestamp.seconds = sec
    ent.timestamp.nanos = nano
    ent.lifetime.seconds = 0
    ent.lifetime.nanos = 150_000_000

    rc = res.road_corridor
    if rc is None or not rc.detected_structures:
        return su

    for det in rc.detected_structures:
        if det.label == "ROAD_OBJECT" and det.area_m2 < 2.0 and det.l_maj_m < 2.5:
            continue
        # Radar ISO (+x right, +y fwd, PCA angle from +X toward +Y)
        # -> ROS FLU (X_flu = y_radar, Y_flu = -x_radar): yaw_flu = angle_rad - pi/2
        x_flu = float(det.cy_m)
        y_flu = float(-det.cx_m)
        yaw_flu = float(det.angle_rad - math.pi * 0.5)

        cube = ent.cubes.add()
        cube.pose.position.x = x_flu
        cube.pose.position.y = y_flu
        cube.pose.orientation.z = math.sin(0.5 * yaw_flu)
        cube.pose.orientation.w = math.cos(0.5 * yaw_flu)
        cube.size.x = max(0.6, float(det.l_maj_m))
        cube.size.y = max(0.6, float(det.l_min_m))

        if det.label == "BUILDING":
            cube.pose.position.z = 0.85
            cube.size.z = 2.4
            cube.color.r, cube.color.g, cube.color.b, cube.color.a = 0.72, 0.22, 0.95, 0.38
            pfx = f"{det.sid} " if det.sid else ""
            tag = f"{pfx}BLDG {det.area_m2:.1f}m2 ({det.l_maj_m:.1f}x{det.l_min_m:.1f}m)"
        elif det.label in ("WALL", "WALL_BAND"):
            cube.pose.position.z = 0.45
            cube.size.z = 1.6
            cube.color.r, cube.color.g, cube.color.b, cube.color.a = 0.95, 0.20, 0.28, 0.42
            pfx = f"{det.sid} " if det.sid else ""
            tag = f"{pfx}{det.label} {det.l_maj_m:.1f}m (er={det.eig_ratio:.1f})"
        elif det.label == "FOLIAGE_CURB":
            cube.pose.position.z = 0.45
            cube.size.z = 1.5
            cube.color.r, cube.color.g, cube.color.b, cube.color.a = 0.22, 0.78, 0.36, 0.40
            pfx = f"{det.sid} " if det.sid else ""
            tag = f"{pfx}FOLIAGE {det.l_maj_m:.1f}x{det.l_min_m:.1f}m"
        elif det.label == "HARD_GUARD":
            cube.pose.position.z = 0.55
            cube.size.z = 1.8
            cube.color.r, cube.color.g, cube.color.b, cube.color.a = 1.0, 0.78, 0.05, 0.35
            tag = f"HARD_GUARD {det.l_maj_m:.1f}x{det.l_min_m:.1f}m"
        elif det.label == "POLE_EXEMPT":
            cube.pose.position.z = 1.2
            cube.size.z = 3.0
            cube.color.r, cube.color.g, cube.color.b, cube.color.a = 1.0, 0.88, 0.15, 0.65
            tag = "POLE_EXEMPT"
        else:  # ROAD_OBJECT
            cube.pose.position.z = 0.35
            cube.size.z = 1.2
            cube.color.r, cube.color.g, cube.color.b, cube.color.a = 0.15, 0.85, 0.55, 0.32
            tag = f"ROAD_OBJ {det.l_maj_m:.1f}x{det.l_min_m:.1f}m"

        txt = ent.texts.add()
        txt.pose.position.x = x_flu
        txt.pose.position.y = y_flu
        txt.pose.position.z = cube.pose.position.z + 0.55 * cube.size.z + 0.35
        txt.billboard = True
        txt.font_size = 0.50
        txt.scale_invariant = False
        txt.text = tag
        txt.color.r, txt.color.g, txt.color.b, txt.color.a = 1.0, 1.0, 1.0, 0.92

    return su


def _resolve_compression_type(name: str):
    from mcap.writer import CompressionType

    k = name.strip().lower()
    if k == "none":
        return CompressionType.NONE
    if k == "lz4":
        try:
            import lz4.frame  # noqa: F401
            return CompressionType.LZ4
        except ImportError:
            print("[WARN] lz4 package not installed; falling back to ZSTD for new custom chunks.")
            return CompressionType.ZSTD
    return CompressionType.ZSTD


def _detect_data_end_offset(fin) -> Optional[int]:
    """
    Locates the exact DataEnd record byte offset right before Summary in a standard MCAP file.
    Footer layout at EOF: [Opcode.FOOTER(1B)][len=20(8B)][summary_start(8B)][summary_offset_start(8B)][crc(4B)][MAGIC(8B)] = 37 bytes.
    """
    from mcap.opcode import Opcode

    fin.seek(0, os.SEEK_END)
    fsize = fin.tell()
    if fsize < 64:
        return None
    fin.seek(fsize - 37)
    tail = fin.read(37)
    if len(tail) != 37 or tail[0] != Opcode.FOOTER:
        return None
    rec_len, summary_start, _, _ = struct.unpack_from("<QQQI", tail, 1)
    if rec_len != 20 or summary_start < 21 or summary_start > fsize - 37:
        return None
    data_end_off = summary_start - 13
    fin.seek(data_end_off)
    de_hdr = fin.read(9)
    if len(de_hdr) != 9 or de_hdr[0] != Opcode.DATA_END:
        return None
    (de_len,) = struct.unpack_from("<Q", de_hdr, 1)
    if de_len != 4:
        return None
    return data_end_off


def export_overlay_mcap(
    out_mcap_path: str,
    session: AlignedSession,
    results: Sequence[PerceptionFrameResult],
    src_radar_times: Sequence[int],
    grid_stride_frames: int = 2,
    z_sign: float = -1.0,
    compression: str = "zstd",
) -> str:
    """
    Writes a lightweight (~5-8 MB, ~2s) Foxglove overlay MCAP containing ONLY the 3 custom tracker channels
    aligned to source UTC timestamps, ideal for rapid multi-file Foxglove iteration.
    """
    from mcap.writer import Writer as RawWriter
    from mcap_protobuf.schema import build_file_descriptor_set
    from foxglove_schemas_protobuf.Grid_pb2 import Grid
    from foxglove_schemas_protobuf.PointCloud_pb2 import PointCloud
    from foxglove_schemas_protobuf.SceneUpdate_pb2 import SceneUpdate

    os.makedirs(os.path.dirname(os.path.abspath(out_mcap_path)), exist_ok=True)
    comp_type = _resolve_compression_type(compression)
    n_align = min(len(src_radar_times), len(results))

    with open(out_mcap_path, "wb") as fout:
        writer = RawWriter(fout, chunk_size=1024 * 1024, compression=comp_type)
        writer.start()
        sid_su = writer.register_schema(
            "foxglove.SceneUpdate", "protobuf", build_file_descriptor_set(SceneUpdate).SerializeToString()
        )
        sid_grid = writer.register_schema(
            "foxglove.Grid", "protobuf", build_file_descriptor_set(Grid).SerializeToString()
        )
        sid_pc = writer.register_schema(
            "foxglove.PointCloud", "protobuf", build_file_descriptor_set(PointCloud).SerializeToString()
        )
        ch_tracks = writer.register_channel("/radar/custom_tracks", "protobuf", sid_su)
        ch_corridor = writer.register_channel("/radar/road_corridor", "protobuf", sid_su)
        ch_scene = writer.register_channel("/radar/sceneanalyzer", "protobuf", sid_su)
        ch_grid = writer.register_channel("/radar/custom_occupancy_grid", "protobuf", sid_grid)
        ch_pts = writer.register_channel("/radar/custom_point_ownership", "protobuf", sid_pc)

        for idx in range(n_align):
            t_ns = int(src_radar_times[idx])
            res = results[idx]
            rf_pts = session.radar_frames[idx].points
            writer.add_message(
                ch_tracks,
                log_time=t_ns,
                data=_build_custom_tracks_scene_update(res, t_ns).SerializeToString(),
                publish_time=t_ns,
            )
            writer.add_message(
                ch_pts,
                log_time=t_ns,
                data=_build_point_ownership_pc(rf_pts, res, t_ns, z_sign=z_sign).SerializeToString(),
                publish_time=t_ns,
            )
            if res.road_corridor is not None:
                writer.add_message(
                    ch_corridor,
                    log_time=t_ns,
                    data=_build_road_corridor_scene_update(res, t_ns).SerializeToString(),
                    publish_time=t_ns,
                )
                writer.add_message(
                    ch_scene,
                    log_time=t_ns,
                    data=_build_sceneanalyzer_scene_update(res, t_ns).SerializeToString(),
                    publish_time=t_ns,
                )
            if res.occupancy_grid is not None and (grid_stride_frames <= 1 or idx % grid_stride_frames == 0):
                writer.add_message(
                    ch_grid,
                    log_time=t_ns,
                    data=_build_occupancy_grid_msg(res, t_ns).SerializeToString(),
                    publish_time=t_ns,
                )
        writer.finish()
    return out_mcap_path


def export_dual_tracker_mcap(
    source_mcap_path: str,
    out_mcap_path: str,
    session: AlignedSession,
    results: Sequence[PerceptionFrameResult],
    grid_stride_frames: int = 2,
    src_radar_times: Optional[Sequence[int]] = None,
    z_sign: float = -1.0,
    compression: str = "zstd",
) -> str:
    """
    Non-destructively copies `source_mcap_path` and injects `/radar/custom_tracks`,
    `/radar/custom_occupancy_grid`, and `/radar/custom_point_ownership` aligned to UTC log_time.

    Fast-path (Zero-Copy Chunk Passthrough): copies `[0 : DataEnd]` verbatim in 8 MB blocks without
    decompressing or re-compressing source chunks (zero 4.4M message loop, ~30x faster!), then appends
    only the 3 new custom channels as fresh compressed chunks and rewrites the unified Summary + Footer.
    """
    from mcap.reader import make_reader
    from mcap.writer import Writer as RawWriter
    from mcap_protobuf.schema import build_file_descriptor_set
    from foxglove_schemas_protobuf.Grid_pb2 import Grid
    from foxglove_schemas_protobuf.PointCloud_pb2 import PointCloud
    from foxglove_schemas_protobuf.SceneUpdate_pb2 import SceneUpdate

    os.makedirs(os.path.dirname(os.path.abspath(out_mcap_path)), exist_ok=True)
    comp_type = _resolve_compression_type(compression)

    if src_radar_times is None:
        radar_ts: List[int] = []
        with open(source_mcap_path, "rb") as f:
            r = make_reader(f)
            for _, _, msg in r.iter_messages(topics=["/radar/points"]):
                radar_ts.append(int(msg.log_time))
    else:
        radar_ts = [int(t) for t in src_radar_times]

    n_align = min(len(radar_ts), len(results))

    _custom_topics = {
        "/radar/custom_tracks",
        "/radar/custom_point_ownership",
        "/radar/custom_occupancy_grid",
        "/radar/road_corridor",
        "/radar/sceneanalyzer",
    }

    # --- Fast-Path: Zero-Copy Source Chunk Passthrough ---
    with open(source_mcap_path, "rb") as fin:
        data_end_off = _detect_data_end_offset(fin)
        fin.seek(0)
        reader = make_reader(fin)
        summary = reader.get_summary()

        has_existing_custom = (
            summary is not None and any(ch.topic in _custom_topics for ch in summary.channels.values())
        )
        can_fast_append = (
            not has_existing_custom
            and data_end_off is not None
            and summary is not None
            and summary.statistics is not None
            and len(summary.chunk_indexes) > 0
            and set(summary.schemas.keys()) == set(range(1, len(summary.schemas) + 1))
            and set(summary.channels.keys()) == set(range(1, len(summary.channels) + 1))
        )

        if can_fast_append:
            assert data_end_off is not None and summary is not None and summary.statistics is not None
            t_cp0 = time.perf_counter()
            with open(out_mcap_path, "wb") as fout:
                # 1. Raw byte-for-byte copy of [0 : DataEnd] (preserves all source chunks/offsets/attachments!)
                fin.seek(0)
                remaining = data_end_off
                buf_sz = 8 * 1024 * 1024
                while remaining > 0:
                    chunk_b = fin.read(min(buf_sz, remaining))
                    if not chunk_b:
                        break
                    fout.write(chunk_b)
                    remaining -= len(chunk_b)
                t_cp = time.perf_counter() - t_cp0

                # 2. Seed RawWriter directly at DataEnd with source Summary indexes & Statistics
                writer = RawWriter(fout, chunk_size=1024 * 1024, compression=comp_type, enable_data_crcs=False)
                writer._Writer__schemas = dict(summary.schemas)
                writer._Writer__channels = dict(summary.channels)
                writer._Writer__chunk_indices = list(summary.chunk_indexes)
                writer._Writer__attachment_indexes = list(summary.attachment_indexes)
                writer._Writer__metadata_indexes = list(summary.metadata_indexes)
                st_copy = copy.deepcopy(summary.statistics)
                st_copy.channel_message_counts = defaultdict(int, st_copy.channel_message_counts)
                writer._Writer__statistics = st_copy

                # 3. Register & append ONLY the 3 new custom channels
                sid_su = writer.register_schema(
                    "foxglove.SceneUpdate", "protobuf", build_file_descriptor_set(SceneUpdate).SerializeToString()
                )
                sid_grid = writer.register_schema(
                    "foxglove.Grid", "protobuf", build_file_descriptor_set(Grid).SerializeToString()
                )
                sid_pc = writer.register_schema(
                    "foxglove.PointCloud", "protobuf", build_file_descriptor_set(PointCloud).SerializeToString()
                )
                ch_tracks = writer.register_channel("/radar/custom_tracks", "protobuf", sid_su)
                ch_corridor = writer.register_channel("/radar/road_corridor", "protobuf", sid_su)
                ch_scene = writer.register_channel("/radar/sceneanalyzer", "protobuf", sid_su)
                ch_grid = writer.register_channel("/radar/custom_occupancy_grid", "protobuf", sid_grid)
                ch_pts = writer.register_channel("/radar/custom_point_ownership", "protobuf", sid_pc)

                t_app0 = time.perf_counter()
                for idx in range(n_align):
                    t_ns = radar_ts[idx]
                    res = results[idx]
                    rf_pts = session.radar_frames[idx].points
                    writer.add_message(
                        ch_tracks,
                        log_time=t_ns,
                        data=_build_custom_tracks_scene_update(res, t_ns).SerializeToString(),
                        publish_time=t_ns,
                    )
                    writer.add_message(
                        ch_pts,
                        log_time=t_ns,
                        data=_build_point_ownership_pc(rf_pts, res, t_ns, z_sign=z_sign).SerializeToString(),
                        publish_time=t_ns,
                    )
                    if res.road_corridor is not None:
                        writer.add_message(
                            ch_corridor,
                            log_time=t_ns,
                            data=_build_road_corridor_scene_update(res, t_ns).SerializeToString(),
                            publish_time=t_ns,
                        )
                        writer.add_message(
                            ch_scene,
                            log_time=t_ns,
                            data=_build_sceneanalyzer_scene_update(res, t_ns).SerializeToString(),
                            publish_time=t_ns,
                        )
                    if res.occupancy_grid is not None and (grid_stride_frames <= 1 or idx % grid_stride_frames == 0):
                        writer.add_message(
                            ch_grid,
                            log_time=t_ns,
                            data=_build_occupancy_grid_msg(res, t_ns).SerializeToString(),
                            publish_time=t_ns,
                        )
                writer.finish()
                t_app = time.perf_counter() - t_app0
            print(f"    [MCAP Fast-Passthrough] raw_copy={t_cp:.2f}s | append_custom={t_app:.2f}s ({n_align:,} radar frames)")
            return out_mcap_path

    # --- Fallback: Full Streaming Chronological Merge ---
    with open(source_mcap_path, "rb") as fin, open(out_mcap_path, "wb") as fout:
        reader = make_reader(fin)
        writer = RawWriter(fout, chunk_size=1024 * 1024, compression=comp_type)
        writer.start()

        schema_id_map: Dict[int, int] = {}
        channel_id_map: Dict[int, int] = {}
        summary = reader.get_summary()
        assert summary is not None
        for old_sid, sc in summary.schemas.items():
            schema_id_map[old_sid] = writer.register_schema(sc.name, sc.encoding, sc.data)
        for old_cid, ch in summary.channels.items():
            if ch.topic in _custom_topics:
                continue
            channel_id_map[old_cid] = writer.register_channel(
                topic=ch.topic,
                message_encoding=ch.message_encoding,
                schema_id=schema_id_map[ch.schema_id],
                metadata=ch.metadata,
            )

        sid_su = writer.register_schema(
            "foxglove.SceneUpdate", "protobuf", build_file_descriptor_set(SceneUpdate).SerializeToString()
        )
        sid_grid = writer.register_schema(
            "foxglove.Grid", "protobuf", build_file_descriptor_set(Grid).SerializeToString()
        )
        sid_pc = writer.register_schema(
            "foxglove.PointCloud", "protobuf", build_file_descriptor_set(PointCloud).SerializeToString()
        )
        ch_tracks = writer.register_channel("/radar/custom_tracks", "protobuf", sid_su)
        ch_corridor = writer.register_channel("/radar/road_corridor", "protobuf", sid_su)
        ch_scene = writer.register_channel("/radar/sceneanalyzer", "protobuf", sid_su)
        ch_grid = writer.register_channel("/radar/custom_occupancy_grid", "protobuf", sid_grid)
        ch_pts = writer.register_channel("/radar/custom_point_ownership", "protobuf", sid_pc)

        def _emit_frame(idx: int) -> None:
            t_ns = radar_ts[idx]
            res = results[idx]
            rf_pts = session.radar_frames[idx].points
            writer.add_message(
                ch_tracks,
                log_time=t_ns,
                data=_build_custom_tracks_scene_update(res, t_ns).SerializeToString(),
                publish_time=t_ns,
            )
            writer.add_message(
                ch_pts,
                log_time=t_ns,
                data=_build_point_ownership_pc(rf_pts, res, t_ns, z_sign=z_sign).SerializeToString(),
                publish_time=t_ns,
            )
            if res.road_corridor is not None:
                writer.add_message(
                    ch_corridor,
                    log_time=t_ns,
                    data=_build_road_corridor_scene_update(res, t_ns).SerializeToString(),
                    publish_time=t_ns,
                )
                writer.add_message(
                    ch_scene,
                    log_time=t_ns,
                    data=_build_sceneanalyzer_scene_update(res, t_ns).SerializeToString(),
                    publish_time=t_ns,
                )
            if res.occupancy_grid is not None and (grid_stride_frames <= 1 or idx % grid_stride_frames == 0):
                writer.add_message(
                    ch_grid,
                    log_time=t_ns,
                    data=_build_occupancy_grid_msg(res, t_ns).SerializeToString(),
                    publish_time=t_ns,
                )

        inj_i = 0
        for _, ch, msg in reader.iter_messages():
            while inj_i < n_align and radar_ts[inj_i] <= msg.log_time:
                _emit_frame(inj_i)
                inj_i += 1
            if ch.id not in channel_id_map:
                continue
            writer.add_message(
                channel_id_map[ch.id],
                log_time=msg.log_time,
                data=msg.data,
                publish_time=msg.publish_time,
                sequence=msg.sequence,
            )

        while inj_i < n_align:
            _emit_frame(inj_i)
            inj_i += 1

        for att in reader.iter_attachments():
            writer.add_attachment(
                create_time=att.create_time,
                log_time=att.log_time,
                name=att.name,
                media_type=att.media_type,
                data=att.data,
            )
        writer.finish()

    return out_mcap_path


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Phase 2 Custom vs. Onboard TLV 3 Replay Benchmark (Plan #132)")
    parser.add_argument("--session", type=str, required=True, help="Path to raw RoadSense session directory")
    parser.add_argument("--vision-json", type=str, default=None, help="Paired *_vision_tracks.json")
    parser.add_argument("--profile", type=str, default=None, help="Path to radar_sensor_profile.json")
    parser.add_argument("--source-mcap", type=str, default=None, help="Source MCAP for Dual-Tracker injection")
    parser.add_argument("--export-mcap", type=str, default=None, help="Output merged Dual-Tracker MCAP path")
    parser.add_argument("--export-overlay-mcap", type=str, default=None, help="Output lightweight custom-only overlay MCAP path (~2s)")
    parser.add_argument("--mcap-compression", type=str, default="zstd", choices=["zstd", "lz4", "none"], help="Compression for new custom MCAP chunks")
    parser.add_argument("--z-sign", type=float, default=None, help="Override DSP Z-axis sign (-1.0 legacy inverted DSP, +1.0 fixed DSP)")
    parser.add_argument("--out-json", type=str, default=None, help="Output benchmark scorecard JSON path")
    parser.add_argument("--max-frames", type=int, default=None, help="Optional frame cap")
    parser.add_argument("--grid-stride", type=int, default=2, help="Emit occupancy grid every K frames into MCAP")
    parser.add_argument(
        "--backend",
        type=str,
        default="auto",
        choices=["auto", "native", "python"],
        help="Perception backend: 'auto' (C++17 DLL if built, else Python), 'native', or 'python'",
    )
    args = parser.parse_args(argv)

    t0 = time.time()
    profile = RadarSensorProfile.from_json(args.profile) if args.profile else RadarSensorProfile.load_default()
    if args.z_sign is not None:
        profile.z_sign = float(args.z_sign)
    t_load0 = time.perf_counter()
    print(f"[+] Loading session: {args.session} (z_sign={profile.z_sign:+.1f})")
    sess = load_raw_session(args.session, vision_json_path=args.vision_json, max_frames=args.max_frames)
    t_load = time.perf_counter() - t_load0
    print(f"[+] Loaded {len(sess.radar_frames):,} frames in {t_load:.1f}s (Vision synced: {sum(i >= 0 for i in sess.radar_to_vision_idx):,})")

    wheel_speeds: Optional[List[float]] = None
    src_radar_times: Optional[List[int]] = None
    t_pre = 0.0
    if args.source_mcap and os.path.isfile(args.source_mcap):
        t_pre0 = time.perf_counter()
        wheel_speeds, src_radar_times = _prescan_source_mcap(args.source_mcap, sess)
        t_pre = time.perf_counter() - t_pre0
        print(f"[+] Source MCAP single-pass prescan finished in {t_pre:.1f}s")

    want_export = bool((args.source_mcap and args.export_mcap) or (src_radar_times and args.export_overlay_mcap))
    keep_stride = args.grid_stride if want_export else 0
    t_rep0 = time.perf_counter()
    results, scorecard = replay_session(
        sess,
        profile,
        keep_grid_stride=keep_stride,
        wheel_speeds_mps=wheel_speeds,
        backend=args.backend,
    )
    t_rep = time.perf_counter() - t_rep0

    print("\n" + "=" * 78)
    print(f" HEAD-TO-HEAD BENCHMARK: {sess.session_id} ({len(results):,} frames)")
    print("=" * 78)
    ob = scorecard["onboard_tlv3"]
    cu = scorecard["custom_dual_path"]
    rows = [
        ("Standstill Stationary Trks/Fr", ob["standstill_mean_stationary_tracks"], cu["standstill_mean_stationary_tracks"]),
        ("Vision Recall Overall (%)", ob["vision_recall_overall_pct"], cu["vision_recall_overall_pct"]),
        ("Vision Recall Moving (%)", ob["vision_recall_moving_pct"], cu["vision_recall_moving_pct"]),
        ("Vision Recall Stationary (%)", ob["vision_recall_stationary_pct"], cu["vision_recall_stationary_pct"]),
        ("Vision Recall 0-20m (%)", ob["vision_recall_by_range_pct"]["0-20m"], cu["vision_recall_by_range_pct"]["0-20m"]),
        ("Vision Recall 20-40m (%)", ob["vision_recall_by_range_pct"]["20-40m"], cu["vision_recall_by_range_pct"]["20-40m"]),
        ("Vision Recall 40-70m (%)", ob["vision_recall_by_range_pct"]["40-70m"], cu["vision_recall_by_range_pct"]["40-70m"]),
        ("In-FOV Unmatched FP (%)", ob["in_fov_unmatched_pct"], cu["in_fov_unmatched_pct"]),
        ("Track Churn <10 frames (%)", ob["short_churn_lt_10_frames_pct"], cu["short_churn_lt_10_frames_pct"]),
        ("Median Lifespan (frames)", ob["median_lifespan_frames"], cu["median_lifespan_frames"]),
        ("Longitudinal MAE <=35m (m)", ob["lon_mae_lt35m"], cu["lon_mae_lt35m"]),
        ("Lateral MAE <=35m (m)", ob["lat_mae_lt35m"], cu["lat_mae_lt35m"]),
    ]
    print(f"{'Metric':34s} | {'Onboard TLV 3':>16s} | {'Custom Dual-Path':>16s}")
    print("-" * 78)
    for name, v_ob, v_cu in rows:
        print(f"{name:34s} | {str(v_ob):>16s} | {str(v_cu):>16s}")
    print("-" * 78)
    print(f"Python Latency: P50 = {scorecard['custom_latency_p50_ms']:.2f} ms | P95 = {scorecard['custom_latency_p95_ms']:.2f} ms")

    if args.out_json:
        os.makedirs(os.path.dirname(os.path.abspath(args.out_json)), exist_ok=True)
        with open(args.out_json, "w", encoding="utf-8") as f:
            json.dump(scorecard, f, indent=2)
        print(f"[+] Scorecard saved: {args.out_json}")

    t_exp = 0.0
    if args.source_mcap and args.export_mcap:
        t_exp0 = time.perf_counter()
        print(f"[+] Exporting Dual-Tracker Foxglove MCAP -> {args.export_mcap} ...")
        out_p = export_dual_tracker_mcap(
            args.source_mcap,
            args.export_mcap,
            sess,
            results,
            grid_stride_frames=args.grid_stride,
            src_radar_times=src_radar_times,
            z_sign=profile.z_sign,
            compression=args.mcap_compression,
        )
        t_exp = time.perf_counter() - t_exp0
        print(f"[+] Foxglove MCAP ready in {t_exp:.1f}s: {out_p}")

    if args.export_overlay_mcap and src_radar_times:
        t_ov0 = time.perf_counter()
        ov_p = export_overlay_mcap(
            args.export_overlay_mcap,
            sess,
            results,
            src_radar_times=src_radar_times,
            grid_stride_frames=args.grid_stride,
            z_sign=profile.z_sign,
            compression=args.mcap_compression,
        )
        print(f"[+] Overlay MCAP ready in {time.perf_counter() - t_ov0:.1f}s: {ov_p}")

    print(
        f"[OK] Benchmark finished in {time.time() - t0:.1f}s "
        f"(Load={t_load:.1f}s | Prescan={t_pre:.1f}s | Replay+Eval={t_rep:.1f}s | Export={t_exp:.1f}s)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
