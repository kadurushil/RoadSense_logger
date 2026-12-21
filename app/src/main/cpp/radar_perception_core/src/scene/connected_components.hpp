#pragma once

/**
 * ========================================================================================
 * Stage 2A-2: 2D Grid CCL & 2x2 PCA Geometry (`src/scene/connected_components.hpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Provides zero-allocation BFS connected-component labeling (`extract_ccl_grid`) and
 *   closed-form 2x2 PCA shape analysis (`compute_component_pca`) over the 160x120 grid.
 *
 * HOW IT WORKS:
 *   - Uses flat packed cell indices (`iy * RPC_GRID_NX + ix`) and a single contiguous
 *     `CclWorkspace` buffer (~240 KB) reused every frame with zero heap allocations.
 *   - Computes eigenvalues/angle analytically (no Eigen/LAPACK dependency).
 *
 * PYTHON MIRROR: `tools/radar_perception_core/scene/connected_components.py`
 * ========================================================================================
 */

#include "rpc_types.h"

#include <cstdint>

namespace rpc {

constexpr int32_t kMaxCclComponents = 512;

/**
 * Flat zero-allocation workspace for connected-component labeling over the 160x120 grid.
 * Each component i occupies `cells[comp_offset[i] .. comp_offset[i] + comp_size[i] - 1]`,
 * where each cell entry is packed as `iy * RPC_GRID_NX + ix`.
 */
struct CclWorkspace {
    uint8_t visited[RPC_GRID_CELLS];
    int32_t queue[RPC_GRID_CELLS];
    int32_t cells[RPC_GRID_CELLS];
    int32_t comp_offset[kMaxCclComponents];
    int32_t comp_size[kMaxCclComponents];
    int32_t num_components = 0;
};

struct PcaStats {
    double cx_m = 0.0;
    double cy_m = 0.0;
    double l_maj_m = 0.0;
    double l_min_m = 0.0;
    double angle_rad = 0.0;
    double area_m2 = 0.0;
    double eig_ratio = 1.0;
    double min_d_center_m = 0.0;
    double mean_d_lat_signed_m = 0.0;
};

/**
 * Extracts all connected components of `mask` (size RPC_GRID_CELLS) using a rectangular
 * gap-bridging neighborhood `[-dy_rad..+dy_rad] x [-dx_rad..+dx_rad]`.
 */
void extract_ccl_grid(
    const uint8_t* mask,
    int dy_rad,
    int dx_rad,
    CclWorkspace& ws
);

/**
 * Computes closed-form 2x2 PCA geometry and lateral offset relative to curved ego centerline
 * `x_c(y) = -0.5 * kappa * y^2` for a list of packed grid cell indices (`iy * NX + ix`).
 */
PcaStats compute_component_pca(
    const int32_t* cell_indices,
    int32_t count,
    double kappa_ema
);

}  // namespace rpc
