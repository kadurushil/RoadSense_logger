"""
========================================================================================
Stage B: Zero-Dependency Probabilistic Track Classifier & Noise Gate
(`tools/radar_perception_core/scene/track_classifier.py`)
========================================================================================

WHAT THIS FILE DOES:
  Loads the Vision-trained portable flat-array GBDT artifact
  (`app/src/main/assets/radar_track_classifier.json`) with ZERO external ML libraries
  (pure Python + NumPy) and runs two-head inference per track every 50 ms frame:
    - Head 1 (Noise / Ghost Gate): Causal EMA-smoothed `P_real` with 4-layer anti-FN
      safety (track-level only, >=3 frames hysteresis, conservative tau_real, and
      hard IN_PATH / HARD_GUARD physical immunity).
    - Head 2 (Semantic Classifier): Upgrades dynamic tracks into `CAR`, `TRUCK_BUS`,
      `TWO_WHEELER`, `PEDESTRIAN` with calibrated `class_confidence_pct`.

C++ MIRROR: `app/src/main/cpp/radar_perception_core/src/scene/track_classifier.cpp`
========================================================================================
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, replace
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from ..data_models import (
    ADAS_ZONE_IN_PATH,
    PerceptionFrameResult,
    RoadCorridorState,
    TrackOutput,
)

# Mode constants
STAGE_B_OFF = "OFF"
STAGE_B_SHADOW = "SHADOW"
STAGE_B_ACTIVE = "ACTIVE"


def _sigmoid_scalar(x: float) -> float:
    x = max(-30.0, min(30.0, x))
    return 1.0 / (1.0 + math.exp(-x))


def _softmax_4(logits: Sequence[float]) -> Tuple[float, float, float, float]:
    m = max(logits[0], logits[1], logits[2], logits[3])
    e0 = math.exp(max(-30.0, min(30.0, logits[0] - m)))
    e1 = math.exp(max(-30.0, min(30.0, logits[1] - m)))
    e2 = math.exp(max(-30.0, min(30.0, logits[2] - m)))
    e3 = math.exp(max(-30.0, min(30.0, logits[3] - m)))
    s = e0 + e1 + e2 + e3
    return (e0 / s, e1 / s, e2 / s, e3 / s)


def _eval_trees_single(trees: List[Dict[str, Any]], fv: np.ndarray) -> float:
    """Fast scalar flat-array tree ensemble evaluation (identical to C++17 loop)."""
    total = 0.0
    for tr in trees:
        feats = tr["feature"]
        thrs = tr["threshold"]
        dleft = tr["default_left"]
        lch = tr["left"]
        rch = tr["right"]
        vals = tr["value"]
        node = 0
        while True:
            fi = feats[node]
            if fi < 0:
                total += vals[node]
                break
            xv = float(fv[fi])
            if math.isnan(xv):
                node = lch[node] if dleft[node] else rch[node]
            elif xv <= thrs[node]:
                node = lch[node]
            else:
                node = rch[node]
    return total


@dataclass
class _ClassifierTrackSlot:
    tid: int
    last_frame: int = 0
    obs_count: int = 0
    ema_logit_real: float = 0.0
    ema_cls_logits: List[float] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.ema_cls_logits is None:
            self.ema_cls_logits = [0.0, 0.0, 0.0, 0.0]


class StageBTrackClassifier:
    """
    Zero-ML-dependency runtime Stage B classifier loading `radar_track_classifier.json`.
    Maintains per-track causal EMA log-odds smoothing and enforces hard IN_PATH immunity.
    """

    def __init__(
        self,
        model_path: Optional[str] = None,
        mode: str = STAGE_B_ACTIVE,
        tau_real_override: Optional[float] = None,
    ) -> None:
        self.mode = mode.upper()
        self.enabled = False
        self.model_path = model_path
        self.feature_names: List[str] = []
        self.semantic_classes: List[str] = ["CAR", "TRUCK_BUS", "TWO_WHEELER", "PEDESTRIAN"]

        self.h1_trees: List[Dict[str, Any]] = []
        self.h1_alpha: float = 0.30
        self.h1_min_veto_frames: int = 2
        self.h1_tau_real: float = 0.15
        self.h1_dynamic_only_veto: bool = True
        self.hard_in_path_guard_m: float = 1.8
        self.hard_in_path_min_snr_db: float = 4.0

        self.h2_trees_by_cls: List[List[Dict[str, Any]]] = [[], [], [], []]
        self.h2_alpha: float = 0.30
        self.h2_min_conf_pct: int = 55

        self._slots: Dict[int, _ClassifierTrackSlot] = {}
        self._feat_extractor = None
        self._feat_indices: List[int] = []

        # Telemetry counters for auditing
        self.total_evaluated: int = 0
        self.total_vetoed: int = 0
        self.total_hard_guard_saved: int = 0

        if self.mode != STAGE_B_OFF:
            resolved = model_path or self._default_model_path()
            if resolved and os.path.isfile(resolved):
                self._load_json(resolved)
                if tau_real_override is not None:
                    self.h1_tau_real = float(tau_real_override)
                self.enabled = True

    @staticmethod
    def _default_model_path() -> str:
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
        return os.path.join(repo_root, "app", "src", "main", "assets", "radar_track_classifier.json")

    def _load_json(self, path: str) -> None:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        self.feature_names = list(raw["feature_names"])
        self.semantic_classes = list(raw.get("semantic_classes", self.semantic_classes))

        h1 = raw["head1_noise_gate"]
        self.h1_trees = list(h1["trees"])
        self.h1_alpha = float(h1.get("ema_alpha", 0.30))
        self.h1_min_veto_frames = int(h1.get("min_veto_frames", 2))
        self.h1_tau_real = float(h1.get("tau_real_veto", 0.15))
        self.h1_dynamic_only_veto = bool(h1.get("dynamic_only_veto", True))
        self.hard_in_path_guard_m = float(h1.get("hard_in_path_guard_m", 1.8))
        self.hard_in_path_min_snr_db = float(h1.get("hard_in_path_min_snr_db", 4.0))

        h2 = raw["head2_semantic"]
        self.h2_trees_by_cls = [list(c) for c in h2["trees_by_class"]]
        self.h2_alpha = float(h2.get("ema_alpha", 0.30))
        self.h2_min_conf_pct = int(h2.get("min_confidence_pct", 55))

        from tools.radar_classifier.feature_extractor import FEATURE_NAMES, TrackFeatureExtractor
        self._feat_extractor = TrackFeatureExtractor()
        self._feat_indices = [FEATURE_NAMES.index(n) for n in self.feature_names]

    def reset(self) -> None:
        self._slots.clear()
        self.total_evaluated = 0
        self.total_vetoed = 0
        self.total_hard_guard_saved = 0
        if self._feat_extractor is not None:
            self._feat_extractor.reset()

    def apply(
        self,
        frame_idx: int,
        dt_s: float,
        xr: np.ndarray,
        yr: np.ndarray,
        zr_up: np.ndarray,
        vr: np.ndarray,
        snr_db: np.ndarray,
        result: PerceptionFrameResult,
    ) -> List[TrackOutput]:
        """
        Scores all confirmed tracks in `result`, applies conservative noise veto (if ACTIVE),
        and upgrades dynamic tracks to 4-class semantic labels (`CAR`, `TRUCK_BUS`,
        `TWO_WHEELER`, `PEDESTRIAN`) with `p_real_pct`.
        """
        trks = list(result.confirmed_tracks)
        if not self.enabled or not trks or self._feat_extractor is None:
            return trks

        # Prune stale classifier slots
        stale = [tid for tid, sl in self._slots.items() if frame_idx - sl.last_frame > 15]
        for tid in stale:
            del self._slots[tid]

        trks_ex, full_feats = self._feat_extractor.extract_frame(
            frame_idx=frame_idx, dt_s=dt_s,
            xr=xr, yr=yr, zr_up=zr_up, vr=vr, snr_db=snr_db,
            result=result, tracks=trks,
        )
        corridor: Optional[RoadCorridorState] = result.road_corridor
        hard_guards = [
            s for s in (corridor.detected_structures if corridor is not None else [])
            if s.label == "HARD_GUARD"
        ]

        out_tracks: List[TrackOutput] = []
        for i, t in enumerate(trks_ex):
            self.total_evaluated += 1
            fv = full_feats[i, self._feat_indices]
            tid = int(t.tid)

            raw_l1 = _eval_trees_single(self.h1_trees, fv)
            raw_l2 = [_eval_trees_single(self.h2_trees_by_cls[k], fv) for k in range(4)]

            sl = self._slots.get(tid)
            if sl is None:
                sl = _ClassifierTrackSlot(
                    tid=tid,
                    last_frame=frame_idx,
                    obs_count=1,
                    ema_logit_real=raw_l1,
                    ema_cls_logits=list(raw_l2),
                )
                self._slots[tid] = sl
            else:
                sl.last_frame = frame_idx
                sl.obs_count += 1
                a1 = self.h1_alpha
                sl.ema_logit_real = (1.0 - a1) * sl.ema_logit_real + a1 * raw_l1
                a2 = self.h2_alpha
                for k in range(4):
                    sl.ema_cls_logits[k] = (1.0 - a2) * sl.ema_cls_logits[k] + a2 * raw_l2[k]

            p_real = _sigmoid_scalar(sl.ema_logit_real)
            p_real_pct = int(round(max(0.0, min(100.0, 100.0 * p_real))))

            # Hard physical safety interlock: NEVER delete strong IN_PATH or HARD_GUARD tracks
            in_path_shield = (
                t.adas_zone == ADAS_ZONE_IN_PATH
                and (t.excess_snr_mean >= self.hard_in_path_min_snr_db or t.is_stationary)
            )
            if not in_path_shield and hard_guards:
                for hg in hard_guards:
                    if math.hypot(t.x - hg.cx_m, t.y - hg.cy_m) <= max(2.0, 0.6 * hg.l_maj_m):
                        in_path_shield = True
                        break

            # Honor dynamic_only_veto (DOGMa handles static walls/buildings/foliage!)
            eligible_for_veto = (not t.is_stationary) if self.h1_dynamic_only_veto else (
                (not t.is_stationary) or (t.class_hint == "STATIC_HAZARD")
            )
            would_veto = (
                eligible_for_veto
                and sl.obs_count >= self.h1_min_veto_frames
                and p_real < self.h1_tau_real
            )

            if would_veto:
                if in_path_shield:
                    self.total_hard_guard_saved += 1
                elif self.mode == STAGE_B_ACTIVE:
                    self.total_vetoed += 1
                    continue

            # Head 2: Upgrade dynamic tracks into 4 finer classes (CAR, TRUCK_BUS, TWO_WHEELER, PEDESTRIAN)
            new_hint = t.class_hint
            new_conf = t.class_confidence_pct
            if not t.is_stationary:
                probs = _softmax_4(sl.ema_cls_logits)
                best_k = max(range(4), key=lambda k: probs[k])
                best_conf = int(round(100.0 * probs[best_k]))
                if best_conf >= self.h2_min_conf_pct:
                    new_hint = self.semantic_classes[best_k]
                    new_conf = best_conf

            out_tracks.append(
                replace(
                    t,
                    class_hint=new_hint,
                    class_confidence_pct=new_conf,
                    p_real_pct=p_real_pct,
                )
            )

        return out_tracks
