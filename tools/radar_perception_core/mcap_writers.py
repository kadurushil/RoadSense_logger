"""
========================================================================================
Foxglove Protobuf & JSON MCAP Channel Builders (`mcap_writers.py`)
========================================================================================

WHAT THIS FILE DOES:
  Provides the single shared set of Foxglove MCAP message builders for custom perception:
    - `/radar/custom_tracks`         (`foxglove.SceneUpdate` cubes + text labels)
    - `/radar/custom_occupancy_grid` (`foxglove.Grid` 2D occupancy + clutter classes)
    - `/radar/custom_point_ownership`(`foxglove.PointCloud` with track_id/clutter/zone)
    - `/radar/scene_structures`      (`foxglove.SceneUpdate` W*/B*/F* boxes & corridors)

HOW IT WORKS:
  Converts Radar ISO (`+x` right, `+y` fwd, `+z` up) into Foxglove/ROS `radar_link`
  FLU (`+X = y_iso`, `+Y = -x_iso`, `+Z = z_iso`) and uses static entity IDs (Bug #13
  fix) so Foxglove atomically replaces 3D tracks per frame with zero ghost trails.
  Used by both `tools/convert_session_to_mcap.py` and `replay_benchmark.py`.
========================================================================================
"""

from __future__ import annotations

import json
import math
import os
from typing import Any, Dict, List, Optional, Sequence

import numpy as np

from .data_models import (
    PerceptionFrameResult,
    TrackOutput,
)
from .sidecar_reader import LiveCustomFrame


def build_tracks_scene_update(
    tracks: Sequence[TrackOutput],
    utc_ns: int,
    entity_id: str = "custom_radar_tracks",
    live_style: bool = False,
) -> Any:
    """Builds a `foxglove.SceneUpdate` for Custom Dual-Path tracks (PC or Phone Live)."""
    from foxglove_schemas_protobuf.SceneUpdate_pb2 import SceneUpdate

    su = SceneUpdate()
    ent = su.entities.add()
    ent.timestamp.seconds = utc_ns // 1_000_000_000
    ent.timestamp.nanos = utc_ns % 1_000_000_000
    ent.frame_id = "radar_link"
    ent.id = entity_id

    for t in tracks:
        if not t.is_confirmed_or_coasted:
            continue
        fx_fwd = float(t.y)
        fy_left = -float(t.x)
        box_h = 1.35 if t.is_stationary else 1.65

        cube = ent.cubes.add()
        cube.pose.position.x = fx_fwd
        cube.pose.position.y = fy_left
        cube.pose.position.z = box_h * 0.5
        yaw_ros = -math.radians(float(t.orientation_deg))
        cube.pose.orientation.x = 0.0
        cube.pose.orientation.y = 0.0
        cube.pose.orientation.z = math.sin(yaw_ros * 0.5)
        cube.pose.orientation.w = math.cos(yaw_ros * 0.5)

        cube.size.x = max(0.7, float(t.major_size))
        cube.size.y = max(0.6, float(t.minor_size))
        cube.size.z = box_h

        if live_style:
            # Distinct emerald/mint tint for Phone Real-Time C++17 tracks vs PC tracks
            if t.is_stationary:
                cube.color.r, cube.color.g, cube.color.b, cube.color.a = 0.95, 0.45, 0.85, 0.42
            else:
                cube.color.r, cube.color.g, cube.color.b, cube.color.a = 0.10, 0.95, 0.55, 0.52
        else:
            cls_h = t.class_hint
            if cls_h == "TRUCK_BUS":
                cube.color.r, cube.color.g, cube.color.b, cube.color.a = 0.05, 0.45, 0.98, 0.76
            elif cls_h in ("CAR", "VEHICLE"):
                cube.color.r, cube.color.g, cube.color.b, cube.color.a = 0.02, 0.78, 0.95, 0.72
            elif cls_h == "TWO_WHEELER":
                cube.color.r, cube.color.g, cube.color.b, cube.color.a = 0.85, 0.30, 0.95, 0.74
            elif cls_h in ("PEDESTRIAN", "VRU"):
                cube.color.r, cube.color.g, cube.color.b, cube.color.a = 0.98, 0.20, 0.65, 0.78
            elif cls_h == "POLE":
                cube.color.r, cube.color.g, cube.color.b, cube.color.a = 0.98, 0.88, 0.12, 0.68
            elif cls_h == "WALL_BARRIER":
                cube.color.r, cube.color.g, cube.color.b, cube.color.a = 0.92, 0.16, 0.24, 0.65
            elif t.is_stationary:
                cube.color.r, cube.color.g, cube.color.b, cube.color.a = 0.96, 0.62, 0.04, 0.58
            else:
                cube.color.r, cube.color.g, cube.color.b, cube.color.a = 0.02, 0.78, 0.95, 0.72

        spd = math.hypot(float(t.vx), float(t.vy))
        if (not t.is_stationary) and spd > 0.35:
            arrow = ent.arrows.add()
            arrow.pose.position.x = fx_fwd
            arrow.pose.position.y = fy_left
            arrow.pose.position.z = box_h * 0.6
            vx_ros = float(t.vy)
            vy_ros = -float(t.vx)
            v_yaw = math.atan2(vy_ros, vx_ros)
            arrow.pose.orientation.z = math.sin(v_yaw * 0.5)
            arrow.pose.orientation.w = math.cos(v_yaw * 0.5)
            arrow.shaft_length = min(6.0, spd * 0.5)
            arrow.shaft_diameter = 0.14
            arrow.head_length = 0.35
            arrow.head_diameter = 0.30
            if live_style:
                arrow.color.r, arrow.color.g, arrow.color.b, arrow.color.a = 0.10, 0.95, 0.55, 0.95
            else:
                arrow.color.r, arrow.color.g, arrow.color.b, arrow.color.a = 0.02, 0.85, 1.0, 0.95

        txt = ent.texts.add()
        txt.pose.position.x = fx_fwd
        txt.pose.position.y = fy_left
        txt.pose.position.z = box_h + (0.75 if live_style else 0.42)
        tag = ("LS" if t.is_stationary else "LD") if live_style else ("S" if t.is_stationary else "D")
        cls_tag = f" {t.class_hint}" if t.class_hint and t.class_hint != "UNKNOWN" else ""
        preal_tag = f" R:{t.p_real_pct}%" if hasattr(t, "p_real_pct") and t.p_real_pct < 100 else ""
        txt.text = f"{tag}{t.tid}{cls_tag} {spd:.1f}m/s ({t.class_confidence_pct or t.confidence_pct}%{preal_tag})"
        txt.font_size = 0.34 if live_style else 0.38
        txt.billboard = True
        if live_style:
            txt.color.r, txt.color.g, txt.color.b, txt.color.a = 0.75, 1.0, 0.85, 1.0
        else:
            txt.color.r, txt.color.g, txt.color.b, txt.color.a = 1.0, 1.0, 1.0, 1.0

    return su


