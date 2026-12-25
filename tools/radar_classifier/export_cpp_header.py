#!/usr/bin/env python3
"""
Exports `app/src/main/assets/radar_track_classifier.json` into a zero-heap C++17
constexpr weights header (`app/src/main/cpp/radar_perception_core/src/scene/track_classifier_weights.hpp`)
so PC `radar_perception.dll` and Android `libradar_perception.so` execute the exact
trained Stage B Shallow GBDT in < 20 us/frame with zero JSON parsing overhead.
"""

from __future__ import annotations

import json
import os
import sys

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
JSON_PATH = os.path.join(REPO_ROOT, "app", "src", "main", "assets", "radar_track_classifier.json")
OUT_HPP = os.path.join(
    REPO_ROOT, "app", "src", "main", "cpp", "radar_perception_core", "src", "scene", "track_classifier_weights.hpp"
)


def _pack_trees(trees: list[dict]) -> tuple[list[int], list[int], list[int], list[float], list[uint8_t], list[int], list[int], list[float]]:  # type: ignore
    offsets = []
    feats, dleft, lch, rch = [], [], [], []
    thrs, vals = [], []
    for tr in trees:
        offsets.append(len(feats))
        feats.extend(int(x) for x in tr["feature"])
        thrs.extend(float(x) for x in tr["threshold"])
        dleft.extend(int(x) for x in tr["default_left"])
        lch.extend(int(x) for x in tr["left"])
        rch.extend(int(x) for x in tr["right"])
        vals.extend(float(x) for x in tr["value"])
    offsets.append(len(feats))
    return offsets, feats, thrs, dleft, lch, rch, vals


def _fmt_ints(arr: list[int], per_line: int = 24) -> str:
    lines = []
    for i in range(0, len(arr), per_line):
        lines.append("    " + ", ".join(str(x) for x in arr[i : i + per_line]))
    return ",\n".join(lines)


def _fmt_doubles(arr: list[float], per_line: int = 8) -> str:
    lines = []
    for i in range(0, len(arr), per_line):
        lines.append("    " + ", ".join(f"{x:.17g}" for x in arr[i : i + per_line]))
    return ",\n".join(lines)


def main() -> int:
    with open(JSON_PATH, "r", encoding="utf-8") as f:
        m = json.load(f)

    h1 = m["head1_noise_gate"]
    h2 = m["head2_semantic"]
    fnames = m["feature_names"]

    h1_off, h1_f, h1_t, h1_dl, h1_l, h1_r, h1_v = _pack_trees(h1["trees"])

    # Concatenate Head 2 trees class-by-class: [cls0 trees..., cls1 trees..., cls2 trees..., cls3 trees...]
    h2_all_trees = []
    for k in range(4):
        h2_all_trees.extend(h2["trees_by_class"][k])
    h2_off, h2_f, h2_t, h2_dl, h2_l, h2_r, h2_v = _pack_trees(h2_all_trees)

    lines = [
        "#pragma once",
        "// AUTO-GENERATED from app/src/main/assets/radar_track_classifier.json — DO NOT EDIT MANUALLY.",
        f"// Schema: {m['schema_version']} | Generated: {m['generated_utc']}",
        "#include <cstdint>",
        "",
        "namespace rpc {",
        "namespace stage_b_weights {",
        "",
        f"constexpr int32_t kNumFeatures = {len(fnames)};",
        f"constexpr double  kH1Alpha = {float(h1['ema_alpha']):.6f};",
        f"constexpr int32_t kH1MinVetoFrames = {int(h1['min_veto_frames'])};",
        f"constexpr double  kH1TauRealVeto = {float(h1['tau_real_veto']):.6f};",
        f"constexpr bool    kH1DynamicOnlyVeto = {'true' if h1.get('dynamic_only_veto', True) else 'false'};",
        f"constexpr float   kHardInPathGuardM = {float(h1['hard_in_path_guard_m']):.4f}f;",
        f"constexpr float   kHardInPathMinSnrDb = {float(h1['hard_in_path_min_snr_db']):.4f}f;",
        f"constexpr int32_t kH1NumTrees = {len(h1['trees'])};",
        f"constexpr int32_t kH1NumNodes = {len(h1_f)};",
        "",
        f"constexpr double  kH2Alpha = {float(h2['ema_alpha']):.6f};",
        f"constexpr int32_t kH2MinConfPct = {int(h2['min_confidence_pct'])};",
        f"constexpr int32_t kH2NumClasses = 4;",
        f"constexpr int32_t kH2TreesPerClass = {int(h2['trees_per_class'])};",
        f"constexpr int32_t kH2NumTreesTotal = {len(h2_all_trees)};",
        f"constexpr int32_t kH2NumNodes = {len(h2_f)};",
        "",
        "// Feature order (" + ", ".join(fnames) + ")",
        "",
        f"constexpr int32_t kH1Offsets[{len(h1_off)}] = {{\n{_fmt_ints(h1_off)}\n}};",
        f"constexpr int8_t  kH1Feature[{len(h1_f)}] = {{\n{_fmt_ints(h1_f)}\n}};",
        f"constexpr double  kH1Threshold[{len(h1_t)}] = {{\n{_fmt_doubles(h1_t)}\n}};",
        f"constexpr uint8_t kH1DefLeft[{len(h1_dl)}] = {{\n{_fmt_ints(h1_dl)}\n}};",
        f"constexpr int16_t kH1Left[{len(h1_l)}] = {{\n{_fmt_ints(h1_l)}\n}};",
        f"constexpr int16_t kH1Right[{len(h1_r)}] = {{\n{_fmt_ints(h1_r)}\n}};",
        f"constexpr double  kH1Value[{len(h1_v)}] = {{\n{_fmt_doubles(h1_v)}\n}};",
        "",
        f"constexpr int32_t kH2Offsets[{len(h2_off)}] = {{\n{_fmt_ints(h2_off)}\n}};",
        f"constexpr int8_t  kH2Feature[{len(h2_f)}] = {{\n{_fmt_ints(h2_f)}\n}};",
        f"constexpr double  kH2Threshold[{len(h2_t)}] = {{\n{_fmt_doubles(h2_t)}\n}};",
        f"constexpr uint8_t kH2DefLeft[{len(h2_dl)}] = {{\n{_fmt_ints(h2_dl)}\n}};",
        f"constexpr int16_t kH2Left[{len(h2_l)}] = {{\n{_fmt_ints(h2_l)}\n}};",
        f"constexpr int16_t kH2Right[{len(h2_r)}] = {{\n{_fmt_ints(h2_r)}\n}};",
        f"constexpr double  kH2Value[{len(h2_v)}] = {{\n{_fmt_doubles(h2_v)}\n}};",
        "",
        "}  // namespace stage_b_weights",
        "}  // namespace rpc",
        "",
    ]

    with open(OUT_HPP, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"[OK] Generated C++17 Stage B weights header: {OUT_HPP} ({os.path.getsize(OUT_HPP)/1024.0:.1f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
