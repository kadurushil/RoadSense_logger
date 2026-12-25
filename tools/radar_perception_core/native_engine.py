"""
========================================================================================
C++17 Native Engine ctypes Bridge (`native_engine.py`)
========================================================================================

WHAT THIS FILE DOES:
  Provides `NativeRadarPerceptionEngine`, a drop-in, API-identical replacement for
  `RadarPerceptionEngine` (`engine.py`) backed by `bin/radar_perception.dll`.

HOW IT WORKS:
  - Loads the shared C++17 library compiled from `app/src/main/cpp/radar_perception_core/`
    (the exact same C++ source used by the Android NDK JNI live engine).
  - Marshals `RadarSensorProfile` and per-frame NumPy arrays into packed C structs
    (`rpc_types.h`) with zero SciPy overhead, delivering ~10x faster execution (~0.5 ms/frame)
    for high-speed MCAP conversion and replay benchmarks.
========================================================================================
"""

from __future__ import annotations

import ctypes
import math
import os
import sys
from pathlib import Path
from typing import List, Optional, Tuple

import numpy as np

from .data_models import (
    EgoHint,
    EgoState,
    OccupancyGridSnapshot,
    PerceptionFrameResult,
    PointAnnotations,
    RoadCorridorState,
    SceneStructureDetection,
    TrackOutput,
)
from .profile import RadarSensorProfile

RPC_MAX_POINTS = 1024
RPC_MAX_TRACKS = 128
RPC_MAX_STRUCTURES = 64
RPC_GRID_NX = 120
RPC_GRID_NY = 160
RPC_GRID_CELLS = RPC_GRID_NX * RPC_GRID_NY
RPC_N_Y_BINS = 60
RPC_AZ_LUT_MAX = 32

_TIER_NAMES = {
    0: "can_gyro",
    1: "imu_ransac",
    2: "pure_radar",
    3: "zupt_locked",
}

_CLASS_NAMES = {
    0: "UNKNOWN",
    1: "VEHICLE",
    2: "VRU",
    3: "STATIC_OBSTACLE",
    4: "PARKED_VEHICLE",
    5: "STATIC_HAZARD",
    6: "POLE",
    7: "WALL_BARRIER",
    8: "CAR",
    9: "TRUCK_BUS",
    10: "TWO_WHEELER",
    11: "PEDESTRIAN",
}

_STRUCT_LABELS = {
    0: "BUILDING",
    1: "WALL",
    2: "HARD_GUARD",
    3: "ROAD_OBJECT",
    4: "POLE_EXEMPT",
    5: "FOLIAGE_CURB",
}


class _RpcProfileC(ctypes.Structure):
    _fields_ = [
        ("sigma_r_m", ctypes.c_float),
        ("sigma_theta_deg_boresight", ctypes.c_float),
        ("sigma_vr_mps_floor", ctypes.c_float),
        ("static_doppler_floor_mps", ctypes.c_float),
        ("moving_world_vr_static_gate_mps", ctypes.c_float),
        ("sigma_z0_m", ctypes.c_float),
        ("sigma_z_per_meter_range", ctypes.c_float),
        ("z_reliable_max_range_m", ctypes.c_float),
        ("overhead_z_min_m", ctypes.c_float),
        ("ground_z_max_m", ctypes.c_float),
        ("cfar_snr_ref_db", ctypes.c_float),
        ("cfar_snr_slope_db_per_dec", ctypes.c_float),
        ("lut_len", ctypes.c_int32),
        ("azimuth_grid_deg", ctypes.c_float * RPC_AZ_LUT_MAX),
        ("two_way_gain_lut_db", ctypes.c_float * RPC_AZ_LUT_MAX),
        ("foliage_excess_snr_max_db", ctypes.c_float),
        ("foliage_snr_var_min_db2", ctypes.c_float),
        ("foliage_micro_doppler_min_mps", ctypes.c_float),
        ("sidelobe_dr_m", ctypes.c_float),
        ("sidelobe_dvr_mps", ctypes.c_float),
        ("sidelobe_min_daz_deg", ctypes.c_float),
        ("sidelobe_min_dsnr_db", ctypes.c_float),
        ("double_bounce_dr_m", ctypes.c_float),
        ("double_bounce_dvr_mps", ctypes.c_float),
        ("double_bounce_max_daz_deg", ctypes.c_float),
        ("double_bounce_min_dsnr_db", ctypes.c_float),
        ("wake_behind_min_m", ctypes.c_float),
        ("wake_behind_max_m", ctypes.c_float),
        ("wake_max_daz_deg", ctypes.c_float),
        ("wake_min_dsnr_db", ctypes.c_float),
        ("mount_x_right_m", ctypes.c_float),
        ("mount_y_fwd_m", ctypes.c_float),
        ("phone_yaw_sign", ctypes.c_float),
        ("bpm_unambiguous_vel_mps", ctypes.c_float),
        ("z_sign", ctypes.c_float),
        ("enable_semantic_promotion", ctypes.c_int32),
        ("pole_promote_max_d_center_m", ctypes.c_float),
        ("wall_promote_max_d_center_m", ctypes.c_float),
        ("in_path_half_width_m", ctypes.c_float),
        ("adjacent_lane_half_width_m", ctypes.c_float),
        ("stage_b_mode", ctypes.c_int32),
    ]


