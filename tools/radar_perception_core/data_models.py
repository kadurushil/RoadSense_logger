"""
========================================================================================
Canonical Data Contracts & ID Namespaces (`data_models.py`)
========================================================================================

WHAT THIS FILE DOES:
  Defines the immutable/typed data contracts passed between all pipeline stages and
  external consumers (Foxglove MCAP writers, native C++ ctypes bridge, replay benchmark):
    - Constants: `MOTION_*`, `MULTIPATH_*`, `CLUTTER_*`, `ZONE_*`, `TRACK_STATE_*`,
      `SEMANTIC_SOURCE_*`, `ADAS_ZONE_*`, and TID namespaces (`1..9999` Dynamic,
      `10001+` Static DOGMa, `20001+` Promoted Scene).
    - Dataclasses: `EgoHint`, `EgoState`, `PointAnnotations`, `TrackOutput`,
      `OccupancyGridSnapshot`, `SceneStructureDetection`, `RoadCorridorState`,
      and `PerceptionFrameResult`.

COORDINATE FRAME (Single-Source Radar ISO Convention):
  +x : Right lateral offset (meters)
  +y : Forward longitudinal range (meters)
  +z : Upward elevation above radar plane (meters)
  azimuth = atan2(x, y) rad (+ = right); doppler < 0 approaching; yaw_rate > 0 CCW left.

C++ MIRROR: `app/src/main/cpp/radar_perception_core/include/rpc_types.h`
========================================================================================
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import numpy as np

# Point motion classes
MOTION_STATIC = 0
MOTION_DYNAMIC = 1
MOTION_JITTER_AMBIGUOUS = 2

# Multipath / DSP artifact flags
MULTIPATH_NONE = 0
MULTIPATH_SIDELOBE = 1
MULTIPATH_DOUBLE_BOUNCE = 2
MULTIPATH_WAKE = 3
MULTIPATH_MIRROR_WALL = 4
MULTIPATH_BPM_GHOST = 5
MULTIPATH_PARALLEL_WALL_BOUNCE = 6

# Semantic clutter hints (shared by point annotations and occupancy grid cells)
CLUTTER_OBJECT = 0
CLUTTER_FOLIAGE = 1
CLUTTER_OVERHEAD_SIGN = 2
CLUTTER_GUARDRAIL = 3
CLUTTER_MULTIPATH = 4
CLUTTER_NOISE = 5
CLUTTER_BUILDING = 6

# BEV Scene Zone IDs (per-cell in RoadCorridorState & per-point in PointAnnotations)
ZONE_DRIVABLE_ROAD = 0     # Open free-space corridor ahead of ego
ZONE_ROAD_BOUNDARY = 1     # On a confirmed wall / guardrail / building facade
ZONE_BEYOND_STRUCTURE = 2  # Physically behind a confirmed solid wall or building

# Track lifecycle states (aligned with RoadSense RadarTrack.kt)
TRACK_STATE_FREE = 0
TRACK_STATE_TENTATIVE = 1
TRACK_STATE_CONFIRMED = 3
TRACK_STATE_COASTED = 4
TRACK_STATE_DEAD = 5

# Track ID namespaces
DYNAMIC_TID_START = 1
STATIC_TID_START = 10001
PROMOTED_TID_START = 20001

# Semantic origin of TrackOutput (Plan #136)
SEMANTIC_SOURCE_DYNAMIC_EKF = 0
SEMANTIC_SOURCE_DOGMA_STATIC = 1
SEMANTIC_SOURCE_SCENE_PROMOTED = 2

# Curved ego-trajectory ADAS relevance zones (Plan #136)
ADAS_ZONE_IN_PATH = 0        # |d_lat| <= 1.8 m (direct FCW/AEB corridor)
ADAS_ZONE_ADJACENT_LANE = 1  # 1.8 m < |d_lat| <= 4.2 m (cut-in / shoulder / pole zone)
ADAS_ZONE_OUTER_CONTEXT = 2  # > 4.2 m (informational context)


@dataclass(frozen=True)
class EgoHint:
    """Optional external ego-motion assist (degrades gracefully to pure radar RANSAC when omitted)."""

    can_valid: bool = False
    can_speed_mps: float = float("nan")
    can_yaw_rate_radps: float = float("nan")
    can_imu_stuck: bool = False
    phone_yaw_rate_radps: float = float("nan")
    phone_gyro_norm_radps: float = float("nan")
    gnss_speed_mps: float = float("nan")
    # Direct VCU CAN wheel speed (/can/VCU_Vehicle_Info3 or Info1), bypassing radar TLV5 echo & IIR lag.
    # Positive in both forward & reverse; EgoMotionEstimator resolves sign via Radar RANSAC when reversing.
    wheel_speed_mps: float = float("nan")


@dataclass(frozen=True)
class EgoState:
    """Estimated ego kinematics and exact frame-to-frame sensor displacement for warping & ML stacking."""

    vx_right_mps: float
    vy_fwd_mps: float
    yaw_rate_radps: float
    is_standstill: bool
    source_tier: str  # "can_gyro" | "imu_ransac" | "pure_radar" | "zupt_locked"
    delta_x_m: float
    delta_y_m: float
    delta_yaw_rad: float
    ransac_inlier_ratio: float


@dataclass
class PointAnnotations:
    """Per-point physics annotations & object ownership aligned 1:1 with input TLV 1 point array."""

    range_m: np.ndarray            # float32 (N,)
    azimuth_rad: np.ndarray        # float32 (N,)
    world_vr_mps: np.ndarray       # float32 (N,)
    excess_snr_db: np.ndarray      # float32 (N,)
    z_trust_weight: np.ndarray     # float32 (N,)
    motion_class: np.ndarray       # uint8 (N,)
    multipath_flag: np.ndarray     # uint8 (N,)
    assigned_track_id: np.ndarray  # int32 (N,) -1 if unassigned, 1..9999 dynamic, 10001+ static
    clutter_hint: np.ndarray       # uint8 (N,)
    scene_zone: np.ndarray = field(default_factory=lambda: np.empty(0, dtype=np.uint8))  # uint8 (N,): ZONE_* codes


@dataclass(frozen=True)
class TrackOutput:
    """Unified Dynamic (IDs 1..9999) and Static (IDs 10001+) tracked object output."""

    tid: int
    x: float
    y: float
    vx: float
    vy: float
    ax: float
    ay: float
    major_size: float
    minor_size: float
    orientation_deg: float
    state: int              # 1=TENTATIVE, 3=CONFIRMED, 4=COASTED
    is_stationary: bool
    existence_prob: float   # [0..1]
    confidence_pct: int     # [0..100]
    num_points: int
    excess_snr_mean: float
    class_hint: str         # "VEHICLE" | "VRU" | "PARKED_VEHICLE" | "STATIC_HAZARD" | "POLE" | "WALL_BARRIER" | "UNKNOWN"
    age_frames: int
    hits: int
    misses: int
    point_indices: Tuple[int, ...] = ()
    z: float = 0.0
    semantic_source: int = SEMANTIC_SOURCE_DYNAMIC_EKF
    adas_zone: int = ADAS_ZONE_OUTER_CONTEXT
    class_confidence_pct: int = 0
    p_real_pct: int = 100

    @property
    def is_confirmed_or_coasted(self) -> bool:
        return self.state in (TRACK_STATE_CONFIRMED, TRACK_STATE_COASTED)


@dataclass
class OccupancyGridSnapshot:
    """Compact 2D static occupancy grid snapshot (120 cols x 160 rows @ 0.5 m)."""

    x_min_m: float
    y_min_m: float
    cell_size_m: float
    nx: int
    ny: int
    occ_prob: np.ndarray         # float32 (ny, nx) in [0..1]
    cell_class: np.ndarray       # uint8 (ny, nx): CLUTTER_* codes
    left_guardrail_x: float      # NaN if not detected
    right_guardrail_x: float     # NaN if not detected


@dataclass(frozen=True)
class SceneStructureDetection:
    """Single classified BEV structure from SceneStructureAnalyzer for /radar/sceneanalyzer."""

    label: str              # "BUILDING" | "WALL" | "HARD_GUARD" | "ROAD_OBJECT" | "POLE_EXEMPT"
    cx_m: float             # centroid x (Radar ISO +right)
    cy_m: float             # centroid y (Radar ISO +fwd)
    l_maj_m: float          # PCA major axis extent (m)
    l_min_m: float          # PCA minor axis extent (m)
    angle_rad: float        # PCA major axis angle in Radar ISO (+X toward +Y)
    area_m2: float          # occupied grid area (m^2)
    eig_ratio: float        # elongation l1 / l2
    min_d_center_m: float   # minimum lateral distance to curved ego centerline (m)
    sid: str = ""           # persistent structure ID (e.g. "B1", "W1") for zero-flicker Foxglove labels


@dataclass
class RoadCorridorState:
    """Dynamic free-space road corridor & structural scene prior extracted from StaticOccupancyGrid."""

    y_bins_m: np.ndarray              # float32 (60,) longitudinal centers 1.0..60.0 m
    x_center_m: np.ndarray            # float32 (60,) curvature-predicted ego centerline
    x_left_wall_m: np.ndarray         # float32 (60,) left boundary (NaN if open)
    x_right_wall_m: np.ndarray        # float32 (60,) right boundary (NaN if open)
    left_solid_mask: np.ndarray       # bool (60,) True where backed by confirmed wall/building
    right_solid_mask: np.ndarray      # bool (60,) True where backed by confirmed wall/building
    zone_grid: np.ndarray             # uint8 (160, 120): ZONE_DRIVABLE_ROAD / BOUNDARY / BEYOND
    structure_polylines: List[Tuple[str, List[Tuple[float, float]]]] = field(default_factory=list)
    detected_structures: List[SceneStructureDetection] = field(default_factory=list)
    # Smart obstacle-carved & horizon-limited drivable free-space envelope (20 Hz)
    x_left_free_m: Optional[np.ndarray] = None   # float32 (60,) carved left drivable boundary
    x_right_free_m: Optional[np.ndarray] = None  # float32 (60,) carved right drivable boundary
    drivable_length_m: float = 48.0              # Smoothed unobstructed forward distance (m)
    blocked_by: str = "OPEN"                     # "OPEN" | "DYNAMIC" | "STATIC" | "WALL" | "SQUEEZE"


@dataclass
class PerceptionFrameResult:
    """Complete immutable per-frame output of RadarPerceptionEngine."""

    frame_number: int
    mono_ns: int
    ego_state: EgoState
    point_annotations: PointAnnotations
    tracks: List[TrackOutput] = field(default_factory=list)
    occupancy_grid: OccupancyGridSnapshot | None = None
    road_corridor: RoadCorridorState | None = None
    proc_time_ms: float = 0.0

    @property
    def confirmed_tracks(self) -> List[TrackOutput]:
        return [t for t in self.tracks if t.is_confirmed_or_coasted]
