import json
import os
import struct
import tempfile
import unittest

from mcap.reader import make_reader

from tools.convert_session_to_mcap import (
    ROAD_MAGIC,
    TI_MAGIC,
    convert_session_to_mcap,
)


def _build_synthetic_radar_frame(mono_ns: int, wall_ms: int, frame_num: int) -> bytes:
    """Builds one ROAD-framed TI AWR1843 packet containing TLV 1, 2, 3, 4, and 7."""
    q_fmt = 7  # 1/128 m resolution
    scale = 1 << q_fmt

    # TLV 1: 12B extended point cloud (1 point with cluster_id=5, is_outlier=1)
    tlv1_body = struct.pack("<HH", 1, q_fmt) + struct.pack(
        "<hHhhhBB",
        int(-2.5 * scale), 1024, int(1.0 * scale), int(12.0 * scale), int(0.5 * scale), 5, 1
    )
    tlv1 = struct.pack("<II", 1, len(tlv1_body)) + tlv1_body

    # TLV 2: 16B extended cluster (cid=5, num_pts=9, is_out=1, is_stat=0, is_dead=1)
    tlv2_body = struct.pack("<HH", 1, q_fmt) + struct.pack(
        "<hhhhHHBBBB",
        int(1.0 * scale), int(12.0 * scale), int(1.8 * scale), int(2.4 * scale),
        5, 9, 1, 0, 1, 0
    )
    tlv2 = struct.pack("<II", 2, len(tlv2_body)) + tlv2_body

    # TLV 3: 28B v2.2 EKF track (tid=42, status=3, cid=5, tti=2.5s, risk=2, is_stat=1, ttc_cat=2, conf=88)
    tlv3_body = struct.pack("<HH", 1, q_fmt) + struct.pack(
        "<hhhhhhhHHHhBBBBH",
        int(1.0 * scale), int(12.0 * scale),
        int(0.5 * scale), int(-3.0 * scale),
        int(2.0 * scale), int(0.9 * scale),
        150, 42, 3, 5, 250, 2, 1, 2, 88, 0
    )
    tlv3 = struct.pack("<II", 3, len(tlv3_body)) + tlv3_body

    # TLV 4: 48B Tracker Diagnostics (with ax_dynamics=1.25 and imu_stuck_flag=1)
    tlv4_body = struct.pack(
        "<HBb10fHBB",
        18, 1, 0,
        0.1, 10.5, 10.6, 0.0, 0.2, 0.3, 0.05, -3.5, 3.5, 1.25,
        420, 1, 0
    )
    tlv4 = struct.pack("<II", 4, len(tlv4_body)) + tlv4_body

    # TLV 7: 12B Subsystem Version Info (DSS 1.2.3, MSS 4.5.6, Tracking 7.8.9)
    dss = (1 << 24) | (2 << 16) | (3 << 8)
    mss = (4 << 24) | (5 << 16) | (6 << 8)
    trk = (7 << 24) | (8 << 16) | (9 << 8)
    tlv7_body = struct.pack("<III", dss, mss, trk)
    tlv7 = struct.pack("<II", 7, len(tlv7_body)) + tlv7_body

    tlvs = tlv1 + tlv2 + tlv3 + tlv4 + tlv7
    total_pkt_len = 40 + len(tlvs)
    ti_hdr = struct.pack("<8sIIIIIIII", TI_MAGIC, 0x0202, total_pkt_len, 0x1843, frame_num, 123456, 1, 5, 0)
    packet = ti_hdr + tlvs
    road_hdr = struct.pack(">4sQQI", ROAD_MAGIC, mono_ns, wall_ms, len(packet))
    return road_hdr + packet


