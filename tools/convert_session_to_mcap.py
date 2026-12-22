#!/usr/bin/env python3
"""
RoadSense MCAP (Foxglove) Multimodal Converter Engine

Converts a RoadSense multi-sensor recording session directory into a standardized,
self-contained, Zstandard-compressed Foxglove MCAP (.mcap) file.

Supported Channels & Modalities:
  - /radar/points           : foxglove.PointCloud (3D Doppler-colored point cloud, radar_link)
  - /radar/clusters         : foxglove.PointCloud (3D Hardware DBSCAN clusters + extent/flags, radar_link)
  - /radar/tracks           : foxglove.SceneUpdate (3D oriented cuboids, velocity vectors, ADAS-highlighted labels)
  - /radar/tracks_telemetry : roadsense.RadarTracks (TLV 3 full EKF track array: status, TTI, risk, conf, stationary)
  - /radar/diagnostics      : roadsense.RadarDiagnostics (TLV 4 tracker stats, ego dynamics, road boundaries, ax, imu_stuck)
  - /radar/adas             : roadsense.RadarAdas (TLV 6 FCW alert stage/TTC, ACC POI, BSD warning)
  - /radar/version          : roadsense.RadarVersion (TLV 7 DSS/MSS/Tracking firmware versions)
  - /camera/video           : foxglove.CompressedVideo (H.264 Annex B bitstream, camera_optical)
  - /camera/calib           : foxglove.CameraCalibration (Pinhole intrinsics K, D, R, P)
  - /gnss/fix               : foxglove.LocationFix (Satellite GPS track, covariance, speed, bearing in wgs84)
  - /gnss/network           : foxglove.LocationFix (Cellular / Wi-Fi coarse network triangulation, wgs84)
  - /gnss/telemetry         : roadsense.GnssTelemetry (Satellites used/in-view, accuracy, speed, bearing, NMEA DOPs)
  - /imu/data            : roadsense.Imu (100 Hz raw phone accelerometer, gyroscope, linear acc, raw Euler angles)
  - /imu/vehicle         : roadsense.ImuVehicle (100 Hz transformed vehicle body kinematics in base_link FLU)
  - /imu/pose            : foxglove.PoseInFrame (100 Hz vehicle orientation quaternion in base_link)
  - /vehicle/telemetry   : roadsense.VehicleTelemetry (Powertrain CAN / TLV 5 dynamics)
  - /tf                  : foxglove.FrameTransforms (6-DOF extrinsics base_link -> radar_link, camera_optical)
  - /diagnostics/logs    : foxglove.Log (Session flight recorder logs)

Attachments:
  - session_metadata.json
  - radar_camera_calib.json
"""

import os
import sys
import math
import glob
import json
import time
import struct
import argparse
from datetime import datetime, timezone
from collections import deque

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

# Ensure local dependencies are present
try:
    from mcap_protobuf.writer import Writer as ProtobufWriter
    from mcap.writer import CompressionType
    from foxglove_schemas_protobuf.PointCloud_pb2 import PointCloud
    from foxglove_schemas_protobuf.PackedElementField_pb2 import PackedElementField
    from foxglove_schemas_protobuf.SceneUpdate_pb2 import SceneUpdate
    from foxglove_schemas_protobuf.LocationFix_pb2 import LocationFix
    from foxglove_schemas_protobuf.CameraCalibration_pb2 import CameraCalibration
    from foxglove_schemas_protobuf.FrameTransforms_pb2 import FrameTransforms
    from foxglove_schemas_protobuf.PoseInFrame_pb2 import PoseInFrame
    from foxglove_schemas_protobuf.Log_pb2 import Log
    from foxglove_schemas_protobuf.Vector3_pb2 import Vector3
    from foxglove_schemas_protobuf.Quaternion_pb2 import Quaternion
    from foxglove_schemas_protobuf.Color_pb2 import Color
    from google.protobuf.timestamp_pb2 import Timestamp
except ImportError as e:
    print(f"[-] Missing Foxglove MCAP dependencies: {e}")
    print("[-] Please run: conda activate roadsense-mcap && pip install -r tools/requirements-mcap.txt")
    sys.exit(1)

# PyAV for H.264 video extraction
try:
    import av
    HAS_PYAV = True
except ImportError:
    HAS_PYAV = False

_HWACCEL_CACHE = None

