"""
========================================================================================
Android Live Custom-Tracker Sidecar Reader (`sidecar_reader.py`)
========================================================================================

WHAT THIS FILE DOES:
  Decodes `radar/custom_perception_live.bin` (RCPC v1 Big-Endian binary sidecar logged
  live on the Android phone by `CustomPerceptionSessionRecorder.kt`).

HOW IT WORKS:
  Parses the 16-byte file header (`RCPC`), 68-byte per-frame headers (`FRAM`), 48-byte
  track records, and 40-byte structure records into `LiveCustomFrame` objects for MCAP
  injection and PC-vs-Android parity comparison, tolerating truncated EOF gracefully.
========================================================================================
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .data_models import (
    EgoState,
    SceneStructureDetection,
    TrackOutput,
)

FILE_MAGIC = b"RCPC"
FRAME_MAGIC = b"FRAM"
FILE_HEADER_FMT = ">4sHHfI"       # 16 bytes
FRAME_HEADER_FMT = ">4sQIf3f2i4f2fHH"  # 68 bytes
TRACK_FMT = ">i7f4i"              # 48 bytes
STRUCT_FMT = ">2i8f"              # 40 bytes

FILE_HEADER_SIZE = struct.calcsize(FILE_HEADER_FMT)
FRAME_HEADER_SIZE = struct.calcsize(FRAME_HEADER_FMT)
TRACK_SIZE = struct.calcsize(TRACK_FMT)
STRUCT_SIZE = struct.calcsize(STRUCT_FMT)

_TIER_NAMES = {0: "can_gyro", 1: "imu_ransac", 2: "pure_radar", 3: "zupt_locked"}
_CLASS_NAMES = {
    0: "UNKNOWN",
    1: "VEHICLE",
    2: "VRU",
    3: "STATIC_OBSTACLE",
    4: "PARKED_VEHICLE",
    5: "STATIC_HAZARD",
    6: "POLE",
    7: "WALL_BARRIER",
}
_STRUCT_LABELS = {0: "BUILDING", 1: "WALL", 2: "HARD_GUARD", 3: "ROAD_OBJECT", 4: "POLE_EXEMPT", 5: "FOLIAGE_CURB"}


@dataclass(frozen=True)
class LiveSidecarHeader:
    format_version: int
    abi_version: int
    z_sign: float
    reserved_flags: int


@dataclass
class LiveCustomFrame:
    host_mono_ns: int
    radar_frame_seq: int
    proc_time_us: float
    ego_state: EgoState
    left_wall_mean_off_m: float
    right_wall_mean_off_m: float
    tracks: List[TrackOutput] = field(default_factory=list)
    structures: List[SceneStructureDetection] = field(default_factory=list)


def sidecar_path_for_session(session_dir: str) -> str:
    return os.path.join(session_dir, "radar", "custom_perception_live.bin")


def has_live_sidecar(session_dir: str) -> bool:
    p = sidecar_path_for_session(session_dir)
    return os.path.isfile(p) and os.path.getsize(p) >= FILE_HEADER_SIZE


def read_live_sidecar(path: str) -> Tuple[Optional[LiveSidecarHeader], List[LiveCustomFrame]]:
    """
    Reads an `RCPC` v1 binary sidecar file.
    Returns `(header, frames)`. Truncated trailing frames are cleanly ignored.
    """
    if not os.path.isfile(path):
        return None, []

    with open(path, "rb") as f:
        data = f.read()

    if len(data) < FILE_HEADER_SIZE:
        return None, []

    magic, ver, abi, z_sign, flags = struct.unpack_from(FILE_HEADER_FMT, data, 0)
    if magic != FILE_MAGIC or ver != 1:
        return None, []

    header = LiveSidecarHeader(
        format_version=int(ver),
        abi_version=int(abi),
        z_sign=float(z_sign),
        reserved_flags=int(flags),
    )

    frames: List[LiveCustomFrame] = []
    pos = FILE_HEADER_SIZE
    total_len = len(data)

    while pos + FRAME_HEADER_SIZE <= total_len:
        if data[pos : pos + 4] != FRAME_MAGIC:
            # Resync forward if any unexpected padding exists
            nxt = data.find(FRAME_MAGIC, pos + 1)
            if nxt < 0:
                break
            pos = nxt
            if pos + FRAME_HEADER_SIZE > total_len:
                break

        (
            _fmagic,
            mono_ns,
            frame_seq,
            proc_us,
            vx,
            vy,
            yaw_rate,
            is_ss,
            tier_id,
            dx,
            dy,
            dyaw,
            inl_ratio,
            left_off,
            right_off,
            n_tracks,
            n_structs,
        ) = struct.unpack_from(FRAME_HEADER_FMT, data, pos)
        pos += FRAME_HEADER_SIZE

        payload_bytes = n_tracks * TRACK_SIZE + n_structs * STRUCT_SIZE
        if pos + payload_bytes > total_len:
            # Truncated tail frame (e.g. abrupt power loss): stop cleanly
            break

        tracks: List[TrackOutput] = []
        for _ in range(n_tracks):
            (
                tid,
                tx,
                ty,
                tvx,
                tvy,
                major,
                minor,
                ori,
                state,
                is_stat,
                conf,
                cls_id,
            ) = struct.unpack_from(TRACK_FMT, data, pos)
            pos += TRACK_SIZE
            tracks.append(
                TrackOutput(
                    tid=int(tid),
                    x=float(tx),
                    y=float(ty),
                    vx=float(tvx),
                    vy=float(tvy),
                    ax=0.0,
                    ay=0.0,
                    major_size=float(major),
                    minor_size=float(minor),
                    orientation_deg=float(ori),
                    state=int(state),
                    is_stationary=bool(is_stat),
                    existence_prob=float(conf) / 100.0,
                    confidence_pct=int(conf),
                    num_points=0,
                    excess_snr_mean=0.0,
                    class_hint=_CLASS_NAMES.get(int(cls_id), "UNKNOWN"),
                    age_frames=0,
                    hits=0,
                    misses=0,
                )
            )

        structs: List[SceneStructureDetection] = []
        for _ in range(n_structs):
            (
                lbl_id,
                sid_num,
                cx_m,
                cy_m,
                l_maj,
                l_min,
                ang,
                area,
                eig,
                min_dc,
            ) = struct.unpack_from(STRUCT_FMT, data, pos)
            pos += STRUCT_SIZE
            lbl = _STRUCT_LABELS.get(int(lbl_id), "ROAD_OBJECT")
            sid = ""
            if sid_num > 0:
                sid = f"B{sid_num}" if lbl == "BUILDING" else f"W{sid_num}"
            structs.append(
                SceneStructureDetection(
                    label=lbl,
                    cx_m=float(cx_m),
                    cy_m=float(cy_m),
                    l_maj_m=float(l_maj),
                    l_min_m=float(l_min),
                    angle_rad=float(ang),
                    area_m2=float(area),
                    eig_ratio=float(eig),
                    min_d_center_m=float(min_dc),
                    sid=sid,
                )
            )

        ego = EgoState(
            vx_right_mps=float(vx),
            vy_fwd_mps=float(vy),
            yaw_rate_radps=float(yaw_rate),
            is_standstill=bool(is_ss),
            source_tier=_TIER_NAMES.get(int(tier_id), "pure_radar"),
            delta_x_m=float(dx),
            delta_y_m=float(dy),
            delta_yaw_rad=float(dyaw),
            ransac_inlier_ratio=float(inl_ratio),
        )

        frames.append(
            LiveCustomFrame(
                host_mono_ns=int(mono_ns),
                radar_frame_seq=int(frame_seq),
                proc_time_us=float(proc_us),
                ego_state=ego,
                left_wall_mean_off_m=float(left_off),
                right_wall_mean_off_m=float(right_off),
                tracks=tracks,
                structures=structs,
            )
        )

    return header, frames


def index_live_frames_by_seq(frames: List[LiveCustomFrame]) -> Dict[int, LiveCustomFrame]:
    return {f.radar_frame_seq: f for f in frames}
