#ifndef RPC_API_H
#define RPC_API_H

#include "rpc_types.h"

#if defined(_WIN32) || defined(__CYGWIN__)
  #ifdef RPC_BUILD_SHARED
    #define RPC_API __declspec(dllexport)
  #else
    #define RPC_API __declspec(dllimport)
  #endif
#else
  #define RPC_API __attribute__((visibility("default")))
#endif

#ifdef __cplusplus
extern "C" {
#endif

typedef struct RpcEngineHandle RpcEngineHandle;

/** Fills `out_profile` with the calibrated AWR1843BOOST Phase-1 defaults. */
RPC_API void rpc_profile_init_default(RpcProfile* out_profile);

/** Creates a stateful perception engine instance. Passing NULL uses defaults. */
RPC_API RpcEngineHandle* rpc_engine_create(const RpcProfile* profile);

/** Destroys a previously created perception engine instance (safe on NULL). */
RPC_API void rpc_engine_destroy(RpcEngineHandle* handle);

/** Resets all stateful filters, occupancy grids, tracks, and structure IDs. */
RPC_API void rpc_engine_reset(RpcEngineHandle* handle);

/**
 * Processes a single 20 Hz radar TLV 1 point cloud frame.
 *
 * Returns 0 on success, non-zero on invalid arguments.
 */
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
);

/** Returns a semantic ABI version integer (13400 = Plan 134 v1.0). */
RPC_API int32_t rpc_api_version(void);

#ifdef __cplusplus
}
#endif

#endif /* RPC_API_H */
