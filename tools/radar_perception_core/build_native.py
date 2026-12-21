"""
========================================================================================
C++17 Native Shared Library Build Helper (`build_native.py`)
========================================================================================

WHAT THIS FILE DOES:
  Cross-platform Python wrapper around CMake + MinGW g++ (never blocked by PowerShell
  `.ps1` execution policies) that compiles `app/src/main/cpp/radar_perception_core/`
  into `tools/radar_perception_core/bin/radar_perception.dll`.

USAGE:
  `conda run -n roadsense-mcap python tools/radar_perception_core/build_native.py`
========================================================================================
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path


def build_native(clean: bool = False) -> Path:
    repo_root = Path(__file__).resolve().parents[2]
    src_dir = repo_root / "app" / "src" / "main" / "cpp" / "radar_perception_core"
    build_dir = repo_root / "tools" / "radar_perception_core" / "build_native"
    bin_dir = repo_root / "tools" / "radar_perception_core" / "bin"

    if not src_dir.is_dir():
        raise FileNotFoundError(f"C++17 core directory not found: {src_dir}")

    if clean and build_dir.exists():
        shutil.rmtree(build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)
    bin_dir.mkdir(parents=True, exist_ok=True)

    cmake_exe = shutil.which("cmake")
    if not cmake_exe:
        raise RuntimeError("cmake not found on PATH. Please install CMake or add it to PATH.")

    configure_cmd = [cmake_exe, "-S", str(src_dir), "-B", str(build_dir), "-DCMAKE_BUILD_TYPE=Release"]
    if os.name == "nt":
        # Prefer MinGW Makefiles if g++ is on PATH and ninja isn't forced
        if shutil.which("mingw32-make") and shutil.which("g++"):
            configure_cmd.extend(["-G", "MinGW Makefiles"])
        elif shutil.which("ninja") and shutil.which("g++"):
            configure_cmd.extend(["-G", "Ninja", "-DCMAKE_CXX_COMPILER=g++"])

    print(f"[build_native] Configuring: {' '.join(configure_cmd)}")
    subprocess.run(configure_cmd, check=True)

    build_cmd = [cmake_exe, "--build", str(build_dir), "--config", "Release", "--parallel"]
    print(f"[build_native] Building:    {' '.join(build_cmd)}")
    subprocess.run(build_cmd, check=True)

    lib_name = "radar_perception.dll" if os.name == "nt" else ("libradar_perception.dylib" if sys.platform == "darwin" else "libradar_perception.so")
    candidates = [
        build_dir / lib_name,
        build_dir / "Release" / lib_name,
        build_dir / f"lib{lib_name}",
    ]
    built_lib = next((p for p in candidates if p.is_file()), None)
    if built_lib is None:
        raise FileNotFoundError(f"Expected built library '{lib_name}' under {build_dir}")

    dst_lib = bin_dir / lib_name
    shutil.copy2(built_lib, dst_lib)
    print(f"[build_native] SUCCESS -> {dst_lib} ({dst_lib.stat().st_size:,} bytes)")
    return dst_lib


def main() -> None:
    ap = argparse.ArgumentParser(description="Build shared C++17 radar_perception native library.")
    ap.add_argument("--clean", action="store_true", help="Clean build directory before compiling.")
    args = ap.parse_args()
    build_native(clean=args.clean)


if __name__ == "__main__":
    main()
