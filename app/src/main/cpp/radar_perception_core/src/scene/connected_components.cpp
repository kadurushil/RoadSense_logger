/**
 * ========================================================================================
 * Shared 2D Grid Connected-Components & PCA Impl (`src/scene/connected_components.cpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Provides zero-allocation 2D BEV grid connected-component labeling (`extract_ccl_grid`)
 *   and closed-form 2x2 PCA oriented-bounding-box extraction (`compute_component_pca`),
 *   shared by `StructureClassifier` and `StaticObjectTracker`.
 *
 * HOW IT WORKS:
 *   - `extract_ccl_grid()` runs an iterative BFS using caller-owned `CclWorkspace` arrays
 *     (`visited`, `queue`, `cells`, `comp_offset`, `comp_size`) with configurable
 *     anisotropic search radius `(dy_rad, dx_rad)` to bridge sparse radar gaps.
 *   - `compute_component_pca()` computes centroid, regularized 2x2 covariance eigenvalues
 *     (`+0.04 m^2` floor), principal angle, oriented extents `(l_maj_m, l_min_m)`,
 *     eigenvalue elongation ratio, and distance to the curved road centerline.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/scene/connected_components.py`
 * ========================================================================================
 */

#include "connected_components.hpp"
#include "../grid/grid_constants.hpp"
#include "../math/scalar_utils.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>