def build_live_diagnostics_json(frame: LiveCustomFrame) -> bytes:
    """Compact JSON payload for `/radar/custom_live_diagnostics` (Foxglove Plot panels)."""
    payload = {
        "radar_frame_seq": frame.radar_frame_seq,
        "proc_time_us": round(frame.proc_time_us, 1),
        "proc_time_ms": round(frame.proc_time_us / 1000.0, 3),
        "ego_vx_mps": round(frame.ego_state.vx_right_mps, 3),
        "ego_vy_mps": round(frame.ego_state.vy_fwd_mps, 3),
        "ego_yaw_rate_radps": round(frame.ego_state.yaw_rate_radps, 4),
        "is_standstill": frame.ego_state.is_standstill,
        "source_tier": frame.ego_state.source_tier,
        "ransac_inlier_ratio": round(frame.ego_state.ransac_inlier_ratio, 3),
        "num_tracks": len(frame.tracks),
        "num_confirmed_tracks": sum(1 for t in frame.tracks if t.is_confirmed_or_coasted),
        "num_structures": len(frame.structures),
        "left_wall_mean_off_m": round(frame.left_wall_mean_off_m, 2),
        "right_wall_mean_off_m": round(frame.right_wall_mean_off_m, 2),
    }
    return json.dumps(payload).encode("utf-8")


