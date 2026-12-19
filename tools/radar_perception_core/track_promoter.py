"""
Stage 2D: Perception Sensor Promotion & ADAS Relevance Gate (Plan #136).

Promotes high-confidence, ADAS-relevant SceneStructureAnalyzer objects (near-road POLE_EXEMPT,
path-blocking/encroaching WALL/BUILDING barriers) and semantically enriches Dynamic (D1..9999) +
Static (S10001+) tracks into a clean, non-overlapping `/radar/custom_tracks` contract for
downstream FCW/AEB/BSD controllers.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import math
from typing import List, Optional, Tuple

import numpy as np

from .data_models import (
    ADAS_ZONE_ADJACENT_LANE,
    ADAS_ZONE_IN_PATH,
    ADAS_ZONE_OUTER_CONTEXT,
    PROMOTED_TID_START,
    SEMANTIC_SOURCE_DOGMA_STATIC,
    SEMANTIC_SOURCE_DYNAMIC_EKF,
    SEMANTIC_SOURCE_SCENE_PROMOTED,
    TRACK_STATE_COASTED,
    TRACK_STATE_CONFIRMED,
    EgoState,
    PointAnnotations,
    RoadCorridorState,
    SceneStructureDetection,
    TrackOutput,
)
from .profile import RadarSensorProfile


@dataclass
class _PromotedSlot:
    tid: int
    class_hint: str
    x: float
    y: float
    major_size: float
    minor_size: float
    orientation_deg: float
    hits: int = 1
    misses: int = 0
    age: int = 1
    class_conf: int = 65


def _obb_overlaps(
    px: float,
    py: float,
    ox: float,
    oy: float,
    o_maj: float,
    o_min: float,
    o_ori_deg: float,
    pad: float,
) -> bool:
    hdg = math.radians(o_ori_deg)
    ux_h, uy_h = math.sin(hdg), math.cos(hdg)
    dx = px - ox
    dy = py - oy
    hl = 0.5 * max(o_maj, 1.0) + pad
    hw = 0.5 * max(o_min, 0.8) + pad
    return abs(dx * ux_h + dy * uy_h) <= hl and abs(dx * uy_h - dy * ux_h) <= hw


class TrackPromotionGate:
    """
    Stage 2D unified object-list assembler:
      1. Enriches Dynamic D* and Static S* tracks with `z`, `adas_zone`, semantic `class_hint`
         (`PARKED_VEHICLE`, `STATIC_HAZARD`, `POLE`, etc.), and `class_confidence_pct`.
      2. Persistently tracks & promotes ADAS-relevant SceneStructure detections (`POLE` <= 3.5m,
         path-blocking `WALL_BARRIER` <= 2.2m) into integer IDs 20001+ after temporal confirmation.
      3. Strictly suppresses ordinary parallel walls, buildings (> 2.2m), and 100% of FOLIAGE_CURB.
      4. Enforces strict zero-overlap ownership and Option-A confirmed/coasted output hygiene.
    """

    def __init__(self, profile: RadarSensorProfile) -> None:
        self.profile = profile
        self._next_promoted_tid = PROMOTED_TID_START
        self._slots: List[_PromotedSlot] = []

    def reset(self) -> None:
        self._next_promoted_tid = PROMOTED_TID_START
        self._slots.clear()

    def _center_x_at(self, y_m: float, corridor: Optional[RoadCorridorState]) -> float:
        if corridor is None or len(corridor.x_center_m) == 0:
            return 0.0
        idx = int(np.clip(round(y_m) - 1, 0, len(corridor.x_center_m) - 1))
        return float(corridor.x_center_m[idx])

    def _adas_zone(self, d_lat: float) -> int:
        if d_lat <= self.profile.in_path_half_width_m:
            return ADAS_ZONE_IN_PATH
        if d_lat <= self.profile.adjacent_lane_half_width_m:
            return ADAS_ZONE_ADJACENT_LANE
        return ADAS_ZONE_OUTER_CONTEXT

    def _median_z(
        self,
        pt_indices: Tuple[int, ...],
        zr_up: np.ndarray,
        annotations: Optional[PointAnnotations],
    ) -> float:
        if not pt_indices or zr_up.size == 0:
            return 0.0
        vals: List[float] = []
        zt = annotations.z_trust_weight if annotations is not None else None
        for idx in pt_indices:
            if 0 <= idx < zr_up.size:
                if zt is None or (idx < zt.size and float(zt[idx]) >= 0.35):
                    zv = float(zr_up[idx])
                    if math.isfinite(zv):
                        vals.append(zv)
        if not vals:
            return 0.0
        return float(np.median(np.asarray(vals, dtype=np.float64)))

    @staticmethod
    def _classify_static_track(
        st: TrackOutput,
        structs: List[SceneStructureDetection],
        d_lat: float,
    ) -> Tuple[str, int]:
        # Check if aligned with a rescued POLE_EXEMPT structure
        for s in structs:
            if s.label == "POLE_EXEMPT" and math.hypot(st.x - s.cx_m, st.y - s.cy_m) <= 1.25:
                if max(st.major_size, st.minor_size) <= 1.8 and st.excess_snr_mean >= 4.5:
                    return "POLE", min(95, 65 + st.hits * 4)

        maj = max(st.major_size, st.minor_size)
        min_s = min(st.major_size, st.minor_size)
        # Strict vehicle-sized metallic static footprint heuristic (avoids curbs/debris/wall fragments)
        if 2.8 <= maj <= 9.5 and min_s >= 1.2 and (maj * min_s >= 3.5) and st.excess_snr_mean >= 3.0:
            conf = 72 + min(24, st.hits * 3 + (10 if d_lat <= 2.2 else 0))
            return "PARKED_VEHICLE", min(96, conf)

        # In-path guard or compact stationary obstacle
        for s in structs:
            if s.label == "HARD_GUARD" and math.hypot(st.x - s.cx_m, st.y - s.cy_m) <= 1.6:
                return "STATIC_HAZARD", min(92, 65 + st.hits * 4)

        return "STATIC_HAZARD", min(88, 55 + st.hits * 4)

    def _warp_slots(self, ego: EgoState) -> None:
        if ego.is_standstill:
            return
        c_y = math.cos(ego.delta_yaw_rad)
        s_y = math.sin(ego.delta_yaw_rad)
        for sl in self._slots:
            tx = sl.x - ego.delta_x_m
            ty = sl.y - ego.delta_y_m
            sl.x = c_y * tx + s_y * ty
            sl.y = -s_y * tx + c_y * ty
            sl.orientation_deg = (sl.orientation_deg + math.degrees(ego.delta_yaw_rad)) % 180.0

    def apply(
        self,
        dynamic_tracks: List[TrackOutput],
        static_tracks: List[TrackOutput],
        road_corridor: Optional[RoadCorridorState],
        zr_up: np.ndarray,
        annotations: Optional[PointAnnotations],
        ego: EgoState,
    ) -> List[TrackOutput]:
        structs = road_corridor.detected_structures if road_corridor is not None else []

        # 1. Enrich Dynamic Tracks (D1..9999)
        enriched_dyn: List[TrackOutput] = []
        for d in dynamic_tracks:
            if d.state not in (TRACK_STATE_CONFIRMED, TRACK_STATE_COASTED):
                continue
            d_lat = abs(d.x - self._center_x_at(d.y, road_corridor))
            z_med = self._median_z(d.point_indices, zr_up, annotations)
            c_conf = d.confidence_pct if d.class_hint in ("VEHICLE", "VRU") else max(40, d.confidence_pct - 15)
            enriched_dyn.append(
                replace(
                    d,
                    z=z_med,
                    semantic_source=SEMANTIC_SOURCE_DYNAMIC_EKF,
                    adas_zone=self._adas_zone(d_lat),
                    class_confidence_pct=int(np.clip(c_conf, 0, 100)),
                )
            )

        # 2. Enrich Static Tracks (S10001+), veto wall/foliage leaks, & consolidate 1:1 with SceneAnalyzer
        veto_structs = [
            s for s in structs
            if s.label == "FOLIAGE_CURB"
            or (s.label in ("WALL", "BUILDING") and s.min_d_center_m > self.profile.wall_promote_max_d_center_m)
        ]
        guard_structs = [s for s in structs if s.label in ("HARD_GUARD", "ROAD_OBJECT")]

        def _struct_ov(px: float, py: float, s: SceneStructureDetection, pad: float) -> bool:
            ori = (90.0 - math.degrees(s.angle_rad)) % 180.0
            return _obb_overlaps(px, py, s.cx_m, s.cy_m, s.l_maj_m, s.l_min_m, ori, pad)

        cand_stat: List[TrackOutput] = []
        for st in static_tracks:
            if st.state not in (TRACK_STATE_CONFIRMED, TRACK_STATE_COASTED):
                continue
            if any(_obb_overlaps(st.x, st.y, d.x, d.y, d.major_size, d.minor_size, d.orientation_deg, 0.45) for d in enriched_dyn):
                continue
            in_hard_guard = any(_struct_ov(st.x, st.y, gs, 0.45) for gs in guard_structs if gs.label == "HARD_GUARD")
            if (not in_hard_guard) and any(_struct_ov(st.x, st.y, vs, 0.50) for vs in veto_structs):
                continue
            cand_stat.append(st)

        # Consolidate multiple S* fragments inside the same HARD_GUARD / ROAD_OBJECT into 1 object
        owner_by_struct: dict[int, int] = {}
        grouped_indices: set[int] = set()
        # Process highest-maturity tracks first so the oldest/strongest S* ID wins
        order = sorted(range(len(cand_stat)), key=lambda i: (-cand_stat[i].hits, cand_stat[i].tid))
        consolidated_stat: List[TrackOutput] = []
        for i in order:
            st = cand_stat[i]
            matched_si = -1
            for si, gs in enumerate(guard_structs):
                if _struct_ov(st.x, st.y, gs, 0.60):
                    matched_si = si
                    break
            if matched_si >= 0:
                if matched_si in owner_by_struct:
                    grouped_indices.add(i)
                    continue
                owner_by_struct[matched_si] = i
                gs = guard_structs[matched_si]
                if gs.l_maj_m > st.major_size or gs.l_min_m > st.minor_size:
                    st = replace(
                        st,
                        x=float(gs.cx_m),
                        y=float(gs.cy_m),
                        major_size=max(st.major_size, float(gs.l_maj_m)),
                        minor_size=max(st.minor_size, float(gs.l_min_m)),
                        orientation_deg=(90.0 - math.degrees(gs.angle_rad)) % 180.0,
                    )
            consolidated_stat.append(st)

        enriched_stat: List[TrackOutput] = []
        for st in consolidated_stat:
            d_lat = abs(st.x - self._center_x_at(st.y, road_corridor))
            cls_name, c_conf = self._classify_static_track(st, structs, d_lat)
            z_med = self._median_z(st.point_indices, zr_up, annotations)
            enriched_stat.append(
                replace(
                    st,
                    class_hint=cls_name,
                    z=z_med,
                    semantic_source=SEMANTIC_SOURCE_DOGMA_STATIC,
                    adas_zone=self._adas_zone(d_lat),
                    class_confidence_pct=int(np.clip(c_conf, 0, 100)),
                )
            )

        # 3. Collect promotable SceneStructure candidates:
        #    - POLE_EXEMPT within <= pole_promote_max_d_center_m (3.5 m)
        #    - WALL / BUILDING only when path-blocking/closely encroaching (<= wall_promote_max_d_center_m = 2.2 m)
        #    - NEVER FOLIAGE_CURB
        prom_cands: List[Tuple[str, float, float, float, float, float]] = []
        existing_objs = enriched_dyn + enriched_stat
        for s in structs:
            if s.cy_m < 1.0 or s.cy_m > 75.0:
                continue
            if s.label == "POLE_EXEMPT":
                if s.min_d_center_m > self.profile.pole_promote_max_d_center_m:
                    continue
                target_cls = "POLE"
            elif s.label in ("WALL", "BUILDING"):
                if s.min_d_center_m > self.profile.wall_promote_max_d_center_m:
                    continue
                target_cls = "WALL_BARRIER"
            else:
                continue

            # Skip if already owned by a Dynamic D* or Static S* track
            if any(_obb_overlaps(s.cx_m, s.cy_m, t.x, t.y, t.major_size, t.minor_size, t.orientation_deg, 0.55) for t in existing_objs):
                continue

            ori_deg = (90.0 - math.degrees(s.angle_rad)) % 180.0
            prom_cands.append((
                target_cls,
                float(s.cx_m),
                float(s.cy_m),
                max(0.8, float(s.l_maj_m)),
                max(0.7, float(s.l_min_m)),
                ori_deg,
            ))

        # 4. Ego-warp & associate promoted slots (requires hits >= 4 before emission -> zero flicker)
        self._warp_slots(ego)
        matched_c = [False] * len(prom_cands)
        surviving: List[_PromotedSlot] = []
        promoted_tracks: List[TrackOutput] = []

        for sl in self._slots:
            best_j = -1
            best_d = 1.8 if sl.class_hint == "POLE" else 2.5
            for j, (t_cls, cx, cy, maj, min_s, ori) in enumerate(prom_cands):
                if matched_c[j] or t_cls != sl.class_hint:
                    continue
                d = math.hypot(sl.x - cx, sl.y - cy)
                if d < best_d:
                    best_d = d
                    best_j = j

            if best_j >= 0:
                matched_c[best_j] = True
                _, cx, cy, maj, min_s, ori = prom_cands[best_j]
                sl.x = 0.50 * cx + 0.50 * sl.x
                sl.y = 0.50 * cy + 0.50 * sl.y
                sl.major_size = 0.35 * maj + 0.65 * sl.major_size
                sl.minor_size = 0.35 * min_s + 0.65 * sl.minor_size
                sl.orientation_deg = ori
                sl.hits += 1
                sl.age += 1
                sl.misses = 0
                surviving.append(sl)
            else:
                sl.misses += 1
                sl.age += 1
                max_miss = 3 if sl.hits >= 4 else 1
                if sl.misses <= max_miss and 0.5 <= sl.y <= 75.0 and abs(sl.x) <= 8.0:
                    surviving.append(sl)

        for j, (t_cls, cx, cy, maj, min_s, ori) in enumerate(prom_cands):
            if matched_c[j]:
                continue
            tid = self._next_promoted_tid
            self._next_promoted_tid += 1
            surviving.append(
                _PromotedSlot(
                    tid=tid,
                    class_hint=t_cls,
                    x=cx,
                    y=cy,
                    major_size=maj,
                    minor_size=min_s,
                    orientation_deg=ori,
                )
            )

        self._slots = surviving

        for sl in self._slots:
            if sl.hits < 4:
                continue
            if any(
                _obb_overlaps(sl.x, sl.y, t.x, t.y, t.major_size, t.minor_size, t.orientation_deg, 0.45)
                for t in (existing_objs + promoted_tracks)
            ):
                continue
            d_lat = abs(sl.x - self._center_x_at(sl.y, road_corridor))
            state = TRACK_STATE_CONFIRMED if sl.misses == 0 else TRACK_STATE_COASTED
            conf = max(45, min(98, 48 + sl.hits * 8 - sl.misses * 10))
            c_conf = min(96, 62 + sl.hits * 5) if sl.class_hint == "POLE" else min(95, 68 + sl.hits * 4)
            promoted_tracks.append(
                TrackOutput(
                    tid=sl.tid,
                    x=sl.x,
                    y=sl.y,
                    vx=-ego.vx_right_mps,
                    vy=-ego.vy_fwd_mps,
                    ax=0.0,
                    ay=0.0,
                    major_size=sl.major_size,
                    minor_size=sl.minor_size,
                    orientation_deg=sl.orientation_deg,
                    state=state,
                    is_stationary=True,
                    existence_prob=min(0.99, 0.55 + 0.08 * sl.hits),
                    confidence_pct=conf,
                    num_points=0,
                    excess_snr_mean=0.0,
                    class_hint=sl.class_hint,
                    age_frames=sl.age,
                    hits=sl.hits,
                    misses=sl.misses,
                    point_indices=(),
                    z=0.0,
                    semantic_source=SEMANTIC_SOURCE_SCENE_PROMOTED,
                    adas_zone=self._adas_zone(d_lat),
                    class_confidence_pct=c_conf,
                )
            )

        return enriched_dyn + enriched_stat + promoted_tracks
