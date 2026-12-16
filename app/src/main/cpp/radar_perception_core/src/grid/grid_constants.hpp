#pragma once

#include "rpc_types.h"

#include <cmath>

namespace rpc {

constexpr double kGridXMin = -30.0;
constexpr double kGridXMax = 30.0;
constexpr double kGridYMin = 0.0;
constexpr double kGridYMax = 80.0;
constexpr double kGridCellSize = 0.5;
constexpr double kGridInvCellSize = 2.0;

inline int grid_idx(int iy, int ix) {
    return iy * RPC_GRID_NX + ix;
}

inline double grid_cell_center_x(int ix) {
    return kGridXMin + (static_cast<double>(ix) + 0.5) * kGridCellSize;
}

inline double grid_cell_center_y(int iy) {
    return kGridYMin + (static_cast<double>(iy) + 0.5) * kGridCellSize;
}

inline int world_to_ix(double x) {
    return static_cast<int>(std::floor((x - kGridXMin) * kGridInvCellSize));
}

inline int world_to_iy(double y) {
    return static_cast<int>(std::floor((y - kGridYMin) * kGridInvCellSize));
}

inline bool grid_in_bounds(int iy, int ix) {
    return (ix >= 0 && ix < RPC_GRID_NX && iy >= 0 && iy < RPC_GRID_NY);
}

}  // namespace rpc