def build_custom_mcap_messages(
    rf_pts: np.ndarray,
    res: PerceptionFrameResult,
    utc_ns: int,
    z_sign: float = -1.0,
) -> Dict[str, Any]:
    """
    Delegates to the canonical builders in `replay_benchmark.py` so both single-pass
    `convert_session_to_mcap.py` and standalone `replay_benchmark.py` emit identical schemas.
    """
    from .replay_benchmark import (
        _build_custom_tracks_scene_update,
        _build_occupancy_grid_msg,
        _build_point_ownership_pc,
        _build_road_corridor_scene_update,
        _build_sceneanalyzer_scene_update,
    )

    out: Dict[str, Any] = {
        "/radar/custom_tracks": _build_custom_tracks_scene_update(res, utc_ns),
        "/radar/custom_point_ownership": _build_point_ownership_pc(rf_pts, res, utc_ns, z_sign=z_sign),
    }
    if res.occupancy_grid is not None:
        grid_msg = _build_occupancy_grid_msg(res, utc_ns)
        if grid_msg is not None:
            out["/radar/custom_occupancy_grid"] = grid_msg
    corr_msg = _build_road_corridor_scene_update(res, utc_ns)
    if corr_msg is not None:
        out["/radar/road_corridor"] = corr_msg
    sa_msg = _build_sceneanalyzer_scene_update(res, utc_ns)
    if sa_msg is not None:
        out["/radar/sceneanalyzer"] = sa_msg
    return out


def extract_wheel_speeds_from_can_bundle(
    can_bundle: Any,
    radar_utc_ns: Sequence[int],
) -> Optional[List[float]]:
    """
    Extracts zero-lag direct VCU CAN wheel speed (m/s) directly from an in-memory
    `CanSessionBundle` (`aligned_utc_ns_by_msg`), avoiding any slow MCAP prescan!
    """
    if can_bundle is None or not radar_utc_ns:
        return None
    load_res = getattr(can_bundle, "load_result", None)
    aligned_map = getattr(can_bundle, "aligned_utc_ns_by_msg", None)
    if load_res is None or not aligned_map:
        return None

    msgs = getattr(load_res, "messages", {}) or {}
    sources = (
        ("VCU_Vehicle_Info3", "ETS_VCU_trueWheel_Speed_kph"),
        ("VCU_Vehicle_Info1", "ETS_VCU_VehSpeed_Act_kmph"),
    )

    series: List[tuple[np.ndarray, np.ndarray]] = []
    for msg_name, sig_name in sources:
        m = msgs.get(msg_name)
        ts = aligned_map.get(msg_name)
        if m is None or ts is None or len(ts) == 0:
            continue
        sig = m.signals.get(sig_name)
        if sig is None or len(sig) != len(ts):
            continue
        vals_mps = np.asarray(sig, dtype=np.float64) / 3.6
        order = np.argsort(ts)
        series.append((np.asarray(ts, dtype=np.int64)[order], vals_mps[order]))

    if not series:
        return None

    n = len(radar_utc_ns)
    out = [float("nan")] * n
    max_dt_ns = 300_000_000  # 300 ms nearest-neighbor window

    for idx, t_ns in enumerate(radar_utc_ns):
        for ts_arr, val_arr in series:
            pos = int(np.searchsorted(ts_arr, t_ns))
            best_dt = max_dt_ns + 1
            best_v = float("nan")
            if pos < len(ts_arr):
                dt = abs(int(ts_arr[pos]) - t_ns)
                if dt < best_dt:
                    best_dt = dt
                    best_v = float(val_arr[pos])
            if pos > 0:
                dt = abs(int(ts_arr[pos - 1]) - t_ns)
                if dt < best_dt:
                    best_dt = dt
                    best_v = float(val_arr[pos - 1])
            if best_dt <= max_dt_ns and math.isfinite(best_v):
                out[idx] = best_v
                break
    return out