class FullSensorMcapIngestionTest(unittest.TestCase):
    def test_gnss_and_radar_tlvs_2_3_4_7_ingested_while_tlv1_stays_raw(self):
        with tempfile.TemporaryDirectory() as tmp:
            session_dir = os.path.join(tmp, "session_20261222_120000")
            os.makedirs(os.path.join(session_dir, "radar"), exist_ok=True)
            os.makedirs(os.path.join(session_dir, "gnss"), exist_ok=True)

            start_wall_ms = 1700000000000  # 2023-11-14T22:13:20Z
            start_mono_ns = 1000000000
            with open(os.path.join(session_dir, "session_metadata.json"), "w", encoding="utf-8") as f:
                json.dump({
                    "sessionId": "session_20261222_120000",
                    "startTimeWallMs": start_wall_ms,
                    "startTimeMonotonicNs": start_mono_ns,
                }, f)

            # Synthetic radar_frames.bin
            with open(os.path.join(session_dir, "radar", "radar_frames.bin"), "wb") as f:
                f.write(_build_synthetic_radar_frame(start_mono_ns + 50_000_000, start_wall_ms + 50, 101))

            # Synthetic gnss_fixes.csv + gnss_raw.nmea (22:13:20 UTC)
            with open(os.path.join(session_dir, "gnss", "gnss_fixes.csv"), "w", encoding="utf-8") as f:
                f.write("elapsed_realtime_ns,utc_time_ms,utc_iso,latitude,longitude,altitude_m,speed_mps,speed_kmh,bearing_deg,accuracy_m,provider,satellites\n")
                f.write(f"{start_mono_ns + 100_000_000},{start_wall_ms + 100},2023-11-14T22:13:20.100Z,18.5204,73.8567,560.2,10.0,36.0,90.0,3.5,gps,14/22\n")

            with open(os.path.join(session_dir, "gnss", "gnss_raw.nmea"), "w", encoding="utf-8") as f:
                f.write("$GNGGA,221320.00,1831.224,N,07351.402,E,1,14,0.85,560.2,M,-67.0,M,,*55\n")
                f.write("$GNGSA,A,3,01,02,03,04,,,,,,,,,1.45,0.85,1.18*00\n")

            out_mcap = os.path.join(tmp, "out.mcap")
            convert_session_to_mcap(
                session_dir=session_dir,
                output_path=out_mcap,
                include_video=False,
                skip_can=True,
                custom_tracker="off",
            )

            topics = {}
            attachments = {}
            with open(out_mcap, "rb") as f:
                reader = make_reader(f)
                for schema, channel, message in reader.iter_messages():
                    topics.setdefault(channel.topic, []).append((schema.name, message.data))
                for att in reader.iter_attachments():
                    attachments[att.name] = att.data

            # 1. TLV 1 stays raw (20-byte stride, 5 fields only)
            self.assertIn("/radar/points", topics)
            from foxglove_schemas_protobuf.PointCloud_pb2 import PointCloud
            pc = PointCloud()
            pc.ParseFromString(topics["/radar/points"][0][1])
            self.assertEqual(pc.point_stride, 20)
            self.assertEqual([fld.name for fld in pc.fields], ["x", "y", "z", "velocity", "snr"])

            # 2. TLV 2 extended cluster fields (48-byte stride, 12 fields)
            self.assertIn("/radar/clusters", topics)
            cc = PointCloud()
            cc.ParseFromString(topics["/radar/clusters"][0][1])
            self.assertEqual(cc.point_stride, 48)
            self.assertEqual(len(cc.fields), 12)
            unpacked = struct.unpack("<12f", cc.data)
            self.assertAlmostEqual(unpacked[5], 1.8, places=2)  # x_size
            self.assertAlmostEqual(unpacked[6], 2.4, places=2)  # y_size
            self.assertEqual(int(unpacked[7]), 5)               # cid
            self.assertEqual(int(unpacked[8]), 9)               # num_pts
            self.assertEqual(int(unpacked[9]), 1)               # is_outlier
            self.assertEqual(int(unpacked[10]), 0)              # is_stationary
            self.assertEqual(int(unpacked[11]), 1)              # is_dead_zone

            # 3. TLV 3 full tracks telemetry
            self.assertIn("/radar/tracks_telemetry", topics)
            tt = json.loads(topics["/radar/tracks_telemetry"][0][1].decode("utf-8"))
            self.assertEqual(tt["track_count"], 1)
            trk = tt["tracks"][0]
            self.assertEqual(trk["tid"], 42)
            self.assertEqual(trk["cid"], 5)
            self.assertTrue(trk["is_stationary"])
            self.assertEqual(trk["ttc_cat"], 2)
            self.assertEqual(trk["confidence_pct"], 88)

            # 4. TLV 4 diagnostics includes ax_dynamics & imu_stuck_flag
            diag = json.loads(topics["/radar/diagnostics"][0][1].decode("utf-8"))
            self.assertAlmostEqual(diag["ax_dynamics"], 1.25, places=3)
            self.assertTrue(diag["imu_stuck_flag"])

            # 5. TLV 7 version
            self.assertIn("/radar/version", topics)
            ver = json.loads(topics["/radar/version"][0][1].decode("utf-8"))
            self.assertEqual(ver["dss_version"], "1.2.3")
            self.assertEqual(ver["mss_version"], "4.5.6")
            self.assertEqual(ver["tracking_version"], "7.8.9")

            # 6. GNSS LocationFix covariance + /gnss/telemetry + gnss_raw.nmea attachment
            from foxglove_schemas_protobuf.LocationFix_pb2 import LocationFix
            lf = LocationFix()
            lf.ParseFromString(topics["/gnss/fix"][0][1])
            self.assertEqual(lf.position_covariance_type, LocationFix.PositionCovarianceType.APPROXIMATED)
            self.assertAlmostEqual(lf.position_covariance[0], 12.25, places=2)

            self.assertIn("/gnss/telemetry", topics)
            gt = json.loads(topics["/gnss/telemetry"][0][1].decode("utf-8"))
            self.assertEqual(gt["satellites_used"], 14)
            self.assertEqual(gt["satellites_in_view"], 22)
            self.assertAlmostEqual(gt["speed_kmh"], 36.0, places=2)
            self.assertAlmostEqual(gt["hdop"], 0.85, places=2)
            self.assertAlmostEqual(gt["vdop"], 1.18, places=2)
            self.assertAlmostEqual(gt["pdop"], 1.45, places=2)
            self.assertEqual(gt["fix_quality"], 1)

            self.assertIn("gnss_raw.nmea", attachments)


if __name__ == "__main__":
    unittest.main()
