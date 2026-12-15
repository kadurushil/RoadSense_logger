"""
Dual-source session reader for RoadSense AWR1843BOOST point-cloud characterization.

Supports:
  1. Raw RoadSense session directories (`logs/session_*` or `D:\\Work\\Android_logs\\*\\session_*`):
     - `radar/radar_frames.bin` (ROAD 24B big-endian header + TI 40B header + TLV 1..7)
     - `imu/imu_frames.csv` (200 Hz LSM6DSL accel/gyro)
     - `gnss/gnss_fixes.csv` (1 Hz GPS speed/fix)
     - `radar_camera_calib.json` & `session_metadata.json`
     - Optional paired `*_vision_tracks.json` from `tools/vision/output/json/`
  2. Vision-enriched Foxglove MCAP files (`tools/vision/output/mcap/*_with_vision.mcap`):
     - Reads `/radar/points` (converting ROS FLU -> canonical Radar ISO +X right, +Y forward, +Z up),
       `/radar/tracks`, `/vehicle/telemetry`, `/imu/data`, and `radar_camera_calib.json` attachment,
       paired with `*_vision_tracks.json` for exact 2D `bbox_2d` pixels.

Canonical Radar ISO Coordinate Frame (all returned point arrays & tracks):
  - x : Lateral (+right, meters)
  - y : Longitudinal (+forward, meters)
  - z : Elevation (+up above radar horizontal plane, meters)
  - doppler : Radial velocity (m/s, negative = approaching, positive = receding)
  - snr_db  : True Range CFAR SNR in dB (`peakVal / 512.0 * 6.0206`)
"""

from __future__ import annotations

import bisect
import csv
import glob
import json
import math
import os
import re
import struct
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .projection import CameraCalib

ROAD_MAGIC = b"ROAD"
ROAD_HEADER_SIZE = 24  # >4sQQI
TI_MAGIC = b"\x02\x01\x04\x03\x06\x05\x08\x07"
TI_HEADER_SIZE = 40

TLV_DETECTED_POINTS = 1
TLV_CLUSTERS = 2
TLV_TRACKS = 3
TLV_TRACKER_DIAGS = 4
TLV_CAN_INPUTS = 5
TLV_CAN_OUTPUTS = 6
TLV_VERSION_INFO = 7

POINT_DTYPE = np.dtype(
    [
        ("x", "<f4"),
        ("y", "<f4"),
        ("z", "<f4"),
        ("doppler", "<f4"),
        ("snr_db", "<f4"),
        ("cluster_id", "<i2"),
        ("is_outlier", "u1"),
    ]
)

TRACK_DTYPE = np.dtype(
    [
        ("tid", "<i4"),
        ("x", "<f4"),
        ("y", "<f4"),
        ("vx", "<f4"),
        ("vy", "<f4"),
        ("major_size", "<f4"),
        ("minor_size", "<f4"),
        ("orientation_deg", "<f4"),
        ("state", "<u2"),
        ("is_stationary", "u1"),
        ("confidence_pct", "<i2"),
    ]
)


@dataclass
class RadarFrameRecord:
    """Single decoded 20 Hz radar frame with optional synced IMU/GNSS/CAN context."""

    frame_number: int
    mono_ns: int
    wall_ms: int
    points: np.ndarray  # structured array of POINT_DTYPE
    tracks: np.ndarray  # structured array of TRACK_DTYPE
    xyz_q_format: int = 7
    # Optional TLV 5 CAN inputs
    can_valid: bool = False
    can_speed_mps: float = float("nan")
    can_yaw_rate_radps: float = float("nan")
    can_accel_x_mps2: float = float("nan")
    can_imu_stuck: bool = False
    # Optional TLV 4 diagnostics
    diag_num_inliers: int = -1
    diag_ransac_ok: bool = False
    diag_ego_vx: float = float("nan")
    diag_ego_vy: float = float("nan")
    diag_road_left_x: float = float("nan")
    diag_road_right_x: float = float("nan")
    # Synced Phone IMU / GNSS (filled by session_reader)
    phone_gyro_norm_radps: float = float("nan")
    phone_yaw_rate_radps: float = float("nan")
    gnss_speed_mps: float = float("nan")


