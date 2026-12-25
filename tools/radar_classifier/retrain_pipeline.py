#!/usr/bin/env python3
"""
========================================================================================
Phase 5: Automated Stage B Retraining & Regression Gate Pipeline
(`tools/radar_classifier/retrain_pipeline.py`)
========================================================================================

One-command end-to-end retraining pipeline:
  1. Phase 0: `dataset_builder.py` (re-mines Vision sessions into `track_features_v1.npz`)
  2. Phase 1: `eda_feature_audit.py` (ranks features & checks Cross-DSP KS drift)
  3. Phase 2: `train_classifier.py` (trains pre-Z-FIX Two-Head Shallow GBDT into candidate JSON)
  4. Regression Gate: Runs `yolo_self_validator.py` on holdout `20261218` and ONLY promotes
     the candidate JSON to `app/src/main/assets/radar_track_classifier.json` if:
       - Overall Vision Recall drop <= max_fn_cap (default 1.0 pt)
       - IN_PATH (<=1.8m) Vision Recall drop <= 0.25 pt
       - Dynamic In-FOV Unmatched FP improves (delta < 0)
       - VEH vs. VRU accuracy >= 85.0%
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from typing import Optional, Sequence

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from tools.radar_classifier.yolo_self_validator import evaluate_session_stage_a_vs_b


def _run(cmd: list[str]) -> None:
    print(f"\n[CMD] {' '.join(cmd)}", flush=True)
    rc = subprocess.call(cmd, cwd=REPO_ROOT)
    if rc != 0:
        raise RuntimeError(f"Command failed with exit code {rc}: {' '.join(cmd)}")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Stage B Automated Retraining & Regression Gate")
    parser.add_argument("--skip-dataset", action="store_true", help="Reuse existing reports/stage_b_dataset/track_features_v1.npz")
    parser.add_argument("--holdout-session", type=str, default=r"D:\Work\Android_logs\DECEMBER\session_20261218_143022")
    parser.add_argument("--holdout-vision", type=str, default=os.path.join(REPO_ROOT, "tools", "vision", "output", "json", "session_20261218_143022_vision_tracks.json"))
    parser.add_argument("--max-recall-drop-pts", type=float, default=1.0)
    parser.add_argument("--max-inpath-drop-pts", type=float, default=0.25)
    parser.add_argument("--min-veh-vru-acc", type=float, default=85.0)
    args = parser.parse_args(argv)

    t0 = time.time()
    py = sys.executable

    if not args.skip_dataset:
        _run([py, os.path.join("tools", "radar_classifier", "dataset_builder.py")])

    _run([py, os.path.join("tools", "radar_classifier", "eda_feature_audit.py")])

    candidate_json = os.path.join(REPO_ROOT, "reports", "stage_b_model", "candidate_radar_track_classifier.json")
    prod_json = os.path.join(REPO_ROOT, "app", "src", "main", "assets", "radar_track_classifier.json")
    _run([
        py,
        os.path.join("tools", "radar_classifier", "train_classifier.py"),
        "--export-json",
        candidate_json,
    ])

    print("\n[+] Running Regression Gate on locked holdout session...", flush=True)
    rep = evaluate_session_stage_a_vs_b(
        session_dir=args.holdout_session,
        vision_json=args.holdout_vision,
        model_json=candidate_json,
    )
    a, b = rep["stage_a"], rep["stage_b"]
    sv = rep["yolo_4class_self_val"]
    rec_drop = a["vision_recall_overall_pct"] - b["vision_recall_overall_pct"]
    inpath_drop = rep["in_path_recall_stage_a_pct"] - rep["in_path_recall_stage_b_pct"]
    fp_delta = b["in_fov_dynamic_unmatched_pct"] - a["in_fov_dynamic_unmatched_pct"]
    veh_vru = sv["acc_veh_vs_vru_pct"]

    checks = [
        ("Overall Recall Drop <= Cap", rec_drop <= args.max_recall_drop_pts, f"{rec_drop:+.2f} pts (cap {args.max_recall_drop_pts})"),
        ("IN_PATH Recall Drop <= Cap", inpath_drop <= args.max_inpath_drop_pts, f"{inpath_drop:+.2f} pts (cap {args.max_inpath_drop_pts})"),
        ("Dynamic FP Reduced", fp_delta < 0.0, f"{fp_delta:+.2f} pts"),
        ("VEH vs VRU Acc >= Floor", veh_vru >= args.min_veh_vru_acc, f"{veh_vru:.1f}% (min {args.min_veh_vru_acc}%)"),
    ]
    all_pass = True
    for name, ok, detail in checks:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name:30s}: {detail}")
        if not ok:
            all_pass = False

    if not all_pass:
        print("\n[BLOCKED] Candidate model failed regression gate — production JSON was NOT overwritten.")
        return 2

    shutil.copy2(candidate_json, prod_json)
    print(f"\n[PROMOTED] All gates PASSED in {time.time() - t0:.1f}s! Updated {prod_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
