import json
import os
import struct
import tempfile
import unittest

from scripts.session_health_check import audit_session, verify_mp4_container_fast


def _make_box(box_type: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), box_type) + payload


def _build_minimal_valid_mp4(duration_sec: float = 10.0, timescale: int = 1000) -> bytes:
    ftyp = _make_box(b"ftyp", b"mp42\x00\x00\x00\x00mp42isom")
    mvhd_payload = struct.pack(
        ">B3sIIII", 0, b"\x00\x00\x00", 0, 0, timescale, int(duration_sec * timescale)
    ) + b"\x00" * 80
    mvhd = _make_box(b"mvhd", mvhd_payload)
    hdlr = _make_box(b"hdlr", b"\x00" * 8 + b"vide" + b"\x00" * 12)
    mdia = _make_box(b"mdia", hdlr)
    trak = _make_box(b"trak", mdia)
    moov = _make_box(b"moov", mvhd + trak)
    mdat = _make_box(b"mdat", b"\x00" * 2048)
    return ftyp + mdat + moov


class SessionHealthCheckTests(unittest.TestCase):
    def test_verify_mp4_container_fast_accepts_valid_and_flags_corrupt(self):
        with tempfile.TemporaryDirectory() as tmp:
            valid_path = os.path.join(tmp, "valid.mp4")
            with open(valid_path, "wb") as f:
                f.write(_build_minimal_valid_mp4(duration_sec=12.0))

            ok, detail, info = verify_mp4_container_fast(valid_path, expected_dur_sec=12.0)
            self.assertTrue(ok, detail)
            self.assertAlmostEqual(info["durationSec"], 12.0, places=2)

            # Duration mismatch
            ok_mismatch, detail_mismatch, _ = verify_mp4_container_fast(valid_path, expected_dur_sec=60.0)
            self.assertFalse(ok_mismatch)
            self.assertIn("duration mismatch", detail_mismatch.lower())

            # Unclosed MP4 missing moov atom
            unclosed_path = os.path.join(tmp, "unclosed.mp4")
            with open(unclosed_path, "wb") as f:
                f.write(_make_box(b"ftyp", b"mp42\x00\x00\x00\x00mp42"))
                f.write(_make_box(b"mdat", b"\x00" * 4096))

            ok_unclosed, detail_unclosed, _ = verify_mp4_container_fast(unclosed_path, expected_dur_sec=10.0)
            self.assertFalse(ok_unclosed)
            self.assertIn("moov", detail_unclosed.lower())

            # 0-byte file
            empty_path = os.path.join(tmp, "empty.mp4")
            open(empty_path, "wb").close()
            ok_empty, detail_empty, _ = verify_mp4_container_fast(empty_path, expected_dur_sec=10.0)
            self.assertFalse(ok_empty)
            self.assertIn("empty", detail_empty.lower())

    def test_audit_flags_crash_termination_and_pending_can_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "camera"), exist_ok=True)
            os.makedirs(os.path.join(tmp, "radar"), exist_ok=True)
            os.makedirs(os.path.join(tmp, "gnss"), exist_ok=True)
            os.makedirs(os.path.join(tmp, "imu"), exist_ok=True)
            os.makedirs(os.path.join(tmp, "can"), exist_ok=True)

            with open(os.path.join(tmp, "session_metadata.json"), "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "sessionId": "session_test",
                        "durationMs": 5000,
                        "systemHealth": {"terminatedByCrash": True, "warnings": ["Low battery (5%)"]},
                        "can": {"syncStatus": "PENDING", "totalFiles": 1},
                    },
                    f,
                )
            with open(os.path.join(tmp, "camera", "camera_video.mp4"), "wb") as f:
                f.write(_build_minimal_valid_mp4(duration_sec=5.0))
            with open(os.path.join(tmp, "session_timeline.csv"), "w", encoding="utf-8") as f:
                f.write("elapsed_realtime_ns,sensor,event,sequence_id,relative_path,summary\n")
                t = 1_000_000_000
                for i in range(150):
                    f.write(f"{t},CAMERA,FRAME,{i},camera/camera_video.mp4,\n")
                    t += 33_333_333

            with open(os.path.join(tmp, "can", "00000001.MF4"), "wb") as f:
                f.write(b"MDF     " + b"\x00" * 64)

            scorecard, overall = audit_session(tmp, quiet=True, save_json=False)
            self.assertIn("FAIL", scorecard["Metadata"])
            self.assertIn("WARN", scorecard["CANedge2"])
            self.assertIn("PASS", scorecard["Camera"])
            self.assertIn("FAIL", overall)


if __name__ == "__main__":
    unittest.main()