@dataclass
class VisionTrackRecord:
    """Single Vision detection/track from `*_vision_tracks.json`."""

    track_id: int
    class_name: str
    confidence: float
    bbox_2d: Tuple[float, float, float, float]  # (x1, y1, x2, y2) px
    range_m: float
    x_radar_m: float  # converted from -y_left_m
    y_radar_m: float  # converted from +x_fwd_m
    length_m: float
    width_m: float
    height_m: float
    is_moving: bool
    speed_mps: float


@dataclass
class VisionFrameRecord:
    """Single Vision camera frame aligned by monotonic and UTC timestamps."""

    frame_index: int
    mono_ns: int
    utc_ns: int
    tracks: List[VisionTrackRecord] = field(default_factory=list)


@dataclass
class AlignedSession:
    """Loaded session ready for all Phase 1 analyzers and Vision-guided profiling."""

    session_id: str
    source_kind: str  # "raw_bin" | "vision_mcap"
    source_path: str
    radar_frames: List[RadarFrameRecord]
    calib: CameraCalib
    vision_frames: List[VisionFrameRecord] = field(default_factory=list)
    radar_to_vision_idx: List[int] = field(default_factory=list)  # -1 if unmatched
    dss_version: str = ""
    mss_version: str = ""
    tracking_version: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def has_vision(self) -> bool:
        return len(self.vision_frames) > 0 and any(i >= 0 for i in self.radar_to_vision_idx)


def _decode_semver(raw: int) -> str:
    return f"{(raw >> 24) & 0xFF}.{(raw >> 16) & 0xFF}.{(raw >> 8) & 0xFF}"


