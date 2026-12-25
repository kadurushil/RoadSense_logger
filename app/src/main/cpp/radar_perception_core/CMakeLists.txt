cmake_minimum_required(VERSION 3.18)
project(radar_perception LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

set(RPC_CORE_SOURCES
    src/profile/sensor_profile.cpp
    src/ego/doppler_ransac.cpp
    src/ego/ego_motion.cpp
    src/physics/multipath_tagger.cpp
    src/physics/physics_preprocessor.cpp
    src/scene/connected_components.cpp
    src/scene/structure_classifier.cpp
    src/scene/road_corridor.cpp
    src/scene/track_classifier.cpp
    src/scene/track_promoter.cpp
    src/grid/static_tracker.cpp
    src/grid/occupancy_grid.cpp
    src/tracking/polar_dbscan.cpp
    src/tracking/imm_ekf.cpp
    src/tracking/static_arbitration.cpp
    src/tracking/gtrack_manager.cpp
    src/engine.cpp
    src/rpc_api.cpp
)

if(ANDROID)
    list(APPEND RPC_CORE_SOURCES jni/jni_bridge.cpp)
endif()

add_library(radar_perception SHARED ${RPC_CORE_SOURCES})

target_include_directories(radar_perception
    PUBLIC  ${CMAKE_CURRENT_SOURCE_DIR}/include
    PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src
)

target_compile_definitions(radar_perception PRIVATE RPC_BUILD_SHARED)

if(MSVC)
    target_compile_options(radar_perception PRIVATE /O2 /W4 /fp:precise)
else()
    # Strictly disable -ffast-math so IEEE NaN sentinels and std::isfinite remain 100% deterministic.
    target_compile_options(radar_perception PRIVATE -O3 -fno-fast-math -Wall -Wextra)
endif()

if(WIN32 AND MINGW)
    # Remove lib prefix on Windows DLL so Python ctypes loads radar_perception.dll cleanly,
    # and statically link MinGW runtime (libstdc++, libgcc, libwinpthread) for zero external DLL deps.
    set_target_properties(radar_perception PROPERTIES PREFIX "")
    target_link_options(radar_perception PRIVATE -static -static-libgcc -static-libstdc++)
endif()

if(ANDROID)
    find_library(log-lib log)
    target_link_libraries(radar_perception PRIVATE ${log-lib})
endif()
