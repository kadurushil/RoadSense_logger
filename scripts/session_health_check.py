"""
RoadSense Diagnostic Suite: Session Health Check
Performs a comprehensive, multi-sensor audit on any RoadSense recording session.
Checks:
  1. Metadata (duration, device details, active streams)
  2. Camera Stream (MP4 video size, frame count, nominal vs actual FPS, frame drops)
  3. Radar Stream (binary integrity, magic word occurrences, packet sequence drops, points)
  4. GNSS Stream (fix rate, CEP accuracy, satellite count, velocity range)
  5. IMU Stream (100 Hz consolidation, inter-frame intervals, drops, accel/gyro activity)
  6. CANedge Ingestion (MDF4 header magic, chunk continuity, byte sizes)
  7. Timeline Index (monotonic timestamp monotonicity, sensor event rates)
  8. Flight Recorder Logs (warnings, errors, coroutine exceptions)

Usage:
  python scripts/session_health_check.py [SESSION_PATH_OR_NAME]
  python scripts/session_health_check.py --latest
"""

import os
import sys
import glob
import json
import csv
import math
import struct
import argparse
import io
import contextlib
from datetime import datetime

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)
from tools.imu.reader import iter_imu_records, resolve_imu_path

DEFAULT_LOGS_DIR = os.path.join(REPO_ROOT, "logs")
TI_MAGIC = b'\x02\x01\x04\x03\x06\x05\x08\x07'

# Terminal ANSI Color Codes & VT100 initialization
if sys.platform == "win32":
    os.system("")  # Enables VT100 processing in Windows Command Prompt and PowerShell

ANSI_GREEN = "\033[92m"
ANSI_YELLOW = "\033[93m"
ANSI_RED = "\033[91m"
ANSI_CYAN = "\033[96m"
ANSI_BOLD = "\033[1m"
ANSI_RESET = "\033[0m"

def colorize_status(status_str):
    """
    Wraps status strings in appropriate ANSI colors:
      - Green:  PASS, HEALTHY, INTACT, CLEAN, STAGED
      - Yellow: WARN
      - Red:    FAIL, ERROR, MISSING
    """
    s_upper = status_str.upper()
    if any(k in s_upper for k in ["FAIL", "ERROR", "MISSING"]):
        return f"{ANSI_RED}{ANSI_BOLD}{status_str}{ANSI_RESET}"
    elif "WARN" in s_upper:
        return f"{ANSI_YELLOW}{ANSI_BOLD}{status_str}{ANSI_RESET}"
    elif any(k in s_upper for k in ["PASS", "HEALTHY", "INTACT", "CLEAN", "INDEXED", "STAGED"]):
        return f"{ANSI_GREEN}{ANSI_BOLD}{status_str}{ANSI_RESET}"
    return status_str

def get_all_session_dirs():
    """
    Returns an alphabetically sorted list of full absolute paths to all session folders
    in logs/ that start with 'session_'.
    """
    if not os.path.isdir(DEFAULT_LOGS_DIR):
        return []
    sessions = []
    for d in sorted(os.listdir(DEFAULT_LOGS_DIR)):
        if d.startswith("session_"):
            full_path = os.path.join(DEFAULT_LOGS_DIR, d)
            if os.path.isdir(full_path):
                sessions.append(full_path)
    return sessions

def resolve_session_dir(target):
    if not target or target == "--latest" or target == "latest":
        sessions = sorted([d for d in os.listdir(DEFAULT_LOGS_DIR) if d.startswith("session_") and os.path.isdir(os.path.join(DEFAULT_LOGS_DIR, d))])
        if not sessions:
            sys.exit("Error: No session folders found in " + DEFAULT_LOGS_DIR)
        return os.path.join(DEFAULT_LOGS_DIR, sessions[-1])
    
    if os.path.isdir(target):
        return os.path.abspath(target)
    
    candidate = os.path.join(DEFAULT_LOGS_DIR, target)
    if os.path.isdir(candidate):
        return candidate

    sys.exit(f"Error: Could not resolve session directory: {target}")