def decode_ti_packet(
    payload: bytes,
    mono_ns: int,
    wall_ms: int,
) -> Tuple[Optional[RadarFrameRecord], Optional[Tuple[str, str, str]]]:
    """
    Decodes a single raw TI AWR1843 Custom MRR packet (40B header + TLVs) with exact
    bit-level parity to RadarTlvDecoder.kt.
    """
    if len(payload) < TI_HEADER_SIZE or payload[:8] != TI_MAGIC:
        return None, None

    _, _, _, frame_num, _, _, num_tlvs, _ = struct.unpack_from("<IIIIIIII", payload, 8)

    pts_arr = np.empty(0, dtype=POINT_DTYPE)
    trks_arr = np.empty(0, dtype=TRACK_DTYPE)
    xyz_q = 7

    can_valid = False
    can_speed_mps = float("nan")
    can_yaw_rate = float("nan")
    can_accel_x = float("nan")
    can_imu_stuck = False

    diag_num_inliers = -1
    diag_ransac_ok = False
    diag_ego_vx = float("nan")
    diag_ego_vy = float("nan")
    diag_road_left = float("nan")
    diag_road_right = float("nan")

    version_tuple: Optional[Tuple[str, str, str]] = None

    offset = TI_HEADER_SIZE
    total_len = len(payload)
    for _ in range(num_tlvs):
        if offset + 8 > total_len:
            break
        tlv_type, tlv_len = struct.unpack_from("<II", payload, offset)
        offset += 8
        if tlv_len < 0 or offset + tlv_len > total_len:
            break
        val = memoryview(payload)[offset : offset + tlv_len]
        offset += tlv_len

        if tlv_type == TLV_DETECTED_POINTS and tlv_len >= 4:
            num_pts, q_fmt = struct.unpack_from("<HH", val, 0)
            q = q_fmt if 0 <= q_fmt <= 31 else 15
            xyz_q = q
            inv_q = 1.0 / float(1 << q)
            body_len = tlv_len - 4
            if num_pts > 0 and body_len >= 10:
                stride = body_len // num_pts
                pt_size = 12 if stride >= 12 else 10
                count = min(num_pts, body_len // pt_size)
                pts_arr = np.empty(count, dtype=POINT_DTYPE)
                if pt_size == 12:
                    raw = np.frombuffer(
                        val[4 : 4 + count * 12],
                        dtype=np.dtype(
                            [
                                ("dop", "<i2"),
                                ("peak", "<u2"),
                                ("x", "<i2"),
                                ("y", "<i2"),
                                ("z", "<i2"),
                                ("cid", "u1"),
                                ("out", "u1"),
                            ]
                        ),
                    )
                    pts_arr["x"] = raw["x"].astype(np.float32) * inv_q
                    pts_arr["y"] = raw["y"].astype(np.float32) * inv_q
                    pts_arr["z"] = raw["z"].astype(np.float32) * inv_q
                    pts_arr["doppler"] = raw["dop"].astype(np.float32) * inv_q
                    pts_arr["snr_db"] = (raw["peak"].astype(np.float32) / 512.0) * 6.0206
                    pts_arr["cluster_id"] = raw["cid"].astype(np.int16)
                    pts_arr["is_outlier"] = (raw["out"] != 0).astype(np.uint8)
                else:
                    raw = np.frombuffer(
                        val[4 : 4 + count * 10],
                        dtype=np.dtype(
                            [("dop", "<i2"), ("peak", "<u2"), ("x", "<i2"), ("y", "<i2"), ("z", "<i2")]
                        ),
                    )
                    pts_arr["x"] = raw["x"].astype(np.float32) * inv_q
                    pts_arr["y"] = raw["y"].astype(np.float32) * inv_q
                    pts_arr["z"] = raw["z"].astype(np.float32) * inv_q
                    pts_arr["doppler"] = raw["dop"].astype(np.float32) * inv_q
                    pts_arr["snr_db"] = (raw["peak"].astype(np.float32) / 512.0) * 6.0206
                    pts_arr["cluster_id"] = 0
                    pts_arr["is_outlier"] = 0

        elif tlv_type == TLV_TRACKS and tlv_len >= 4:
            num_trks, q_fmt = struct.unpack_from("<HH", val, 0)
            q = q_fmt if 0 <= q_fmt <= 31 else 15
            inv_q = 1.0 / float(1 << q)
            body_len = tlv_len - 4
            if num_trks > 0 and body_len >= 12:
                stride = body_len // num_trks
                trk_size = 28 if stride >= 28 else (20 if stride >= 20 else (14 if stride >= 14 else 12))
                count = min(num_trks, body_len // trk_size)
                rows = []
                for idx in range(count):
                    base = 4 + idx * trk_size
                    if trk_size == 28:
                        (
                            xr,
                            yr,
                            vxr,
                            vyr,
                            majr,
                            minr,
                            orir,
                            tid,
                            st,
                            _cid,
                            _tti,
                            _risk,
                            is_stat,
                            _ttc_cat,
                            conf,
                            _res,
                        ) = struct.unpack_from("<hhhhhhhHHHhBBBBH", val, base)
                        ori_deg = orir * 0.1
                    elif trk_size == 20:
                        xr, yr, vxr, vyr, majr, minr, orir, tid, st, _res = struct.unpack_from(
                            "<hhhhhhhHHH", val, base
                        )
                        ori_deg = orir * 0.1
                        is_stat = 0
                        conf = 100
                    elif trk_size == 14:
                        xr, yr, vxr, vyr, majr, minr, tid = struct.unpack_from("<hhhhhhH", val, base)
                        st = 3
                        ori_deg = 0.0
                        is_stat = 0
                        conf = 100
                    else:
                        xr, yr, vxr, vyr, majr, minr = struct.unpack_from("<hhhhhh", val, base)
                        tid = idx + 1
                        st = 3
                        ori_deg = 0.0
                        is_stat = 0
                        conf = 100

                    xf, yf, vxf, vyf = xr * inv_q, yr * inv_q, vxr * inv_q, vyr * inv_q
                    if st == 0 or (xf == 0.0 and yf == 0.0 and vxf == 0.0 and vyf == 0.0):
                        continue
                    rows.append((tid, xf, yf, vxf, vyf, majr * inv_q, minr * inv_q, ori_deg, st, is_stat, conf))
                if rows:
                    trks_arr = np.array(rows, dtype=TRACK_DTYPE)

        elif tlv_type == TLV_TRACKER_DIAGS and tlv_len >= 48:
            d = struct.unpack_from("<HBb10fHBB", val, 0)
            diag_num_inliers = int(d[0])
            diag_ransac_ok = bool(d[1])
            diag_ego_vy = float(d[5])
            diag_ego_vx = float(d[6])
            diag_road_left = float(d[10])
            diag_road_right = float(d[11])

        elif tlv_type == TLV_CAN_INPUTS and tlv_len >= 56:
            c = struct.unpack_from("<11fIBBbBBB2s", val, 0)
            speed_kmph = float(c[0])
            yaw_r = float(c[1])
            ax = float(c[4])
            is_vcu_ok = bool(c[15])
            imu_stuck = bool(c[16])
            can_valid = is_vcu_ok and math.isfinite(speed_kmph)
            if can_valid:
                can_speed_mps = speed_kmph / 3.6
                can_yaw_rate = yaw_r if math.isfinite(yaw_r) else float("nan")
                can_accel_x = ax if math.isfinite(ax) else float("nan")
            can_imu_stuck = imu_stuck

        elif tlv_type == TLV_VERSION_INFO and tlv_len >= 12:
            dss_v, mss_v, trk_v = struct.unpack_from("<III", val, 0)
            version_tuple = (_decode_semver(dss_v), _decode_semver(mss_v), _decode_semver(trk_v))

    rec = RadarFrameRecord(
        frame_number=int(frame_num),
        mono_ns=int(mono_ns),
        wall_ms=int(wall_ms),
        points=pts_arr,
        tracks=trks_arr,
        xyz_q_format=xyz_q,
        can_valid=can_valid,
        can_speed_mps=can_speed_mps,
        can_yaw_rate_radps=can_yaw_rate,
        can_accel_x_mps2=can_accel_x,
        can_imu_stuck=can_imu_stuck,
        diag_num_inliers=diag_num_inliers,
        diag_ransac_ok=diag_ransac_ok,
        diag_ego_vx=diag_ego_vx,
        diag_ego_vy=diag_ego_vy,
        diag_road_left_x=diag_road_left,
        diag_road_right_x=diag_road_right,
    )
    return rec, version_tuple


def _load_vision_tracks_json(vision_json_path: str) -> Tuple[List[VisionFrameRecord], Dict[str, Any]]:
    """Loads `*_vision_tracks.json` into lightweight VisionFrameRecord objects."""
    with open(vision_json_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    header = {k: v for k, v in data.items() if k != "frames"}
    v_frames: List[VisionFrameRecord] = []
    for fr in data.get("frames", []):
        tracks: List[VisionTrackRecord] = []
        for tr in fr.get("tracks", []):
            bbox = tr.get("bbox_2d")
            if not bbox or len(bbox) < 4:
                continue
            pos = tr.get("position_3d", {})
            dims = tr.get("dimensions_3d", {})
            x_fwd = float(pos.get("x_fwd_m", 0.0))
            y_left = float(pos.get("y_left_m", 0.0))
            rng = float(tr.get("range_m", math.hypot(x_fwd, y_left)))
            tracks.append(
                VisionTrackRecord(
                    track_id=int(tr.get("track_id") if tr.get("track_id") is not None else -1),
                    class_name=str(tr.get("class_name") or "unknown").lower(),
                    confidence=float(tr.get("confidence") if tr.get("confidence") is not None else 0.0),
                    bbox_2d=(float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])),
                    range_m=rng,
                    x_radar_m=-y_left,
                    y_radar_m=x_fwd,
                    length_m=float(dims.get("length_m") or 4.0),
                    width_m=float(dims.get("width_m") or 1.8),
                    height_m=float(dims.get("height_m") or 1.5),
                    is_moving=bool(tr.get("is_moving", False)),
                    speed_mps=float(tr.get("speed_mps") or 0.0),
                )
            )
        v_frames.append(
            VisionFrameRecord(
                frame_index=int(fr.get("frame_index") if fr.get("frame_index") is not None else len(v_frames)),
                mono_ns=int(fr.get("timestamp_mono_ns") or 0),
                utc_ns=int(fr.get("timestamp_utc_ns") or fr.get("timestamp_ns") or 0),
                tracks=tracks,
            )
        )
    return v_frames, header


def _align_nearest_timestamps(
    query_ts: Sequence[int],
    ref_ts: Sequence[int],
    max_delta_ns: int,
) -> List[int]:
    """Finds index of nearest ref_ts for each query_ts within max_delta_ns, else -1."""
    if not ref_ts:
        return [-1] * len(query_ts)
    n_ref = len(ref_ts)
    out: List[int] = []
    for q in query_ts:
        pos = bisect.bisect_left(ref_ts, q)
        best_i = -1
        best_d = max_delta_ns + 1
        for cand in (pos - 1, pos):
            if 0 <= cand < n_ref:
                d = abs(ref_ts[cand] - q)
                if d < best_d:
                    best_d = d
                    best_i = cand
        out.append(best_i if best_d <= max_delta_ns else -1)
    return out


def _attach_imu_and_gnss(session_dir: str, radar_frames: List[RadarFrameRecord]) -> None:
    """Attaches nearest 200 Hz phone IMU gyro and 1 Hz GNSS ground speed to each radar frame."""
    if not radar_frames:
        return
    radar_ts = [f.mono_ns for f in radar_frames]

    imu_path = os.path.join(session_dir, "imu", "imu_frames.csv")
    if os.path.isfile(imu_path):
        imu_ts: List[int] = []
        gyro_norm: List[float] = []
        gyro_yaw: List[float] = []
        try:
            with open(imu_path, "r", encoding="utf-8") as f:
                reader = csv.reader(f)
                header = next(reader, None)
                if header:
                    col = {name.strip(): idx for idx, name in enumerate(header)}
                    i_ts = col.get("elapsed_realtime_ns", 0)
                    i_gx = col.get("gx", 5)
                    i_gy = col.get("gy", 6)
                    i_gz = col.get("gz", 7)
                    for row in reader:
                        if len(row) <= max(i_ts, i_gx, i_gy, i_gz):
                            continue
                        ts = int(row[i_ts])
                        gx = float(row[i_gx])
                        gy = float(row[i_gy])
                        gz = float(row[i_gz])
                        imu_ts.append(ts)
                        gyro_norm.append(math.sqrt(gx * gx + gy * gy + gz * gz))
                        # Landscape phone mount: vehicle yaw rate aligns with phone +X (landscape vertical axis)
                        gyro_yaw.append(gx)
        except Exception:
            imu_ts = []

        if imu_ts:
            idx_map = _align_nearest_timestamps(radar_ts, imu_ts, max_delta_ns=20_000_000)
            for rf, idx in zip(radar_frames, idx_map):
                if idx >= 0:
                    rf.phone_gyro_norm_radps = gyro_norm[idx]
                    rf.phone_yaw_rate_radps = gyro_yaw[idx]

    gnss_path = os.path.join(session_dir, "gnss", "gnss_fixes.csv")
    if os.path.isfile(gnss_path):
        gnss_ts: List[int] = []
        gnss_spd: List[float] = []
        try:
            with open(gnss_path, "r", encoding="utf-8") as f:
                reader = csv.reader(f)
                header = next(reader, None)
                if header:
                    col = {name.strip(): idx for idx, name in enumerate(header)}
                    i_ts = col.get("elapsed_realtime_ns", 0)
                    i_spd = col.get("speed_mps", 6)
                    for row in reader:
                        if len(row) <= max(i_ts, i_spd):
                            continue
                        gnss_ts.append(int(row[i_ts]))
                        gnss_spd.append(float(row[i_spd]))
        except Exception:
            gnss_ts = []

        if gnss_ts:
            idx_map = _align_nearest_timestamps(radar_ts, gnss_ts, max_delta_ns=1_500_000_000)
            for rf, idx in zip(radar_frames, idx_map):
                if idx >= 0:
                    rf.gnss_speed_mps = gnss_spd[idx]


def load_raw_session(
    session_dir: str,
    vision_json_path: Optional[str] = None,
    max_frames: Optional[int] = None,
) -> AlignedSession:
    """Loads a RoadSense recording directory (`radar/radar_frames.bin` + optional Vision JSON)."""
    session_dir = os.path.abspath(session_dir)
    session_id = os.path.basename(session_dir)

    meta: Dict[str, Any] = {}
    meta_path = os.path.join(session_dir, "session_metadata.json")
    if os.path.isfile(meta_path):
        with open(meta_path, "r", encoding="utf-8") as f:
            meta = json.load(f)
        session_id = str(meta.get("sessionId", session_id))

    calib = CameraCalib()
    calib_path = os.path.join(session_dir, "radar_camera_calib.json")
    if os.path.isfile(calib_path):
        calib = CameraCalib.from_calib_json(calib_path)

    bin_path = os.path.join(session_dir, "radar", "radar_frames.bin")
    if not os.path.isfile(bin_path):
        bin_path = os.path.join(session_dir, "radar_frames.bin")
    if not os.path.isfile(bin_path):
        raise FileNotFoundError(f"radar_frames.bin not found in {session_dir}")

    radar_frames: List[RadarFrameRecord] = []
    dss_ver, mss_ver, trk_ver = "", "", ""

    with open(bin_path, "rb") as f:
        data = f.read()

    pos = 0
    total = len(data)
    while pos + ROAD_HEADER_SIZE <= total:
        magic, mono_ns, wall_ms, pkt_len = struct.unpack_from(">4sQQI", data, pos)
        if magic != ROAD_MAGIC:
            nxt = data.find(ROAD_MAGIC, pos + 1)
            if nxt < 0:
                break
            pos = nxt
            continue
        pos += ROAD_HEADER_SIZE
        if pos + pkt_len > total:
            break
        pkt_bytes = data[pos : pos + pkt_len]
        pos += pkt_len

        rec, ver = decode_ti_packet(pkt_bytes, mono_ns, wall_ms)
        if rec is not None:
            radar_frames.append(rec)
            if ver is not None and not dss_ver:
                dss_ver, mss_ver, trk_ver = ver
            if max_frames is not None and len(radar_frames) >= max_frames:
                break

    _attach_imu_and_gnss(session_dir, radar_frames)

    vision_frames: List[VisionFrameRecord] = []
    r2v: List[int] = [-1] * len(radar_frames)
    if vision_json_path and os.path.isfile(vision_json_path):
        vision_frames, v_header = _load_vision_tracks_json(vision_json_path)
        if "camera_extrinsics" in v_header:
            calib = CameraCalib.from_vision_json_header(v_header, fallback=calib)
        if vision_frames and radar_frames:
            v_mono = [vf.mono_ns for vf in vision_frames]
            if v_mono[0] > 0:
                r2v = _align_nearest_timestamps([rf.mono_ns for rf in radar_frames], v_mono, max_delta_ns=45_000_000)
            else:
                v_utc = [vf.utc_ns for vf in vision_frames]
                r2v = _align_nearest_timestamps(
                    [rf.wall_ms * 1_000_000 for rf in radar_frames], v_utc, max_delta_ns=45_000_000
                )

    return AlignedSession(
        session_id=session_id,
        source_kind="raw_bin",
        source_path=session_dir,
        radar_frames=radar_frames,
        calib=calib,
        vision_frames=vision_frames,
        radar_to_vision_idx=r2v,
        dss_version=dss_ver,
        mss_version=mss_ver,
        tracking_version=trk_ver,
        metadata=meta,
    )


def load_vision_mcap(
    mcap_path: str,
    vision_json_path: Optional[str] = None,
    max_frames: Optional[int] = None,
) -> AlignedSession:
    """
    Loads radar point clouds, tracks, and calibration directly from a RoadSense MCAP file
    (e.g., `tools/vision/output/mcap/*_with_vision.mcap`) and pairs with `*_vision_tracks.json`.
    Converts MCAP `/radar/points` from ROS FLU (+x fwd, +y left, +z up) back into canonical
    Radar ISO (+x right, +y fwd, +z up).
    """
    from foxglove_schemas_protobuf.PointCloud_pb2 import PointCloud
    from mcap.reader import make_reader

    mcap_path = os.path.abspath(mcap_path)
    base_name = os.path.basename(mcap_path)
    m = re.match(r"(session_\d{8}_\d{6})", base_name)
    session_id = m.group(1) if m else os.path.splitext(base_name)[0]

    calib = CameraCalib()
    meta: Dict[str, Any] = {}
    radar_frames: List[RadarFrameRecord] = []

    with open(mcap_path, "rb") as f:
        reader = make_reader(f)
        for att in reader.iter_attachments():
            if att.name == "radar_camera_calib.json":
                calib = CameraCalib.from_dict(json.loads(att.data.decode("utf-8")))
            elif att.name == "session_metadata.json":
                meta = json.loads(att.data.decode("utf-8"))

    with open(mcap_path, "rb") as f:
        reader = make_reader(f)
        seq = 0
        for _, _, msg in reader.iter_messages(topics=["/radar/points"]):
            pc = PointCloud.FromString(msg.data)
            stride = pc.point_stride or 20
            raw_bytes = pc.data
            n_pts = len(raw_bytes) // stride
            if n_pts > 0 and stride == 20:
                vals = np.frombuffer(raw_bytes[: n_pts * 20], dtype="<f4").reshape(n_pts, 5)
                pts = np.empty(n_pts, dtype=POINT_DTYPE)
                # Convert ROS FLU (+x fwd, +y left, +z up) -> Radar ISO (+x right, +y fwd, +z up)
                pts["x"] = -vals[:, 1]
                pts["y"] = vals[:, 0]
                pts["z"] = vals[:, 2]
                pts["doppler"] = vals[:, 3]
                pts["snr_db"] = vals[:, 4]
                pts["cluster_id"] = 0
                pts["is_outlier"] = 0
            else:
                pts = np.empty(0, dtype=POINT_DTYPE)

            utc_ns = int(msg.log_time)
            radar_frames.append(
                RadarFrameRecord(
                    frame_number=seq,
                    mono_ns=utc_ns,
                    wall_ms=utc_ns // 1_000_000,
                    points=pts,
                    tracks=np.empty(0, dtype=TRACK_DTYPE),
                )
            )
            seq += 1
            if max_frames is not None and seq >= max_frames:
                break

    vision_frames: List[VisionFrameRecord] = []
    r2v: List[int] = [-1] * len(radar_frames)
    if vision_json_path and os.path.isfile(vision_json_path):
        vision_frames, v_header = _load_vision_tracks_json(vision_json_path)
        if "camera_extrinsics" in v_header:
            calib = CameraCalib.from_vision_json_header(v_header, fallback=calib)
        if vision_frames and radar_frames:
            v_utc = [vf.utc_ns for vf in vision_frames]
            r2v = _align_nearest_timestamps([rf.mono_ns for rf in radar_frames], v_utc, max_delta_ns=45_000_000)

    return AlignedSession(
        session_id=session_id,
        source_kind="vision_mcap",
        source_path=mcap_path,
        radar_frames=radar_frames,
        calib=calib,
        vision_frames=vision_frames,
        radar_to_vision_idx=r2v,
        metadata=meta,
    )


def _canonical_session_key(name: str) -> str:
    m = re.match(r"(session_\d{8}_\d{6})", name)
    return m.group(1) if m else name


def discover_sessions_and_vision(
    fleet_dirs: Sequence[str],
    vision_dir: Optional[str] = None,
    mcap_dir: Optional[str] = None,
) -> List[Dict[str, Optional[str]]]:
    """
    Discovers all available RoadSense sessions across `logs/`, optional archives like
    `D:\\Work\\Android_logs`, `tools/vision/output/json/`, and `tools/vision/output/mcap/`.
    Prefers raw `radar_frames.bin` folders over MCAPs when both exist for the same session ID,
    and automatically pairs matching `*_vision_tracks.json` files.
    """
    vision_map: Dict[str, str] = {}
    if vision_dir and os.path.isdir(vision_dir):
        for path in sorted(glob.glob(os.path.join(vision_dir, "*_vision_tracks.json"))):
            if "_slice_" in os.path.basename(path):
                continue
            key = _canonical_session_key(os.path.basename(path))
            vision_map[key] = os.path.abspath(path)

    discovered: Dict[str, Dict[str, Optional[str]]] = {}

    for root in fleet_dirs:
        if not root or not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            base = os.path.basename(dirpath)
            if base.startswith("session_"):
                bin_cand = os.path.join(dirpath, "radar", "radar_frames.bin")
                if not os.path.isfile(bin_cand):
                    bin_cand = os.path.join(dirpath, "radar_frames.bin")
                if os.path.isfile(bin_cand):
                    key = _canonical_session_key(base)
                    if key not in discovered:
                        discovered[key] = {
                            "session_id": key,
                            "raw_dir": os.path.abspath(dirpath),
                            "mcap_path": None,
                            "vision_json": vision_map.get(key),
                        }
                dirnames[:] = []  # Do not recurse inside a matched session folder

    if mcap_dir and os.path.isdir(mcap_dir):
        for path in sorted(glob.glob(os.path.join(mcap_dir, "*_with_vision.mcap"))):
            key = _canonical_session_key(os.path.basename(path))
            if key in discovered:
                discovered[key]["mcap_path"] = os.path.abspath(path)
            else:
                discovered[key] = {
                    "session_id": key,
                    "raw_dir": None,
                    "mcap_path": os.path.abspath(path),
                    "vision_json": vision_map.get(key),
                }

    return [discovered[k] for k in sorted(discovered.keys())]