namespace rpc {

/**
 * Iterative BFS connected-component labeling over binary `mask[RPC_GRID_CELLS]`.
 * Neighborhood is a box `[cy-dy_rad..cy+dy_rad] x [cx-dx_rad..cx+dx_rad]` clamped to bounds.
 * Packed cell indices are written contiguously into `ws.cells` sliced by `comp_offset`/`comp_size`.
 */
void extract_ccl_grid(
    const uint8_t* mask,
    int dy_rad,
    int dx_rad,
    CclWorkspace& ws
) {
    std::memset(ws.visited, 0, sizeof(ws.visited));
    ws.num_components = 0;
    int32_t total_cells_stored = 0;

    for (int iy = 0; iy < RPC_GRID_NY; ++iy) {
        const int row_base = iy * RPC_GRID_NX;
        for (int ix = 0; ix < RPC_GRID_NX; ++ix) {
            const int start_idx = row_base + ix;
            if (mask[start_idx] == 0 || ws.visited[start_idx] != 0) {
                continue;
            }
            if (ws.num_components >= kMaxCclComponents) {
                return;
            }

            const int32_t comp_idx = ws.num_components;
            ws.comp_offset[comp_idx] = total_cells_stored;
            int32_t q_head = 0;
            int32_t q_tail = 0;
            ws.visited[start_idx] = 1;
            ws.queue[q_tail++] = start_idx;

            while (q_head < q_tail) {
                const int32_t cur = ws.queue[q_head++];
                ws.cells[total_cells_stored++] = cur;
                const int cy = cur / RPC_GRID_NX;
                const int cx = cur - cy * RPC_GRID_NX;

                const int y0 = std::max(0, cy - dy_rad);
                const int y1 = std::min(RPC_GRID_NY - 1, cy + dy_rad);
                const int x0 = std::max(0, cx - dx_rad);
                const int x1 = std::min(RPC_GRID_NX - 1, cx + dx_rad);

                for (int ny = y0; ny <= y1; ++ny) {
                    const int nrow = ny * RPC_GRID_NX;
                    for (int nx = x0; nx <= x1; ++nx) {
                        const int nidx = nrow + nx;
                        if (mask[nidx] != 0 && ws.visited[nidx] == 0) {
                            ws.visited[nidx] = 1;
                            ws.queue[q_tail++] = nidx;
                        }
                    }
                }
            }

            ws.comp_size[comp_idx] = total_cells_stored - ws.comp_offset[comp_idx];
            ++ws.num_components;
        }
    }
}

/**
 * Computes centroid, oriented bounding box (`l_maj_m`, `l_min_m`, `angle_rad`), area,
 * elongation ratio (`l1 / l2`), and signed/min lateral distance to curved centerline `kappa_ema`.
 */
PcaStats compute_component_pca(
    const int32_t* cell_indices,
    int32_t count,
    double kappa_ema
) {
    PcaStats st{};
    if (count <= 0) return st;

    double sum_x = 0.0;
    double sum_y = 0.0;
    double sum_dlat = 0.0;
    double min_d_center = std::numeric_limits<double>::infinity();

    // Pass 1: accumulate centroid (x, y) and lateral offset to curved centerline
    for (int32_t k = 0; k < count; ++k) {
        const int32_t idx = cell_indices[k];
        const int iy = idx / RPC_GRID_NX;
        const int ix = idx - iy * RPC_GRID_NX;
        const double x = grid_cell_center_x(ix);
        const double y = grid_cell_center_y(iy);
        const double xc_line = corridor_center_x(kappa_ema, y);
        const double d_lat = x - xc_line;
        sum_x += x;
        sum_y += y;
        sum_dlat += d_lat;
        const double ad = std::fabs(d_lat);
        if (ad < min_d_center) min_d_center = ad;
    }

    const double inv_n = 1.0 / static_cast<double>(count);
    const double cx_m = sum_x * inv_n;
    const double cy_m = sum_y * inv_n;

    double sum_xx = 0.0;
    double sum_yy = 0.0;
    double sum_xy = 0.0;
    // Pass 2: accumulate 2x2 centered position covariance (sum_xx, sum_yy, sum_xy)
    for (int32_t k = 0; k < count; ++k) {
        const int32_t idx = cell_indices[k];
        const int iy = idx / RPC_GRID_NX;
        const int ix = idx - iy * RPC_GRID_NX;
        const double dx = grid_cell_center_x(ix) - cx_m;
        const double dy = grid_cell_center_y(iy) - cy_m;
        sum_xx += dx * dx;
        sum_yy += dy * dy;
        sum_xy += dx * dy;
    }

    // Regularize 2x2 covariance (+0.04 m^2) so 1-cell clusters stay well-conditioned
    const double cxx = sum_xx * inv_n + 0.04;
    const double cyy = sum_yy * inv_n + 0.04;
    const double cxy = sum_xy * inv_n;
    const double tr = cxx + cyy;
    const double diff = cxx - cyy;
    const double disc = diff * diff + 4.0 * cxy * cxy;
    const double sq = std::sqrt((disc > 0.0) ? disc : 0.0);
    const double l1 = std::max(0.04, 0.5 * (tr + sq));
    const double l2 = std::max(0.04, 0.5 * (tr - sq));
    const double ang = 0.5 * std::atan2(2.0 * cxy, cxx - cyy);
    const double ca = std::cos(ang);
    const double sa = std::sin(ang);

    double u_min = std::numeric_limits<double>::infinity();
    double u_max = -std::numeric_limits<double>::infinity();
    double v_min = std::numeric_limits<double>::infinity();
    double v_max = -std::numeric_limits<double>::infinity();

    // Project every cell into the PCA eigen-frame (u = major, v = minor) for tight OBB spans
    for (int32_t k = 0; k < count; ++k) {
        const int32_t idx = cell_indices[k];
        const int iy = idx / RPC_GRID_NX;
        const int ix = idx - iy * RPC_GRID_NX;
        const double dx = grid_cell_center_x(ix) - cx_m;
        const double dy = grid_cell_center_y(iy) - cy_m;
        const double u = dx * ca + dy * sa;
        const double v = -dx * sa + dy * ca;
        if (u < u_min) u_min = u;
        if (u > u_max) u_max = u;
        if (v < v_min) v_min = v;
        if (v > v_max) v_max = v;
    }

    st.cx_m = cx_m;
    st.cy_m = cy_m;
    st.l_maj_m = (u_max - u_min) + kGridCellSize;
    st.l_min_m = (v_max - v_min) + kGridCellSize;
    st.angle_rad = ang;
    st.area_m2 = static_cast<double>(count) * (kGridCellSize * kGridCellSize);
    st.eig_ratio = l1 / l2;
    st.min_d_center_m = min_d_center;
    st.mean_d_lat_signed_m = sum_dlat * inv_n;
    return st;
}

}  // namespace rpc