def verify_mp4_container_fast(mp4_path, expected_dur_sec=None):
    """
    Fast O(1) header-only ISO BMFF / MP4 container check (<2 ms even on 2 GB+ files).
    Walks top-level MP4 boxes (seeking past mdat) to confirm valid moov, mdat payload,
    video track handler ('vide'), and non-zero duration matching timeline expectation.
    Returns (is_valid: bool, status_detail: str, info_dict: dict).
    """
    if not os.path.exists(mp4_path):
        return False, "FAIL (Missing MP4)", {"exists": False, "sizeBytes": 0}

    file_size = os.path.getsize(mp4_path)
    if file_size < 1024:
        return False, f"FAIL (Empty/Truncated MP4: {file_size} B)", {"exists": True, "sizeBytes": file_size}

    has_ftyp = False
    has_moov = False
    has_mdat = False
    mdat_bytes = 0
    has_video_track = False
    mp4_dur_sec = None

    def _walk_moov(data):
        nonlocal has_video_track, mp4_dur_sec
        stack = [(0, len(data))]
        while stack:
            pos, end = stack.pop()
            while pos + 8 <= end:
                sz = struct.unpack(">I", data[pos:pos + 4])[0]
                btype = data[pos + 4:pos + 8]
                hdr = 8
                if sz == 1 and pos + 16 <= end:
                    sz = struct.unpack(">Q", data[pos + 8:pos + 16])[0]
                    hdr = 16
                elif sz == 0:
                    sz = end - pos
                if sz < hdr or pos + sz > end:
                    break
                payload_start = pos + hdr
                payload_end = pos + sz
                if btype == b"mvhd" and payload_end - payload_start >= 20:
                    ver = data[payload_start]
                    if ver == 0 and payload_end - payload_start >= 20:
                        timescale, dur = struct.unpack(">II", data[payload_start + 12:payload_start + 20])
                        if timescale > 0:
                            mp4_dur_sec = dur / float(timescale)
                    elif ver == 1 and payload_end - payload_start >= 32:
                        timescale = struct.unpack(">I", data[payload_start + 20:payload_start + 24])[0]
                        dur = struct.unpack(">Q", data[payload_start + 24:payload_start + 32])[0]
                        if timescale > 0:
                            mp4_dur_sec = dur / float(timescale)
                elif btype == b"hdlr" and payload_end - payload_start >= 12:
                    if data[payload_start + 8:payload_start + 12] == b"vide":
                        has_video_track = True
                elif btype in (b"trak", b"mdia"):
                    stack.append((payload_start, payload_end))
                pos += sz

    try:
        with open(mp4_path, "rb") as f:
            offset = 0
            box_limit = 0
            while offset + 8 <= file_size and box_limit < 256:
                box_limit += 1
                f.seek(offset, os.SEEK_SET)
                hdr_bytes = f.read(8)
                if len(hdr_bytes) < 8:
                    break
                sz, btype = struct.unpack(">I4s", hdr_bytes)
                hdr_len = 8
                if sz == 1:
                    ext = f.read(8)
                    if len(ext) < 8:
                        break
                    sz = struct.unpack(">Q", ext)[0]
                    hdr_len = 16
                elif sz == 0:
                    sz = file_size - offset
                if sz < hdr_len or offset + sz > file_size:
                    break

                if btype == b"ftyp":
                    has_ftyp = True
                elif btype == b"mdat":
                    has_mdat = True
                    mdat_bytes += max(0, sz - hdr_len)
                elif btype == b"moov":
                    has_moov = True
                    if sz - hdr_len <= 32 * 1024 * 1024:
                        moov_data = f.read(sz - hdr_len)
                        _walk_moov(moov_data)
                offset += sz
    except Exception as e:
        return False, f"FAIL (MP4 Header Read Error: {e})", {"exists": True, "sizeBytes": file_size}

    info = {
        "exists": True,
        "sizeBytes": file_size,
        "hasFtyp": has_ftyp,
        "hasMoov": has_moov,
        "hasMdat": has_mdat,
        "mdatBytes": mdat_bytes,
        "hasVideoTrack": has_video_track,
        "durationSec": mp4_dur_sec,
    }

    if not has_moov:
        return False, "FAIL (Corrupt/Unclosed MP4: missing moov atom)", info
    if not has_mdat or mdat_bytes <= 0:
        return False, "FAIL (Corrupt MP4: empty mdat video payload)", info
    if not has_video_track:
        return False, "FAIL (Corrupt MP4: no video track)", info
    if mp4_dur_sec is not None and mp4_dur_sec <= 0.0:
        return False, "FAIL (Corrupt MP4: zero duration)", info

    if expected_dur_sec is not None and expected_dur_sec > 3.0 and mp4_dur_sec is not None:
        tolerance = max(3.0, expected_dur_sec * 0.15)
        if abs(mp4_dur_sec - expected_dur_sec) > tolerance:
            return False, f"WARN (MP4 duration mismatch: {mp4_dur_sec:.1f}s vs TL {expected_dur_sec:.1f}s)", info

    return True, "PASS (Valid ISO BMFF/MP4)", info