def inject_custom_perception_into_mcap(
    writer: Any,
    session_dir: str,
    time_offset_ns: int,
    count_msg: Any,
    mode: str = "auto",
    backend: str = "auto",
    grid_stride: int = 2,
    can_bundle: Any = None,
    progress_cb: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Single-pass Custom Radar Perception injector called directly by `convert_session_to_mcap.py` (Plan #135).

    Modes:
      - `off`       : Skip custom tracker completely.
      - `live-only` : Inject `/radar/custom_tracks_live` + `/radar/custom_live_diagnostics` ONLY if
                      `radar/custom_perception_live.bin` exists.
      - `recompute` : Always run fast PC C++17 (or Python fallback) engine inline.
      - `auto`      : Inject live sidecar if present AND run fast PC C++17 pass (+CANedge2 wheel speed
                      + full DOGMa occupancy grid + point ownership + road corridor + sceneanalyzer).
    """
    summary: Dict[str, Any] = {
        "mode": mode,
        "live_frames_injected": 0,
        "pc_frames_injected": 0,
        "backend_used": None,
    }
    if mode == "off":
        return summary

    from .sidecar_reader import has_live_sidecar, read_live_sidecar, sidecar_path_for_session

    # 1. Inject Phone Live Sidecar when present (mode in auto, live-only)
    sidecar_exists = has_live_sidecar(session_dir)
    if sidecar_exists and mode in ("auto", "live-only"):
        sc_path = sidecar_path_for_session(session_dir)
        header, live_frames = read_live_sidecar(sc_path)
        if live_frames:
            diag_schema_id = writer._writer.register_schema(
                name="roadsense.CustomTrackerDiag",
                encoding="jsonschema",
                data=b'{"type":"object"}',
            )
            diag_chan_id = writer._writer.register_channel(
                topic="/radar/custom_live_diagnostics",
                message_encoding="json",
                schema_id=diag_schema_id,
            )
            for lf in live_frames:
                utc_ns = int(lf.host_mono_ns) + int(time_offset_ns)
                su_live = build_tracks_scene_update(
                    lf.tracks,
                    utc_ns=utc_ns,
                    entity_id="custom_radar_tracks_live",
                    live_style=True,
                )
                writer.write_message("/radar/custom_tracks_live", su_live, log_time=utc_ns)
                count_msg("/radar/custom_tracks_live")

                writer._writer.add_message(
                    channel_id=diag_chan_id,
                    log_time=utc_ns,
                    data=build_live_diagnostics_json(lf),
                    publish_time=utc_ns,
                )
                count_msg("/radar/custom_live_diagnostics")

            summary["live_frames_injected"] = len(live_frames)
            abi_str = f"ABI {header.abi_version}" if header else "RCPC"
            print(f"      [+] Ingested {len(live_frames):,} live phone custom tracker frames ({abi_str}) -> /radar/custom_tracks_live")

    if mode == "live-only":
        return summary

    # 2. Fast PC C++17 (or Python fallback) inline replay for full DOGMa + CANedge2 wheel speed
    radar_bin = os.path.join(session_dir, "radar", "radar_frames.bin")
    if not os.path.isfile(radar_bin) or os.path.getsize(radar_bin) == 0:
        return summary

    from .data_models import EgoHint
    from .engine import RadarPerceptionEngine
    from .native_engine import NativeRadarPerceptionEngine, is_native_available
    from .profile import RadarSensorProfile
    from .replay_benchmark import load_raw_session

    profile = RadarSensorProfile.load_default()
    use_native = (backend == "native") or (backend == "auto" and is_native_available())
    if use_native:
        engine = NativeRadarPerceptionEngine(profile)
        summary["backend_used"] = "C++17 native (radar_perception.dll)"
    else:
        engine = RadarPerceptionEngine(profile)
        summary["backend_used"] = "Python fallback"

    print(f"    - Running Custom Dual-Path Tracker [{summary['backend_used']}] (grid_stride={grid_stride})...")
    sess = load_raw_session(session_dir)
    n_total = len(sess.radar_frames)
    if n_total == 0:
        if hasattr(engine, "close"):
            engine.close()
        return summary

    radar_utc_ns = [int(rf.mono_ns) + int(time_offset_ns) for rf in sess.radar_frames]
    wheel_speeds = extract_wheel_speeds_from_can_bundle(can_bundle, radar_utc_ns)
    if wheel_speeds is not None:
        n_ws = sum(1 for v in wheel_speeds if math.isfinite(v))
        print(f"      [+] Aligned {n_ws:,}/{n_total:,} frames with zero-lag CANedge2 VCU wheel speed.")

    prev_mono_ns = 0
    try:
        for idx, rf in enumerate(sess.radar_frames):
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

            utc_ns = radar_utc_ns[idx]
            msgs = build_custom_mcap_messages(pts, res, utc_ns, z_sign=profile.z_sign)
            for topic, msg in msgs.items():
                writer.write_message(topic, msg, log_time=utc_ns)
                count_msg(topic)

            if progress_cb is not None and (idx == 0 or (idx + 1) % 2000 == 0 or idx + 1 == n_total):
                progress_cb(idx + 1, n_total)
    finally:
        if hasattr(engine, "close"):
            engine.close()

    summary["pc_frames_injected"] = n_total
    print(f"      [+] Ingested {n_total:,} PC Custom Dual-Path frames -> /radar/custom_* + /radar/road_corridor + /radar/sceneanalyzer")
    return summary

