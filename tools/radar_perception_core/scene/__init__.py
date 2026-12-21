"""Stage 2A-2, 2C, 2D: Scene Classifier, Road Corridor, Free-Space & Track Promoter."""

from .connected_components import (
    compute_behind_free_frac,
    compute_component_pca,
    extract_ccl,
    obb_overlaps,
    point_in_obb,
)
from .road_corridor import SceneStructureAnalyzer
from .structure_classifier import StructureClassifier
from .track_promoter import TrackPromotionGate

__all__ = [
    "SceneStructureAnalyzer",
    "StructureClassifier",
    "TrackPromotionGate",
    "extract_ccl",
    "compute_component_pca",
    "compute_behind_free_frac",
    "point_in_obb",
    "obb_overlaps",
]