def detect_hardware_video_acceleration():
    """
    Probes system and PyAV for NVIDIA GPU hardware acceleration (NVDEC & NVENC).
    Returns a dictionary of capabilities and recommended codecs.
    """
    global _HWACCEL_CACHE
    if _HWACCEL_CACHE is not None:
        return _HWACCEL_CACHE

    result = {
        "available": False,
        "gpu_name": "",
        "nvenc": False,
        "nvdec": False,
        "dec_codec": "h264",
        "enc_codec": "libx264"
    }

    if not HAS_PYAV:
        _HWACCEL_CACHE = result
        return result

    codecs = getattr(av, "codecs_available", set())
    has_nvenc = "h264_nvenc" in codecs
    has_cuvid = "h264_cuvid" in codecs

    if not (has_nvenc or has_cuvid):
        _HWACCEL_CACHE = result
        return result

    gpu_name = ""
    try:
        import subprocess
        smi = subprocess.run(
            ["nvidia-smi", "--query-gpu=gpu_name", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=3
        )
        if smi.returncode == 0 and smi.stdout.strip():
            gpu_name = smi.stdout.strip().splitlines()[0]
    except Exception:
        pass

    # Validate NVENC with a micro-test
    nvenc_ok = False
    if has_nvenc:
        try:
            import io
            buf = io.BytesIO()
            test_c = av.open(buf, mode="w", format="h264")
            test_s = test_c.add_stream("h264_nvenc", rate=30)
            test_s.width = 64
            test_s.height = 64
            test_s.pix_fmt = "yuv420p"
            test_s.options = {"preset": "p1", "tune": "ull"}
            test_c.close()
            nvenc_ok = True
        except Exception:
            nvenc_ok = False

    result["available"] = nvenc_ok
    result["gpu_name"] = gpu_name or ("NVIDIA GPU" if nvenc_ok else "")
    result["nvenc"] = nvenc_ok
    result["nvdec"] = has_cuvid and nvenc_ok
    result["dec_codec"] = "h264_cuvid" if (has_cuvid and nvenc_ok) else "h264"
    result["enc_codec"] = "h264_nvenc" if nvenc_ok else "libx264"

    _HWACCEL_CACHE = result
    return result

# RoadSense Framing Constants
ROAD_MAGIC = b"ROAD"
ROAD_HEADER_SIZE = 24  # >4sQQI (magic, monoNs, wallMs, packetLen)
TI_MAGIC = bytes([0x02, 0x01, 0x04, 0x03, 0x06, 0x05, 0x08, 0x07])
TI_HEADER_SIZE = 40


def safe_float(val, default=0.0):
    if val is None:
        return default
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return default
        return round(f, 4)
    except (ValueError, TypeError):
        return default


def euler_to_quaternion(roll_rad, pitch_rad, yaw_rad):
    """Converts Euler angles (Roll-Pitch-Yaw / XYZ intrinsic) to Quaternion [x, y, z, w]."""
    cy = math.cos(yaw_rad * 0.5)
    sy = math.sin(yaw_rad * 0.5)
    cp = math.cos(pitch_rad * 0.5)
    sp = math.sin(pitch_rad * 0.5)
    cr = math.cos(roll_rad * 0.5)
    sr = math.sin(roll_rad * 0.5)

    w = cr * cp * cy + sr * sp * sy
    x = sr * cp * cy - cr * sp * sy
    y = cr * sp * cy + sr * cp * sy
    z = cr * cp * sy - sr * sp * cy
    return x, y, z, w


def compute_camera_optical_tf(pitch_deg, yaw_deg, roll_deg, setback, lateral, height):
    """
    Computes exact ROS TF FrameTransform quaternion and translation from base_link to camera_optical
    matching RoadSense SpatialProjectionEngine.kt.
    """
    pitch = math.radians(pitch_deg)
    yaw = math.radians(yaw_deg)
    roll = math.radians(roll_deg)

    # Base optical transform (base_link FLU -> camera_optical RDF)
    # X_c = -Y_b (right), Y_c = -Z_b (down), Z_c = X_b (forward)
    import numpy as np
    R0 = np.array([
        [ 0, -1,  0],
        [ 0,  0, -1],
        [ 1,  0,  0]
    ], dtype=float)

    # Extrinsic rotations in camera optical frame
    # Yaw (pan around camera Y axis, pointing down)
    Ry = np.array([
        [ math.cos(yaw), 0, -math.sin(yaw)],
        [ 0,             1,  0],
        [ math.sin(yaw), 0,  math.cos(yaw)]
    ], dtype=float)

    # Pitch (tilt around camera X axis, pointing right: positive pitch tilts downward toward asphalt)
    Rx = np.array([
        [ 1, 0,                0],
        [ 0, math.cos(pitch), -math.sin(pitch)],
        [ 0, math.sin(pitch),  math.cos(pitch)]
    ], dtype=float)

    # Roll (roll around camera Z axis, pointing forward)
    Rz = np.array([
        [ math.cos(roll), math.sin(roll), 0],
        [-math.sin(roll), math.cos(roll), 0],
        [ 0,              0,              1]
    ], dtype=float)

    R_ext = Rz @ Rx @ Ry
    R_total = R_ext @ R0
    R_tf = R_total.T

    tr = R_tf[0, 0] + R_tf[1, 1] + R_tf[2, 2]
    if tr > 0:
        S = math.sqrt(tr + 1.0) * 2
        qx = (R_tf[2, 1] - R_tf[1, 2]) / S
        qy = (R_tf[0, 2] - R_tf[2, 0]) / S
        qz = (R_tf[1, 0] - R_tf[0, 1]) / S
        qw = 0.25 * S
    elif (R_tf[0, 0] > R_tf[1, 1]) and (R_tf[0, 0] > R_tf[2, 2]):
        S = math.sqrt(1.0 + R_tf[0, 0] - R_tf[1, 1] - R_tf[2, 2]) * 2
        qx = 0.25 * S
        qy = (R_tf[0, 1] + R_tf[1, 0]) / S
        qz = (R_tf[0, 2] + R_tf[2, 0]) / S
        qw = (R_tf[2, 1] - R_tf[1, 2]) / S
    elif R_tf[1, 1] > R_tf[2, 2]:
        S = math.sqrt(1.0 + R_tf[1, 1] - R_tf[0, 0] - R_tf[2, 2]) * 2
        qx = (R_tf[0, 1] + R_tf[1, 0]) / S
        qy = 0.25 * S
        qz = (R_tf[1, 2] + R_tf[2, 1]) / S
        qw = (R_tf[0, 2] - R_tf[2, 0]) / S
    else:
        S = math.sqrt(1.0 + R_tf[2, 2] - R_tf[0, 0] - R_tf[1, 1]) * 2
        qx = (R_tf[0, 2] + R_tf[2, 0]) / S
        qy = (R_tf[1, 2] + R_tf[2, 1]) / S
        qz = 0.25 * S
        qw = (R_tf[1, 0] - R_tf[0, 1]) / S

    norm = math.sqrt(qx*qx + qy*qy + qz*qz + qw*qw)
    quat = (float(qx / norm), float(qy / norm), float(qz / norm), float(qw / norm))
    trans = (-setback, -lateral, height)
    return quat, trans


def extract_video_orientation_degrees(mp4_path):
    """
    Parses MPEG-4 tkhd (Track Header) matrix to determine the video display rotation (0, 90, 180, 270).
    Uses direct ISO box atom-traversal to jump to the 'moov' atom in O(1) time regardless of file size,
    with a 10MB tail-window fallback for malformed/interleaved containers.
    """
    if not os.path.isfile(mp4_path):
        return 0
    try:
        file_size = os.path.getsize(mp4_path)
        with open(mp4_path, 'rb') as f:
            # 1. Fast Box-Traversal directly to 'moov' atom
            offset = 0
            while offset < file_size:
                f.seek(offset)
                hdr = f.read(8)
                if len(hdr) < 8:
                    break
                box_size, box_type = struct.unpack('>I4s', hdr)
                if box_size == 1:  # 64-bit extended size
                    hdr64 = f.read(8)
                    if len(hdr64) < 8:
                        break
                    box_size = struct.unpack('>Q', hdr64)[0]
                elif box_size == 0:  # Box extends to EOF
                    box_size = file_size - offset

                if box_type == b'moov':
                    # Found moov atom: read header data (up to 4MB)
                    f.seek(offset)
                    moov_data = f.read(min(box_size, 4 * 1024 * 1024))
                    tkhd_idx = moov_data.find(b'tkhd')
                    if tkhd_idx != -1 and tkhd_idx + 80 <= len(moov_data):
                        matrix_data = moov_data[tkhd_idx+44:tkhd_idx+44+36]
                        m = struct.unpack('>9i', matrix_data)
                        a, b, u, c, d, v, x, y, w = [round(val / 65536.0, 2) for val in m]
                        if a == -1.0 and d == -1.0:
                            return 180
                        elif b == 1.0 and c == -1.0:
                            return 90
                        elif b == -1.0 and c == 1.0:
                            return 270
                        elif a == 1.0 and d == 1.0:
                            return 0
                    break

                offset += box_size

            # 2. Fallback: Search last 10MB of file
            search_len = min(file_size, 10 * 1024 * 1024)
            f.seek(max(0, file_size - search_len))
            data = f.read(search_len)
            idx = data.find(b'tkhd')
            if idx != -1 and idx + 80 <= len(data):
                matrix_data = data[idx+44:idx+44+36]
                m = struct.unpack('>9i', matrix_data)
                a, b, u, c, d, v, x, y, w = [round(val / 65536.0, 2) for val in m]
                if a == -1.0 and d == -1.0:
                    return 180
                elif b == 1.0 and c == -1.0:
                    return 90
                elif b == -1.0 and c == 1.0:
                    return 270
                elif a == 1.0 and d == 1.0:
                    return 0
    except Exception:
        pass
    return 0


def parse_radar_stream(radar_bin_path, progress_state=None):
    """
    Generator yielding radar frames parsed from radar_frames.bin with nanosecond timestamps.
    Handles adaptive 12B/10B point clouds, 28B/20B/14B tracks, and TLVs 4-6.
    """
    if not os.path.isfile(radar_bin_path):
        return

    with open(radar_bin_path, "rb") as f:
        data = f.read()

    total_len = len(data)
    if progress_state is not None:
        progress_state["total_bytes"] = total_len
        progress_state["bytes_read"] = 0
    offset = 0

    while offset + ROAD_HEADER_SIZE <= total_len:
        if data[offset : offset + 4] != ROAD_MAGIC:
            next_sync = data.find(ROAD_MAGIC, offset + 1)
            if next_sync == -1:
                break
            offset = next_sync
            if offset + ROAD_HEADER_SIZE > total_len:
                break

        _, mono_ns, wall_ms, packet_len = struct.unpack_from(">4sQQI", data, offset)
        frame_data_offset = offset + ROAD_HEADER_SIZE

        if frame_data_offset + packet_len > total_len:
            break

        radar_bytes = data[frame_data_offset : frame_data_offset + packet_len]
        offset = frame_data_offset + packet_len
        if progress_state is not None:
            progress_state["bytes_read"] = offset

        if len(radar_bytes) < TI_HEADER_SIZE or radar_bytes[:8] != TI_MAGIC:
            continue

        _, version, total_packet_len, platform, frame_num, cpu_cycles, num_det, num_tlvs, subframe = struct.unpack_from(
            "<8sIIIIIIII", radar_bytes, 0
        )

        frame_data = {
            "mono_ns": mono_ns,
            "wall_ms": wall_ms,
            "hw_frame_num": frame_num,
            "subframe": subframe,
            "points": [],
            "clusters": [],
            "tracks": [],
            "diags": None,
            "can_inputs": None,
            "can_outputs": None
        }

        tlv_offset = TI_HEADER_SIZE
        for _ in range(num_tlvs):
            if tlv_offset + 8 > len(radar_bytes):
                break
            tlv_type, tlv_len = struct.unpack_from("<II", radar_bytes, tlv_offset)
            tlv_offset += 8
            tlv_data = radar_bytes[tlv_offset : tlv_offset + tlv_len]
            tlv_offset += tlv_len

            if len(tlv_data) < 4:
                continue

            # --- TLV 1, 2, 3: Array TLVs (<HH: num_objs, q_format) ---
            if tlv_type in (1, 2, 3):
                num_objs, q_format = struct.unpack_from("<HH", tlv_data, 0)
                if q_format > 31:
                    q_format = 15
                inv_q = 1.0 / (1 << q_format)
                payload_size = len(tlv_data) - 4

                # TLV 1: Point Cloud (12B Extended / 10B Legacy)
                if tlv_type == 1:
                    stride = 12 if ((num_objs > 0 and (payload_size // num_objs) >= 12) or (payload_size % 12 == 0 and payload_size > 0)) else 10
                    count = min(num_objs, payload_size // stride) if num_objs > 0 else (payload_size // stride)
                    for i in range(count):
                        poff = 4 + i * stride
                        if stride >= 12:
                            doppler_raw, peak_raw, x_raw, y_raw, z_raw, cluster_id, is_outlier = struct.unpack_from(
                                "<hHhhhBB", tlv_data, poff
                            )
                        else:
                            doppler_raw, peak_raw, x_raw, y_raw, z_raw = struct.unpack_from(
                                "<hHhhh", tlv_data, poff
                            )
                        snr_db = (peak_raw / 512.0) * 6.0206
                        frame_data["points"].append((
                            safe_float(y_raw * inv_q),       # Forward distance (ROS +X)
                            safe_float(-x_raw * inv_q),      # Left lateral offset (ROS +Y)
                            safe_float(z_raw * inv_q),       # Up elevation (ROS +Z)
                            safe_float(doppler_raw * inv_q), # Radial Doppler velocity (m/s)
                            safe_float(snr_db)               # SNR (dB)
                        ))

                # TLV 2: Target Clusters (16B Extended / 10B / 8B Legacy)
                elif tlv_type == 2:
                    calc_stride = (payload_size // num_objs) if num_objs > 0 else 0
                    stride = 16 if calc_stride >= 16 else (10 if calc_stride >= 10 else (8 if calc_stride >= 8 else (
                        16 if (payload_size % 16 == 0 and payload_size > 0) else (
                            10 if (payload_size % 10 == 0 and payload_size > 0) else 8
                        )
                    )))
                    count = min(num_objs, payload_size // stride) if num_objs > 0 else (payload_size // stride)
                    for i in range(count):
                        coff = 4 + i * stride
                        if stride >= 16:
                            x_raw, y_raw, xs_raw, ys_raw, cid, num_pts, is_out, is_stat, is_dead, _ = struct.unpack_from(
                                "<hhhhHHBBBB", tlv_data, coff
                            )
                            x_val = x_raw * inv_q
                            y_val = y_raw * inv_q
                            vx_val = 0.0
                            vy_val = 0.0
                            x_size = xs_raw * inv_q
                            y_size = ys_raw * inv_q
                            num_pts_val = int(num_pts)
                            is_out_val = int(is_out)
                            is_stat_val = int(is_stat)
                            is_dead_val = int(is_dead)
                        elif stride >= 10:
                            x_raw, y_raw, xs_raw, ys_raw, cid = struct.unpack_from("<hhhhH", tlv_data, coff)
                            x_val = x_raw * inv_q
                            y_val = y_raw * inv_q
                            vx_val = xs_raw * inv_q
                            vy_val = ys_raw * inv_q
                            x_size = 0.0
                            y_size = 0.0
                            num_pts_val = 0
                            is_out_val = 0
                            is_stat_val = 0
                            is_dead_val = 0
                        else:
                            x_raw, y_raw, xs_raw, ys_raw = struct.unpack_from("<hhhh", tlv_data, coff)
                            cid = i + 1
                            x_val = x_raw * inv_q
                            y_val = y_raw * inv_q
                            vx_val = 0.0
                            vy_val = 0.0
                            x_size = xs_raw * inv_q
                            y_size = ys_raw * inv_q
                            num_pts_val = 0
                            is_out_val = 0
                            is_stat_val = 0
                            is_dead_val = 0

                        dist = math.hypot(x_val, y_val)
                        rad_speed = (x_val * vx_val + y_val * vy_val) / dist if dist > 0 and (vx_val != 0.0 or vy_val != 0.0) else 0.0

                        # Map to ROS base_link frame (+X forward, +Y left, +Z up)
                        frame_data["clusters"].append((
                            safe_float(y_val),       # Forward distance (ROS +X)
                            safe_float(-x_val),      # Left lateral offset (ROS +Y)
                            0.0,                     # Ground contact (Z=0.0)
                            safe_float(rad_speed),   # Radial speed (m/s)
                            20.0,                    # Fixed cluster synthetic intensity (dB)
                            safe_float(x_size),      # Cluster lateral extent (m)
                            safe_float(y_size),      # Cluster longitudinal extent (m)
                            float(cid),              # Hardware cluster ID
                            float(num_pts_val),      # Constituent points count
                            float(is_out_val),       # Dynamic outlier flag (0/1)
                            float(is_stat_val),      # Stationary in-corridor flag (0/1)
                            float(is_dead_val)       # Bumper dead-zone flag (0/1)
                        ))

                # TLV 3: EKF Tracked Objects (28B v2.2 / 20B / 14B / 12B)
                elif tlv_type == 3:
                    calc_stride = (payload_size // num_objs) if num_objs > 0 else 0
                    stride = 28 if calc_stride >= 28 else (20 if calc_stride >= 20 else (14 if calc_stride >= 14 else (
                        28 if (payload_size % 28 == 0 and payload_size > 0) else 14
                    )))
                    count = min(num_objs, payload_size // stride) if num_objs > 0 else (payload_size // stride)
                    for i in range(count):
                        toff = 4 + i * stride
                        cid_val = 0
                        if stride >= 28:
                            x_raw, y_raw, vx_raw, vy_raw, maj_raw, min_raw, ori_raw, tid, status, cid, tti_raw, risk, is_stat, ttc_cat, conf, res = struct.unpack_from(
                                "<hhhhhhhHHHhBBBBH", tlv_data, toff
                            )
                            x_val = x_raw * inv_q
                            y_val = y_raw * inv_q
                            vx_val = vx_raw * inv_q
                            vy_val = vy_raw * inv_q
                            maj_val = maj_raw * inv_q
                            min_val = min_raw * inv_q
                            ori_deg = ori_raw * 0.1
                            tti_sec = (tti_raw * 0.01) if tti_raw >= 0 else 100.0
                            risk_val = int(risk)
                            cid_val = int(cid)
                            is_stat_val = bool(is_stat)
                            ttc_cat_val = int(ttc_cat)
                            conf_val = int(conf)
                        elif stride >= 20:
                            x_raw, y_raw, vx_raw, vy_raw, maj_raw, min_raw, ori_raw, tid, status, res = struct.unpack_from(
                                "<hhhhhhhHHH", tlv_data, toff
                            )
                            x_val, y_val, vx_val, vy_val = x_raw * inv_q, y_raw * inv_q, vx_raw * inv_q, vy_raw * inv_q
                            maj_val, min_val = maj_raw * inv_q, min_raw * inv_q
                            ori_deg, tti_sec, risk_val = ori_raw * 0.1, 100.0, 0
                            is_stat_val, ttc_cat_val, conf_val = False, 0, 100
                        else:
                            x_raw, y_raw, vx_raw, vy_raw, xs_raw, ys_raw, tid = struct.unpack_from(
                                "<hhhhhhH", tlv_data, toff
                            )
                            x_val, y_val, vx_val, vy_val = x_raw * inv_q, y_raw * inv_q, vx_raw * inv_q, vy_raw * inv_q
                            # In legacy 14B: xs_raw is cluster lateral extent, ys_raw is longitudinal extent
                            maj_val, min_val, ori_deg, status, tti_sec, risk_val = (ys_raw * inv_q) * 0.5, (xs_raw * inv_q) * 0.5, 0.0, 3, 100.0, 0
                            is_stat_val, ttc_cat_val, conf_val = False, 0, 100

                        if status == 0 or status == 5 or (x_val == 0.0 and y_val == 0.0 and vx_val == 0.0 and vy_val == 0.0):
                            continue

                        # Aligned 100% with Gitea Source of Truth (convert_gtrack_to_track_history_v2.py & read_and_parse_frame.py):
                        # Field 5 is unpacked as major_size (maj_val)
                        # Field 6 is unpacked as minor_size (min_val)
                        # MCAP bounding box dimensions:
                        # length along vehicle longitudinal axis is 2 * maj_val
                        # width transverse to vehicle heading is 2 * min_val
                        frame_data["tracks"].append({
                            "tid": int(tid),
                            "cid": cid_val,
                            "status": int(status),
                            "x_sensor": safe_float(x_val),   # TI radar lateral X (m)
                            "y_sensor": safe_float(y_val),   # TI radar forward Y (m)
                            "x_fwd": safe_float(y_val),      # Forward distance in vehicle frame (m)
                            "y_left": safe_float(-x_val),    # Left lateral offset in vehicle frame (m)
                            "vx_fwd": safe_float(vy_val),    # Forward velocity (m/s)
                            "vy_left": safe_float(-vx_val),  # Lateral velocity (m/s)
                            "major_size": safe_float(maj_val),
                            "minor_size": safe_float(min_val),
                            "length": max(safe_float(maj_val * 2.0), 1.5), # Full length along vehicle longitudinal axis
                            "width": max(safe_float(min_val * 2.0), 0.8),  # Full width along vehicle lateral axis
                            "height": 1.5,
                            "heading_deg": safe_float(ori_deg),
                            "tti": safe_float(tti_sec),
                            "risk": risk_val,
                            "is_stationary": is_stat_val,
                            "ttc_cat": ttc_cat_val,
                            "confidence_pct": conf_val
                        })

            # TLV 4: Tracker Diagnostics (48 Bytes)
            elif tlv_type == 4 and len(tlv_data) >= 48:
                d = struct.unpack_from("<HBb10fHBB", tlv_data, 0)
                frame_data["diags"] = {
                    "num_inliers": int(d[0]),
                    "ransac_ok": bool(d[1]),
                    "motion_state": int(d[2]),
                    "filtered_vx_iir": safe_float(d[3]),
                    "filtered_vy_iir": safe_float(d[4]),
                    "ego_vy": safe_float(d[5]),
                    "ego_vx": safe_float(d[6]),
                    "ego_ax": safe_float(d[7]),
                    "ego_ay": safe_float(d[8]),
                    "ego_yaw_rate": safe_float(d[9]),
                    "road_boundary_left_x": safe_float(d[10]),
                    "road_boundary_right_x": safe_float(d[11]),
                    "ax_dynamics": safe_float(d[12]),
                    "tracker_proc_time_us": int(d[13]),
                    "imu_stuck_flag": bool(d[14])
                }

            # TLV 5: Powertrain & Vehicle CAN Inputs (56 Bytes)
            elif tlv_type == 5 and len(tlv_data) >= 56:
                c = struct.unpack_from("<fffffffffffIBBbBBB2s", tlv_data, 0)
                frame_data["can_inputs"] = {
                    "speed_kmph": safe_float(c[0]),
                    "yaw_rate_radps": safe_float(c[1]),
                    "pitch_rate_radps": safe_float(c[2]),
                    "roll_rate_radps": safe_float(c[3]),
                    "accel_x_mps2": safe_float(c[4]),
                    "accel_y_mps2": safe_float(c[5]),
                    "accel_avg_mps2": safe_float(c[6]),
                    "road_grade_deg": safe_float(c[7]),
                    "shaft_torque_nm": safe_float(c[8]),
                    "roll_cf_deg": safe_float(c[9]),
                    "yaw_cf_deg": safe_float(c[10]),
                    "timestamp_ms": int(c[11]),
                    "gear": int(c[12]),
                    "brake_status": int(c[13]),
                    "motion_state": int(c[14]),
                    "is_vcu_can_valid": bool(c[15]),
                    "imu_stuck_flag": bool(c[16]),
                    "accel_pedal_pct": int(c[17])
                }

            # TLV 7: Subsystem Version Information (12 Bytes: DSS, MSS, Tracking)
            elif tlv_type == 7 and len(tlv_data) >= 12:
                dss_v, mss_v, trk_v = struct.unpack_from("<III", tlv_data, 0)
                frame_data["version_info"] = {
                    "dss_version": f"{(dss_v >> 24) & 0xFF}.{(dss_v >> 16) & 0xFF}.{(dss_v >> 8) & 0xFF}",
                    "mss_version": f"{(mss_v >> 24) & 0xFF}.{(mss_v >> 16) & 0xFF}.{(mss_v >> 8) & 0xFF}",
                    "tracking_version": f"{(trk_v >> 24) & 0xFF}.{(trk_v >> 16) & 0xFF}.{(trk_v >> 8) & 0xFF}"
                }

            # TLV 6: Vehicle Safety ADAS CAN Outputs (24 Bytes: FCW, BSD, ACC)
            elif tlv_type == 6 and len(tlv_data) >= 24:
                fcw_bytes = tlv_data[0:8]
                bsd_bytes = tlv_data[8:16]
                acc_bytes = tlv_data[16:24]

                b0, b1, b2, b3, b4, b5, b6, b7 = struct.unpack_from("BBBBBBBB", fcw_bytes, 0)
                fcw_stage = b0 & 0x03
                fcw_track_id = (b1 << 8) | b2
                fcw_ttc = b3 * 0.1
                fcw_target_y = b4 * 0.5
                fcw_target_x = b5 * 0.2 - 25.6
                fcw_target_vy = b6 * 0.5 - 64.0
                fcw_target_vx = b7 * 0.2 - 25.6

                bsd0, bsd1, bsd2, bsd3, _, _, _, _ = struct.unpack_from("BBBBBBBB", bsd_bytes, 0)

                acc0, acc1, acc2, acc3, acc4, acc5, acc6, acc7 = struct.unpack_from("BBBBBBBB", acc_bytes, 0)
                acc_poi_id = (acc0 << 8) | acc1
                acc_target_y = acc2 * 0.5
                acc_target_x = acc3 * 0.2 - 25.6
                acc_target_vy = acc4 * 0.5 - 64.0
                acc_tti = acc5 * 0.1
                acc_v_safe = acc6 * 0.1
                # Master Spec v4.0 / MSS v1.0.1: Byte 7 is ACC_ADAS_FSM_State_St_enum (0: IDLE, 1: FCW, 2: ACC, 3: AEB)
                acc_fsm_state = int(acc7)
                acc_a_ref = 0.0

                frame_data["can_outputs"] = {
                    "fcw": {
                        "stage": int(fcw_stage),
                        "track_id": int(fcw_track_id),
                        "ttc_sec": safe_float(fcw_ttc),
                        "target_y": safe_float(fcw_target_y),
                        "target_x": safe_float(fcw_target_x),
                        "target_vy": safe_float(fcw_target_vy),
                        "target_vx": safe_float(fcw_target_vx)
                    },
                    "acc": {
                        "poi_id": int(acc_poi_id),
                        "target_y": safe_float(acc_target_y),
                        "target_x": safe_float(acc_target_x),
                        "target_vy": safe_float(acc_target_vy),
                        "tti_sec": safe_float(acc_tti),
                        "v_safe_mps": safe_float(acc_v_safe),
                        "fsm_state": int(acc_fsm_state),
                        "a_ref_mps2": safe_float(acc_a_ref)
                    },
                    "bsd": {
                        "left_active": bool(bsd0 != 0),
                        "right_active": bool(bsd1 != 0),
                        "warning_level": int(bsd2),
                        "approach_ttc_sec": safe_float(bsd3 * 0.1 if bsd3 != 255 else 25.5)
                    }
                }

        yield frame_data


def _build_imu_protobuf_classes():
    """Builds dynamic Protobuf message classes for /imu/data and /imu/vehicle."""
    from google.protobuf import descriptor_pb2, message_factory

    fdp = descriptor_pb2.FileDescriptorProto(
        name="roadsense_imu.proto",
        package="roadsense",
        syntax="proto3"
    )
    vec3 = fdp.message_type.add(name="ImuVec3")
    for idx, fname in enumerate(["x", "y", "z"], 1):
        vec3.field.add(name=fname, number=idx, label=1, type=2)  # TYPE_FLOAT

    quat = fdp.message_type.add(name="ImuQuat")
    for idx, fname in enumerate(["x", "y", "z", "w"], 1):
        quat.field.add(name=fname, number=idx, label=1, type=2)

    for msg_name in ("Imu", "ImuVehicle"):
        msg = fdp.message_type.add(name=msg_name)
        msg.field.add(name="mono_ns", number=1, label=1, type=3)   # TYPE_INT64
        msg.field.add(name="wall_ms", number=2, label=1, type=3)   # TYPE_INT64
        msg.field.add(name="acceleration", number=3, label=1, type=11, type_name=".roadsense.ImuVec3")
        msg.field.add(name="angular_velocity", number=4, label=1, type=11, type_name=".roadsense.ImuVec3")
        msg.field.add(name="linear_acceleration", number=5, label=1, type=11, type_name=".roadsense.ImuVec3")
        msg.field.add(name="orientation", number=6, label=1, type=11, type_name=".roadsense.ImuQuat")
        scalar_fields = [
            "ax", "ay", "az",
            "gx", "gy", "gz",
            "lin_ax", "lin_ay", "lin_az",
            "qx", "qy", "qz", "qw",
            "roll_deg", "pitch_deg", "yaw_deg"
        ]
        for idx, fname in enumerate(scalar_fields, 7):
            msg.field.add(name=fname, number=idx, label=1, type=2)

    classes = message_factory.GetMessages([fdp])
    return classes["roadsense.Imu"], classes["roadsense.ImuVehicle"]


def _populate_imu_proto(msg_cls, sample, out_msg=None):
    """Populates a roadsense.Imu or roadsense.ImuVehicle Protobuf message from sample dict."""
    if out_msg is None:
        msg = msg_cls(
            mono_ns=sample["mono_ns"],
            wall_ms=sample["wall_ms"],
            ax=sample["ax"], ay=sample["ay"], az=sample["az"],
            gx=sample["gx"], gy=sample["gy"], gz=sample["gz"],
            lin_ax=sample["lin_ax"], lin_ay=sample["lin_ay"], lin_az=sample["lin_az"],
            qx=sample["qx"], qy=sample["qy"], qz=sample["qz"], qw=sample["qw"],
            roll_deg=sample["roll_deg"], pitch_deg=sample["pitch_deg"], yaw_deg=sample["yaw_deg"],
        )
    else:
        msg = out_msg
        msg.mono_ns = sample["mono_ns"]
        msg.wall_ms = sample["wall_ms"]
        msg.ax, msg.ay, msg.az = sample["ax"], sample["ay"], sample["az"]
        msg.gx, msg.gy, msg.gz = sample["gx"], sample["gy"], sample["gz"]
        msg.lin_ax, msg.lin_ay, msg.lin_az = sample["lin_ax"], sample["lin_ay"], sample["lin_az"]
        msg.qx, msg.qy, msg.qz, msg.qw = sample["qx"], sample["qy"], sample["qz"], sample["qw"]
        msg.roll_deg, msg.pitch_deg, msg.yaw_deg = sample["roll_deg"], sample["pitch_deg"], sample["yaw_deg"]
    acc = sample["acceleration"]
    msg.acceleration.x, msg.acceleration.y, msg.acceleration.z = acc["x"], acc["y"], acc["z"]
    gyr = sample["angular_velocity"]
    msg.angular_velocity.x, msg.angular_velocity.y, msg.angular_velocity.z = gyr["x"], gyr["y"], gyr["z"]
    lin = sample["linear_acceleration"]
    msg.linear_acceleration.x, msg.linear_acceleration.y, msg.linear_acceleration.z = lin["x"], lin["y"], lin["z"]
    ori = sample["orientation"]
    msg.orientation.x, msg.orientation.y, msg.orientation.z, msg.orientation.w = ori["x"], ori["y"], ori["z"], ori["w"]
    return msg


def _count_csv_rows_fast(csv_path):
    """Fast newline count for large CSV files (excludes header row)."""
    try:
        newlines = 0
        with open(csv_path, "rb") as f:
            while True:
                chunk = f.read(1024 * 1024)
                if not chunk:
                    break
                newlines += chunk.count(b"\n")
        return max(0, newlines - 1)
    except Exception:
        return 0


def parse_imu_csv(imu_path, gnss_csv_path=None, calib_params=None):
    """Generator yielding (raw_sample, vehicle_sample) tuples from imu_frames.bin or imu_frames.csv.
    
    Delegates to modular tools.imu.ImuSessionProcessor (with automatic RIMM v1 binary
    and legacy CSV fallback):
    - raw_sample: Unmodified phone HAL sensor coordinates (for /imu/data)
    - vehicle_sample: Transformed into vehicle body frame (base_link ISO 8855 FLU),
      compensated for 6-DOF windshield mounting angles (pitchDeg, rollDeg, cameraYawDeg),
      with GNSS-IMU EKF course fusion and stationary ZUPT bias removal.
    """
    from tools.imu.processor import ImuSessionProcessor
    processor = ImuSessionProcessor(calib_params=calib_params)
    yield from processor.process_stream(imu_path, gnss_csv_path=gnss_csv_path)


def parse_gnss_csv(gnss_csv_path):
    """Generator yielding GNSS fixes from gnss_fixes.csv with nanosecond timestamps and satellite counts."""
    if not os.path.isfile(gnss_csv_path):
        return
    import csv
    with open(gnss_csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            try:
                mono_ns = int(row["elapsed_realtime_ns"])
                utc_time_ms = int(row["utc_time_ms"]) if row.get("utc_time_ms") else None
                lat = float(row["latitude"])
                lon = float(row["longitude"])
                alt = float(row["altitude_m"]) if row.get("altitude_m") else 0.0
                speed = float(row["speed_mps"]) if row.get("speed_mps") else 0.0
                speed_kmh = float(row["speed_kmh"]) if row.get("speed_kmh") else (speed * 3.6)
                bearing = float(row["bearing_deg"]) if row.get("bearing_deg") else 0.0
                accuracy = float(row["accuracy_m"]) if row.get("accuracy_m") else 0.0
                provider = row.get("provider", "gps").strip().lower()
                sats_used, sats_in_view = 0, 0
                sat_raw = (row.get("satellites") or "").strip()
                if "/" in sat_raw:
                    parts = sat_raw.split("/", 1)
                    try:
                        sats_used = int(parts[0])
                        sats_in_view = int(parts[1])
                    except ValueError:
                        pass
                yield {
                    "mono_ns": mono_ns,
                    "utc_time_ms": utc_time_ms,
                    "lat": lat,
                    "lon": lon,
                    "alt": alt,
                    "speed": speed,
                    "speed_kmh": speed_kmh,
                    "bearing": bearing,
                    "accuracy": accuracy,
                    "provider": provider,
                    "satellites_used": sats_used,
                    "satellites_in_view": sats_in_view,
                }
            except (ValueError, KeyError):
                continue


def parse_gnss_nmea(nmea_path):
    """
    Parses raw NMEA sentences (`$GxGGA`, `$GxGSA`) into a dict keyed by UTC `hhmmss`
    so GNSS fixes can be enriched with fix quality and HDOP/VDOP/PDOP.
    """
    by_utc = {}
    if not nmea_path or not os.path.isfile(nmea_path):
        return by_utc
    current_hhmmss = None
    with open(nmea_path, "r", encoding="utf-8", errors="ignore") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line.startswith("$"):
                continue
            if "*" in line:
                line = line.split("*", 1)[0]
            fields = line.split(",")
            talker_msg = fields[0][1:]
            if len(talker_msg) < 5:
                continue
            msg_type = talker_msg[2:5].upper()
            if msg_type == "GGA" and len(fields) >= 9:
                utc_raw = fields[1].strip()
                if len(utc_raw) >= 6:
                    hhmmss = utc_raw[:6]
                    current_hhmmss = hhmmss
                    rec = by_utc.setdefault(hhmmss, {})
                    try:
                        if fields[6]:
                            rec["fix_quality"] = int(fields[6])
                    except ValueError:
                        pass
                    try:
                        if fields[7]:
                            rec["nmea_sats_used"] = int(fields[7])
                    except ValueError:
                        pass
                    try:
                        if fields[8]:
                            rec["hdop"] = float(fields[8])
                    except ValueError:
                        pass
            elif msg_type == "GSA" and len(fields) >= 18 and current_hhmmss:
                rec = by_utc.setdefault(current_hhmmss, {})
                try:
                    if fields[15]:
                        rec["pdop"] = float(fields[15])
                except ValueError:
                    pass
                try:
                    if fields[16]:
                        rec.setdefault("hdop", float(fields[16]))
                except ValueError:
                    pass
                try:
                    if fields[17]:
                        rec["vdop"] = float(fields[17])
                except ValueError:
                    pass
    return by_utc


def parse_camera_video_frames(video_mp4_path, frames_csv_path, sync_master=None, flip_video=False, hwaccel="auto", pct_start=30.0, pct_end=95.0):
    """
    Generator yielding Annex B H.264 video frame packets from camera_video.mp4,
    synchronized with exact shutter monotonic timestamps from MasterTimelineSynchronizer
    or camera_frames.csv.
    If flip_video is True, frames are physically rotated 180° (vflip + hflip) and re-encoded
    using GPU hardware acceleration (NVDEC h264_cuvid + NVENC h264_nvenc) when available,
    or software CPU libx264 as fallback.
    """
    if not HAS_PYAV or not os.path.isfile(video_mp4_path):
        return

    import csv
    shutter_timestamps = []
    if frames_csv_path and os.path.isfile(frames_csv_path):
        with open(frames_csv_path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                try:
                    shutter_timestamps.append(int(row["shutter_monotonic_ns"]))
                except (ValueError, KeyError):
                    continue

    if not shutter_timestamps and sync_master is None:
        return

    try:
        hw_info = detect_hardware_video_acceleration() if hwaccel != "cpu" else {"available": False}
        use_gpu = hwaccel in ("auto", "nvenc", "cuda") and hw_info.get("available", False)

        container = None
        if flip_video and use_gpu and hw_info.get("nvdec", False):
            try:
                container = av.open(video_mp4_path, options={"c:v": "h264_cuvid"})
            except Exception:
                container = None

        if container is None:
            container = av.open(video_mp4_path)

        stream = container.streams.video[0]
        stream.thread_type = "AUTO"
        rec_count = len(sync_master.recording_camera_events) if (sync_master and sync_master.recording_camera_events) else len(shutter_timestamps)
        total_frames = rec_count if rec_count > 0 else (stream.frames or 1)
        t_vid_start = time.time()
        last_report_t = t_vid_start

        if flip_video:
            import io
            out_buf = io.BytesIO()
            out_container = av.open(out_buf, mode="w", format="h264")

            enc_opts_cpu = {
                "preset": "veryfast",
                "crf": "24",
                "g": "30",
                "repeat-headers": "1"
            }
            desc_tag = "CPU libx264"

            if use_gpu and hw_info.get("nvenc", False):
                try:
                    out_stream = out_container.add_stream("h264_nvenc", rate=30)
                    out_stream.width = stream.width
                    out_stream.height = stream.height
                    out_stream.pix_fmt = "yuv420p"
                    out_stream.gop_size = 30
                    out_stream.options = {
                        "preset": "p1",
                        "tune": "ull",
                        "g": "30",              # Force IDR keyframe every 30 frames (1.0s at 30 fps)
                        "forced-idr": "1",      # Force keyframes to be IDR for clean seek recovery
                        "repeat-headers": "1",  # Repeat SPS and PPS before every IDR frame for Foxglove seeking
                        "spatial_aq": "0",
                        "temporal_aq": "0",
                        "rc-lookahead": "0",
                        "zerolatency": "1",
                        "b_adapt": "0"
                    }
                    desc_tag = f"GPU NVDEC+NVENC ({hw_info.get('gpu_name', 'NVIDIA')})"
                except Exception as e:
                    print(f"    [-] NVENC initialization failed ({e}), falling back to CPU libx264.")
                    out_stream = out_container.add_stream("libx264", rate=30)
                    out_stream.width = stream.width
                    out_stream.height = stream.height
                    out_stream.pix_fmt = "yuv420p"
                    out_stream.gop_size = 30
                    out_stream.options = enc_opts_cpu
            else:
                out_stream = out_container.add_stream("libx264", rate=30)
                out_stream.width = stream.width
                out_stream.height = stream.height
                out_stream.pix_fmt = "yuv420p"
                out_stream.gop_size = 30
                out_stream.options = enc_opts_cpu

            graph = av.filter.Graph()
            src = graph.add_buffer(template=stream)
            hflip = graph.add("hflip")
            vflip = graph.add("vflip")
            sink = graph.add("buffersink")
            src.link_to(hflip)
            hflip.link_to(vflip)
            vflip.link_to(sink)
            graph.configure()

            frame_idx = 0
            for frame in container.decode(video=0):
                graph.push(frame)
                out_frame = graph.pull()
                packets = out_stream.encode(out_frame)
                for p in packets:
                    raw_bytes = bytes(p)
                    pts_sec = float(frame.pts * stream.time_base) if frame.pts is not None else (frame_idx / 30.0)
                    if sync_master:
                        mono_ns, hw_seq_id = sync_master.get_camera_frame_details(pts_sec, frame_idx)
                    elif frame_idx < len(shutter_timestamps):
                        mono_ns = shutter_timestamps[frame_idx]
                        hw_seq_id = frame_idx
                    else:
                        mono_ns = shutter_timestamps[-1] + (frame_idx - len(shutter_timestamps) + 1) * 33_333_333
                        hw_seq_id = frame_idx

                    yield {
                        "mono_ns": mono_ns,
                        "hw_seq_id": hw_seq_id,
                        "pts_sec": pts_sec,
                        "frame_idx": frame_idx,
                        "data": raw_bytes,
                        "is_keyframe": p.is_keyframe,
                        "width": stream.width,
                        "height": stream.height
                    }
                    frame_idx += 1

                now = time.time()
                if now - last_report_t >= 0.4:
                    last_report_t = now
                    elapsed = max(now - t_vid_start, 0.001)
                    fps = frame_idx / elapsed
                    rem_frames = max(total_frames - frame_idx, 0)
                    eta_s = rem_frames / fps if fps > 0 else 0
                    pct = min(round(pct_start + (frame_idx / total_frames) * max(pct_end - pct_start, 0.1), 1), pct_end)
                    print(f"[PROGRESS] {json.dumps({'step': 'video_reencode', 'desc': f'Rotating 180° Video ({desc_tag})', 'current': frame_idx, 'total': total_frames, 'pct': pct, 'fps': round(fps, 1), 'eta_s': round(eta_s, 1)})}", flush=True)

            # Flush encoder
            for p in out_stream.encode(None):
                raw_bytes = bytes(p)
                last_mono = sync_master.recording_camera_events[-1]["mono_ns"] if (sync_master and sync_master.recording_camera_events) else shutter_timestamps[-1]
                yield {
                    "mono_ns": last_mono,
                    "pts_sec": float(frame_idx / 30.0),
                    "frame_idx": frame_idx,
                    "data": raw_bytes,
                    "is_keyframe": p.is_keyframe,
                    "width": stream.width,
                    "height": stream.height
                }
        else:
            # Zero-copy fast Annex B bitstream extraction
            bsf = av.BitStreamFilterContext("h264_mp4toannexb", stream)
            frame_idx = 0
            for packet in container.demux(stream):
                if packet.dts is None:
                    continue
                pts_sec = float(packet.pts * stream.time_base) if packet.pts is not None else (frame_idx / 30.0)
                annexb_packets = bsf.filter(packet)
                for p in annexb_packets:
                    raw_bytes = bytes(p)
                    if sync_master:
                        mono_ns, hw_seq_id = sync_master.get_camera_frame_details(pts_sec, frame_idx)
                    elif frame_idx < len(shutter_timestamps):
                        mono_ns = shutter_timestamps[frame_idx]
                        hw_seq_id = frame_idx
                    else:
                        mono_ns = shutter_timestamps[-1] + (frame_idx - len(shutter_timestamps) + 1) * 33_333_333
                        hw_seq_id = frame_idx

                    yield {
                        "mono_ns": mono_ns,
                        "hw_seq_id": hw_seq_id,
                        "pts_sec": pts_sec,
                        "frame_idx": frame_idx,
                        "data": raw_bytes,
                        "is_keyframe": p.is_keyframe,
                        "width": stream.width,
                        "height": stream.height
                    }
                    frame_idx += 1

                now = time.time()
                if now - last_report_t >= 0.4:
                    last_report_t = now
                    elapsed = max(now - t_vid_start, 0.001)
                    fps = frame_idx / elapsed
                    rem_frames = max(total_frames - frame_idx, 0)
                    eta_s = rem_frames / fps if fps > 0 else 0
                    pct = min(round(pct_start + (frame_idx / total_frames) * max(pct_end - pct_start, 0.1), 1), pct_end)
                    print(f"[PROGRESS] {json.dumps({'step': 'video_demux', 'desc': 'Demuxing H.264 Video Stream (Zero-Copy Pass-Through)', 'current': frame_idx, 'total': total_frames, 'pct': pct, 'fps': round(fps, 1), 'eta_s': round(eta_s, 1)})}", flush=True)
        container.close()
    except Exception as e:
        print(f"[-] Video processing warning: {e}")


def parse_flight_recorder_logs(session_log_path, start_wall_ms, start_iso_str=None):
    """
    Generator yielding diagnostic flight recorder logs from session_debug.log.
    Computes elapsed time relative to session start to guarantee timezone independence.
    Filters out pre-session breadcrumbs recorded before recording started.
    """
    if not os.path.isfile(session_log_path):
        return

    import re
    log_pattern = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3})\]\s*\[(\w+)\s*\]\s*\[(\w+)\]\s*(.*)$")
    level_map = {
        "DEBUG": Log.Level.DEBUG,
        "INFO": Log.Level.INFO,
        "WARN": Log.Level.WARNING,
        "WARNING": Log.Level.WARNING,
        "ERROR": Log.Level.ERROR,
        "FATAL": Log.Level.FATAL
    }

    start_dt = None
    if start_iso_str:
        try:
            clean_str = start_iso_str[:23].replace("T", " ")
            start_dt = datetime.strptime(clean_str, "%Y-%m-%d %H:%M:%S.%f")
        except Exception:
            start_dt = None

    with open(session_log_path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            m = log_pattern.match(line.strip())
            if not m:
                continue
            dt_str, lvl_str, tag, msg = m.groups()
            try:
                dt = datetime.strptime(dt_str, "%Y-%m-%d %H:%M:%S.%f")
                if start_dt:
                    delta_sec = (dt - start_dt).total_seconds()
                    # Filter out pre-session breadcrumbs recorded minutes before recording started
                    if delta_sec < -2.0:
                        continue
                    utc_ns = (start_wall_ms * 1_000_000) + int(delta_sec * 1_000_000_000)
                else:
                    utc_ns = int(dt.timestamp() * 1_000_000_000)

                lvl = level_map.get(lvl_str.strip().upper(), Log.Level.INFO)
                yield {
                    "utc_ns": utc_ns,
                    "level": lvl,
                    "tag": tag,
                    "message": msg
                }
            except Exception:
                continue


EVENT_MARKER_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "sequence_id": {"type": "integer"},
        "event_type": {"type": "string"},
        "note": {"type": "string"},
        "elapsed_realtime_ns": {"type": "integer"},
        "wall_time_ms": {"type": "integer"},
        "sensor": {"type": "string"},
        "raw_summary": {"type": "string"}
    },
    "required": ["sequence_id", "event_type", "elapsed_realtime_ns"]
}


def parse_timeline_events(timeline_csv_path):
    """
    Parses driver/engineer `USER,EVENT_MARKER` bookmarks from `session_timeline.csv`.
    Returns a list of structured event dicts preserving monotonic and wall timestamps.
    """
    events = []
    if not timeline_csv_path or not os.path.isfile(timeline_csv_path):
        return events

    import csv
    with open(timeline_csv_path, "r", encoding="utf-8", errors="ignore") as f:
        reader = csv.DictReader(f)
        for row in reader:
            try:
                sensor = (row.get("sensor") or "").strip().upper()
                event_name = (row.get("event") or "").strip().upper()
                if sensor != "USER" or event_name != "EVENT_MARKER":
                    continue
                mono_ns = int(row.get("elapsed_realtime_ns") or 0)
                wall_ms = int(row.get("wall_time_ms") or 0)
                seq_id = int(row.get("sequence_id") or (len(events) + 1))
                summary = (row.get("summary") or "").strip()

                event_type = "EVENT"
                note = ""
                for part in summary.split(";"):
                    part = part.strip()
                    if part.startswith("type="):
                        val = part[len("type="):].strip()
                        if val:
                            event_type = val
                    elif part.startswith("note="):
                        note = part[len("note="):].strip()

                events.append({
                    "sequence_id": seq_id,
                    "event_type": event_type,
                    "note": note,
                    "elapsed_realtime_ns": mono_ns,
                    "wall_time_ms": wall_ms,
                    "sensor": sensor,
                    "raw_summary": summary
                })
            except (ValueError, TypeError):
                continue
    return events


def resolve_session_calibration(session_dir):
    """
    Resolves the 6-DOF camera-radar mounting calibration using a 4-tier hierarchy:
    1. Priority 1 (Session Snapshot): session_dir/radar_camera_calib.json
    2. Priority 2 (Smart Log Parsing): Parse session_debug.log for latest Saved/Restored baseline calibration
    3. Priority 3 (Global Backup): logs/calibration/radar_camera_calib.json or phone backup
    4. Priority 4 (Hardcoded Default): Safe vehicular geometry with explicit warning

    Returns (calib_params: dict, calib_file_path: str or None, source_tier: str)
    """
    calib_params = {
        "pitchDeg": 7.0,
        "yawDeg": -1.0,
        "rollDeg": 0.0,
        "cameraYawDeg": 0.0,
        "radarYawOffsetDeg": -1.0,
        "setbackM": 0.30,
        "heightOffsetM": 0.50,
        "lateralOffsetM": 0.00,
        "radarHeightM": 0.95,
        "targetDistanceM": 10.0,
        "targetWidthM": 1.30,
        "streamWidth": 1920,
        "streamHeight": 1080,
        "fx": 1486.5,
        "fy": 1486.5,
        "cx": 960.0,
        "cy": 540.0,
        "hfovDeg": 65.7,
        "vfovDeg": 39.8,
        "profileName": "Default Vehicular Baseline"
    }

    session_calib_path = os.path.join(session_dir, "radar_camera_calib.json")

    # Priority 1: Check session directory snapshot
    if os.path.isfile(session_calib_path):
        try:
            with open(session_calib_path, "r", encoding="utf-8") as f:
                cdata = json.load(f)
                calib_params.update(cdata)

                # Auto-heal legacy 836.16 px intrinsics from portrait-viewport bug
                sw = int(calib_params.get("streamWidth", 1920))
                sh = int(calib_params.get("streamHeight", 1080))
                raw_fx = float(calib_params.get("fx", 1486.5))
                raw_cx = float(calib_params.get("cx", sw / 2.0))
                if (sw == 1920 and (raw_fx < 1100.0 or abs(raw_cx - 960.0) > 50.0)) or \
                   (sw == 1280 and (raw_fx < 750.0 or abs(raw_cx - 640.0) > 50.0)):
                    hfov = 65.7
                    clean_fx = (sw / (2.0 * math.tan(math.radians(hfov / 2.0))))
                    calib_params["fx"] = clean_fx
                    calib_params["fy"] = clean_fx
                    calib_params["cx"] = sw / 2.0
                    calib_params["cy"] = sh / 2.0
                    calib_params["hfovDeg"] = hfov
                    calib_params["vfovDeg"] = math.degrees(2.0 * math.atan(sh / (2.0 * clean_fx)))
                    print(f"[!] Healed corrupted legacy intrinsics in {os.path.basename(session_calib_path)}: fx was {raw_fx:.1f} -> restored to {clean_fx:.1f} (stream {sw}x{sh})")

                print(f"[+] [Priority 1: Session Snapshot] Loaded calibration from {os.path.basename(session_calib_path)}:")
                print(f"    -> Pitch={calib_params['pitchDeg']}°, Yaw={calib_params['yawDeg']}°, Roll={calib_params.get('rollDeg', 0.0)}°, Profile='{calib_params.get('profileName', 'Unknown')}'")
                return calib_params, session_calib_path, "Priority 1: Session Snapshot"
        except Exception as e:
            print(f"[-] Failed reading session calibration snapshot: {e}")

    # Priority 2: Smart Log Extraction from session_debug.log (Flight Recorder)
    session_log_path = os.path.join(session_dir, "session_debug.log")
    parsed_pitch = None
    parsed_yaw = None
    if os.path.isfile(session_log_path):
        import re
        calib_regex = re.compile(r"(?:Saved baseline calibration|Restored saved baseline calibration):\s*Pitch=([-\d.]+)°,\s*Yaw=([-\d.]+)°")
        try:
            with open(session_log_path, "r", encoding="utf-8", errors="ignore") as lf:
                for line in lf:
                    m = calib_regex.search(line)
                    if m:
                        parsed_pitch = float(m.group(1))
                        parsed_yaw = float(m.group(2))
        except Exception as e:
            print(f"[-] Error scanning session_debug.log for calibration: {e}")

    if parsed_pitch is not None and parsed_yaw is not None:
        # Seed non-angular mounting offsets from Priority 3 global backup if available
        global_calib_candidates = [
            os.path.join(os.path.dirname(session_dir), "calibration", "radar_camera_calib.json"),
            os.path.join(os.path.dirname(os.path.dirname(session_dir)), "logs", "calibration", "radar_camera_calib.json"),
            os.path.join(os.path.dirname(session_dir), "..", "files", "calibration", "radar_camera_calib.json")
        ]
        for g_candidate in global_calib_candidates:
            if os.path.isfile(g_candidate):
                try:
                    with open(g_candidate, "r", encoding="utf-8") as gf:
                        calib_params.update(json.load(gf))
                        break
                except Exception:
                    pass

        calib_params["pitchDeg"] = parsed_pitch
        calib_params["yawDeg"] = parsed_yaw
        calib_params["profileName"] = "Flight-Recorder Recovered Profile"

        # Synthesize and write session_dir/radar_camera_calib.json so downstream tools have it
        try:
            with open(session_calib_path, "w", encoding="utf-8") as wf:
                json.dump(calib_params, wf, indent=2)
            print(f"[+] [Priority 2: Flight Recorder Log] Recovered calibration from session_debug.log:")
            print(f"    -> Pitch={calib_params['pitchDeg']}°, Yaw={calib_params['yawDeg']}° (Synthesized {os.path.basename(session_calib_path)})")
            return calib_params, session_calib_path, "Priority 2: Flight Recorder Log Extraction"
        except Exception as e:
            print(f"[-] Could not write synthesized calibration file: {e}")
            return calib_params, None, "Priority 2: Flight Recorder Log Extraction"

    # Priority 3: Device Global Backup in logs/calibration/radar_camera_calib.json
    global_calib_candidates = [
        os.path.join(os.path.dirname(session_dir), "calibration", "radar_camera_calib.json"),
        os.path.join(os.path.dirname(os.path.dirname(session_dir)), "logs", "calibration", "radar_camera_calib.json"),
        os.path.join(os.path.dirname(session_dir), "..", "files", "calibration", "radar_camera_calib.json")
    ]
    for g_path in global_calib_candidates:
        if os.path.isfile(g_path):
            try:
                with open(g_path, "r", encoding="utf-8") as gf:
                    cdata = json.load(gf)
                    calib_params.update(cdata)
                # Save a copy into the session folder
                try:
                    with open(session_calib_path, "w", encoding="utf-8") as wf:
                        json.dump(calib_params, wf, indent=2)
                except Exception:
                    pass
                print(f"[+] [Priority 3: Global Phone Backup] Loaded calibration from {g_path}:")
                print(f"    -> Pitch={calib_params['pitchDeg']}°, Yaw={calib_params['yawDeg']}°, Profile='{calib_params.get('profileName', 'Global Backup')}'")
                return calib_params, session_calib_path, "Priority 3: Global Phone Backup"
            except Exception as e:
                print(f"[-] Failed reading global calibration backup from {g_path}: {e}")

    # Priority 4: Fallback Defaults
    print("[!] [Priority 4: Hardcoded Fallback] WARNING: No session snapshot, log entry, or global calibration found!")
    print(f"    -> Using default geometry: Pitch={calib_params['pitchDeg']}°, Yaw={calib_params['yawDeg']}°, Height={calib_params['radarHeightM']}m")
    return calib_params, None, "Priority 4: Hardcoded Fallback"


def convert_session_to_mcap(
    session_dir,
    output_path=None,
    include_video=True,
    flip_video=False,
    hwaccel="auto",
    urdf_root="velodyne_frame",
    urdf_x=-1.40,
    urdf_y=0.00,
    urdf_z=0.00,
    vision_json=None,
    can_bundle=None,
    can_config=None,
    can_mode=None,
    strict_can=False,
    skip_can=False,
    custom_tracker="auto",
    custom_backend="auto",
    custom_grid_stride=2,
    pct_range=(0.0, 100.0),
):
    """
    Main conversion entrypoint. Ingests all session data and compiles a unified Foxglove MCAP.
    If flip_video is True, physically rotates video frames 180° during conversion using hardware acceleration when available.
    Bridges vehicle URDF models via base_link -> velodyne_frame (and common aliases), aligning the car's bonnet with radar (0,0,0).
    """
    session_dir = os.path.abspath(session_dir)
    session_name = os.path.basename(session_dir.rstrip("\\/"))

    if not output_path:
        output_path = os.path.join(session_dir, f"{session_name}.mcap")

    print(f"\n========================================================")
    print(f" RoadSense -> Foxglove MCAP Conversion Engine")
    print(f" Session: {session_name}")
    print(f" Source:  {session_dir}")
    print(f" Output:  {output_path}")
    print(f"========================================================")

    # 1. Load Session Metadata & Establish UTC Reference Epoch
    meta_path = os.path.join(session_dir, "session_metadata.json")
    start_wall_ms = 0
    start_mono_ns = 0
    start_iso_str = ""
    if os.path.isfile(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
                start_wall_ms = meta.get("startTimeWallMs", 0)
                start_mono_ns = meta.get("startTimeMonotonicNs", 0)
                start_iso_str = meta.get("startTimeIso", "")
        except Exception as e:
            print(f"[-] Could not read session metadata: {e}")

    # Fallback to current time if metadata is missing
    if start_wall_ms == 0 or start_mono_ns == 0:
        start_wall_ms = int(time.time() * 1000)
        start_mono_ns = 0

    # Nanosecond conversion factor between monotonic clock and UTC wall clock
    time_offset_ns = (start_wall_ms * 1_000_000) - start_mono_ns

    # 2. Load Extrinsic Calibration using 4-tier Resolution Hierarchy
    calib_params, calib_file, calib_tier = resolve_session_calibration(session_dir)

    # 3. Locate Modality Stream Files
    radar_bin = os.path.join(session_dir, "radar", "radar_frames.bin")
    if not os.path.isfile(radar_bin):
        radar_bin = os.path.join(session_dir, "radar_frames.bin")

    gnss_csv = os.path.join(session_dir, "gnss", "gnss_fixes.csv")
    if not os.path.isfile(gnss_csv):
        gnss_csv = os.path.join(session_dir, "gnss_fixes.csv")

    video_mp4 = os.path.join(session_dir, "camera", "camera_video.mp4")
    if not os.path.isfile(video_mp4):
        video_mp4 = os.path.join(session_dir, "camera_video.mp4")

    frames_csv = os.path.join(session_dir, "camera", "camera_frames.csv")
    if not os.path.isfile(frames_csv):
        frames_csv = os.path.join(session_dir, "camera_frames.csv")

    session_log = os.path.join(session_dir, "session_debug.log")

    from tools.imu.reader import count_imu_records, resolve_imu_path
    imu_path, is_imu_bin = resolve_imu_path(session_dir)

    # 3.1 Initialize Master Timeline Synchronizer
    sync_master = None
    try:
        from scripts.master_timeline_synchronizer import MasterTimelineSynchronizer
        sync_master = MasterTimelineSynchronizer(session_dir)
        print(f"    [+] MasterTimelineSynchronizer active (recording video start sequence #{sync_master.video_start_seq_id}, {sync_master.pre_roll_count} pre-roll frames skipped).")
    except Exception as e:
        print(f"    [!] Note: MasterTimelineSynchronizer could not be initialized ({e}). Using fallback timing.")

    # 4. Open MCAP Writer with Zstandard Compression
    temp_output = output_path + ".tmp"
    message_counts = {}
    pct_lo, pct_hi = float(pct_range[0]), float(pct_range[1])
    pct_span = max(pct_hi - pct_lo, 0.1)

    def _mcap_pct(frac):
        return round(pct_lo + max(0.0, min(1.0, float(frac))) * pct_span, 1)

    has_can_step = (not skip_can) and (can_bundle is not None or os.path.isdir(os.path.join(session_dir, "can")))
    has_vid_step = include_video and os.path.isfile(video_mp4) and (sync_master is not None or os.path.isfile(frames_csv))

    def count_msg(topic):
        message_counts[topic] = message_counts.get(topic, 0) + 1

    t_start = time.time()
    try:
        with open(temp_output, "wb") as f_out:
            writer = ProtobufWriter(f_out, chunk_size=1024 * 1024, compression=CompressionType.ZSTD)

            # Register JSON Telemetry Schemas
            telemetry_schema_id = writer._writer.register_schema(
                name="roadsense.VehicleTelemetry",
                encoding="jsonschema",
                data=json.dumps({
                    "type": "object",
                    "properties": {
                        "speed_kmph": {"type": "number"},
                        "radar_frame_id_rel": {"type": "integer"},
                        "radar_frame_id_abs": {"type": "integer"},
                        "yaw_rate_radps": {"type": "number"},
                        "pitch_rate_radps": {"type": "number"},
                        "roll_rate_radps": {"type": "number"},
                        "accel_x_mps2": {"type": "number"},
                        "accel_y_mps2": {"type": "number"},
                        "accel_avg_mps2": {"type": "number"},
                        "road_grade_deg": {"type": "number"},
                        "shaft_torque_nm": {"type": "number"},
                        "roll_cf_deg": {"type": "number"},
                        "yaw_cf_deg": {"type": "number"},
                        "timestamp_ms": {"type": "integer"},
                        "gear": {"type": "integer"},
                        "brake_status": {"type": "integer"},
                        "motion_state": {"type": "integer"},
                        "is_vcu_can_valid": {"type": "boolean"},
                        "imu_stuck_flag": {"type": "boolean"},
                        "accel_pedal_pct": {"type": "number"}
                    }
                }).encode("utf-8")
            )
            telemetry_chan_id = writer._writer.register_channel(
                topic="/vehicle/telemetry",
                message_encoding="json",
                schema_id=telemetry_schema_id
            )

            diags_schema_id = writer._writer.register_schema(
                name="roadsense.RadarDiagnostics",
                encoding="jsonschema",
                data=json.dumps({
                    "type": "object",
                    "properties": {
                        "num_inliers": {"type": "integer"},
                        "radar_frame_id_rel": {"type": "integer"},
                        "radar_frame_id_abs": {"type": "integer"},
                        "ransac_ok": {"type": "boolean"},
                        "motion_state": {"type": "integer"},
                        "filtered_vx_iir": {"type": "number"},
                        "filtered_vy_iir": {"type": "number"},
                        "ego_vy": {"type": "number"},
                        "ego_vx": {"type": "number"},
                        "ego_ax": {"type": "number"},
                        "ego_ay": {"type": "number"},
                        "ego_yaw_rate": {"type": "number"},
                        "road_boundary_left_x": {"type": "number"},
                        "road_boundary_right_x": {"type": "number"},
                        "ax_dynamics": {"type": "number"},
                        "tracker_proc_time_us": {"type": "integer"},
                        "imu_stuck_flag": {"type": "boolean"}
                    }
                }).encode("utf-8")
            )
            diags_chan_id = writer._writer.register_channel(
                topic="/radar/diagnostics",
                message_encoding="json",
                schema_id=diags_schema_id
            )

            tracks_telem_schema_id = writer._writer.register_schema(
                name="roadsense.RadarTracks",
                encoding="jsonschema",
                data=json.dumps({
                    "type": "object",
                    "properties": {
                        "radar_frame_id_rel": {"type": "integer"},
                        "radar_frame_id_abs": {"type": "integer"},
                        "track_count": {"type": "integer"},
                        "tracks": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "tid": {"type": "integer"},
                                    "cid": {"type": "integer"},
                                    "status": {"type": "integer"},
                                    "x_fwd": {"type": "number"},
                                    "y_left": {"type": "number"},
                                    "vx_fwd": {"type": "number"},
                                    "vy_left": {"type": "number"},
                                    "major_size": {"type": "number"},
                                    "minor_size": {"type": "number"},
                                    "heading_deg": {"type": "number"},
                                    "tti": {"type": "number"},
                                    "risk": {"type": "integer"},
                                    "is_stationary": {"type": "boolean"},
                                    "ttc_cat": {"type": "integer"},
                                    "confidence_pct": {"type": "integer"}
                                }
                            }
                        }
                    }
                }).encode("utf-8")
            )
            tracks_telem_chan_id = writer._writer.register_channel(
                topic="/radar/tracks_telemetry",
                message_encoding="json",
                schema_id=tracks_telem_schema_id
            )

            version_schema_id = writer._writer.register_schema(
                name="roadsense.RadarVersion",
                encoding="jsonschema",
                data=json.dumps({
                    "type": "object",
                    "properties": {
                        "radar_frame_id_abs": {"type": "integer"},
                        "dss_version": {"type": "string"},
                        "mss_version": {"type": "string"},
                        "tracking_version": {"type": "string"}
                    }
                }).encode("utf-8")
            )
            version_chan_id = writer._writer.register_channel(
                topic="/radar/version",
                message_encoding="json",
                schema_id=version_schema_id
            )

            gnss_telem_schema_id = writer._writer.register_schema(
                name="roadsense.GnssTelemetry",
                encoding="jsonschema",
                data=json.dumps({
                    "type": "object",
                    "properties": {
                        "latitude": {"type": "number"},
                        "longitude": {"type": "number"},
                        "altitude_m": {"type": "number"},
                        "speed_mps": {"type": "number"},
                        "speed_kmh": {"type": "number"},
                        "bearing_deg": {"type": "number"},
                        "accuracy_m": {"type": "number"},
                        "provider": {"type": "string"},
                        "satellites_used": {"type": "integer"},
                        "satellites_in_view": {"type": "integer"},
                        "hdop": {"type": "number"},
                        "vdop": {"type": "number"},
                        "pdop": {"type": "number"},
                        "fix_quality": {"type": "integer"}
                    }
                }).encode("utf-8")
            )
            gnss_telem_chan_id = writer._writer.register_channel(
                topic="/gnss/telemetry",
                message_encoding="json",
                schema_id=gnss_telem_schema_id
            )

            # Register Sync Ground Truth Frame Info Schema
            sync_schema_id = writer._writer.register_schema(
                name="roadsense.SyncFrameInfo",
                encoding="jsonschema",
                data=json.dumps({
                    "type": "object",
                    "properties": {
                        "video_frame_index": {"type": "integer"},
                        "camera_hw_frame_number": {"type": "integer"},
                        "radar_frame_id_rel": {"type": "integer"},
                        "radar_frame_id_abs": {"type": "integer"},
                        "sync_delta_ms": {"type": "number"},
                        "speed_kmph": {"type": "number"}
                    }
                }).encode("utf-8")
            )
            sync_chan_id = writer._writer.register_channel(
                topic="/sync/frame_info",
                message_encoding="json",
                schema_id=sync_schema_id
            )

            adas_schema_id = writer._writer.register_schema(
                name="roadsense.RadarAdas",
                encoding="jsonschema",
                data=json.dumps({
                    "type": "object",
                    "properties": {
                        "fcw": {
                            "type": "object",
                            "properties": {
                                "stage": {"type": "integer"},
                                "track_id": {"type": "integer"},
                                "ttc_sec": {"type": "number"},
                                "target_y": {"type": "number"},
                                "target_x": {"type": "number"},
                                "target_vy": {"type": "number"},
                                "target_vx": {"type": "number"}
                            }
                        },
                        "acc": {
                            "type": "object",
                            "properties": {
                                "poi_id": {"type": "integer"},
                                "target_y": {"type": "number"},
                                "target_x": {"type": "number"},
                                "target_vy": {"type": "number"},
                                "tti_sec": {"type": "number"},
                                "v_safe_mps": {"type": "number"},
                                "fsm_state": {"type": "integer"},
                                "a_ref_mps2": {"type": "number"}
                            }
                        },
                        "bsd": {
                            "type": "object",
                            "properties": {
                                "left_active": {"type": "boolean"},
                                "right_active": {"type": "boolean"},
                                "warning_level": {"type": "integer"},
                                "approach_ttc_sec": {"type": "number"}
                            }
                        }
                    }
                }).encode("utf-8")
            )
            adas_chan_id = writer._writer.register_channel(
                topic="/radar/adas",
                message_encoding="json",
                schema_id=adas_schema_id
            )

            # Build binary Protobuf schemas for /imu/data and /imu/vehicle (eliminates JSON parsing overhead in Foxglove)
            imu_raw_cls, imu_veh_cls = _build_imu_protobuf_classes()

            # 5. Emit Static Transforms & Camera Calibration
            base_sec = start_wall_ms // 1000
            base_nano = (start_wall_ms % 1000) * 1_000_000

            # FrameTransforms: base_link -> radar_link and base_link -> camera_optical
            tf_msg = FrameTransforms()
            
            # Transform 1: base_link -> radar_link
            tf_radar = tf_msg.transforms.add()
            tf_radar.timestamp.seconds = base_sec
            tf_radar.timestamp.nanos = base_nano
            tf_radar.parent_frame_id = "base_link"
            tf_radar.child_frame_id = "radar_link"
            tf_radar.translation.x = 0.0
            tf_radar.translation.y = 0.0
            tf_radar.translation.z = calib_params["radarHeightM"]
            tf_radar.rotation.w = 1.0  # Aligned with vehicle coordinate frame

            # Transform 2: base_link -> camera_optical
            # In ROS/Foxglove: camera_optical frame has +Z pointing into the scene, +X pointing right, +Y pointing down.
            # Windshield camera is elevated by heightOffsetM, set back by setbackM, and rotated by pitch and yaw.
            tf_cam = tf_msg.transforms.add()
            tf_cam.timestamp.seconds = base_sec
            tf_cam.timestamp.nanos = base_nano
            tf_cam.parent_frame_id = "base_link"
            tf_cam.child_frame_id = "camera_optical"

            # Determine camera optical roll:
            # If flip_video is False, video is demuxed zero-copy (raw sensor orientation).
            # We auto-detect the MP4 container's orientation hint (e.g. 180° for reverse landscape mounts)
            # and fold it into the optical roll angle so Foxglove's 3D frustum projects 100% upright in world space!
            mp4_rot = extract_video_orientation_degrees(video_mp4) if os.path.isfile(video_mp4) else 0
            if not flip_video and mp4_rot != 0:
                effective_roll = (calib_params.get("rollDeg", 0.0) + mp4_rot) % 360.0
                print(f"[+] Camera mount orientation: {mp4_rot}° detected -> Adjusted 3D optical frame roll to {effective_roll}° (Zero-Copy Upright)")
            else:
                effective_roll = calib_params.get("rollDeg", 0.0)

            camera_yaw_deg = float(calib_params.get("cameraYawDeg", 0.0))
            cam_quat, cam_trans = compute_camera_optical_tf(
                pitch_deg=calib_params.get("pitchDeg", 7.0),
                yaw_deg=camera_yaw_deg,
                roll_deg=effective_roll,
                setback=calib_params.get("setbackM", 0.30),
                lateral=calib_params.get("lateralOffsetM", 0.00),
                height=calib_params.get("radarHeightM", 0.95) + calib_params.get("heightOffsetM", 0.50)
            )
            tf_cam.translation.x = cam_trans[0]
            tf_cam.translation.y = cam_trans[1]
            tf_cam.translation.z = cam_trans[2]
            tf_cam.rotation.x = cam_quat[0]
            tf_cam.rotation.y = cam_quat[1]
            tf_cam.rotation.z = cam_quat[2]
            tf_cam.rotation.w = cam_quat[3]

            # Transform 3: base_link -> velodyne_frame (URDF Root Bridge)
            # Bridges the vehicle URDF root frame to the RoadSense coordinate tree.
            # Places the car body such that radar (0,0,0) aligns with the car's front bumper / bonnet.
            effective_urdf_root = calib_params.get("urdfRootFrame", urdf_root)
            effective_urdf_x = float(calib_params.get("urdfOffsetX", urdf_x))
            effective_urdf_y = float(calib_params.get("urdfOffsetY", urdf_y))
            effective_urdf_z = float(calib_params.get("urdfOffsetZ", urdf_z))

            tf_urdf = tf_msg.transforms.add()
            tf_urdf.timestamp.seconds = base_sec
            tf_urdf.timestamp.nanos = base_nano
            tf_urdf.parent_frame_id = "base_link"
            tf_urdf.child_frame_id = effective_urdf_root
            tf_urdf.translation.x = effective_urdf_x
            tf_urdf.translation.y = effective_urdf_y
            tf_urdf.translation.z = effective_urdf_z
            tf_urdf.rotation.w = 1.0

            # Transform 4..N: Standard Automotive URDF Aliases (base_footprint, chassis, car_link, vehicle_frame)
            standard_aliases = ["velodyne_frame", "base_footprint", "chassis", "car_link", "vehicle_frame", "ego_vehicle"]
            for alias_frame in standard_aliases:
                if alias_frame != effective_urdf_root:
                    tf_alias = tf_msg.transforms.add()
                    tf_alias.timestamp.seconds = base_sec
                    tf_alias.timestamp.nanos = base_nano
                    tf_alias.parent_frame_id = "base_link"
                    tf_alias.child_frame_id = alias_frame
                    tf_alias.translation.x = effective_urdf_x
                    tf_alias.translation.y = effective_urdf_y
                    tf_alias.translation.z = effective_urdf_z
                    tf_alias.rotation.w = 1.0

            writer.write_message("/tf", tf_msg, log_time=start_wall_ms * 1_000_000)
            count_msg("/tf")

            # Camera Calibration
            cal_msg = CameraCalibration()
            cal_msg.timestamp.seconds = base_sec
            cal_msg.timestamp.nanos = base_nano
            cal_msg.frame_id = "camera_optical"

            # Auto-detect actual video container resolution to ensure 100% 1:1 match with /camera/video
            actual_vid_w = None
            actual_vid_h = None
            if os.path.isfile(video_mp4):
                try:
                    import av
                    _c = av.open(video_mp4)
                    if _c.streams.video:
                        actual_vid_w = _c.streams.video[0].width
                        actual_vid_h = _c.streams.video[0].height
                    _c.close()
                except Exception:
                    pass

            stream_w = actual_vid_w if actual_vid_w else int(calib_params.get("streamWidth", 1920))
            stream_h = actual_vid_h if actual_vid_h else int(calib_params.get("streamHeight", 1080))
            hfov_deg = float(calib_params.get("hfovDeg", 65.7))

            calib_w = int(calib_params.get("streamWidth", stream_w))
            scale = stream_w / float(calib_w) if (calib_w > 0 and calib_w != stream_w) else 1.0

            default_fx = (stream_w / 2.0) / math.tan(math.radians(hfov_deg / 2.0))
            fx = float(calib_params.get("fx", default_fx)) * scale
            fy = float(calib_params.get("fy", default_fx)) * scale
            cx = (float(calib_params.get("cx", stream_w / 2.0))) * scale
            cy = (float(calib_params.get("cy", stream_h / 2.0))) * scale

            cal_msg.width = stream_w
            cal_msg.height = stream_h
            cal_msg.distortion_model = "plumb_bob"
            cal_msg.D.extend([0.0, 0.0, 0.0, 0.0, 0.0])
            cal_msg.K.extend([fx, 0.0, cx, 0.0, fy, cy, 0.0, 0.0, 1.0])
            cal_msg.R.extend([1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0])
            cal_msg.P.extend([fx, 0.0, cx, 0.0, 0.0, fy, cy, 0.0, 0.0, 0.0, 1.0, 0.0])

            writer.write_message("/camera/calib", cal_msg, log_time=start_wall_ms * 1_000_000)
            count_msg("/camera/calib")

            # 6. Stream & Transcode Multimodal Sensors
            print("[+] Processing and writing sensor streams...")

            # Setup PointCloud Fields Descriptor once (TLV 1 raw 5-float; TLV 2 extended 12-float)
            point_fields = [
                PackedElementField(name="x", offset=0, type=PackedElementField.NumericType.FLOAT32),
                PackedElementField(name="y", offset=4, type=PackedElementField.NumericType.FLOAT32),
                PackedElementField(name="z", offset=8, type=PackedElementField.NumericType.FLOAT32),
                PackedElementField(name="velocity", offset=12, type=PackedElementField.NumericType.FLOAT32),
                PackedElementField(name="snr", offset=16, type=PackedElementField.NumericType.FLOAT32)
            ]
            cluster_fields = point_fields + [
                PackedElementField(name="x_size", offset=20, type=PackedElementField.NumericType.FLOAT32),
                PackedElementField(name="y_size", offset=24, type=PackedElementField.NumericType.FLOAT32),
                PackedElementField(name="cid", offset=28, type=PackedElementField.NumericType.FLOAT32),
                PackedElementField(name="num_pts", offset=32, type=PackedElementField.NumericType.FLOAT32),
                PackedElementField(name="is_outlier", offset=36, type=PackedElementField.NumericType.FLOAT32),
                PackedElementField(name="is_stationary", offset=40, type=PackedElementField.NumericType.FLOAT32),
                PackedElementField(name="is_dead_zone", offset=44, type=PackedElementField.NumericType.FLOAT32)
            ]

            # Ingest Radar Frames
            radar_speed_by_abs = {}
            last_emitted_version = None
            if os.path.isfile(radar_bin):
                print(f"    - Ingesting Radar Point Clouds & EKF Tracks: {radar_bin}")
                print(f"[PROGRESS] {json.dumps({'step': 'radar_start', 'desc': 'Ingesting Radar Point Clouds & EKF Tracks', 'pct': _mcap_pct(0.05), 'eta_s': 0})}", flush=True)
                radar_count = 0
                t_radar_start = time.monotonic()
                last_radar_report = t_radar_start
                radar_prog = {"bytes_read": 0, "total_bytes": max(os.path.getsize(radar_bin), 1)}
                for r_frame in parse_radar_stream(radar_bin, progress_state=radar_prog):
                    radar_count += 1
                    now_r = time.monotonic()
                    if (now_r - last_radar_report) >= 0.4:
                        last_radar_report = now_r
                        r_elapsed = max(now_r - t_radar_start, 0.001)
                        r_fps = radar_count / r_elapsed
                        frac_b = radar_prog["bytes_read"] / max(radar_prog["total_bytes"], 1)
                        pct = _mcap_pct(0.05 + frac_b * 0.17)
                        eta_s = (r_elapsed * (1.0 - frac_b) / frac_b) if frac_b > 0.01 else 0.0
                        hw_fn = r_frame["hw_frame_num"]
                        print(f"[PROGRESS] {json.dumps({'step': 'radar', 'desc': f'Ingesting Radar Frame #{hw_fn}', 'current': radar_count, 'pct': pct, 'fps': round(r_fps, 1), 'eta_s': round(eta_s, 1)})}", flush=True)
                    utc_ns = r_frame["mono_ns"] + time_offset_ns
                    sec = utc_ns // 1_000_000_000
                    nano = utc_ns % 1_000_000_000

                    # 6.1 Point Cloud
                    pts = r_frame["points"]
                    if pts:
                        pc_msg = PointCloud()
                        pc_msg.timestamp.seconds = sec
                        pc_msg.timestamp.nanos = nano
                        pc_msg.frame_id = "radar_link"
                        pc_msg.point_stride = 20
                        pc_msg.fields.extend(point_fields)
                        # Pack binary float32 array
                        buf = bytearray(len(pts) * 20)
                        struct.pack_into(f"<{len(pts)*5}f", buf, 0, *[val for pt in pts for val in pt])
                        pc_msg.data = bytes(buf)

                        writer.write_message("/radar/points", pc_msg, log_time=utc_ns)
                        count_msg("/radar/points")

                    # 6.1.1 Target Clusters PointCloud (/radar/clusters)
                    cls_pts = r_frame.get("clusters", [])
                    if cls_pts:
                        cls_msg = PointCloud()
                        cls_msg.timestamp.seconds = sec
                        cls_msg.timestamp.nanos = nano
                        cls_msg.frame_id = "radar_link"
                        cls_msg.point_stride = 48
                        cls_msg.fields.extend(cluster_fields)
                        c_buf = bytearray(len(cls_pts) * 48)
                        struct.pack_into(f"<{len(cls_pts)*12}f", c_buf, 0, *[val for pt in cls_pts for val in pt])
                        cls_msg.data = bytes(c_buf)

                        writer.write_message("/radar/clusters", cls_msg, log_time=utc_ns)
                        count_msg("/radar/clusters")

                    # 6.2 3D Scene Update (EKF Tracks with ADAS Alert Highlighting)
                    # Use static entity ID so Foxglove replaces the previous frame's entity
                    # rather than rendering overlapping ghost tracks from consecutive frames.
                    tracks = r_frame["tracks"]
                    can_out = r_frame.get("can_outputs")
                    fcw = can_out.get("fcw") if can_out else None
                    acc = can_out.get("acc") if can_out else None

                    fcw_stage = fcw.get("stage", 0) if fcw else 0
                    fcw_tid = fcw.get("track_id", 0) if fcw else 0
                    fcw_tx = fcw.get("target_x", 0.0) if fcw else 0.0
                    fcw_ty = fcw.get("target_y", 0.0) if fcw else 0.0
                    fcw_ttc = fcw.get("ttc_sec", 0.0) if fcw else 0.0

                    acc_poi = acc.get("poi_id", 0) if acc else 0
                    acc_tx = acc.get("target_x", 0.0) if acc else 0.0
                    acc_ty = acc.get("target_y", 0.0) if acc else 0.0
                    acc_tti = acc.get("tti_sec", 0.0) if acc else 0.0

                    su_msg = SceneUpdate()
                    entity = su_msg.entities.add()
                    entity.id = "radar_tracks"
                    entity.frame_id = "base_link"
                    entity.timestamp.seconds = sec
                    entity.timestamp.nanos = nano
                    entity.lifetime.nanos = 150_000_000 # 150 ms fallback persistence

                    # Multi-tiered FCW Target Matching
                    matched_fcw_idx = None
                    if fcw and fcw_stage > 0:
                        # Tier 1: ID / Cluster / Slot / Modulo 256 match
                        for idx, t in enumerate(tracks):
                            if fcw_tid > 0 and (t["tid"] == fcw_tid or t.get("cid") == fcw_tid or (idx + 1) == fcw_tid or (t["tid"] % 256) == fcw_tid):
                                matched_fcw_idx = idx
                                break
                        # Tier 2: Distance matching (Longitudinal distance within 4.0m or 2D Euclidean distance < 5.0m)
                        if matched_fcw_idx is None and fcw_ty > 0.5:
                            for idx, t in enumerate(tracks):
                                if abs(t["x_fwd"] - fcw_ty) < 4.0 or math.hypot(t.get("x_sensor", -t["y_left"]) - fcw_tx, t.get("y_sensor", t["x_fwd"]) - fcw_ty) < 5.0:
                                    matched_fcw_idx = idx
                                    break
                        # Tier 3: High-Risk Forward Corridor matching
                        if matched_fcw_idx is None:
                            candidates = [(idx, t) for idx, t in enumerate(tracks) if t["risk"] >= 2 and abs(t["y_left"]) <= 4.5 and t["x_fwd"] <= 50.0]
                            if not candidates:
                                candidates = [(idx, t) for idx, t in enumerate(tracks) if t["risk"] >= 1 and t["vx_fwd"] < -1.0 and abs(t["y_left"]) <= 4.5]
                            if candidates:
                                candidates.sort(key=lambda item: (-item[1]["risk"], item[1]["x_fwd"]))
                                matched_fcw_idx = candidates[0][0]

                    # Multi-tiered ACC Target Matching
                    matched_acc_idx = None
                    if acc and (acc_poi > 0 or acc_ty > 0.5):
                        for idx, t in enumerate(tracks):
                            if acc_poi > 0 and (t["tid"] == acc_poi or t.get("cid") == acc_poi or (idx + 1) == acc_poi or (t["tid"] % 256) == acc_poi):
                                matched_acc_idx = idx
                                break
                        if matched_acc_idx is None and acc_ty > 0.5:
                            for idx, t in enumerate(tracks):
                                if abs(t["x_fwd"] - acc_ty) < 4.0 or math.hypot(t.get("x_sensor", -t["y_left"]) - acc_tx, t.get("y_sensor", t["x_fwd"]) - acc_ty) < 5.0:
                                    matched_acc_idx = idx
                                    break

                    for idx, t in enumerate(tracks):
                        is_fcw = (idx == matched_fcw_idx)
                        is_acc = (idx == matched_acc_idx)

                        # Radar tracks in vehicle base_link frame (+X forward, +Y left)
                        x_fwd = t["x_fwd"]
                        y_left = t["y_left"]
                        vx_fwd = t["vx_fwd"]
                        vy_left = t["vy_left"]

                        # 3D Bounding Box (Ground-Contact 3D Cuboid: bottom sits flush at Z=0.0)
                        track_h = float(t.get("height", 1.5))
                        cube = entity.cubes.add()
                        cube.pose.position.x = x_fwd
                        cube.pose.position.y = y_left
                        cube.pose.position.z = track_h / 2.0
                        
                        # Radar frame: +Y forward, +X right (clockwise positive).
                        # ROS base_link frame: +X forward, +Y left (counter-clockwise positive yaw).
                        heading_rad = math.radians(-t["heading_deg"])
                        qx, qy, qz, qw = euler_to_quaternion(0.0, 0.0, heading_rad)
                        cube.pose.orientation.x = qx
                        cube.pose.orientation.y = qy
                        cube.pose.orientation.z = qz
                        cube.pose.orientation.w = qw

                        cube.size.x = t["length"]
                        cube.size.y = t["width"]
                        cube.size.z = track_h

                        # Unified Color Palette matching RoadSense App (RadarBevPlot & ViewfinderRadarOverlay)
                        if is_fcw and is_acc:
                            # Combined FCW + ACC Target (Magenta / Purple)
                            cube.color.r = 0.83; cube.color.g = 0.0; cube.color.b = 0.98; cube.color.a = 0.90
                            arrow_r, arrow_g, arrow_b = 0.85, 0.10, 1.0
                            label_prefix = f"[FCW S{fcw_stage}+ACC] "
                            label_suffix = f" | TTC {fcw_ttc:.1f}s" if fcw_ttc > 0 else ""
                            txt_r, txt_g, txt_b = 0.95, 0.40, 1.0
                        elif is_fcw:
                            # Vivid Crimson Red (FCW Alert Target)
                            cube.color.r = 1.0; cube.color.g = 0.09; cube.color.b = 0.27; cube.color.a = 0.88
                            arrow_r, arrow_g, arrow_b = 1.0, 0.12, 0.25
                            label_prefix = f"[FCW S{fcw_stage}] "
                            label_suffix = f" | TTC {fcw_ttc:.1f}s" if fcw_ttc > 0 else ""
                            txt_r, txt_g, txt_b = 1.0, 0.35, 0.35
                        elif is_acc:
                            # Electric Cyan (ACC POI Lead Vehicle)
                            cube.color.r = 0.0; cube.color.g = 0.90; cube.color.b = 1.0; cube.color.a = 0.85
                            arrow_r, arrow_g, arrow_b = 0.0, 0.95, 1.0
                            label_prefix = "[ACC LEAD] "
                            label_suffix = ""
                            txt_r, txt_g, txt_b = 0.35, 0.95, 1.0
                        else:
                            # Standard Active Track: Golden Yellow / Amber (Uniform across all non-ADAS tracks)
                            cube.color.r = 1.0; cube.color.g = 0.75; cube.color.b = 0.0; cube.color.a = 0.75
                            arrow_r, arrow_g, arrow_b = 1.0, 0.85, 0.10
                            label_prefix = ""
                            label_suffix = f" [RISK {t['risk']}]" if t["risk"] > 0 else ""
                            txt_r, txt_g, txt_b = 1.0, 0.95, 0.70

                        # Velocity Vector Arrow
                        speed_mag = math.hypot(vx_fwd, vy_left)
                        if speed_mag > 0.5:
                            arrow = entity.arrows.add()
                            arrow.pose.position.x = x_fwd
                            arrow.pose.position.y = y_left
                            arrow.pose.position.z = track_h / 2.0

                            vel_yaw = math.atan2(vy_left, vx_fwd)
                            aqx, aqy, aqz, aqw = euler_to_quaternion(0.0, 0.0, vel_yaw)
                            arrow.pose.orientation.x = aqx
                            arrow.pose.orientation.y = aqy
                            arrow.pose.orientation.z = aqz
                            arrow.pose.orientation.w = aqw

                            arrow.shaft_length = min(speed_mag * 0.5, 5.0)
                            arrow.shaft_diameter = 0.15 if (is_fcw or is_acc) else 0.12
                            arrow.head_length = 0.40 if (is_fcw or is_acc) else 0.35
                            arrow.head_diameter = 0.30 if (is_fcw or is_acc) else 0.25
                            arrow.color.r = arrow_r; arrow.color.g = arrow_g; arrow.color.b = arrow_b; arrow.color.a = 0.95

                        # Floating Label
                        txt = entity.texts.add()
                        txt.pose.position.x = x_fwd
                        txt.pose.position.y = y_left
                        txt.pose.position.z = track_h + (0.50 if (is_fcw or is_acc) else 0.35)
                        txt.text = f"{label_prefix}ID #{t['tid']} | {vx_fwd:.1f} m/s | TTI {t['tti']:.1f}s{label_suffix}"
                        txt.font_size = 0.50 if (is_fcw or is_acc) else 0.42
                        txt.billboard = True
                        txt.color.r = txt_r; txt.color.g = txt_g; txt.color.b = txt_b; txt.color.a = 1.0

                    # 6.2.1 Fallback Dedicated FCW Target (if active FCW alert had no associated track in table)
                    if fcw and fcw_stage > 0 and matched_fcw_idx is None and fcw_ty > 0.5:
                        fx_fwd = fcw_ty
                        fy_left = -fcw_tx
                        fb_h = 1.5
                        cube = entity.cubes.add()
                        cube.pose.position.x = fx_fwd
                        cube.pose.position.y = fy_left
                        cube.pose.position.z = fb_h / 2.0
                        cube.pose.orientation.w = 1.0
                        cube.size.x = 2.5
                        cube.size.y = 1.8
                        cube.size.z = fb_h
                        cube.color.r = 1.0; cube.color.g = 0.09; cube.color.b = 0.27; cube.color.a = 0.90

                        txt = entity.texts.add()
                        txt.pose.position.x = fx_fwd
                        txt.pose.position.y = fy_left
                        txt.pose.position.z = fb_h + 0.50
                        ttc_str = f" | TTC {fcw_ttc:.1f}s" if fcw_ttc > 0 else ""
                        txt.text = f"[FCW S{fcw_stage} HAZARD]{ttc_str}"
                        txt.font_size = 0.55
                        txt.billboard = True
                        txt.color.r = 1.0; txt.color.g = 0.35; txt.color.b = 0.35; txt.color.a = 1.0

                    writer.write_message("/radar/tracks", su_msg, log_time=utc_ns)
                    count_msg("/radar/tracks")

                    # 6.2.2 Structured Hardware EKF Tracks Telemetry (TLV 3 full fields)
                    if tracks:
                        tracks_payload = {
                            "radar_frame_id_rel": radar_count,
                            "radar_frame_id_abs": r_frame["hw_frame_num"],
                            "track_count": len(tracks),
                            "tracks": tracks,
                        }
                        writer._writer.add_message(
                            channel_id=tracks_telem_chan_id,
                            log_time=utc_ns,
                            data=json.dumps(tracks_payload).encode("utf-8"),
                            publish_time=utc_ns
                        )
                        count_msg("/radar/tracks_telemetry")

                    # 6.3 Vehicle Powertrain CAN Inputs (TLV 5)
                    if r_frame["can_inputs"]:
                        r_frame["can_inputs"]["radar_frame_id_rel"] = radar_count
                        r_frame["can_inputs"]["radar_frame_id_abs"] = r_frame["hw_frame_num"]
                        radar_speed_by_abs[r_frame["hw_frame_num"]] = r_frame["can_inputs"].get("speed_kmph", 0.0)
                        writer._writer.add_message(
                            channel_id=telemetry_chan_id,
                            log_time=utc_ns,
                            data=json.dumps(r_frame["can_inputs"]).encode("utf-8"),
                            publish_time=utc_ns
                        )
                        count_msg("/vehicle/telemetry")

                    # 6.4 Radar Tracker Diagnostics (TLV 4)
                    if r_frame["diags"]:
                        r_frame["diags"]["radar_frame_id_rel"] = radar_count
                        r_frame["diags"]["radar_frame_id_abs"] = r_frame["hw_frame_num"]
                        writer._writer.add_message(
                            channel_id=diags_chan_id,
                            log_time=utc_ns,
                            data=json.dumps(r_frame["diags"]).encode("utf-8"),
                            publish_time=utc_ns
                        )
                        count_msg("/radar/diagnostics")

                    # 6.5 Vehicle Safety ADAS Outputs (TLV 6: FCW, BSD, ACC)
                    if r_frame.get("can_outputs"):
                        writer._writer.add_message(
                            channel_id=adas_chan_id,
                            log_time=utc_ns,
                            data=json.dumps(r_frame["can_outputs"]).encode("utf-8"),
                            publish_time=utc_ns
                        )
                        count_msg("/radar/adas")

                    # 6.6 Subsystem Firmware Version Info (TLV 7 - emitted once or on change)
                    ver_info = r_frame.get("version_info")
                    if ver_info:
                        ver_key = (ver_info["dss_version"], ver_info["mss_version"], ver_info["tracking_version"])
                        if ver_key != last_emitted_version:
                            last_emitted_version = ver_key
                            ver_payload = dict(ver_info)
                            ver_payload["radar_frame_id_abs"] = r_frame["hw_frame_num"]
                            writer._writer.add_message(
                                channel_id=version_chan_id,
                                log_time=utc_ns,
                                data=json.dumps(ver_payload).encode("utf-8"),
                                publish_time=utc_ns
                            )
                            count_msg("/radar/version")

            # Ingest GNSS Fixes (Decouple satellite GPS from cellular/network triangulation)
            gnss_nmea_path = os.path.join(session_dir, "gnss", "gnss_raw.nmea")
            nmea_by_hhmmss = parse_gnss_nmea(gnss_nmea_path) if os.path.isfile(gnss_nmea_path) else {}
            if os.path.isfile(gnss_csv):
                print(f"    - Ingesting GNSS Fixes & Telemetry: {gnss_csv}")
                print(f"[PROGRESS] {json.dumps({'step': 'gnss', 'desc': 'Ingesting GNSS Satellite Fixes', 'pct': _mcap_pct(0.22)})}", flush=True)
                all_gnss = list(parse_gnss_csv(gnss_csv))
                has_satellite_gps = any(f["provider"] == "gps" for f in all_gnss)

                for fix in all_gnss:
                    utc_ns = fix["mono_ns"] + time_offset_ns
                    loc_msg = LocationFix()
                    loc_msg.timestamp.seconds = utc_ns // 1_000_000_000
                    loc_msg.timestamp.nanos = utc_ns % 1_000_000_000
                    loc_msg.frame_id = "wgs84"
                    loc_msg.latitude = fix["lat"]
                    loc_msg.longitude = fix["lon"]
                    loc_msg.altitude = fix["alt"]
                    # Foxglove LocationFix.heading is in RADIANS clockwise from North
                    loc_msg.heading = math.radians(fix["bearing"])
                    # Geographic ENU velocities: Vx = East speed, Vy = North speed
                    loc_msg.velocity.x = fix["speed"] * math.sin(math.radians(fix["bearing"]))
                    loc_msg.velocity.y = fix["speed"] * math.cos(math.radians(fix["bearing"]))
                    loc_msg.velocity.z = 0.0
                    acc_m = fix["accuracy"]
                    if acc_m > 0.0:
                        var_xy = acc_m * acc_m
                        var_z = (acc_m * 1.5) ** 2
                        loc_msg.position_covariance.extend([var_xy, 0.0, 0.0, 0.0, var_xy, 0.0, 0.0, 0.0, var_z])
                        loc_msg.position_covariance_type = LocationFix.PositionCovarianceType.APPROXIMATED

                    is_network = (fix["provider"] == "network" and has_satellite_gps)
                    if is_network:
                        # Style cellular network triangulation with distinct Amber color (#FF9800)
                        loc_msg.color.r = 1.0
                        loc_msg.color.g = 0.6
                        loc_msg.color.b = 0.0
                        loc_msg.color.a = 0.8
                        writer.write_message("/gnss/network", loc_msg, log_time=utc_ns)
                        count_msg("/gnss/network")
                    else:
                        writer.write_message("/gnss/fix", loc_msg, log_time=utc_ns)
                        count_msg("/gnss/fix")

                    telem_payload = {
                        "latitude": fix["lat"],
                        "longitude": fix["lon"],
                        "altitude_m": fix["alt"],
                        "speed_mps": fix["speed"],
                        "speed_kmh": fix["speed_kmh"],
                        "bearing_deg": fix["bearing"],
                        "accuracy_m": acc_m,
                        "provider": fix["provider"],
                        "satellites_used": fix["satellites_used"],
                        "satellites_in_view": fix["satellites_in_view"],
                    }
                    if nmea_by_hhmmss:
                        utc_sec = (fix["utc_time_ms"] // 1000) if fix.get("utc_time_ms") else (utc_ns // 1_000_000_000)
                        hhmmss = datetime.fromtimestamp(utc_sec, tz=timezone.utc).strftime("%H%M%S")
                        nmea_extra = nmea_by_hhmmss.get(hhmmss)
                        if nmea_extra:
                            for k in ("hdop", "vdop", "pdop", "fix_quality"):
                                if k in nmea_extra:
                                    telem_payload[k] = nmea_extra[k]
                    writer._writer.add_message(
                        channel_id=gnss_telem_chan_id,
                        log_time=utc_ns,
                        data=json.dumps(telem_payload).encode("utf-8"),
                        publish_time=utc_ns
                    )
                    count_msg("/gnss/telemetry")

            # Ingest IMU Telemetry (Full rate Protobuf on /imu/data & /imu/vehicle; 50 Hz PoseInFrame on /imu/pose)
            if imu_path and os.path.isfile(imu_path):
                fmt_label = "RIMM v1 binary" if is_imu_bin else "legacy CSV"
                print(f"    - Ingesting IMU Telemetry (Binary Protobuf, {fmt_label}): {imu_path}")
                total_imu_rows = count_imu_records(imu_path)
                print(f"[PROGRESS] {json.dumps({'step': 'imu', 'desc': 'Ingesting IMU Telemetry (Protobuf)', 'current': 0, 'total': total_imu_rows, 'pct': _mcap_pct(0.24), 'unit': 'rows/s'})}", flush=True)
                last_pose_utc_ns = 0
                imu_count = 0
                t_imu_start = time.monotonic()
                last_imu_report = t_imu_start
                raw_imu_msg = imu_raw_cls()
                veh_imu_msg = imu_veh_cls()
                pose_msg = PoseInFrame()
                pose_msg.frame_id = "base_link"
                raw_imu_cid = None
                veh_imu_cid = None
                pose_cid = None
                raw_w = getattr(writer, "_writer", None)
                w_channels = getattr(writer, "_channels", None)

                for imu_sample, imu_vehicle in parse_imu_csv(imu_path, gnss_csv_path=gnss_csv, calib_params=calib_params):
                    utc_ns = imu_sample["mono_ns"] + time_offset_ns
                    _populate_imu_proto(imu_raw_cls, imu_sample, out_msg=raw_imu_msg)
                    if raw_imu_cid is not None and raw_w is not None:
                        raw_w.add_message(
                            channel_id=raw_imu_cid,
                            log_time=utc_ns,
                            data=raw_imu_msg.SerializeToString(),
                            publish_time=utc_ns,
                        )
                    else:
                        writer.write_message("/imu/data", raw_imu_msg, log_time=utc_ns, publish_time=utc_ns)
                        if w_channels is not None:
                            raw_imu_cid = w_channels.get("/imu/data")
                    count_msg("/imu/data")

                    _populate_imu_proto(imu_veh_cls, imu_vehicle, out_msg=veh_imu_msg)
                    if veh_imu_cid is not None and raw_w is not None:
                        raw_w.add_message(
                            channel_id=veh_imu_cid,
                            log_time=utc_ns,
                            data=veh_imu_msg.SerializeToString(),
                            publish_time=utc_ns,
                        )
                    else:
                        writer.write_message("/imu/vehicle", veh_imu_msg, log_time=utc_ns, publish_time=utc_ns)
                        if w_channels is not None:
                            veh_imu_cid = w_channels.get("/imu/vehicle")
                    count_msg("/imu/vehicle")

                    # Orientation Pose in base_link capped at ~50 Hz (full 200 Hz quaternion preserved in /imu/vehicle)
                    if last_pose_utc_ns == 0 or (utc_ns - last_pose_utc_ns) >= 19_000_000:
                        last_pose_utc_ns = utc_ns
                        pose_msg.timestamp.seconds = utc_ns // 1_000_000_000
                        pose_msg.timestamp.nanos = utc_ns % 1_000_000_000
                        pose_msg.pose.orientation.x = imu_vehicle["qx"]
                        pose_msg.pose.orientation.y = imu_vehicle["qy"]
                        pose_msg.pose.orientation.z = imu_vehicle["qz"]
                        pose_msg.pose.orientation.w = imu_vehicle["qw"]
                        if pose_cid is not None and raw_w is not None:
                            raw_w.add_message(
                                channel_id=pose_cid,
                                log_time=utc_ns,
                                data=pose_msg.SerializeToString(),
                                publish_time=utc_ns,
                            )
                        else:
                            writer.write_message("/imu/pose", pose_msg, log_time=utc_ns, publish_time=utc_ns)
                            if w_channels is not None:
                                pose_cid = w_channels.get("/imu/pose")
                        count_msg("/imu/pose")

                    imu_count += 1
                    now_i = time.monotonic()
                    if (now_i - last_imu_report) >= 0.4:
                        last_imu_report = now_i
                        i_elapsed = max(now_i - t_imu_start, 0.001)
                        i_rate = imu_count / i_elapsed
                        frac_i = min(imu_count / max(total_imu_rows, 1), 1.0)
                        eta_i = ((max(total_imu_rows - imu_count, 0)) / i_rate) if (total_imu_rows > 0 and i_rate > 0) else 0.0
                        print(f"[PROGRESS] {json.dumps({'step': 'imu', 'desc': 'Ingesting IMU Telemetry (Protobuf)', 'current': imu_count, 'total': total_imu_rows, 'pct': _mcap_pct(0.24 + frac_i * 0.16), 'fps': round(i_rate, 1), 'unit': 'rows/s', 'eta_s': round(eta_i, 1)})}", flush=True)

                print(f"[PROGRESS] {json.dumps({'step': 'imu', 'desc': 'Ingesting IMU Telemetry (Protobuf)', 'current': imu_count, 'total': max(total_imu_rows, imu_count), 'pct': _mcap_pct(0.40), 'unit': 'rows/s'})}", flush=True)

            # Ingest Camera Video Bitstream (H.264 Annex B)
            if has_vid_step:
                if flip_video:
                    print(f"    - Demuxing & Rotating (180° Inversion) H.264 Video Stream: {video_mp4}")
                else:
                    print(f"    - Demuxing H.264 Video Stream: {video_mp4}")
                from foxglove_schemas_protobuf.CompressedVideo_pb2 import CompressedVideo
                vid_pct_lo = _mcap_pct(0.40)
                vid_pct_hi = _mcap_pct(0.58 if has_can_step else 0.94)
                for v_frame in parse_camera_video_frames(video_mp4, frames_csv, sync_master=sync_master, flip_video=flip_video, hwaccel=hwaccel, pct_start=vid_pct_lo, pct_end=vid_pct_hi):
                    utc_ns = v_frame["mono_ns"] + time_offset_ns
                    vid_msg = CompressedVideo()
                    vid_msg.timestamp.seconds = utc_ns // 1_000_000_000
                    vid_msg.timestamp.nanos = utc_ns % 1_000_000_000
                    vid_msg.frame_id = "camera_optical"
                    vid_msg.data = v_frame["data"]
                    vid_msg.format = "h264"

                    writer.write_message("/camera/video", vid_msg, log_time=utc_ns)
                    count_msg("/camera/video")

                    # Emit Live Ground-Truth Frame Sync Metadata for Foxglove Verification
                    if sync_master:
                        rel_id, matched_rad_abs, delta_ms = sync_master.match_camera_to_radar(v_frame["mono_ns"])
                        speed_val = radar_speed_by_abs.get(matched_rad_abs, 0.0)
                        sync_info = {
                            "video_frame_index": v_frame["frame_idx"],
                            "camera_hw_frame_number": v_frame.get("hw_seq_id", v_frame["frame_idx"]),
                            "radar_frame_id_rel": rel_id,
                            "radar_frame_id_abs": matched_rad_abs,
                            "sync_delta_ms": round(delta_ms, 2),
                            "speed_kmph": round(speed_val, 2)
                        }
                        writer._writer.add_message(
                            channel_id=sync_chan_id,
                            log_time=utc_ns,
                            data=json.dumps(sync_info).encode("utf-8"),
                            publish_time=utc_ns
                        )
                        count_msg("/sync/frame_info")

            # Ingest Diagnostic Logs
            if os.path.isfile(session_log):
                print(f"    - Ingesting Diagnostic Flight Recorder Logs: {session_log}")
                for log_entry in parse_flight_recorder_logs(session_log, start_wall_ms, start_iso_str):
                    log_msg = Log()
                    log_msg.timestamp.seconds = log_entry["utc_ns"] // 1_000_000_000
                    log_msg.timestamp.nanos = log_entry["utc_ns"] % 1_000_000_000
                    log_msg.level = log_entry["level"]
                    log_msg.name = log_entry["tag"]
                    log_msg.message = log_entry["message"]

                    writer.write_message("/diagnostics/logs", log_msg, log_time=log_entry["utc_ns"])
                    count_msg("/diagnostics/logs")

            # Ingest User Event Bookmarks (`USER,EVENT_MARKER`) from session_timeline.csv
            timeline_csv_path = os.path.join(session_dir, "session_timeline.csv")
            timeline_events = parse_timeline_events(timeline_csv_path)
            if timeline_events:
                print(f"    - Ingesting {len(timeline_events)} User Event Bookmark(s) -> /events & /diagnostics/logs")
                events_schema_id = writer._writer.register_schema(
                    name="roadsense.EventMarker",
                    encoding="jsonschema",
                    data=json.dumps(EVENT_MARKER_JSON_SCHEMA).encode("utf-8")
                )
                events_chan_id = writer._writer.register_channel(
                    schema_id=events_schema_id,
                    topic="/events",
                    message_encoding="json"
                )
                for ev in timeline_events:
                    ev_utc_ns = (ev["elapsed_realtime_ns"] + time_offset_ns) if ev["elapsed_realtime_ns"] > 0 else (ev["wall_time_ms"] * 1_000_000)
                    writer._writer.add_message(
                        channel_id=events_chan_id,
                        log_time=ev_utc_ns,
                        data=json.dumps(ev).encode("utf-8"),
                        publish_time=ev_utc_ns
                    )
                    count_msg("/events")

                    bm_log = Log()
                    bm_log.timestamp.seconds = ev_utc_ns // 1_000_000_000
                    bm_log.timestamp.nanos = ev_utc_ns % 1_000_000_000
                    bm_log.level = Log.Level.WARNING
                    bm_log.name = "BOOKMARK"
                    note_suffix = f" — {ev['note']}" if ev.get("note") else ""
                    bm_log.message = f"[#{ev['sequence_id']}] {ev['event_type']}{note_suffix}"
                    writer.write_message("/diagnostics/logs", bm_log, log_time=ev_utc_ns)
                    count_msg("/diagnostics/logs")

            # 6.5. Ingest Vision Perception Tracks & Telemetry Sub-Topics (if available)
            v_candidates = []
            if vision_json:
                v_candidates.append(vision_json)
            v_candidates.extend([
                os.path.join(REPO_ROOT, "tools", "vision", "output", "json", f"{session_name}_vision_tracks.json"),
                os.path.join(session_dir, "baseline_yolo_tracking.json"),
                os.path.join(session_dir, "vision_tracks.json"),
            ])
            resolved_vision_json = next((vc for vc in v_candidates if os.path.isfile(vc)), None)
            if resolved_vision_json:
                print(f"    - Ingesting Vision Tracks & Telemetry Topics: {resolved_vision_json}")
                try:
                    from tools.vision.mcap.mcap_scene_writer import (
                        McapSceneWriter,
                        TrajectoryTracker,
                        VISION_DIAGNOSTICS_JSON_SCHEMA,
                    )

                    v_diag_schema = writer._writer.register_schema(
                        name="roadsense.VisionDiagnostics",
                        encoding="jsonschema",
                        data=json.dumps(VISION_DIAGNOSTICS_JSON_SCHEMA).encode("utf-8")
                    )
                    v_diag_chan = writer._writer.register_channel(
                        schema_id=v_diag_schema,
                        topic="/vision/diagnostics",
                        message_encoding="json"
                    )

                    with open(resolved_vision_json, "r", encoding="utf-8") as vf:
                        v_data = json.load(vf)
                    v_frames = v_data.get("frames", [])
                    v_extrinsics = v_data.get("camera_extrinsics", {})
                    # If flip_video is False, video in MCAP has raw sensor orientation (e.g. mp4_rot = 180).
                    # Foxglove camera_view applies "rotation": 180, so annotations must map to raw coordinates.
                    # If flip_video is True, video in MCAP was flipped upright, so effective annotation rotation is 0.
                    effective_annot_rot = 0 if flip_video else mp4_rot
                    img_w = int(v_data.get("image_width", 0)) or int(v_extrinsics.get("cx", 640) * 2) or 1280
                    img_h = int(v_data.get("image_height", 0)) or int(v_extrinsics.get("cy", 360) * 2) or 720
                    v_traj_tracker = TrajectoryTracker(max_age_seconds=15.0, min_interval_seconds=0.10)

                    for v_idx, v_f in enumerate(v_frames):
                        if "timestamp_utc_ns" in v_f and v_f["timestamp_utc_ns"] > 1e16:
                            v_utc = int(v_f["timestamp_utc_ns"])
                        elif "timestamp_ns" in v_f and v_f["timestamp_ns"] > 1e16:
                            v_utc = int(v_f["timestamp_ns"])
                        else:
                            v_utc = int(v_f.get("timestamp_ns", 0)) + time_offset_ns

                        v_tracks = v_f.get("tracks", [])
                        v_traj_history = v_traj_tracker.update(v_utc, v_tracks)

                        # 1. 3D Scene Update
                        su_m = McapSceneWriter.create_scene_update(v_utc, v_tracks)
                        writer.write_message("/vision/geo_tracks", su_m, log_time=v_utc)
                        count_msg("/vision/geo_tracks")

                        # 2. 2D Image Annotations
                        ia_m = McapSceneWriter.create_image_annotations(
                            timestamp_ns=v_utc,
                            tracks=v_tracks,
                            image_width=img_w,
                            image_height=img_h,
                            video_rotation_deg=effective_annot_rot,
                        )
                        writer.write_message("/vision/2d_boxes", ia_m, log_time=v_utc)
                        count_msg("/vision/2d_boxes")

                        # 3. 3D Trajectory History
                        tu_m = McapSceneWriter.create_trajectories_update(v_utc, v_traj_history)
                        writer.write_message("/vision/trajectories", tu_m, log_time=v_utc)
                        count_msg("/vision/trajectories")

                        # 4. Camera Frustum (every 10 frames)
                        if v_idx % 10 == 0:
                            fu_m = McapSceneWriter.create_camera_frustum_update(v_utc)
                            writer.write_message("/vision/camera_frustum", fu_m, log_time=v_utc)
                            count_msg("/vision/camera_frustum")

                        # 5. Diagnostics & State Matrix Telemetry
                        v_spd = float(v_f.get("ego_speed_mps", 0.0))
                        v_yr = float(v_f.get("ego_yaw_rate_radps", 0.0))
                        diag_payload = McapSceneWriter.create_diagnostics_message(
                            timestamp_ns=v_utc,
                            frame_idx=v_f.get("frame_index", v_idx),
                            tracks=v_tracks,
                            ego_speed_mps=v_spd,
                            ego_yaw_rate_can_radps=v_yr,
                            ego_yaw_rate_smoothed_radps=-v_yr,
                            turning_model_active=abs(v_yr) > 0.015,
                            deadband_scale=1.0,
                        )
                        writer._writer.add_message(
                            channel_id=v_diag_chan,
                            log_time=v_utc,
                            data=json.dumps(diag_payload).encode("utf-8"),
                            publish_time=v_utc
                        )
                        count_msg("/vision/diagnostics")
                except Exception as e:
                    print(f"[-] Vision tracks ingestion error ({e}). Skipping vision topics.")

            # 6.6. Ingest CANedge2 MDF4 Telemetry Topics (Modular tools/CAN_Processing/)
            active_can_bundle = can_bundle
            can_dir = os.path.join(session_dir, "can")
            if has_can_step:
                try:
                    from tools.CAN_Processing.pipeline import (
                        format_can_prep_progress,
                        prepare_can_bundle,
                        write_can_bundle_to_mcap,
                    )

                    can_frac_lo = 0.58 if has_vid_step else 0.40
                    can_frac_hi = 0.95
                    prep_frac_hi = can_frac_lo + (can_frac_hi - can_frac_lo) * 0.25 if can_bundle is None else can_frac_lo
                    prep_pct_lo, prep_pct_hi = _mcap_pct(can_frac_lo), _mcap_pct(prep_frac_hi)

                    def _emit_can_prep_progress(ev):
                        payload = format_can_prep_progress(ev, prep_pct_lo, prep_pct_hi)
                        print(f"[PROGRESS] {json.dumps(payload)}", flush=True)

                    def _emit_can_write_progress(ev):
                        phase = ev.get("phase", "")
                        cur = ev.get("current", 0)
                        tot = ev.get("total", 0)
                        rate = ev.get("rate", 0.0)
                        eta_s = ev.get("eta_s", 0.0)
                        if phase == "prepare_topics":
                            pct = _mcap_pct(prep_frac_hi)
                            print(f"[PROGRESS] {json.dumps({'step': 'can_write', 'desc': 'Preparing CAN Protobuf Topics...', 'pct': pct})}", flush=True)
                            return
                        frac_w = (cur / max(tot, 1)) if tot > 0 else 0.0
                        pct = _mcap_pct(prep_frac_hi + frac_w * (can_frac_hi - prep_frac_hi))
                        print(f"[PROGRESS] {json.dumps({'step': 'can_write', 'desc': 'Ingesting CAN Protobuf Telemetry', 'current': cur, 'total': tot, 'pct': pct, 'fps': round(rate, 1), 'unit': 'msg/s', 'eta_s': round(eta_s, 1)})}", flush=True)

                    active_can_bundle = can_bundle
                    if active_can_bundle is None:
                        print(f"    - Processing CANedge2 MF4 Logs (30-60s rolling align): {can_dir}")
                        print(f"[PROGRESS] {json.dumps({'step': 'can_prepare', 'desc': 'Loading CANedge2 MF4 Logs...', 'pct': _mcap_pct(can_frac_lo)})}", flush=True)
                        active_can_bundle = prepare_can_bundle(
                            session_dir=session_dir,
                            time_offset_ns=time_offset_ns,
                            config_path=can_config,
                            can_mode=can_mode,
                            strict_can=strict_can,
                            progress_cb=_emit_can_prep_progress,
                        )

                    comp = active_can_bundle.completeness
                    align = active_can_bundle.alignment
                    print(
                        f"      [CAN] Tier={align.primary_tier} | Chunks={comp.chunk_count} "
                        f"| Coverage={comp.coverage_pct:.1f}% ({comp.status}) "
                        f"| Offset={align.global_median_offset_sec:+.3f}s | Drift={align.estimated_drift_ppm:+.1f}ppm"
                    )
                    for w in comp.warnings:
                        print(f"      [WARN] CAN Audit: {w}")

                    written_can = write_can_bundle_to_mcap(
                        writer=writer,
                        bundle=active_can_bundle,
                        count_msg=count_msg,
                        start_wall_ms=start_wall_ms,
                        progress_cb=_emit_can_write_progress,
                    )
                    print(f"      [+] Ingested {written_can:,} CAN Protobuf messages into MCAP.")
                except Exception as e:
                    if strict_can:
                        raise
                    print(f"    [!] CAN ingestion skipped/warned ({e}).")

            # 6.7 Plan #135: Single-Pass Custom Radar Perception Injection (Live Sidecar + Fast C++17 DOGMa)
            if custom_tracker != "off" and os.path.isfile(radar_bin):
                try:
                    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                    if repo_root not in sys.path:
                        sys.path.insert(0, repo_root)
                    from tools.radar_perception_core.mcap_writers import inject_custom_perception_into_mcap

                    def _emit_custom_prog(cur_f, tot_f):
                        frac = cur_f / max(tot_f, 1)
                        print(
                            f"[PROGRESS] {json.dumps({'step': 'custom_tracker', 'desc': f'Custom C++17 Tracker ({cur_f:,}/{tot_f:,})', 'current': cur_f, 'total': tot_f, 'pct': _mcap_pct(0.88 + 0.08 * frac)})}",
                            flush=True,
                        )

                    inject_custom_perception_into_mcap(
                        writer=writer,
                        session_dir=session_dir,
                        time_offset_ns=time_offset_ns,
                        count_msg=count_msg,
                        mode=custom_tracker,
                        backend=custom_backend,
                        grid_stride=custom_grid_stride,
                        can_bundle=active_can_bundle,
                        progress_cb=_emit_custom_prog,
                    )
                except Exception as e:
                    print(f"    [!] Custom Radar Perception injection skipped/warned ({e}).")

            # 7. Add Native MCAP Attachments
            if os.path.isfile(meta_path):
                with open(meta_path, "rb") as mf:
                    writer._writer.add_attachment(
                        create_time=start_wall_ms * 1_000_000,
                        log_time=start_wall_ms * 1_000_000,
                        name="session_metadata.json",
                        media_type="application/json",
                        data=mf.read()
                    )
                print("    - Embedded attachment: session_metadata.json")

            if calib_file and os.path.isfile(calib_file):
                with open(calib_file, "rb") as cf:
                    writer._writer.add_attachment(
                        create_time=start_wall_ms * 1_000_000,
                        log_time=start_wall_ms * 1_000_000,
                        name="radar_camera_calib.json",
                        media_type="application/json",
                        data=cf.read()
                    )
                print("    - Embedded attachment: radar_camera_calib.json")

            if os.path.isfile(gnss_nmea_path):
                with open(gnss_nmea_path, "rb") as nf:
                    writer._writer.add_attachment(
                        create_time=start_wall_ms * 1_000_000,
                        log_time=start_wall_ms * 1_000_000,
                        name="gnss_raw.nmea",
                        media_type="text/plain",
                        data=nf.read()
                    )
                print("    - Embedded attachment: gnss_raw.nmea")

            # Embed default RoadSense Cockpit Layout (prefers ROADSENSE_Layout_RUSHIL.json, falls back to RoadSense_Cockpit_Layout.json)
            layouts_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "foxglove_layouts")
            preferred_layout = os.path.join(layouts_dir, "ROADSENSE_Layout_RUSHIL.json")
            fallback_layout = os.path.join(layouts_dir, "RoadSense_Cockpit_Layout.json")
            layout_file = preferred_layout if os.path.isfile(preferred_layout) else fallback_layout
            if os.path.isfile(layout_file):
                layout_name = os.path.basename(layout_file)
                with open(layout_file, "rb") as lf:
                    layout_data = lf.read()
                    writer._writer.add_attachment(
                        create_time=start_wall_ms * 1_000_000,
                        log_time=start_wall_ms * 1_000_000,
                        name=layout_name,
                        media_type="application/json",
                        data=layout_data
                    )
                    writer._writer.add_attachment(
                        create_time=start_wall_ms * 1_000_000,
                        log_time=start_wall_ms * 1_000_000,
                        name="foxglove.layout",
                        media_type="application/json",
                        data=layout_data
                    )
                print(f"    - Embedded attachment: {layout_name}")

            # 8. Flush Summary Indexes & Close
            print("[+] Finalizing chunk indexes, summary statistics, and footer...")
            print(f"[PROGRESS] {json.dumps({'step': 'finalize', 'desc': 'Finalizing Chunk Indexes & Compressing...', 'pct': _mcap_pct(0.97)})}", flush=True)
            writer.finish()
    except Exception:
        if os.path.exists(temp_output):
            try:
                os.remove(temp_output)
            except OSError:
                pass
        raise

    # Atomically move temp output to final destination
    if os.path.exists(output_path):
        os.remove(output_path)
    os.rename(temp_output, output_path)

    elapsed = time.time() - t_start
    size_mb = os.path.getsize(output_path) / (1024 * 1024)

    print(f"\n[+] MCAP Conversion Complete! ({elapsed:.2f}s, {size_mb:.2f} MB)")
    print(f"    Summary of Written Channels:")
    for topic, count in sorted(message_counts.items()):
        print(f"      * {topic:<24}: {count:,} messages")
    print(f"    Saved to: {output_path}\n")
    done_pct = 100 if abs(pct_hi - 100.0) < 0.5 else round(pct_hi, 1)
    print(f"[PROGRESS] {json.dumps({'step': 'done', 'desc': f'MCAP Created: {session_name}.mcap ({size_mb:.1f} MB)', 'pct': done_pct})}", flush=True)
    return output_path


def main():
    parser = argparse.ArgumentParser(description="Convert RoadSense recording sessions to Foxglove MCAP format.")
    parser.add_argument("session_dir", help="Path to recording session directory (e.g. logs/session_20260922_120145)")
    parser.add_argument("--output", "-o", help="Optional output .mcap file path")
    parser.add_argument("--no-video", action="store_true", help="Exclude video stream for ultra-compact MCAP")
    parser.add_argument("--flip-video", action="store_true", help="Physically rotate video 180° during conversion so raw stream is upright everywhere")
    parser.add_argument("--hwaccel", choices=["auto", "nvenc", "cpu"], default="auto", help="Hardware acceleration mode for video re-encoding (default: auto)")
    parser.add_argument("--urdf-root", default="velodyne_frame", help="Root frame ID of vehicle URDF to bridge to base_link (default: velodyne_frame)")
    parser.add_argument("--urdf-x", type=float, default=-1.40, help="X translation in meters from base_link (radar bonnet) to URDF root (default: -1.40)")
    parser.add_argument("--urdf-y", type=float, default=0.00, help="Y translation in meters from base_link to URDF root (default: 0.00)")
    parser.add_argument("--urdf-z", type=float, default=0.00, help="Z translation in meters from base_link to URDF root (default: 0.00)")
    parser.add_argument("--vision-json", default=None, help="Optional path to pre-computed vision_tracks.json (auto-discovered if omitted)")
    parser.add_argument("--can-config", default=None, help="Optional path to can_mcap_config.json")
    parser.add_argument("--can-mode", choices=["all", "whitelist"], default=None, help="Override CAN message ingest mode (default from config)")
    parser.add_argument("--strict-can", action="store_true", help="Abort conversion if CAN completeness/continuity audit finds gaps")
    parser.add_argument("--skip-can", action="store_true", help="Skip CANedge2 .MF4 ingestion")
    parser.add_argument(
        "--custom-tracker",
        choices=["auto", "recompute", "live-only", "off"],
        default="auto",
        help="Custom C++17 Radar Perception mode: auto (live sidecar + fast PC DOGMa), recompute, live-only, or off (default: auto)",
    )
    parser.add_argument(
        "--custom-backend",
        choices=["auto", "native", "python"],
        default="auto",
        help="Backend for PC custom tracker pass (default: auto -> C++17 DLL if built)",
    )
    parser.add_argument(
        "--custom-grid-stride",
        type=int,
        default=2,
        help="Emit /radar/custom_occupancy_grid every N frames (default: 2 = 10 Hz; 0 = tracks only)",
    )

    args = parser.parse_args()
    if not os.path.isdir(args.session_dir):
        print(f"[-] Session directory not found: {args.session_dir}")
        sys.exit(1)

    convert_session_to_mcap(
        session_dir=args.session_dir,
        output_path=args.output,
        include_video=not args.no_video,
        flip_video=args.flip_video,
        hwaccel=args.hwaccel,
        urdf_root=args.urdf_root,
        urdf_x=args.urdf_x,
        urdf_y=args.urdf_y,
        urdf_z=args.urdf_z,
        vision_json=args.vision_json,
        can_config=args.can_config,
        can_mode=args.can_mode,
        strict_can=args.strict_can,
        skip_can=args.skip_can,
        custom_tracker=args.custom_tracker,
        custom_backend=args.custom_backend,
        custom_grid_stride=args.custom_grid_stride,
    )


if __name__ == "__main__":
    main()
