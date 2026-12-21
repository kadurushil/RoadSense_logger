/**
 * ========================================================================================
 * C ABI Trampoline Implementation (`src/rpc_api.cpp`)
 * ========================================================================================
 *
 * WHAT THIS FILE DOES:
 *   Bridges the exported `extern "C"` functions in `include/rpc_api.h` to the internal C++
 *   `rpc::RadarPerceptionEngine` and `rpc::SensorProfile` classes.
 *
 * HOW IT WORKS:
 *   - Wraps `rpc::RadarPerceptionEngine` inside `struct RpcEngineHandle`.
 *   - Uses `new (std::nothrow)` in `rpc_engine_create()` so allocation failure returns
 *     `nullptr` safely across the C/JNI/ctypes boundary instead of throwing.
 *   - Guards every entry point against null handles or null output pointers.
 *
 * PYTHON MIRROR: `tools/radar_perception_core/native_engine.py`
 * ========================================================================================
 */

#include "rpc_api.h"
#include "engine.hpp"
#include "profile/sensor_profile.hpp"

#include <new>

struct RpcEngineHandle {
    rpc::RadarPerceptionEngine engine;
    explicit RpcEngineHandle(const RpcProfile* profile) : engine(profile) {}
};

extern "C" {

RPC_API void rpc_profile_init_default(RpcProfile* out_profile) {
    if (out_profile == nullptr) return;
    *out_profile = rpc::SensorProfile::make_default_raw();
}

RPC_API RpcEngineHandle* rpc_engine_create(const RpcProfile* profile) {
    return new (std::nothrow) RpcEngineHandle(profile);
}

RPC_API void rpc_engine_destroy(RpcEngineHandle* handle) {
    delete handle;
}

RPC_API void rpc_engine_reset(RpcEngineHandle* handle) {
    if (handle != nullptr) {
        handle->engine.reset();
    }
}

RPC_API int32_t rpc_engine_process_frame(
    RpcEngineHandle* handle,
    int32_t num_points,
    const float* xr,
    const float* yr,
    const float* zr,
    const float* vr,
    const float* snr_db,
    float dt_s,
    const RpcEgoHint* ego_hint,
    RpcFrameOutput* out
) {
    if (handle == nullptr) return -10;
    return handle->engine.process_frame(num_points, xr, yr, zr, vr, snr_db, dt_s, ego_hint, out);
}

RPC_API int32_t rpc_api_version(void) {
    return 13400;
}

}  // extern "C"