class _RpcEgoHintC(ctypes.Structure):
    _fields_ = [
        ("can_valid", ctypes.c_int32),
        ("can_speed_mps", ctypes.c_float),
        ("can_yaw_rate_radps", ctypes.c_float),
        ("can_imu_stuck", ctypes.c_int32),
        ("phone_yaw_rate_radps", ctypes.c_float),
        ("phone_gyro_norm_radps", ctypes.c_float),
        ("gnss_speed_mps", ctypes.c_float),
        ("wheel_speed_mps", ctypes.c_float),
    ]


class _RpcEgoStateC(ctypes.Structure):
    _fields_ = [
        ("vx_right_mps", ctypes.c_float),
        ("vy_fwd_mps", ctypes.c_float),
        ("yaw_rate_radps", ctypes.c_float),
        ("is_standstill", ctypes.c_int32),
        ("source_tier", ctypes.c_int32),
        ("delta_x_m", ctypes.c_float),
        ("delta_y_m", ctypes.c_float),
        ("delta_yaw_rad", ctypes.c_float),
        ("ransac_inlier_ratio", ctypes.c_float),
    ]


class _RpcTrackOutputC(ctypes.Structure):
    _fields_ = [
        ("tid", ctypes.c_int32),
        ("x", ctypes.c_float),
        ("y", ctypes.c_float),
        ("vx", ctypes.c_float),
        ("vy", ctypes.c_float),
        ("ax", ctypes.c_float),
        ("ay", ctypes.c_float),
        ("major_size", ctypes.c_float),
        ("minor_size", ctypes.c_float),
        ("orientation_deg", ctypes.c_float),
        ("state", ctypes.c_int32),
        ("is_stationary", ctypes.c_int32),
        ("existence_prob", ctypes.c_float),
        ("confidence_pct", ctypes.c_int32),
        ("num_points", ctypes.c_int32),
        ("excess_snr_mean", ctypes.c_float),
        ("class_hint", ctypes.c_int32),
        ("age_frames", ctypes.c_int32),
        ("hits", ctypes.c_int32),
        ("misses", ctypes.c_int32),
        ("z", ctypes.c_float),
        ("semantic_source", ctypes.c_int32),
        ("adas_zone", ctypes.c_int32),
        ("class_confidence_pct", ctypes.c_int32),
        ("p_real_pct", ctypes.c_int32),
    ]


class _RpcSceneStructureC(ctypes.Structure):
    _fields_ = [
        ("label", ctypes.c_int32),
        ("sid_num", ctypes.c_int32),
        ("cx_m", ctypes.c_float),
        ("cy_m", ctypes.c_float),
        ("l_maj_m", ctypes.c_float),
        ("l_min_m", ctypes.c_float),
        ("angle_rad", ctypes.c_float),
        ("area_m2", ctypes.c_float),
        ("eig_ratio", ctypes.c_float),
        ("min_d_center_m", ctypes.c_float),
    ]


