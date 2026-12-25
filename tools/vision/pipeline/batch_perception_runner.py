#!/usr/bin/env python3
"""
batch_perception_runner.py
--------------------------
Sequentially runs `tools/vision/pipeline/perception_runner.py` (JSON-only, no MCAP)
across every `session_*` folder under one or more root directories (e.g. `D:\\Work\\Android_logs`),
automatically skipping any session that already has a generated `*_vision_tracks.json`
in `tools/vision/output/json/`.

Runs each session in a fresh child process so PyTorch/CUDA VRAM is cleanly released
between long recordings, with full live tqdm output directly in your terminal.
"""

from __future__ import annotations

import argparse
import glob
import os
import subprocess
import sys
import time
from typing import List, Tuple

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
VISION_JSON_DIR = os.path.join(REPO_ROOT, "tools", "vision", "output", "json")
PERCEPTION_RUNNER = os.path.join(REPO_ROOT, "tools", "vision", "pipeline", "perception_runner.py")


def _canonical_session_id(name: str) -> str:
    parts = name.split("_")
    return "_".join(parts[:3]) if len(parts) >= 3 else name


def _discover_sessions(roots: List[str]) -> List[Tuple[str, str]]:
    found: List[Tuple[str, str]] = []
    seen = set()
    for root in roots:
        if not os.path.isdir(root):
            print(f"[WARN] Root directory not found: {root}")
            continue
        for cur_root, dirs, _files in os.walk(root):
            dirs.sort()
            for d in list(dirs):
                if d.startswith("session_"):
                    full = os.path.join(cur_root, d)
                    has_vid = (
                        os.path.isfile(os.path.join(full, "camera", "camera_video.mp4"))
                        or os.path.isfile(os.path.join(full, "camera_video.mp4"))
                    )
                    if has_vid and full not in seen:
                        seen.add(full)
                        found.append((full, d))
                    dirs.remove(d)
    found.sort(key=lambda item: item[1])
    return found


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Sequentially generate missing *_vision_tracks.json files across all RoadSense logs."
    )
    parser.add_argument(
        "roots",
        nargs="+",
        help=r'One or more log root folders (e.g. "D:\Work\Android_logs")',
    )
    parser.add_argument(
        "--out-dir",
        default=VISION_JSON_DIR,
        help=f"Directory holding *_vision_tracks.json (default: {VISION_JSON_DIR})",
    )
    parser.add_argument("-c", "--conf", type=float, default=0.25, help="YOLO confidence threshold (default: 0.25)")
    parser.add_argument("--dry-run", action="store_true", help="List sessions to skip/run without executing")
    parser.add_argument("--force", action="store_true", help="Re-run even if *_vision_tracks.json already exists")
    args = parser.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    existing = {
        os.path.basename(p).replace("_vision_tracks.json", "")
        for p in glob.glob(os.path.join(args.out_dir, "*_vision_tracks.json"))
    }

    all_sessions = _discover_sessions(args.roots)
    to_run: List[Tuple[str, str]] = []
    skipped: List[Tuple[str, str]] = []
    for full, name in all_sessions:
        canon = _canonical_session_id(name)
        if (not args.force) and ((name in existing) or (canon in existing)):
            skipped.append((full, name))
        else:
            to_run.append((full, name))

    print("=" * 78)
    print(f" RoadSense Batch Vision JSON Generator")
    print(f" Roots:     {', '.join(args.roots)}")
    print(f" Output:    {args.out_dir}")
    print(f" Found:     {len(all_sessions)} sessions with video | Skip (existing): {len(skipped)} | Queue: {len(to_run)}")
    print("=" * 78)

    if skipped:
        print(f"\n[SKIP] {len(skipped)} session(s) already have vision JSON:")
        for _full, name in skipped:
            print(f"   - {name}")

    if not to_run:
        print("\n[OK] All sessions already have vision JSON! Nothing to run.")
        return 0

    print(f"\n[QUEUE] {len(to_run)} session(s) to process sequentially:")
    for idx, (full, name) in enumerate(to_run, 1):
        print(f"   {idx:2d}. {name}  ({full})")

    if args.dry_run:
        print("\n[DRY-RUN] Exiting without running.")
        return 0

    t_all0 = time.time()
    passed: List[str] = []
    failed: List[Tuple[str, int]] = []

    for idx, (full, name) in enumerate(to_run, 1):
        out_json = os.path.join(args.out_dir, f"{name}_vision_tracks.json")
        print("\n" + "=" * 78)
        print(f" [{idx}/{len(to_run)}] Running Vision Pipeline: {name}")
        print(f" Source: {full}")
        print(f" Output: {out_json}")
        print("=" * 78, flush=True)

        t0 = time.time()
        cmd = [
            sys.executable,
            PERCEPTION_RUNNER,
            full,
            "-c",
            str(args.conf),
            "-o",
            out_json,
        ]
        rc = subprocess.call(cmd, cwd=REPO_ROOT)
        dt = time.time() - t0
        if rc == 0 and os.path.isfile(out_json):
            sz_mb = os.path.getsize(out_json) / (1024.0 * 1024.0)
            print(f"[OK] [{idx}/{len(to_run)}] {name} finished in {dt/60.0:.1f} min ({sz_mb:.1f} MB)")
            passed.append(name)
        else:
            print(f"[FAIL] [{idx}/{len(to_run)}] {name} exited with code {rc} after {dt:.1f}s")
            failed.append((name, rc))

    tot_min = (time.time() - t_all0) / 60.0
    print("\n" + "=" * 78)
    print(f" BATCH COMPLETE in {tot_min:.1f} min | Passed: {len(passed)} | Failed: {len(failed)} | Skipped: {len(skipped)}")
    if failed:
        print(" Failed sessions:")
        for name, rc in failed:
            print(f"   - {name} (exit {rc})")
    print("=" * 78)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
