#!/usr/bin/env python3
"""
CLI Orchestrator for Phase 1 AWR1843BOOST Point-Cloud Characterization (Plan #131).

Examples:
  # Day-0 Fleet + Vision-Guided Test 0 Sweep (Zero Fieldwork)
  conda run -n roadsense-mcap python tools/radar_characterization/run_characterization.py \
      --fleet logs/ --archive-dir D:/Work/Android_logs \
      --vision-dir tools/vision/output/json/ --mcap-dir tools/vision/output/mcap/

  # Single Session Deep Dive
  conda run -n roadsense-mcap python tools/radar_characterization/run_characterization.py \
      --session logs/session_20261209_172815 \
      --vision-json tools/vision/output/json/session_20261209_172815_vision_tracks.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime
from typing import Dict, List, Optional

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from tools.radar_characterization.analyzers import (
    analyze_clutter_zoo,
    analyze_ego_motion_and_residuals,
    analyze_multipath_signatures,
    analyze_rcs_and_antenna_pattern,
    analyze_standstill_jitter,
    analyze_z_trust_vs_range,
    audit_onboard_tlv3_failures,
)
from tools.radar_characterization.profile_builder import build_radar_sensor_profile
from tools.radar_characterization.report_generator import generate_characterization_reports
from tools.radar_characterization.session_reader import (
    AlignedSession,
    discover_sessions_and_vision,
    load_raw_session,
    load_vision_mcap,
)
from tools.radar_characterization.vision_radar_profiler import profile_vision_matched_sessions


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="TI AWR1843BOOST Point-Cloud Characterization Suite (Plan #131)")
    parser.add_argument("--session", type=str, default=None, help="Single RoadSense session directory")
    parser.add_argument("--vision-json", type=str, default=None, help="Vision tracks JSON paired with --session")
    parser.add_argument("--fleet", type=str, nargs="*", default=None, help="Fleet root folder(s), e.g. logs/")
    parser.add_argument("--archive-dir", type=str, default=None, help="Optional archive root (e.g. D:/Work/Android_logs)")
    parser.add_argument("--vision-dir", type=str, default=None, help="Directory containing *_vision_tracks.json")
    parser.add_argument("--mcap-dir", type=str, default=None, help="Directory containing *_with_vision.mcap")
    parser.add_argument("--vision-only", action="store_true", help="Only load sessions that have matched Vision tracks")
    parser.add_argument("--clutter-manifest", type=str, default=None, help="JSON mapping clutter label -> list of session dirs")
    parser.add_argument("--max-frames-per-session", type=int, default=None, help="Optional frame cap per session for fast runs")
    parser.add_argument("--export-npz", action="store_true", help="Export sample auto-labeled Vision-matched points (.npz)")
    parser.add_argument("--out-dir", type=str, default=None, help="Output directory (default reports/radar_char_<ts>)")
    args = parser.parse_args(argv)

    t0 = time.time()
    sessions: List[AlignedSession] = []

    if args.session:
        print(f"[+] Loading single session: {args.session}")
        sessions.append(load_raw_session(args.session, vision_json_path=args.vision_json, max_frames=args.max_frames_per_session))
    else:
        roots: List[str] = list(args.fleet or [])
        if args.archive_dir:
            roots.append(args.archive_dir)
        if not roots and not args.mcap_dir:
            roots = [os.path.join(REPO_ROOT, "logs")]
        entries = discover_sessions_and_vision(roots, vision_dir=args.vision_dir, mcap_dir=args.mcap_dir)
        print(f"[+] Discovered {len(entries)} unique sessions across roots & MCAPs")

        for ent in entries:
            if args.vision_only and not ent["vision_json"]:
                continue
            sid = ent["session_id"]
            try:
                if ent["raw_dir"]:
                    s = load_raw_session(
                        ent["raw_dir"],
                        vision_json_path=ent["vision_json"],
                        max_frames=args.max_frames_per_session,
                    )
                    sessions.append(s)
                    print(
                        f"    [RAW]  {sid}: {len(s.radar_frames):5d} radar frames | vision={'YES ('+str(sum(i>=0 for i in s.radar_to_vision_idx))+' synced)' if s.has_vision else 'no'}"
                    )
                elif ent["mcap_path"] and ent["vision_json"]:
                    s = load_vision_mcap(
                        ent["mcap_path"],
                        vision_json_path=ent["vision_json"],
                        max_frames=args.max_frames_per_session,
                    )
                    sessions.append(s)
                    print(
                        f"    [MCAP] {sid}: {len(s.radar_frames):5d} radar frames | vision={'YES ('+str(sum(i>=0 for i in s.radar_to_vision_idx))+' synced)' if s.has_vision else 'no'}"
                    )
            except Exception as exc:
                print(f"    [!] Skipped {sid}: {exc}")

    if not sessions:
        print("[-] No valid sessions loaded. Exiting.")
        return 1

    # Load optional controlled clutter clips (Test 3)
    clutter_sessions: Dict[str, List[AlignedSession]] = {}
    if args.clutter_manifest and os.path.isfile(args.clutter_manifest):
        with open(args.clutter_manifest, "r", encoding="utf-8") as f:
            manifest = json.load(f)
        for label, dirs in manifest.items():
            clutter_sessions[label] = []
            for d in dirs:
                if os.path.isdir(d):
                    clutter_sessions[label].append(load_raw_session(d, max_frames=args.max_frames_per_session))

    out_dir = args.out_dir or os.path.join(REPO_ROOT, "reports", f"radar_char_{datetime.now().strftime('%Y%m%d_%H%M%S')}")
    os.makedirs(out_dir, exist_ok=True)

    print("[+] Running Test 0: Vision-Guided Radar Point-Cloud Profiler...")
    npz_path = os.path.join(out_dir, "test0_autolabeled_points_sample.npz") if args.export_npz else None
    vision_summary = profile_vision_matched_sessions(sessions, export_npz_path=npz_path)

    print("[+] Running 7 Physics Analyzers...")
    z_res = analyze_z_trust_vs_range(sessions, vision_summary=vision_summary)
    jitter_res = analyze_standstill_jitter(sessions)
    rcs_res = analyze_rcs_and_antenna_pattern(sessions)
    clutter_res = analyze_clutter_zoo(vision_summary, labeled_clutter_sessions=clutter_sessions or None)
    multipath_res = analyze_multipath_signatures(sessions, vision_summary=vision_summary)
    ego_res = analyze_ego_motion_and_residuals(sessions)
    tlv3_res = audit_onboard_tlv3_failures(sessions)

    print("[+] Synthesizing calibrated radar_sensor_profile.json & reports...")
    profile = build_radar_sensor_profile(
        sessions=sessions,
        z_res=z_res,
        jitter_res=jitter_res,
        rcs_res=rcs_res,
        clutter_res=clutter_res,
        multipath_res=multipath_res,
        ego_res=ego_res,
        vision_summary=vision_summary,
    )
    outputs = generate_characterization_reports(
        out_dir=out_dir,
        sessions=sessions,
        z_res=z_res,
        jitter_res=jitter_res,
        rcs_res=rcs_res,
        clutter_res=clutter_res,
        multipath_res=multipath_res,
        ego_res=ego_res,
        tlv3_res=tlv3_res,
        profile=profile,
        vision_summary=vision_summary,
    )

    elapsed = time.time() - t0
    print(f"\n[OK] Phase 1 Characterization completed in {elapsed:.1f}s")
    for k, v in outputs.items():
        print(f"     {k:18s}: {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