class _RpcFrameOutputC(ctypes.Structure):
    _fields_ = [
        ("ego_state", _RpcEgoStateC),
        ("proc_time_ms", ctypes.c_float),
        ("left_guardrail_x", ctypes.c_float),
        ("right_guardrail_x", ctypes.c_float),
        ("out_range_m", ctypes.POINTER(ctypes.c_float)),
        ("out_azimuth_rad", ctypes.POINTER(ctypes.c_float)),
        ("out_world_vr_mps", ctypes.POINTER(ctypes.c_float)),
        ("out_excess_snr_db", ctypes.POINTER(ctypes.c_float)),
        ("out_z_trust_weight", ctypes.POINTER(ctypes.c_float)),
        ("out_motion_class", ctypes.POINTER(ctypes.c_uint8)),
        ("out_multipath_flag", ctypes.POINTER(ctypes.c_uint8)),
        ("out_assigned_track_id", ctypes.POINTER(ctypes.c_int32)),
        ("out_clutter_hint", ctypes.POINTER(ctypes.c_uint8)),
        ("out_scene_zone", ctypes.POINTER(ctypes.c_uint8)),
        ("out_tracks", ctypes.POINTER(_RpcTrackOutputC)),
        ("tracks_capacity", ctypes.c_int32),
        ("num_tracks", ctypes.c_int32),
        ("out_structures", ctypes.POINTER(_RpcSceneStructureC)),
        ("structures_capacity", ctypes.c_int32),
        ("num_structures", ctypes.c_int32),
        ("out_y_bins_m", ctypes.POINTER(ctypes.c_float)),
        ("out_x_center_m", ctypes.POINTER(ctypes.c_float)),
        ("out_x_left_wall_m", ctypes.POINTER(ctypes.c_float)),
        ("out_x_right_wall_m", ctypes.POINTER(ctypes.c_float)),
        ("out_left_solid_mask", ctypes.POINTER(ctypes.c_uint8)),
        ("out_right_solid_mask", ctypes.POINTER(ctypes.c_uint8)),
        ("build_grid_snapshot", ctypes.c_int32),
        ("out_occ_prob", ctypes.POINTER(ctypes.c_float)),
        ("out_cell_class", ctypes.POINTER(ctypes.c_uint8)),
        ("out_zone_grid", ctypes.POINTER(ctypes.c_uint8)),
        ("out_x_left_free_m", ctypes.POINTER(ctypes.c_float)),
        ("out_x_right_free_m", ctypes.POINTER(ctypes.c_float)),
        ("drivable_length_m", ctypes.c_float),
        ("blocked_by", ctypes.c_int32),
    ]


_BLOCKED_NAMES = {
    0: "OPEN",
    1: "DYNAMIC",
    2: "STATIC",
    3: "WALL",
    4: "SQUEEZE",
}


def default_native_lib_path() -> Path:
    env_override = os.environ.get("RPC_NATIVE_DLL")
    if env_override:
        return Path(env_override)
    lib_name = (
        "radar_perception.dll"
        if os.name == "nt"
        else ("libradar_perception.dylib" if sys.platform == "darwin" else "libradar_perception.so")
    )
    return Path(__file__).resolve().parent / "bin" / lib_name


def is_native_available(lib_path: Optional[Path] = None) -> bool:
    p = lib_path or default_native_lib_path()
    return p.is_file()


_CACHED_LIB: Optional[ctypes.CDLL] = None


def _load_native_lib(lib_path: Optional[Path] = None) -> ctypes.CDLL:
    global _CACHED_LIB
    if _CACHED_LIB is not None and lib_path is None:
        return _CACHED_LIB

    path = lib_path or default_native_lib_path()
    if not path.is_file():
        raise FileNotFoundError(
            f"Native library not found at {path}. Build it with:\n"
            f"  conda run -n roadsense-mcap python tools/radar_perception_core/build_native.py"
        )

    lib = ctypes.CDLL(str(path))
    lib.rpc_profile_init_default.argtypes = [ctypes.POINTER(_RpcProfileC)]
    lib.rpc_profile_init_default.restype = None

    lib.rpc_engine_create.argtypes = [ctypes.POINTER(_RpcProfileC)]
    lib.rpc_engine_create.restype = ctypes.c_void_p

    lib.rpc_engine_destroy.argtypes = [ctypes.c_void_p]
    lib.rpc_engine_destroy.restype = None

    lib.rpc_engine_reset.argtypes = [ctypes.c_void_p]
    lib.rpc_engine_reset.restype = None

    lib.rpc_engine_process_frame.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int32,
        ctypes.POINTER(ctypes.c_float),
        ctypes.POINTER(ctypes.c_float),
        ctypes.POINTER(ctypes.c_float),
        ctypes.POINTER(ctypes.c_float),
        ctypes.POINTER(ctypes.c_float),
        ctypes.c_float,
        ctypes.POINTER(_RpcEgoHintC),
        ctypes.POINTER(_RpcFrameOutputC),
    ]
    lib.rpc_engine_process_frame.restype = ctypes.c_int32

    lib.rpc_api_version.argtypes = []
    lib.rpc_api_version.restype = ctypes.c_int32

    if lib_path is None:
        _CACHED_LIB = lib
    return lib


