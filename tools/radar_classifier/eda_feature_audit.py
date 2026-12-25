#!/usr/bin/env python3
"""
========================================================================================
Phase 1: Data-Science EDA, Feature Importance & Cross-DSP Drift Audit
(`tools/radar_classifier/eda_feature_audit.py`)
========================================================================================

Evaluates all 45 candidate features from Phase 0 (`track_features_v1.npz`):
  1. Single-feature ROC-AUC for REAL vs. HARD_NOISE_GHOST (All, Dynamic D*, Static S*)
  2. Multi-class Mutual Information across CAR / TRUCK_BUS / TWO_WHEELER / PEDESTRIAN
  3. Cross-DSP Stability (2-sample KS statistic between Dec 18 MSS 1.0.0 & Dec 24 MSS 1.1.0)
  4. LightGBM Gain Importance probe on TRAIN split only (zero holdout leakage!)
  5. Collinearity pruning (`|r| > 0.92`) -> exports locked `selected_features.json` (~20 features)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from sklearn.metrics import roc_auc_score
from sklearn.feature_selection import mutual_info_classif
import lightgbm as lgb

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)


def _ks_2samp(a: np.ndarray, b: np.ndarray) -> float:
    """Fast zero-scipy two-sample Kolmogorov-Smirnov statistic in [0, 1]."""
    a = a[np.isfinite(a)]
    b = b[np.isfinite(b)]
    if a.size < 20 or b.size < 20:
        return 0.0
    a = np.sort(a)
    b = np.sort(b)
    all_v = np.concatenate([a, b])
    cdf_a = np.searchsorted(a, all_v, side="right") / float(a.size)
    cdf_b = np.searchsorted(b, all_v, side="right") / float(b.size)
    return float(np.max(np.abs(cdf_a - cdf_b)))


def _safe_auc(y_bin: np.ndarray, x_col: np.ndarray) -> float:
    m = np.isfinite(x_col)
    if m.sum() < 50:
        return 0.5
    yb = y_bin[m]
    if yb.min() == yb.max():
        return 0.5
    auc = float(roc_auc_score(yb, x_col[m]))
    return max(auc, 1.0 - auc)  # direction-agnostic separability in [0.5, 1.0]


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Stage B Phase 1 EDA & Feature Selection")
    parser.add_argument("--dataset-dir", type=str, default=os.path.join(REPO_ROOT, "reports", "stage_b_dataset"))
    parser.add_argument("--out-dir", type=str, default=os.path.join(REPO_ROOT, "reports", "stage_b_eda"))
    parser.add_argument("--top-k", type=int, default=22, help="Number of features to lock into production vector")
    parser.add_argument("--max-drift-ks", type=float, default=0.35, help="Flag features with KS drift above this threshold")
    args = parser.parse_args(argv)

    os.makedirs(args.out_dir, exist_ok=True)

    data = np.load(os.path.join(args.dataset_dir, "track_features_v1.npz"))
    with open(os.path.join(args.dataset_dir, "dataset_meta.json"), "r", encoding="utf-8") as f:
        meta = json.load(f)

    X: np.ndarray = data["X"]
    y: np.ndarray = data["y"]
    split_idx: np.ndarray = data["split_idx"]
    sid_idx: np.ndarray = data["session_idx"]
    is_stat: np.ndarray = data["is_stat"]
    feat_names: List[str] = meta["feature_names"]
    split_names: List[str] = meta["split_names"]
    session_ids: List[str] = meta["session_ids"]

    id_train = split_names.index("TRAIN")
    id_val = split_names.index("VAL")
    id_1218 = split_names.index("HOLDOUT_1218")
    id_1224 = split_names.index("HOLDOUT_1224")

    # Clean pre-Z-FIX road-driving split (excludes 20261224 DSP_Z_FIX & 20261223 handheld corner reflector tests)
    train_sids = {
        i for i, s in enumerate(session_ids)
        if s in {
            "session_20261021_112414",
            "session_20261120_112453",
            "session_20261124_120846",
            "session_20261209_172815",
            "session_20261216_165154",
        }
    }
    val_sids = {i for i, s in enumerate(session_ids) if s == "session_20261217_170854"}

    m_tr = np.isin(sid_idx, list(train_sids))
    m_tv = m_tr | np.isin(sid_idx, list(val_sids))

    # Binary REAL (CAR=2, TRUCK=3, 2W=4, PED=5) vs HARD_NOISE_GHOST (1)
    m_bin_tv = m_tv & ((y == 1) | ((y >= 2) & (y <= 5)))
    y_bin_tv = (y[m_bin_tv] >= 2).astype(np.int32)
    X_bin_tv = X[m_bin_tv]
    stat_bin_tv = is_stat[m_bin_tv]

    # 4-Class semantic subset on TRAIN + VAL
    m_cls_tv = m_tv & (y >= 2) & (y <= 5)
    X_cls_tv = X[m_cls_tv]
    y_cls_tv = y[m_cls_tv] - 2  # 0=CAR, 1=TRUCK, 2=2W, 3=PED

    # Unsupervised Cross-DSP drift (all rows of HOLDOUT_1218 vs HOLDOUT_1224, NO labels used!)
    X_1218 = X[split_idx == id_1218]
    X_1224 = X[split_idx == id_1224]

    print(f"[+] Phase 1 EDA on {len(feat_names)} features | Binary(TV)={m_bin_tv.sum():,} | 4-Class(TV)={m_cls_tv.sum():,}")

    # Subsample for Mutual Information speed (up to 40k rows)
    rng = np.random.default_rng(42)
    if X_cls_tv.shape[0] > 40_000:
        sub_i = rng.choice(X_cls_tv.shape[0], size=40_000, replace=False)
        X_mi = np.nan_to_num(X_cls_tv[sub_i], nan=-999.0)
        y_mi = y_cls_tv[sub_i]
    else:
        X_mi = np.nan_to_num(X_cls_tv, nan=-999.0)
        y_mi = y_cls_tv
    mi_scores = mutual_info_classif(X_mi, y_mi, random_state=42)

    # LightGBM Gain Importance probes on TRAIN ONLY
    m_bin_tr = m_tr & ((y == 1) | ((y >= 2) & (y <= 5)))
    y_bin_tr = (y[m_bin_tr] >= 2).astype(np.int32)
    w_bin_tr = np.where(y_bin_tr == 1, 4.0, 1.0)
    clf_bin = lgb.LGBMClassifier(
        n_estimators=40, max_depth=4, num_leaves=12, learning_rate=0.08,
        min_child_samples=80, subsample=0.8, colsample_bytree=0.8, random_state=42, verbose=-1
    )
    clf_bin.fit(X[m_bin_tr], y_bin_tr, sample_weight=w_bin_tr)
    gain_bin = clf_bin.booster_.feature_importance(importance_type="gain")
    gain_bin_norm = gain_bin / max(float(gain_bin.sum()), 1e-9)

    m_cls_tr = m_tr & (y >= 2) & (y <= 5)
    clf_cls = lgb.LGBMClassifier(
        objective="multiclass", num_class=4, class_weight="balanced",
        n_estimators=40, max_depth=4, num_leaves=12, learning_rate=0.08,
        min_child_samples=60, subsample=0.8, colsample_bytree=0.8, random_state=42, verbose=-1
    )
    clf_cls.fit(X[m_cls_tr], y[m_cls_tr] - 2)
    gain_cls = clf_cls.booster_.feature_importance(importance_type="gain")
    gain_cls_norm = gain_cls / max(float(gain_cls.sum()), 1e-9)

    # Pairwise correlation matrix (on finite filled values)
    X_corr_in = np.where(np.isfinite(X_bin_tv), X_bin_tv, np.nanmedian(X_bin_tv, axis=0))
    std_cols = np.std(X_corr_in, axis=0)
    valid_corr = std_cols > 1e-8
    corr_mat = np.zeros((len(feat_names), len(feat_names)), dtype=np.float64)
    if np.any(valid_corr):
        c_sub = np.corrcoef(X_corr_in[:, valid_corr], rowvar=False)
        idxs = np.flatnonzero(valid_corr)
        for ii, a in enumerate(idxs):
            for jj, b in enumerate(idxs):
                corr_mat[a, b] = float(c_sub[ii, jj]) if np.isfinite(c_sub[ii, jj]) else 0.0

    rows: List[Dict[str, Any]] = []
    for j, fname in enumerate(feat_names):
        col = X_bin_tv[:, j]
        auc_all = _safe_auc(y_bin_tv, col)
        auc_dyn = _safe_auc(y_bin_tv[stat_bin_tv == 0], col[stat_bin_tv == 0])
        auc_stat = _safe_auc(y_bin_tv[stat_bin_tv == 1], col[stat_bin_tv == 1])
        ks_dsp = _ks_2samp(X_1218[:, j], X_1224[:, j]) if (X_1218.size and X_1224.size) else 0.0
        nan_pct = 100.0 * float(np.mean(~np.isfinite(col)))

        # Composite utility score: prioritizes Head 1 Noise-Rejection + Head 2 Semantic + DSP Stability
        # Heavily rewards gain importance & AUC, penalizes severe cross-DSP drift (KS > 0.25)
        drift_penalty = max(0.0, ks_dsp - 0.18) * 0.45
        composite = (
            0.45 * (auc_all - 0.5) * 2.0
            + 0.30 * min(1.0, float(gain_bin_norm[j]) * 8.0)
            + 0.25 * min(1.0, float(gain_cls_norm[j]) * 8.0)
            + 0.15 * min(1.0, float(mi_scores[j]) * 3.0)
            - drift_penalty
        )
        rows.append({
            "idx": j,
            "name": fname,
            "auc_real_vs_noise": round(auc_all, 4),
            "auc_dyn_only": round(auc_dyn, 4),
            "auc_stat_only": round(auc_stat, 4),
            "mi_4class": round(float(mi_scores[j]), 4),
            "lgb_gain_noise_pct": round(100.0 * float(gain_bin_norm[j]), 2),
            "lgb_gain_cls_pct": round(100.0 * float(gain_cls_norm[j]), 2),
            "ks_dsp_drift": round(ks_dsp, 4),
            "nan_pct": round(nan_pct, 1),
            "composite_score": round(composite, 4),
        })

    rows.sort(key=lambda r: -r["composite_score"])

    # Greedy collinearity-aware selection of top-K features (skip |r| > 0.92 with already selected)
    selected: List[Dict[str, Any]] = []
    skipped_collinear: List[Tuple[str, str, float]] = []
    for r in rows:
        if len(selected) >= args.top_k:
            break
        # Reject extreme DSP-drift features unless they are essential geometry (range/azimuth/stationary)
        if r["ks_dsp_drift"] > args.max_drift_ks and r["name"] not in ("range_m", "abs_azimuth_deg", "is_stationary_flag"):
            continue
        j = r["idx"]
        dup_of = None
        for s in selected:
            cval = abs(corr_mat[j, s["idx"]])
            if cval > 0.92:
                dup_of = (s["name"], round(cval, 3))
                break
        if dup_of is not None:
            skipped_collinear.append((r["name"], dup_of[0], dup_of[1]))
            continue
        selected.append(r)

    # Always guarantee core conditioning features are present
    selected_names = [s["name"] for s in selected]
    for must_have in ("range_m", "abs_azimuth_deg", "is_stationary_flag"):
        if must_have not in selected_names:
            match = next(r for r in rows if r["name"] == must_have)
            selected.append(match)
            selected_names.append(must_have)

    # Save selected_features.json
    sel_out = {
        "top_k": len(selected_names),
        "selected_features": selected_names,
        "selected_indices": [feat_names.index(n) for n in selected_names],
        "skipped_collinear": [{"feature": a, "correlated_with": b, "abs_r": c} for a, b, c in skipped_collinear],
        "all_ranked_features": rows,
    }
    sel_path = os.path.join(args.out_dir, "selected_features.json")
    with open(sel_path, "w", encoding="utf-8") as f:
        json.dump(sel_out, f, indent=2)

    # Markdown report
    md = [
        "# Stage B Phase 1 — Feature Importance & Cross-DSP Drift Audit",
        "",
        f"- **Candidate Features Evaluated:** `{len(feat_names)}` | **Locked Production Features:** `{len(selected_names)}`",
        f"- **Binary Evaluation Pool (TRAIN+VAL):** `{int(m_bin_tv.sum()):,}` rows (`REAL={int(y_bin_tv.sum()):,}`, `NOISE={int((y_bin_tv==0).sum()):,}`)",
        f"- **4-Class Semantic Pool (TRAIN+VAL):** `{int(m_cls_tv.sum()):,}` rows",
        "",
        "## 1. Locked Production Features (Ranked)",
        "",
        "| Rank | Feature | Noise AUC (All) | Noise AUC (D*) | Noise AUC (S*) | 4-Cls MI | LGB Noise Gain | LGB 4-Cls Gain | Cross-DSP KS Drift |",
        "|---:|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for rk, r in enumerate(selected, 1):
        md.append(
            f"| {rk} | `{r['name']}` | `{r['auc_real_vs_noise']:.3f}` | `{r['auc_dyn_only']:.3f}` | `{r['auc_stat_only']:.3f}` | "
            f"`{r['mi_4class']:.3f}` | `{r['lgb_gain_noise_pct']:.1f}%` | `{r['lgb_gain_cls_pct']:.1f}%` | `{r['ks_dsp_drift']:.3f}` |"
        )
    if skipped_collinear:
        md += ["", "## 2. Pruned Redundant (Collinear `|r| > 0.92`) Features", ""]
        for a, b, c in skipped_collinear:
            md.append(f"- Dropped `{a}` (correlated `|r| = {c}` with higher-ranked `{b}`)")

    md_path = os.path.join(args.out_dir, "feature_ranking.md")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")

    # Visual 1: Top-22 AUC + Cross-DSP Drift Chart
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13.5, 6.8), dpi=180, sharey=True)
    y_pos = np.arange(len(selected))
    names_rev = [r["name"] for r in selected][::-1]
    aucs_rev = [r["auc_real_vs_noise"] for r in selected][::-1]
    drifts_rev = [r["ks_dsp_drift"] for r in selected][::-1]

    ax1.barh(y_pos, aucs_rev, color="#1D4ED8", alpha=0.88)
    ax1.axvline(0.5, color="#64748B", ls="--", lw=1)
    ax1.set_yticks(y_pos)
    ax1.set_yticklabels(names_rev, fontsize=8.5)
    ax1.set_xlim(0.48, 1.0)
    ax1.set_xlabel("Single-Feature ROC-AUC (REAL vs. NOISE)")
    ax1.set_title("Separability: Real Road Users vs. Noise Ghosts")
    ax1.grid(axis="x", alpha=0.3)

    colors_d = ["#15803D" if d < 0.15 else ("#D97706" if d < 0.28 else "#BE123C") for d in drifts_rev]
    ax2.barh(y_pos, drifts_rev, color=colors_d, alpha=0.88)
    ax2.axvline(0.25, color="#BE123C", ls="--", lw=1, label="Caution (KS=0.25)")
    ax2.set_xlabel("2-Sample KS Drift (Dec 18 MSS 1.0 vs. Dec 24 MSS 1.1)")
    ax2.set_title("Cross-DSP Feature Stability (Lower = More Resilient)")
    ax2.legend(loc="lower right", fontsize=8)
    ax2.grid(axis="x", alpha=0.3)

    plt.tight_layout()
    plt.savefig(os.path.join(args.out_dir, "01_feature_auc_and_dsp_drift.png"), dpi=180)
    plt.close(fig)

    print(f"[OK] Phase 1 EDA Complete! Locked {len(selected_names)} features -> {sel_path}")
    print("     Top 10:", ", ".join(selected_names[:10]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
