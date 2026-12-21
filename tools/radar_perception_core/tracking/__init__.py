"""Stage 2B: Dynamic Multi-Target Tracking (Polar DBSCAN, IMM-EKF, Arbitration, GTRACK)."""

from .gtrack_manager import GtrackDynamicTracker
from .imm_ekf import (
    build_cv_ca_F_Q,
    ego_compensate_state,
    imm_fuse,
    imm_predict,
    imm_update_polar,
    polar_measurement_model,
    sigmoid,
    wrap_angle,
)
from .polar_dbscan import polar_dbscan_2d
from .static_arbitration import (
    allow_dynamic_birth_on_static,
    classify_static_overlap,
    should_prune_by_static_dominance,
)

__all__ = [
    "GtrackDynamicTracker",
    "polar_dbscan_2d",
    "build_cv_ca_F_Q",
    "ego_compensate_state",
    "polar_measurement_model",
    "imm_fuse",
    "imm_predict",
    "imm_update_polar",
    "sigmoid",
    "wrap_angle",
    "classify_static_overlap",
    "allow_dynamic_birth_on_static",
    "should_prune_by_static_dominance",
]