def _profile_to_c(profile: RadarSensorProfile) -> _RpcProfileC:
    c = _RpcProfileC()
    c.sigma_r_m = float(profile.sigma_r_m)
    c.sigma_theta_deg_boresight = float(profile.sigma_theta_deg_boresight)
    c.sigma_vr_mps_floor = float(profile.sigma_vr_mps_floor)
    c.static_doppler_floor_mps = float(profile.static_doppler_floor_mps)
    c.moving_world_vr_static_gate_mps = float(profile.moving_world_vr_static_gate_mps)
    c.sigma_z0_m = float(profile.sigma_z0_m)
    c.sigma_z_per_meter_range = float(profile.sigma_z_per_meter_range)
    c.z_reliable_max_range_m = float(profile.z_reliable_max_range_m)
    c.overhead_z_min_m = float(profile.overhead_z_min_m)
    c.ground_z_max_m = float(profile.ground_z_max_m)
    c.cfar_snr_ref_db = float(profile.cfar_snr_ref_db)
    c.cfar_snr_slope_db_per_dec = float(profile.cfar_snr_slope_db_per_dec)
    n_lut = min(len(profile.azimuth_grid_deg), len(profile.two_way_gain_lut_db), RPC_AZ_LUT_MAX)
    c.lut_len = n_lut
    for i in range(n_lut):
        c.azimuth_grid_deg[i] = float(profile.azimuth_grid_deg[i])
        c.two_way_gain_lut_db[i] = float(profile.two_way_gain_lut_db[i])
    c.foliage_excess_snr_max_db = float(profile.foliage_excess_snr_max_db)
    c.foliage_snr_var_min_db2 = float(profile.foliage_snr_var_min_db2)
    c.foliage_micro_doppler_min_mps = float(profile.foliage_micro_doppler_min_mps)
    c.sidelobe_dr_m = float(profile.sidelobe_dr_m)
    c.sidelobe_dvr_mps = float(profile.sidelobe_dvr_mps)
    c.sidelobe_min_daz_deg = float(profile.sidelobe_min_daz_deg)
    c.sidelobe_min_dsnr_db = float(profile.sidelobe_min_dsnr_db)
    c.double_bounce_dr_m = float(profile.double_bounce_dr_m)
    c.double_bounce_dvr_mps = float(profile.double_bounce_dvr_mps)
    c.double_bounce_max_daz_deg = float(profile.double_bounce_max_daz_deg)
    c.double_bounce_min_dsnr_db = float(profile.double_bounce_min_dsnr_db)
    c.wake_behind_min_m = float(profile.wake_behind_min_m)
    c.wake_behind_max_m = float(profile.wake_behind_max_m)
    c.wake_max_daz_deg = float(profile.wake_max_daz_deg)
    c.wake_min_dsnr_db = float(profile.wake_min_dsnr_db)
    c.mount_x_right_m = float(profile.mount_x_right_m)
    c.mount_y_fwd_m = float(profile.mount_y_fwd_m)
    c.phone_yaw_sign = float(profile.phone_yaw_sign)
    c.bpm_unambiguous_vel_mps = float(profile.bpm_unambiguous_vel_mps)
    c.z_sign = float(profile.z_sign)
    c.enable_semantic_promotion = 1 if profile.enable_semantic_promotion else 0
    c.pole_promote_max_d_center_m = float(profile.pole_promote_max_d_center_m)
    c.wall_promote_max_d_center_m = float(profile.wall_promote_max_d_center_m)
    c.in_path_half_width_m = float(profile.in_path_half_width_m)
    c.adjacent_lane_half_width_m = float(profile.adjacent_lane_half_width_m)
    c.stage_b_mode = int(getattr(profile, "stage_b_mode", 2))
    return c


