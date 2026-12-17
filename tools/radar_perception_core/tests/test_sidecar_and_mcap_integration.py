"""
Unit tests for Plan #135:
  - RCPC v1 binary sidecar reader (`sidecar_reader.py`) matching Android `CustomPerceptionSessionRecorder.kt`
  - Truncated-EOF resilience on abrupt power loss
  - Direct VCU CAN wheel speed alignment from in-memory `CanSessionBundle`
  - Web Dashboard C++17 native core status probe (`roadsense_web_server.get_custom_tracker_status`)
"""

from __future__ import annotations

import os
import struct
import tempfile
import unittest
from types import SimpleNamespace

import numpy as np

from tools.radar_perception_core.mcap_writers import (
    build_live_diagnostics_json,
    extract_wheel_speeds_from_can_bundle,
)
from tools.radar_perception_core.sidecar_reader import (
    FILE_HEADER_FMT,
    FILE_MAGIC,
    FRAME_HEADER_FMT,
    FRAME_MAGIC,
    STRUCT_FMT,
    TRACK_FMT,
    read_live_sidecar,
)


class TestSidecarAndPipelineIntegration(unittest.TestCase):
    def test_rcpc_v1_roundtrip_and_truncated_tail_resilience(self) -> None:
        buf = bytearray()
        buf += struct.pack(FILE_HEADER_FMT, FILE_MAGIC, 1, 13400, -1.0, 0)

        # Frame 1: 2 tracks + 1 structure
        buf += struct.pack(
            FRAME_HEADER_FMT,
            FRAME_MAGIC,
            123_456_789_000,
            420,
            640.5,
            0.05,
            8.0,
            -0.02,
            0,
            0,
            0.002,
            0.40,
            -0.001,
            0.82,
            -4.1,
            4.6,
            2,
            1,
        )
        buf += struct.pack(TRACK_FMT, 7, -1.25, 18.5, 0.2, -4.5, 4.2, 1.8, 2.5, 3, 0, 94, 1)
        buf += struct.pack(TRACK_FMT, 10002, 3.1, 12.0, 0.0, -8.0, 0.8, 0.8, 0.0, 3, 1, 88, 3)
        buf += struct.pack(STRUCT_FMT, 1, 3, 4.5, 15.0, 14.0, 1.2, 0.02, 16.8, 11.5, 4.1)

        # Append a truncated partial frame (simulating battery loss mid-write)
        buf += struct.pack(
            FRAME_HEADER_FMT,
            FRAME_MAGIC,
            123_506_789_000,
            421,
            510.0,
            0.0,
            8.0,
            0.0,
            0,
            0,
            0.0,
            0.40,
            0.0,
            0.80,
            -4.1,
            4.6,
            5,
            0,
        )
        buf += b"\x00" * 20  # Incomplete track payload

        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "custom_perception_live.bin")
            with open(p, "wb") as f:
                f.write(buf)

            hdr, frames = read_live_sidecar(p)
            self.assertIsNotNone(hdr)
            assert hdr is not None
            self.assertEqual(hdr.format_version, 1)
            self.assertEqual(hdr.abi_version, 13400)
            self.assertAlmostEqual(hdr.z_sign, -1.0, places=5)

            # Complete frame 1 parsed, truncated frame 2 cleanly skipped
            self.assertEqual(len(frames), 1)
            fr = frames[0]
            self.assertEqual(fr.radar_frame_seq, 420)
            self.assertEqual(fr.host_mono_ns, 123_456_789_000)
            self.assertAlmostEqual(fr.proc_time_us, 640.5, places=3)
            self.assertEqual(len(fr.tracks), 2)
            self.assertEqual(fr.tracks[0].tid, 7)
            self.assertFalse(fr.tracks[0].is_stationary)
            self.assertEqual(fr.tracks[1].tid, 10002)
            self.assertTrue(fr.tracks[1].is_stationary)
            self.assertEqual(len(fr.structures), 1)
            self.assertEqual(fr.structures[0].label, "WALL")
            self.assertEqual(fr.structures[0].sid, "W3")

            diag_bytes = build_live_diagnostics_json(fr)
            self.assertIn(b'"proc_time_us": 640.5', diag_bytes)

    def test_wheel_speed_extraction_from_can_bundle(self) -> None:
        ts = np.array([1_000_000_000, 1_050_000_000, 1_100_000_000], dtype=np.int64)
        kph = np.array([36.0, 39.6, 43.2], dtype=np.float64)  # 10, 11, 12 m/s
        bundle = SimpleNamespace(
            load_result=SimpleNamespace(
                messages={
                    "VCU_Vehicle_Info3": SimpleNamespace(
                        signals={"ETS_VCU_trueWheel_Speed_kph": kph}
                    )
                }
            ),
            aligned_utc_ns_by_msg={"VCU_Vehicle_Info3": ts},
        )
        ws = extract_wheel_speeds_from_can_bundle(bundle, [1_005_000_000, 1_095_000_000, 2_500_000_000])
        self.assertIsNotNone(ws)
        assert ws is not None
        self.assertAlmostEqual(ws[0], 10.0, places=4)
        self.assertAlmostEqual(ws[1], 12.0, places=4)
        self.assertTrue(np.isnan(ws[2]))

    def test_web_server_custom_tracker_status_probe(self) -> None:
        from tools.roadsense_web_server import get_custom_tracker_status

        st = get_custom_tracker_status()
        self.assertIn("native_ready", st)
        self.assertIn("abi_version", st)
        if st["native_ready"]:
            self.assertEqual(st["abi_version"], 13400)


if __name__ == "__main__":
    unittest.main()