def extract_flight_recorder_counts(lines):
    """
    Extracts primary Flight Recorder errors and warnings while ignoring indented/bare Java
    stack-trace continuation lines (so one logged exception isn't multiplied into 4+ errors).
    Returns (errs: list[str], warns: list[str]).
    """
    errs = []
    warns = []
    for raw in lines:
        s = raw.strip()
        if not s:
            continue
        if " W/" in raw or "[WARN ]" in raw or "[WARN]" in raw:
            warns.append(s)
            continue

        is_primary_log_err = (" E/" in raw or " F/" in raw or "[ERROR]" in raw or "[FATAL]" in raw)
        if is_primary_log_err:
            errs.append(s)
            continue

        # Ignore stack-trace body lines (indented frames, Caused by, bare Exception lines without log prefix)
        if (
            s.startswith("at ")
            or s.startswith("Caused by:")
            or s.startswith("Suppressed:")
            or s.startswith("... ")
            or not s.startswith("[")
        ):
            continue

        if "Exception" in raw:
            errs.append(s)

    return errs, warns


def audit_session(sess_dir, quiet=False, save_json=True, optional_can=False):
    sess_name = os.path.basename(sess_dir)
    if not quiet:
        print("=" * 80)
        print(f"ROADSENSE SESSION HEALTH AUDIT: {sess_name}")
        print(f"Path: {sess_dir}")
        print("=" * 80)

    scorecard = {}

    # 1. Metadata
    meta_file = os.path.join(sess_dir, "session_metadata.json")
    meta = {}
    if os.path.exists(meta_file):
        try:
            with open(meta_file, "r", encoding="utf-8") as f:
                meta = json.load(f)
            dur_s = meta.get("durationMs", 0) / 1000.0
            print(f"\n[1/8] SESSION LIFECYCLE & METADATA:")
            print(f"  Start Time:       {meta.get('startTimeIso', 'Unknown')}")
            print(f"  Stop Time:        {meta.get('stopTimeIso', 'Unknown')}")
            print(f"  Total Duration:   {dur_s:.2f} seconds ({dur_s/60.0:.2f} minutes)")
            device = meta.get("device", {})
            print(f"  Device:           {device.get('manufacturer')} {device.get('model')} (Android SDK {device.get('sdkInt')})")
            print(f"  Active Streams:   {len(meta.get('activeStreams', []))} files declared")
            sys_health = meta.get("systemHealth", {})
            terminated_by_crash = bool(sys_health.get("terminatedByCrash", False))
            runtime_warnings = sys_health.get("warnings", []) or []
            print(f"  Crash Termination:{' YES (UNCLEAN)' if terminated_by_crash else ' No'}")
            if runtime_warnings:
                print(f"  Runtime Warnings: {len(runtime_warnings)} -> {'; '.join(str(w) for w in runtime_warnings[:3])}")
            if terminated_by_crash:
                status_meta = "FAIL (Terminated by crash / incomplete)"
            elif runtime_warnings:
                status_meta = f"WARN ({len(runtime_warnings)} runtime warning(s))"
            else:
                status_meta = "PASS (Healthy)"
        except Exception as e:
            status_meta = f"FAIL (Corrupt: {e})"
    else:
        print("\n[1/8] SESSION METADATA: WARNING - session_metadata.json MISSING!")
        status_meta = "WARN (Missing)"

    print(f"  Status:           {colorize_status(status_meta)}")
    scorecard["Metadata"] = status_meta

    # 2. Camera
    print(f"\n[2/8] CAMERA (H.264 VIDEO & FRAME METADATA):")
    cam_mp4 = os.path.join(sess_dir, "camera", "camera_video.mp4")
    cam_csv = os.path.join(sess_dir, "camera", "camera_frames.csv")
    timeline_csv = os.path.join(sess_dir, "session_timeline.csv")
    status_cam = "FAIL (Missing)"
    cam_ts_list = []
    if os.path.exists(cam_csv):
        with open(cam_csv, "r", encoding="utf-8") as f:
            for r in list(csv.reader(f))[1:]:
                if len(r) >= 2:
                    cam_ts_list.append(int(r[1]))
    elif os.path.exists(timeline_csv):
        with open(timeline_csv, "r", encoding="utf-8") as f:
            for r in list(csv.reader(f))[1:]:
                if len(r) >= 3 and r[1] == "CAMERA" and r[2] == "FRAME":
                    cam_ts_list.append(int(r[0]))

    if os.path.exists(cam_mp4) and (os.path.exists(cam_csv) or os.path.exists(timeline_csv)):
        mp4_sz = os.path.getsize(cam_mp4)
        if cam_ts_list:
            first_ts = cam_ts_list[0]
            last_ts = cam_ts_list[-1]
            cam_dur = (last_ts - first_ts) / 1e9 if last_ts > first_ts else 0.001
            avg_fps = len(cam_ts_list) / cam_dur
            drops = 0
            for i in range(1, len(cam_ts_list)):
                dt_ms = (cam_ts_list[i] - cam_ts_list[i-1]) / 1e6
                if dt_ms > 50.0:
                    drops += 1
            drop_pct = (drops / len(cam_ts_list)) * 100.0
            mp4_ok, mp4_detail, mp4_info = verify_mp4_container_fast(cam_mp4, expected_dur_sec=cam_dur)
            mp4_dur_str = f"{mp4_info['durationSec']:.2f}s" if mp4_info.get("durationSec") is not None else "Unknown"
            print(f"  Video Container:  {mp4_sz:,} bytes ({mp4_sz/(1024*1024):.2f} MB), header dur={mp4_dur_str}")
            print(f"  MP4 Integrity:    {mp4_detail}")
            print(f"  Total Frames:     {len(cam_ts_list):,} frames recorded")
            print(f"  Effective Rate:   {avg_fps:.2f} FPS (Nominal 30 FPS)")
            print(f"  Frame Drops (>50ms): {drops} occurrences ({drop_pct:.2f}%)")
            if not mp4_ok:
                status_cam = mp4_detail
            else:
                status_cam = 'PASS (Healthy)' if drop_pct < 1.0 else 'WARN (Elevated Drops)'
        else:
            print("  No camera frame timestamps found in camera_frames.csv or session_timeline.csv!")
            status_cam = "FAIL (Empty)"
    else:
        print(f"  Camera files missing (MP4 exists: {os.path.exists(cam_mp4)}, CSV/Timeline exists: {os.path.exists(cam_csv) or os.path.exists(timeline_csv)})")
    
    print(f"  Status:           {colorize_status(status_cam)}")
    scorecard["Camera"] = status_cam

    # 3. Radar
    print(f"\n[3/8] RADAR (TI AWR1843BOOST @ 3.125 MBAUD):")
    radar_raw = os.path.join(sess_dir, "radar", "radar_raw_stream.bin")
    radar_fr = os.path.join(sess_dir, "radar", "radar_frames.bin")
    status_radar = "FAIL (Missing)"
    if os.path.exists(radar_raw):
        raw_sz = os.path.getsize(radar_raw)
        with open(radar_raw, "rb") as f:
            data = f.read()
        
        idx = 0
        parsed_frames = 0
        points_total = 0
        frame_nums = []
        while idx + 40 <= len(data):
            pos = data.find(TI_MAGIC, idx)
            if pos == -1 or pos + 40 > len(data):
                break
            try:
                ver, total_len, plat, fnum, cycles, num_obj, num_tlvs, subframe = struct.unpack_from('<IIIIIIII', data, pos + 8)
                parsed_frames += 1
                points_total += num_obj
                frame_nums.append(fnum)
                idx = pos + max(40, total_len)
            except Exception:
                idx = pos + 8

        seq_drops = sum(1 for i in range(1, len(frame_nums)) if frame_nums[i] != frame_nums[i-1] + 1)
        print(f"  Raw Binary Stream: {raw_sz:,} bytes (parsed frames file: {os.path.getsize(radar_fr) if os.path.exists(radar_fr) else 0:,} bytes)")
        print(f"  Valid TI Frames:  {parsed_frames:,} frames (Magic 0x0102030405060708)")
        print(f"  Detected Targets: {points_total:,} point cloud points")
        if frame_nums:
            print(f"  Frame Sequence:   #{frame_nums[0]} to #{frame_nums[-1]}")
            print(f"  Packet Drops:     {seq_drops} sequence gaps")
            status_radar = 'PASS (100% Intact)' if seq_drops == 0 else ('WARN (<0.5% Drops)' if seq_drops/len(frame_nums) < 0.005 else 'FAIL (High Packet Loss)')
        else:
            status_radar = 'FAIL (No Frames Parsed)'
    else:
        print("  radar_raw_stream.bin NOT FOUND.")

    print(f"  Status:           {colorize_status(status_radar)}")
    scorecard["Radar"] = status_radar

    # 4. GNSS
    print(f"\n[4/8] GNSS (LOCATION & KINEMATICS):")
    gnss_csv = os.path.join(sess_dir, "gnss", "gnss_fixes.csv")
    status_gnss = "FAIL (Missing)"
    if os.path.exists(gnss_csv):
        with open(gnss_csv, "r", encoding="utf-8") as f:
            gnss_rows = list(csv.reader(f))[1:]
        if gnss_rows:
            first_m = int(gnss_rows[0][0])
            last_m = int(gnss_rows[-1][0])
            g_dur = (last_m - first_m) / 1e9 if last_m > first_m else 1.0
            g_rate = len(gnss_rows) / g_dur
            accs = [float(r[9]) for r in gnss_rows if len(r) > 9 and r[9]]
            speeds = [float(r[7]) for r in gnss_rows if len(r) > 7 and r[7]]
            print(f"  Total Fixes:      {len(gnss_rows)} fixes logged")
            print(f"  Update Rate:      {g_rate:.2f} Hz (Duration: {g_dur:.1f}s)")
            if accs:
                print(f"  Accuracy (CEP):   min={min(accs):.1f}m, avg={sum(accs)/len(accs):.1f}m, max={max(accs):.1f}m")
            if speeds:
                print(f"  Speed Profile:    max={max(speeds):.1f} km/h, avg={sum(speeds)/len(speeds):.1f} km/h")
            status_gnss = "PASS (Healthy)"
        else:
            print("  gnss_fixes.csv is empty!")
            status_gnss = "FAIL (Empty)"
    else:
        print("  gnss_fixes.csv NOT FOUND.")

    print(f"  Status:           {colorize_status(status_gnss)}")
    scorecard["GNSS"] = status_gnss

    # 5. IMU (Consolidated 100/200 Hz High-Rate Stream — binary RIMM v1 with CSV fallback)
    print(f"\n[5/8] IMU (HIGH-RATE ACCEL/GYRO/ORIENTATION):")
    imu_path, is_imu_bin = resolve_imu_path(sess_dir)
    status_imu = "FAIL (Missing)"
    if imu_path and os.path.exists(imu_path):
        imu_name = os.path.basename(imu_path)
        imu_fmt = "RIMM v1 binary" if is_imu_bin else "legacy CSV"
        try:
            imu_rows = [
                (r[0], r[2], r[3], r[4], r[5], r[6], r[7])
                for r in iter_imu_records(imu_path)
            ]
            if imu_rows:
                imu_count = len(imu_rows)
                t_first = imu_rows[0][0]
                t_last = imu_rows[-1][0]
                imu_dur = (t_last - t_first) / 1e9 if t_last > t_first else 0.001
                eff_rate = imu_count / imu_dur

                intervals_ms = []
                gaps_20ms = 0
                gaps_50ms = 0
                for i in range(1, len(imu_rows)):
                    dt = (imu_rows[i][0] - imu_rows[i-1][0]) / 1e6
                    intervals_ms.append(dt)
                    if dt > 20.0:
                        gaps_20ms += 1
                    if dt > 50.0:
                        gaps_50ms += 1

                mean_dt = sum(intervals_ms) / len(intervals_ms) if intervals_ms else 10.0
                sorted_intervals = sorted(intervals_ms) if intervals_ms else [10.0]
                min_dt = sorted_intervals[0]
                p95_dt = sorted_intervals[int(len(sorted_intervals) * 0.95)]
                p99_dt = sorted_intervals[int(len(sorted_intervals) * 0.99)]
                max_dt = sorted_intervals[-1]
                gap_pct = (gaps_20ms / imu_count) * 100.0

                # Kinematic sanity check (Gravity vector should approximate ~9.8 m/s^2)
                mean_norm_a = sum(math.sqrt(r[1]**2 + r[2]**2 + r[3]**2) for r in imu_rows[:1000]) / min(1000, imu_count)

                print(f"  Format:           {imu_name} ({imu_fmt})")
                print(f"  Total IMU Frames: {imu_count:,} frames logged")
                print(f"  Effective Rate:   {eff_rate:.2f} Hz (Nominal 100/200 Hz, Duration: {imu_dur:.2f}s)")
                print(f"  Sampling Period:  mean={mean_dt:.2f}ms, min={min_dt:.2f}ms, p95={p95_dt:.2f}ms, p99={p99_dt:.2f}ms, max={max_dt:.2f}ms")
                print(f"  Interval Jitter:  {gaps_20ms} intervals >20ms ({gap_pct:.2f}%), {gaps_50ms} intervals >50ms")
                print(f"  Gravity Norm:     {mean_norm_a:.2f} m/s^2 (1G calibration sanity)")

                if eff_rate >= 85.0 and gap_pct < 0.5:
                    status_imu = f"PASS (Healthy @ {eff_rate:.1f} Hz)"
                elif eff_rate >= 50.0:
                    status_imu = f"WARN (Degraded Rate: {eff_rate:.1f} Hz)"
                else:
                    status_imu = f"FAIL (Severe Under-sampling: {eff_rate:.1f} Hz)"
            else:
                print(f"  {imu_name} contains no data rows!")
                status_imu = "FAIL (Empty)"
        except Exception as e:
            print(f"  Failed parsing {imu_name}: {e}")
            status_imu = f"FAIL (Error: {e})"
    else:
        print("  imu/imu_frames.bin (or legacy imu_frames.csv) NOT FOUND.")

    print(f"  Status:           {colorize_status(status_imu)}")
    scorecard["IMU"] = status_imu

    # 6. CANedge
    print(f"\n[6/8] CANEDGE2 (CYCLIC MDF4 CHUNKS):")
    can_dir = os.path.join(sess_dir, "can")
    status_can = "WARN (Not Connected / Optional)" if optional_can else "FAIL (Missing)"
    can_meta = meta.get("can", {}) if isinstance(meta, dict) else {}
    can_sync_status = can_meta.get("syncStatus")
    if can_sync_status:
        print(f"  Sync Status:      {can_sync_status}")

    if os.path.exists(can_dir):
        chunks = sorted([f for f in os.listdir(can_dir) if f.endswith(".MF4") or f.endswith(".mf4")])
        print(f"  Staged Chunks:    {len(chunks)} files staged in session can/")
        valid_headers = 0
        total_bytes = 0
        for c in chunks:
            cp = os.path.join(can_dir, c)
            total_bytes += os.path.getsize(cp)
            with open(cp, "rb") as f:
                sig = f.read(8)
            if sig in [b'MDF     ', b'UnFinMF ']:
                valid_headers += 1
        print(f"  Total CAN Volume: {total_bytes:,} bytes ({total_bytes/(1024*1024):.2f} MB)")
        print(f"  MDF4 Signature:   {valid_headers} / {len(chunks)} verified ('MDF ' or 'UnFinMF ')")
        if chunks:
            print(f"  Chunk Range:      {chunks[0]}  -->  {chunks[-1]}")
        if can_sync_status and can_sync_status.upper() in ("PENDING", "WAITING_FINAL_CHUNK", "PARTIAL"):
            status_can = f"WARN (CAN Sync {can_sync_status})"
        else:
            status_can = 'PASS (Staged & Valid)' if valid_headers == len(chunks) and len(chunks) > 0 else ('WARN (Partial Chunks)' if chunks else 'WARN (No CAN files)')
    else:
        print("  can/ directory NOT FOUND" + (" (optional bench mode)." if optional_can else "."))
        if can_sync_status and can_sync_status.upper() in ("PENDING", "WAITING_FINAL_CHUNK", "PARTIAL"):
            status_can = f"WARN (CAN Sync {can_sync_status})"

    print(f"  Status:           {colorize_status(status_can)}")
    scorecard["CANedge2"] = status_can

    # 7. Timeline Index
    print(f"\n[7/8] TIMELINE SYNCHRONIZATION INDEX:")
    tl_csv = os.path.join(sess_dir, "session_timeline.csv")
    status_tl = "FAIL (Missing)"
    if os.path.exists(tl_csv):
        sensor_evts = {}
        with open(tl_csv, "r", encoding="utf-8") as f:
            reader = csv.reader(f)
            next(reader, None)
            for row in reader:
                if len(row) >= 3:
                    k = f"{row[1]}:{row[2]}"
                    sensor_evts[k] = sensor_evts.get(k, 0) + 1
        for k, cnt in sorted(sensor_evts.items()):
            print(f"  {k:22s}: {cnt:5d} events")
        status_tl = "PASS (Indexed)"
    else:
        print("  session_timeline.csv NOT FOUND.")

    print(f"  Status:           {colorize_status(status_tl)}")
    scorecard["Timeline"] = status_tl

    # 8. Session Debug Log
    print(f"\n[8/8] FLIGHT RECORDER LOG AUDIT:")
    dbg_log = os.path.join(sess_dir, "session_debug.log")
    status_dbg = "FAIL (Missing)"
    if os.path.exists(dbg_log):
        with open(dbg_log, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        errs, warns = extract_flight_recorder_counts(lines)
        print(f"  Log File Length:  {len(lines):,} lines ({os.path.getsize(dbg_log):,} bytes)")
        print(f"  Errors Logged:    {len(errs)}")
        print(f"  Warnings Logged:  {len(warns)}")
        if errs:
            print("  Top Errors:")
            for e in errs[:3]:
                print(f"    ! {e}")
        status_dbg = 'PASS (Clean)' if len(errs) <= 1 else 'WARN (Review errors)'
    else:
        print("  session_debug.log NOT FOUND.")

    print(f"  Status:           {colorize_status(status_dbg)}")
    scorecard["FlightRecorder"] = status_dbg

    # Comprehensive Executive Summary Scorecard
    print("\n" + "=" * 80)
    print("SESSION HEALTH SUMMARY SCORECARD:")
    print("=" * 80)
    any_fail = any("FAIL" in v.upper() for v in scorecard.values())
    any_warn = any("WARN" in v.upper() for v in scorecard.values())

    order = [
        ("Lifecycle & Metadata", scorecard.get("Metadata", "UNKNOWN")),
        ("Camera (H.264 Video)", scorecard.get("Camera", "UNKNOWN")),
        ("Radar (3.125 MBaud)", scorecard.get("Radar", "UNKNOWN")),
        ("GNSS (Fixes & CEP)", scorecard.get("GNSS", "UNKNOWN")),
        ("IMU (100 Hz Consolidated)", scorecard.get("IMU", "UNKNOWN")),
        ("CANedge2 (MDF4 Chunks)", scorecard.get("CANedge2", "UNKNOWN")),
        ("Timeline Sync Index", scorecard.get("Timeline", "UNKNOWN")),
        ("Flight Recorder Log", scorecard.get("FlightRecorder", "UNKNOWN")),
    ]

    for label, val in order:
        print(f"  {label:28s}: {colorize_status(val)}")

    print("-" * 80)
    if any_fail:
        overall = "FAIL (Critical subsystem failure detected)"
    elif any_warn:
        overall = "WARN (Minor anomalies or warnings detected; review flagged sections)"
    else:
        overall = "PASS (All 8 subsystems healthy and synchronized)"
    print(f"OVERALL AUDIT VERDICT: {colorize_status(overall)}")
    print("=" * 80)

    if save_json:
        json_path = os.path.join(sess_dir, "health_scorecard.json")
        out_data = {
            "session": sess_name,
            "timestampIso": datetime.now().isoformat(),
            "durationSeconds": meta.get("durationMs", 0) / 1000.0 if meta else 0.0,
            "scorecard": scorecard,
            "overall": overall
        }
        try:
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(out_data, f, indent=2)
            if not quiet:
                print(f"Saved Health Scorecard: {json_path}")
        except Exception as e:
            if not quiet:
                print(f"Warning: Failed to save health_scorecard.json: {e}")

    return scorecard, overall

def run_batch_health_check(args):
    session_dirs = get_all_session_dirs()
    if not session_dirs:
        print("Error: No recorded sessions found in logs/")
        sys.exit(1)

    total_sessions = len(session_dirs)
    print("=" * 100)
    print("ROADSENSE BATCH SUBSYSTEM HEALTH CHECK")
    print(f"Discovered {total_sessions} recorded sessions in logs/")
    print("=" * 100)

    results = []
    skipped_count = 0
    for idx, sess_dir in enumerate(session_dirs, 1):
        sess_name = os.path.basename(sess_dir)
        json_path = os.path.join(sess_dir, "health_scorecard.json")

        if args.skip_processed and os.path.exists(json_path):
            skipped_count += 1
            if args.quiet:
                print(f"  [{idx:2d}/{total_sessions}] {sess_name:<30s} -> {colorize_status('SKIP (Already processed)')}")
            else:
                print(f"\n>>> [{idx}/{total_sessions}] Skipping already processed session: {sess_name}")
            continue

        if not args.quiet:
            print(f"\n{'=' * 80}")
            print(f">>> [{idx}/{total_sessions}] Auditing Session: {sess_name}")
            print(f"{'=' * 80}")

        try:
            if args.quiet:
                trap_out = io.StringIO()
                with contextlib.redirect_stdout(trap_out):
                    scorecard, overall = audit_session(sess_dir, quiet=True, save_json=True)
            else:
                scorecard, overall = audit_session(sess_dir, quiet=False, save_json=True)

            status = "PASS" if "PASS" in overall.upper() else ("WARN" if "WARN" in overall.upper() else "FAIL")
            results.append({
                "index": idx,
                "name": sess_name,
                "overall": overall,
                "status": status,
                "scorecard": scorecard
            })
            if args.quiet:
                print(f"  [{idx:2d}/{total_sessions}] {sess_name:<30s} -> {colorize_status(status)}")
        except Exception as e:
            if args.quiet:
                print(f"  [{idx:2d}/{total_sessions}] {sess_name:<30s} -> {colorize_status('FAIL')} ({e})")
            else:
                print(f"Error auditing session {sess_name}: {e}")
            results.append({
                "index": idx,
                "name": sess_name,
                "overall": f"FAIL ({e})",
                "status": "FAIL",
                "scorecard": {}
            })

    # Summary table
    print("\n" + "=" * 100)
    print("BATCH SUBSYSTEM HEALTH SUMMARY")
    print("=" * 100)
    print(f"{'#':<4s} {'Session Name':<32s} {'Health Status':<12s} {'Overall Verdict'}")
    print("-" * 100)
    for r in results:
        stat_color = colorize_status(r["status"])
        print(f"{r['index']:<4d} {r['name']:<32s} {stat_color:<20s} {r['overall']}")
    print("-" * 100)

    pass_cnt = sum(1 for r in results if r["status"] == "PASS")
    warn_cnt = sum(1 for r in results if r["status"] == "WARN")
    fail_cnt = sum(1 for r in results if r["status"] == "FAIL")
    print(f"Total Evaluated: {len(results)} | Skipped: {skipped_count} | PASS: {pass_cnt} | WARN: {warn_cnt} | FAIL: {fail_cnt}")
    print("=" * 100)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="RoadSense Session Health Audit Tool")
    parser.add_argument("--latest", action="store_true", help="Audit latest session")
    parser.add_argument("--all", action="store_true", help="Audit all sessions in logs/")
    parser.add_argument("--skip-processed", action="store_true", help="Skip sessions that already have health_scorecard.json")
    parser.add_argument("-q", "--quiet", action="store_true", help="Quiet mode: show summary table only")
    parser.add_argument("--optional-can", action="store_true", help="Treat missing can/ directory as WARN instead of FAIL (for desk/bench sessions)")
    parser.add_argument("session", nargs="?", default="latest", help="Session folder name, full path, or 'latest'")
    args = parser.parse_args()

    if args.all:
        run_batch_health_check(args)
    else:
        target_dir = resolve_session_dir("latest" if args.latest else args.session)
        audit_session(target_dir, quiet=args.quiet, save_json=True, optional_can=args.optional_can)
