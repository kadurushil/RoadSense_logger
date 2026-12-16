"""
RoadSense Standalone Dual-Path Radar Perception Core (Plan #132, Phase 2).

UI-agnostic, zero-SciPy radar point-cloud perception engine designed 1:1 for
Phase 3 zero-GC Kotlin porting and Part 2 Cross-Modal Auto-Labeling / Radar ML.

Public API:
  - RadarSensorProfile
  - RadarPerceptionEngine
  - EgoHint, EgoState, PointAnnotations, TrackOutput, OccupancyGridSnapshot, PerceptionFrameResult
"""

from .engine import RadarPerceptionEngine
from .native_engine import NativeRadarPerceptionEngine, is_native_available
from .profile import RadarSensorProfile
from .data_models import (
    CLUTTER_FOLIAGE,
    CLUTTER_GUARDRAIL,
    CLUTTER_MULTIPATH,
    CLUTTER_NOISE,
    CLUTTER_OBJECT,
    CLUTTER_OVERHEAD_SIGN,
    MOTION_DYNAMIC,
    MOTION_JITTER_AMBIGUOUS,
    MOTION_STATIC,
    MULTIPATH_DOUBLE_BOUNCE,
    MULTIPATH_MIRROR_WALL,
    MULTIPATH_NONE,
    MULTIPATH_SIDELOBE,
    MULTIPATH_WAKE,
    EgoHint,
    EgoState,
    OccupancyGridSnapshot,
    PerceptionFrameResult,
    PointAnnotations,
    TrackOutput,
)

__all__ = [
    "RadarPerceptionEngine",
    "RadarSensorProfile",
    "EgoHint",
    "EgoState",
    "PointAnnotations",
    "TrackOutput",
    "OccupancyGridSnapshot",
    "PerceptionFrameResult",
    "MOTION_STATIC",
    "MOTION_DYNAMIC",
    "MOTION_JITTER_AMBIGUOUS",
    "MULTIPATH_NONE",
    "MULTIPATH_SIDELOBE",
    "MULTIPATH_DOUBLE_BOUNCE",
    "MULTIPATH_WAKE",
    "MULTIPATH_MIRROR_WALL",
    "CLUTTER_OBJECT",
    "CLUTTER_FOLIAGE",
    "CLUTTER_OVERHEAD_SIGN",
    "CLUTTER_GUARDRAIL",
    "CLUTTER_MULTIPATH",
    "CLUTTER_NOISE",
]
