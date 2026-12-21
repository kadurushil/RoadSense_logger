"""
RoadSense Standalone Dual-Path Radar Perception Core (Plan #132 / Plan #137).

UI-agnostic, zero-SciPy radar point-cloud perception engine organized 1:1 with the
C++17 native core (`app/src/main/cpp/radar_perception_core/src/`):

  - tuning.py    : Single-source centralized tuning configuration (TrackerTuning, DEFAULT_TUNING)
  - engine.py    : Top-level orchestrator (RadarPerceptionEngine)
  - ego/         : Stage 0 — Doppler RANSAC & Tiered Ego-Motion / ZUPT
  - physics/     : Stage 1 — Physics Preprocessor & Geometric Multipath Tagger
  - grid/        : Stage 2A — 2D DOGMa Occupancy Grid & Static S* Tracker
  - scene/       : Stage 2A-2/2C/2D — CCL/PCA, 5-Class Classifier, Road Corridor & Track Promoter
  - tracking/    : Stage 2B — Polar DBSCAN, 6D IMM-EKF, Static Arbitration & GTRACK Manager
"""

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
from .ego import EgoMotionEstimator
from .engine import RadarPerceptionEngine
from .grid import StaticOccupancyGrid
from .native_engine import NativeRadarPerceptionEngine, is_native_available
from .physics import PointPhysicsPreprocessor
from .profile import RadarSensorProfile, SceneStructureProfile
from .scene import SceneStructureAnalyzer, TrackPromotionGate
from .tracking import GtrackDynamicTracker, polar_dbscan_2d
from .tuning import DEFAULT_TUNING, TrackerTuning

__all__ = [
    "RadarPerceptionEngine",
    "NativeRadarPerceptionEngine",
    "is_native_available",
    "RadarSensorProfile",
    "SceneStructureProfile",
    "TrackerTuning",
    "DEFAULT_TUNING",
    "EgoMotionEstimator",
    "PointPhysicsPreprocessor",
    "StaticOccupancyGrid",
    "SceneStructureAnalyzer",
    "TrackPromotionGate",
    "GtrackDynamicTracker",
    "polar_dbscan_2d",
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