class NativeRadarPerceptionEngine:
    """
    Drop-in C++17 native engine matching `RadarPerceptionEngine.process_frame(...)`.
    Pre-allocates all scratch arrays once so per-frame ctypes overhead is < 0.05 ms.
    """

    def __init__(
        self,
        profile: Optional[RadarSensorProfile] = None,
        lib_path: Optional[Path] = None,
    ) -> None:
        self.profile = profile or RadarSensorProfile.load_default()
        self._lib = _load_native_lib(lib_path)
        c_prof = _profile_to_c(self.profile)
        self._handle = self._lib.rpc_engine_create(ctypes.byref(c_prof))
        if not self._handle:
            raise RuntimeError("rpc_engine_create returned NULL")

        # Pre-allocated contiguous scratch buffers
        self._range_m = np.empty(RPC_MAX_POINTS, dtype=np.float32)
        self._az_rad = np.empty(RPC_MAX_POINTS, dtype=np.float32)
        self._world_vr = np.empty(RPC_MAX_POINTS, dtype=np.float32)
        self._excess_snr = np.empty(RPC_MAX_POINTS, dtype=np.float32)
        self._z_trust = np.empty(RPC_MAX_POINTS, dtype=np.float32)
        self._motion = np.empty(RPC_MAX_POINTS, dtype=np.uint8)
        self._mp_flag = np.empty(RPC_MAX_POINTS, dtype=np.uint8)
        self._assigned_tid = np.empty(RPC_MAX_POINTS, dtype=np.int32)
        self._clutter = np.empty(RPC_MAX_POINTS, dtype=np.uint8)
        self._scene_zone = np.empty(RPC_MAX_POINTS, dtype=np.uint8)

        self._tracks_c = (_RpcTrackOutputC * RPC_MAX_TRACKS)()
        self._structs_c = (_RpcSceneStructureC * RPC_MAX_STRUCTURES)()

        self._y_bins = np.empty(RPC_N_Y_BINS, dtype=np.float32)
        self._x_center = np.empty(RPC_N_Y_BINS, dtype=np.float32)
        self._x_left = np.empty(RPC_N_Y_BINS, dtype=np.float32)
        self._x_right = np.empty(RPC_N_Y_BINS, dtype=np.float32)
        self._x_left_free = np.empty(RPC_N_Y_BINS, dtype=np.float32)
        self._x_right_free = np.empty(RPC_N_Y_BINS, dtype=np.float32)
        self._left_solid = np.empty(RPC_N_Y_BINS, dtype=np.uint8)
        self._right_solid = np.empty(RPC_N_Y_BINS, dtype=np.uint8)

        self._occ_prob = np.empty((RPC_GRID_NY, RPC_GRID_NX), dtype=np.float32)
        self._cell_class = np.empty((RPC_GRID_NY, RPC_GRID_NX), dtype=np.uint8)
        self._zone_grid = np.empty((RPC_GRID_NY, RPC_GRID_NX), dtype=np.uint8)

        # Pre-wire constant pointers on output struct
        self._out = _RpcFrameOutputC()
        self._out.out_range_m = self._range_m.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
        self._out.out_azimuth_rad = self._az_rad.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
        self._out.out_world_vr_mps = self._world_vr.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
        self._out.out_excess_snr_db = self._excess_snr.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
        self._out.out_z_trust_weight = self._z_trust.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
        self._out.out_motion_class = self._motion.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8))
        self._out.out_multipath_flag = self._mp_flag.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8))
        self._out.out_assigned_track_id = self._assigned_tid.ctypes.data_as(ctypes.POINTER(ctypes.c_int32))
        self._out.out_clutter_hint = self._clutter.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8))
        self._out.out_scene_zone = self._scene_zone.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8))
        self._out.out_tracks = self._tracks_c
        self._out.tracks_capacity = RPC_MAX_TRACKS
        self._out.out_structures = self._structs_c
        self._out.structures_capacity = RPC_MAX_STRUCTURES
        self._out.out_y_bins_m = self._y_bins.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
        self._out.out_x_center_m = self._x_center.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
        self._out.out_x_left_wall_m = self._x_left.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
        self._out.out_x_right_wall_m = self._x_right.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
        self._out.out_left_solid_mask = self._left_solid.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8))
        self._out.out_right_solid_mask = self._right_solid.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8))
        self._out.out_occ_prob = self._occ_prob.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
        self._out.out_cell_class = self._cell_class.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8))
        self._out.out_zone_grid = self._zone_grid.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8))
        self._out.out_x_left_free_m = self._x_left_free.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
        self._out.out_x_right_free_m = self._x_right_free.ctypes.data_as(ctypes.POINTER(ctypes.c_float))

    def close(self) -> None:
        if getattr(self, "_handle", None):
            self._lib.rpc_engine_destroy(self._handle)
            self._handle = None

    def __del__(self) -> None:
        self.close()

    def reset(self) -> None:
        if self._handle:
            self._lib.rpc_engine_reset(self._handle)

    def process_frame(
        self,
        xr: np.ndarray,
        yr: np.ndarray,
        zr: np.ndarray,
        vr: np.ndarray,
        snr_db: np.ndarray,
        dt_s: float = 0.05,
        ego_hint: Optional[EgoHint] = None,
        frame_number: int = 0,
        mono_ns: int = 0,
        build_grid_snapshot: bool = True,
    ) -> PerceptionFrameResult:
        n = min(int(xr.size), RPC_MAX_POINTS)
        if n > 0:
            xr_f = np.ascontiguousarray(xr[:n], dtype=np.float32)
            yr_f = np.ascontiguousarray(yr[:n], dtype=np.float32)
            zr_f = np.ascontiguousarray(zr[:n], dtype=np.float32)
            vr_f = np.ascontiguousarray(vr[:n], dtype=np.float32)
            sn_f = np.ascontiguousarray(snr_db[:n], dtype=np.float32)
            px = xr_f.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
            py = yr_f.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
            pz = zr_f.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
            pv = vr_f.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
            ps = sn_f.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
        else:
            px = py = pz = pv = ps = None

        hint_ptr = None
        if ego_hint is not None:
            h = _RpcEgoHintC()
            h.can_valid = 1 if ego_hint.can_valid else 0
            h.can_speed_mps = float(ego_hint.can_speed_mps)
            h.can_yaw_rate_radps = float(ego_hint.can_yaw_rate_radps)
            h.can_imu_stuck = 1 if ego_hint.can_imu_stuck else 0
            h.phone_yaw_rate_radps = float(ego_hint.phone_yaw_rate_radps)
            h.phone_gyro_norm_radps = float(ego_hint.phone_gyro_norm_radps)
            h.gnss_speed_mps = float(ego_hint.gnss_speed_mps)
            h.wheel_speed_mps = float(ego_hint.wheel_speed_mps)
            hint_ptr = ctypes.byref(h)

        self._out.build_grid_snapshot = 1 if build_grid_snapshot else 0
        rc = self._lib.rpc_engine_process_frame(
            self._handle,
            n,
            px,
            py,
            pz,
            pv,
            ps,
            float(dt_s),
            hint_ptr,
            ctypes.byref(self._out),
        )
        if rc != 0:
            raise RuntimeError(f"rpc_engine_process_frame failed with code {rc}")

        e = self._out.ego_state
        ego = EgoState(
            vx_right_mps=float(e.vx_right_mps),
            vy_fwd_mps=float(e.vy_fwd_mps),
            yaw_rate_radps=float(e.yaw_rate_radps),
            is_standstill=bool(e.is_standstill),
            source_tier=_TIER_NAMES.get(int(e.source_tier), "pure_radar"),
            delta_x_m=float(e.delta_x_m),
            delta_y_m=float(e.delta_y_m),
            delta_yaw_rad=float(e.delta_yaw_rad),
            ransac_inlier_ratio=float(e.ransac_inlier_ratio),
        )

        annotations = PointAnnotations(
            range_m=self._range_m[:n].copy(),
            azimuth_rad=self._az_rad[:n].copy(),
            world_vr_mps=self._world_vr[:n].copy(),
            excess_snr_db=self._excess_snr[:n].copy(),
            z_trust_weight=self._z_trust[:n].copy(),
            motion_class=self._motion[:n].copy(),
            multipath_flag=self._mp_flag[:n].copy(),
            assigned_track_id=self._assigned_tid[:n].copy(),
            clutter_hint=self._clutter[:n].copy(),
            scene_zone=self._scene_zone[:n].copy(),
        )

        tracks: List[TrackOutput] = []
        for i in range(int(self._out.num_tracks)):
            tc = self._tracks_c[i]
            tracks.append(
                TrackOutput(
                    tid=int(tc.tid),
                    x=float(tc.x),
                    y=float(tc.y),
                    vx=float(tc.vx),
                    vy=float(tc.vy),
                    ax=float(tc.ax),
                    ay=float(tc.ay),
                    major_size=float(tc.major_size),
                    minor_size=float(tc.minor_size),
                    orientation_deg=float(tc.orientation_deg),
                    state=int(tc.state),
                    is_stationary=bool(tc.is_stationary),
                    existence_prob=float(tc.existence_prob),
                    confidence_pct=int(tc.confidence_pct),
                    num_points=int(tc.num_points),
                    excess_snr_mean=float(tc.excess_snr_mean),
                    class_hint=_CLASS_NAMES.get(int(tc.class_hint), "UNKNOWN"),
                    age_frames=int(tc.age_frames),
                    hits=int(tc.hits),
                    misses=int(tc.misses),
                    point_indices=(),
                    z=float(tc.z),
                    semantic_source=int(tc.semantic_source),
                    adas_zone=int(tc.adas_zone),
                    class_confidence_pct=int(tc.class_confidence_pct),
                    p_real_pct=int(tc.p_real_pct),
                )
            )

        structs: List[SceneStructureDetection] = []
        for i in range(int(self._out.num_structures)):
            sc = self._structs_c[i]
            lbl = _STRUCT_LABELS.get(int(sc.label), "ROAD_OBJECT")
            sid = ""
            if sc.sid_num > 0:
                if lbl == "BUILDING":
                    sid = f"B{sc.sid_num}"
                elif lbl == "FOLIAGE_CURB":
                    sid = f"F{sc.sid_num}"
                else:
                    sid = f"W{sc.sid_num}"
            structs.append(
                SceneStructureDetection(
                    label=lbl,
                    cx_m=float(sc.cx_m),
                    cy_m=float(sc.cy_m),
                    l_maj_m=float(sc.l_maj_m),
                    l_min_m=float(sc.l_min_m),
                    angle_rad=float(sc.angle_rad),
                    area_m2=float(sc.area_m2),
                    eig_ratio=float(sc.eig_ratio),
                    min_d_center_m=float(sc.min_d_center_m),
                    sid=sid,
                )
            )

        grid_snap: Optional[OccupancyGridSnapshot] = None
        if build_grid_snapshot:
            grid_snap = OccupancyGridSnapshot(
                x_min_m=-30.0,
                y_min_m=0.0,
                cell_size_m=0.5,
                nx=RPC_GRID_NX,
                ny=RPC_GRID_NY,
                occ_prob=self._occ_prob.copy(),
                cell_class=self._cell_class.copy(),
                left_guardrail_x=float(self._out.left_guardrail_x),
                right_guardrail_x=float(self._out.right_guardrail_x),
            )

        corridor = RoadCorridorState(
            y_bins_m=self._y_bins.copy(),
            x_center_m=self._x_center.copy(),
            x_left_wall_m=self._x_left.copy(),
            x_right_wall_m=self._x_right.copy(),
            left_solid_mask=self._left_solid.astype(bool),
            right_solid_mask=self._right_solid.astype(bool),
            zone_grid=self._zone_grid.copy(),
            structure_polylines=[],
            detected_structures=structs,
            x_left_free_m=self._x_left_free.copy(),
            x_right_free_m=self._x_right_free.copy(),
            drivable_length_m=float(self._out.drivable_length_m),
            blocked_by=_BLOCKED_NAMES.get(int(self._out.blocked_by), "OPEN"),
        )

        return PerceptionFrameResult(
            frame_number=frame_number,
            mono_ns=mono_ns,
            ego_state=ego,
            point_annotations=annotations,
            tracks=tracks,
            occupancy_grid=grid_snap,
            road_corridor=corridor,
            proc_time_ms=float(self._out.proc_time_ms),
        )
