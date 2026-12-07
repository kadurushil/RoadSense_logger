#!/usr/bin/env python3
"""
RoadSense Flight-Recorder UI & System Performance Analyzer
===========================================================

Offline analyzer and A/B comparator for RoadSense `session_debug.log` and
`app_system.log` files (supports both Release and Debug packages).

Features:
  - Separates Pre-Session Boot/Idle breadcrumbs vs Active Recording phases
  - Aggregates `[WINDOW_5S]` UI frame pacing (weighted FPS, Jank %, Slow-33ms %,
    P50/P95/Max frame time, and stage latencies: anim/draw/layout/sync/gpu/unk/swap)
  - Computes steady-state active UI stats (`frames >= min_window_frames`, ignoring
    1 Hz idle DVFS ticks) alongside overall window stats
  - Classifies `[SLOW_FRAME_33MS]` spikes by primary bottleneck stage + suppressed count
  - Extracts `[RECOMP_5S]` recomposition hot spots, `DisplayPacer` drops/trims,
    recording close/audit timings, and `[ERROR]` / non-UiPerf `[WARN]` counts
  - Compares any two logs or session directories (e.g., Release v1.0 vs Debug)
  - Optional `--pull-latest` pulls the newest Release (`com.bajajauto.roadsense`)
    and Debug (`com.bajajauto.roadsense.debug`) sessions via ADB and compares them

Usage:
  python scripts/analyze_debug_perf.py logs/session_20261207_143443
  python scripts/analyze_debug_perf.py logs/session_20261207_141908 logs/session_20261207_143443
  python scripts/analyze_debug_perf.py --pull-latest --labels "v1.0 Release" "Latest Debug"
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import statistics
import subprocess
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RELEASE_PKG = "com.bajajauto.roadsense"
DEBUG_PKG = "com.bajajauto.roadsense.debug"

if sys.platform == "win32":
    os.system("")

ANSI_GREEN = "\033[92m"
ANSI_YELLOW = "\033[93m"
ANSI_RED = "\033[91m"
ANSI_CYAN = "\033[96m"
ANSI_BOLD = "\033[1m"
ANSI_DIM = "\033[2m"
ANSI_RESET = "\033[0m"


# ---------------------------------------------------------------------------
# Compiled log regex patterns
# ---------------------------------------------------------------------------

RE_LINE_PREFIX = re.compile(
    r"^\[(?P<ts>\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}\.\d{3})\]\s+"
    r"\[(?P<level>[A-Z]+)\s*\]\s+"
    r"\[(?P<tag>[^\]]+)\]\s+"
    r"\((?P<thread>[^)]+)\)\s+"
    r"(?P<msg>.*)$"
)

RE_BUILD_HEADER = re.compile(
    r"(?:App Build:|Build=)\s*(?P<ver>[^\s(]+)\s*"
    r"\([^)]*type=(?P<type>[^,)]+),\s*commit=(?P<commit>[^,)]+)"
)
RE_SESSION_DIR = re.compile(r"^Session Directory:\s*(?P<sid>\S+)")
RE_ATTACHED_AT = re.compile(r"^Attached At:\s*(?P<ts>.+)$")

RE_WINDOW_5S = re.compile(
    r"\[WINDOW_5S\]\s+frames=(?P<frames>\d+)\s*\|\s*"
    r"jank=(?P<jank>\d+)\s*\([^)]+\)\s*\|\s*"
    r"slow33=(?P<slow33>\d+)\s*\([^)]+\)\s*\|\s*"
    r"p50=(?P<p50>[0-9.]+)ms\s*\|\s*"
    r"p95=(?P<p95>[0-9.]+)ms\s*\|\s*"
    r"max=(?P<max>[0-9.]+)ms\s*\|\s*"
    r"animP50=(?P<animP50>[0-9.]+)ms\s*\|\s*"
    r"animP95=(?P<animP95>[0-9.]+)ms\s*\|\s*"
    r"drawP50=(?P<drawP50>[0-9.]+)ms\s*\|\s*"
    r"drawP95=(?P<drawP95>[0-9.]+)ms\s*\|\s*"
    r"layoutP95=(?P<layoutP95>[0-9.]+)ms\s*\|\s*"
    r"syncP95=(?P<syncP95>[0-9.]+)ms\s*\|\s*"
    r"gpuP95=(?P<gpuP95>[0-9.]+)ms\s*\|\s*"
    r"unkP95=(?P<unkP95>[0-9.]+)ms\s*\|\s*"
    r"swapP95=(?P<swapP95>[0-9.]+)ms"
)

RE_SLOW_FRAME = re.compile(
    r"\[SLOW_FRAME_33MS\]\s+total=(?P<total>[0-9.]+)ms\s*\|\s*"
    r"anim=(?P<anim>[0-9.]+)ms\s*\|\s*"
    r"layout=(?P<layout>[0-9.]+)ms\s*\|\s*"
    r"draw=(?P<draw>[0-9.]+)ms\s*\|\s*"
    r"sync=(?P<sync>[0-9.]+)ms\s*\|\s*"
    r"gpu=(?P<gpu>[0-9.]+)ms\s*\|\s*"
    r"unk=(?P<unk>[0-9.]+)ms\s*\|\s*"
    r"swap=(?P<swap>[0-9.]+)ms\s*\|\s*"
    r"input=(?P<input>[0-9.]+)ms\s*\|\s*"
    r"drops=(?P<drops>\d+)"
    r"(?:\s*\|\s*suppressed=(?P<suppressed>\d+))?"
)

RE_JANK_FRAME = re.compile(
    r"\[JANK_FRAME\]\s+total=(?P<total>[0-9.]+)ms"
)

RE_RECOMP_5S = re.compile(r"\[RECOMP_5S\]\s+(?P<items>.+)$")
RE_DISPLAY_PACER_SUMMARY = re.compile(
    r"\[DISPLAY_PACER\].*?rendered=(?P<rendered>\d+).*?"
    r"(?:dropped|drops)=(?P<drops>\d+)"
)
RE_PACER_TRIM = re.compile(r"\[(?P<kind>BLOAT_TRIM|DROP)\]\s+seq=#(?P<seq>\d+)\s*\|\s*qDepth=(?P<q>\d+)\s*\|\s*totalDrops=(?P<tot>\d+)")
RE_SESSION_AUDIT = re.compile(r"Cross-sensor audit\s*\([^,]+,\s*(?P<ms>\d+)ms\):\s*(?P<note>.+)$")
RE_RADAR_TELEM = re.compile(
    r"Radar Session Telemetry:\s*framesRecorded=(?P<frames>\d+).*?"
    r"droppedFrames=(?P<drops>\d+).*?chunksDropped=(?P<chunks>\d+)"
)
RE_CAM_STOPPED = re.compile(r"Stopped video recording cleanly\.\s*Total frames captured:\s*(?P<frames>\d+)")


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------

@dataclass
class WindowSample:
    ts: str
    phase: str  # "pre" or "active"
    frames: int
    jank: int
    slow33: int
    p50: float
    p95: float
    max_ms: float
    anim_p50: float
    anim_p95: float
    draw_p50: float
    draw_p95: float
    layout_p95: float
    sync_p95: float
    gpu_p95: float
    unk_p95: float
    swap_p95: float


@dataclass
class SlowFrameSpike:
    ts: str
    phase: str
    total_ms: float
    anim_ms: float
    layout_ms: float
    draw_ms: float
    sync_ms: float
    gpu_ms: float
    unk_ms: float
    swap_ms: float
    input_ms: float
    drops: int
    suppressed: int

    def primary_stage(self) -> str:
        stages = {
            "anim": self.anim_ms,
            "layout": self.layout_ms,
            "draw": self.draw_ms,
            "sync": self.sync_ms,
            "gpu": self.gpu_ms,
            "unk": self.unk_ms,
            "swap": self.swap_ms,
            "input": self.input_ms,
        }
        return max(stages.items(), key=lambda kv: kv[1])[0]


@dataclass
class PerfSummary:
    source_path: str
    label: str
    session_id: str = ""
    build_version: str = "unknown"
    build_type: str = "unknown"
    build_commit: str = "unknown"
    phase_scope: str = "active"
    min_window_frames: int = 25

    total_lines: int = 0
    error_count: int = 0
    non_ui_warn_count: int = 0
    error_samples: List[str] = field(default_factory=list)

    # Window stats (scoped to phase)
    window_count: int = 0
    steady_window_count: int = 0
    total_ui_frames: int = 0
    total_jank_frames: int = 0
    total_slow33_frames: int = 0
    avg_ui_fps: float = 0.0
    jank_pct: float = 0.0
    slow33_pct: float = 0.0

    # Steady-state (frames >= min_window_frames) or fallback to all scoped windows
    steady_used_fallback: bool = False
    steady_ui_frames: int = 0
    steady_avg_fps: float = 0.0
    steady_jank_pct: float = 0.0
    steady_slow33_pct: float = 0.0
    p50_median_ms: float = 0.0
    p95_median_ms: float = 0.0
    p95_max_ms: float = 0.0
    max_frame_ms: float = 0.0

    anim_p50_median_ms: float = 0.0
    anim_p95_median_ms: float = 0.0
    draw_p50_median_ms: float = 0.0
    draw_p95_median_ms: float = 0.0
    layout_p95_median_ms: float = 0.0
    sync_p95_median_ms: float = 0.0
    gpu_p95_median_ms: float = 0.0
    unk_p95_median_ms: float = 0.0
    swap_p95_median_ms: float = 0.0

    # Slow-frame spikes (>33.33 ms)
    slow_spike_logs: int = 0
    slow_spike_total_incl_suppressed: int = 0
    slow_spike_worst_ms: float = 0.0
    slow_spike_p95_ms: float = 0.0
    slow_spike_stage_counts: Dict[str, int] = field(default_factory=dict)
    top_spikes: List[Dict[str, Any]] = field(default_factory=list)
    sf_drops_sum: int = 0

    # Optional Recomp & DisplayPacer & Lifecycle
    jank_frame_logs: int = 0
    recomp_totals: Dict[str, int] = field(default_factory=dict)
    pacer_bloat_trims: int = 0
    pacer_drops: int = 0
    pacer_total_drops_max: int = 0
    radar_frames: Optional[int] = None
    radar_drops: Optional[int] = None
    camera_frames: Optional[int] = None
    imu_frames: Optional[int] = None
    sync_grade: Optional[str] = None
    audit_ms: Optional[int] = None
    span_seconds: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# Path & parsing helpers
# ---------------------------------------------------------------------------

def resolve_log_path(target: str) -> str:
    """Resolves a session directory or file path to a readable log file."""
    path = os.path.abspath(target)
    if os.path.isdir(path):
        for candidate in ("session_debug.log", "app_system.log"):
            p = os.path.join(path, candidate)
            if os.path.isfile(p):
                return p
        raise FileNotFoundError(f"No session_debug.log or app_system.log found in {path}")
    if os.path.isfile(path):
        return path
    raise FileNotFoundError(f"Log file or directory not found: {path}")


def _percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(math.ceil(len(s) * pct / 100.0)) - 1))
    return s[idx]


def _parse_ts(ts: str) -> Optional[datetime]:
    try:
        return datetime.strptime(ts, "%Y-%m-%d %H:%M:%S.%f")
    except ValueError:
        return None


def analyze_log(
    target: str,
    phase_scope: str = "active",
    min_window_frames: int = 25,
    custom_label: Optional[str] = None,
) -> PerfSummary:
    """Parses a RoadSense debug/system log and extracts UI & system performance metrics."""
    log_path = resolve_log_path(target)
    with open(log_path, "r", encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()

    session_id = ""
    attached_at = ""
    build_version = "unknown"
    build_type = "unknown"
    build_commit = "unknown"
    has_breadcrumb_banner = False
    attached_seen = False

    windows: List[WindowSample] = []
    spikes: List[SlowFrameSpike] = []
    jank_logs_scoped = 0
    recomp_totals: Counter[str] = Counter()
    pacer_bloat_trims = 0
    pacer_drops = 0
    pacer_total_drops_max = 0
    error_count = 0
    non_ui_warn_count = 0
    error_samples: List[str] = []

    radar_frames: Optional[int] = None
    radar_drops: Optional[int] = None
    camera_frames: Optional[int] = None
    audit_ms: Optional[int] = None

    scoped_timestamps: List[datetime] = []

    # First pass for breadcrumb header presence
    for line in lines[:30]:
        if "--- PRE-SESSION BREADCRUMBS DUMP" in line:
            has_breadcrumb_banner = True
            break

    for line in lines:
        if not line.strip():
            continue

        if not session_id:
            m_sid = RE_SESSION_DIR.match(line)
            if m_sid:
                session_id = m_sid.group("sid")
                continue

        if not attached_at:
            m_att = RE_ATTACHED_AT.match(line)
            if m_att:
                attached_at = m_att.group("ts").strip()
                continue

        if build_type == "unknown":
            m_bld = RE_BUILD_HEADER.search(line)
            if m_bld:
                build_version = m_bld.group("ver")
                build_type = m_bld.group("type")
                build_commit = m_bld.group("commit")

        m_line = RE_LINE_PREFIX.match(line)
        if not m_line:
            continue

        ts_str = m_line.group("ts")
        level = m_line.group("level")
        tag = m_line.group("tag")
        msg = m_line.group("msg")

        if has_breadcrumb_banner and not attached_seen:
            current_phase = "pre"
            is_current_session_attach = (
                "Attached session flight recorder:" in msg
                and (not session_id or session_id in msg)
            )
            is_past_attached_at = bool(attached_at and ts_str >= attached_at)
            if is_current_session_attach or is_past_attached_at:
                attached_seen = True
                current_phase = "active"
        else:
            current_phase = "active"

        in_scope = (phase_scope == "all") or (current_phase == phase_scope)

        if not in_scope:
            continue

        # Lifecycle metadata parsed inside active/selected scope
        m_rad = RE_RADAR_TELEM.search(msg)
        if m_rad:
            radar_frames = int(m_rad.group("frames"))
            radar_drops = int(m_rad.group("drops"))

        m_cam = RE_CAM_STOPPED.search(msg)
        if m_cam:
            camera_frames = int(m_cam.group("frames"))

        m_aud = RE_SESSION_AUDIT.search(msg)
        if m_aud:
            audit_ms = int(m_aud.group("ms"))

        dt_obj = _parse_ts(ts_str)
        if dt_obj is not None:
            scoped_timestamps.append(dt_obj)

        if level == "ERROR":
            error_count += 1
            if len(error_samples) < 5:
                error_samples.append(f"[{ts_str}] [{tag}] {msg[:120]}")
        elif level == "WARN" and tag != "UiPerf":
            non_ui_warn_count += 1

        if tag == "UiPerf":
            m_win = RE_WINDOW_5S.search(msg)
            if m_win:
                windows.append(
                    WindowSample(
                        ts=ts_str,
                        phase=current_phase,
                        frames=int(m_win.group("frames")),
                        jank=int(m_win.group("jank")),
                        slow33=int(m_win.group("slow33")),
                        p50=float(m_win.group("p50")),
                        p95=float(m_win.group("p95")),
                        max_ms=float(m_win.group("max")),
                        anim_p50=float(m_win.group("animP50")),
                        anim_p95=float(m_win.group("animP95")),
                        draw_p50=float(m_win.group("drawP50")),
                        draw_p95=float(m_win.group("drawP95")),
                        layout_p95=float(m_win.group("layoutP95")),
                        sync_p95=float(m_win.group("syncP95")),
                        gpu_p95=float(m_win.group("gpuP95")),
                        unk_p95=float(m_win.group("unkP95")),
                        swap_p95=float(m_win.group("swapP95")),
                    )
                )
                continue

            m_slow = RE_SLOW_FRAME.search(msg)
            if m_slow:
                spikes.append(
                    SlowFrameSpike(
                        ts=ts_str,
                        phase=current_phase,
                        total_ms=float(m_slow.group("total")),
                        anim_ms=float(m_slow.group("anim")),
                        layout_ms=float(m_slow.group("layout")),
                        draw_ms=float(m_slow.group("draw")),
                        sync_ms=float(m_slow.group("sync")),
                        gpu_ms=float(m_slow.group("gpu")),
                        unk_ms=float(m_slow.group("unk")),
                        swap_ms=float(m_slow.group("swap")),
                        input_ms=float(m_slow.group("input")),
                        drops=int(m_slow.group("drops")),
                        suppressed=int(m_slow.group("suppressed") or 0),
                    )
                )
                continue

            if RE_JANK_FRAME.search(msg):
                jank_logs_scoped += 1
                continue

        if tag == "RecompAudit":
            m_rec = RE_RECOMP_5S.search(msg)
            if m_rec:
                for token in m_rec.group("items").split("|"):
                    token = token.strip()
                    if "=" in token:
                        k, v = token.split("=", 1)
                        try:
                            recomp_totals[k.strip()] += int(v.strip())
                        except ValueError:
                            pass

        if tag == "DisplayPacer":
            m_pt = RE_PACER_TRIM.search(msg)
            if m_pt:
                if m_pt.group("kind") == "BLOAT_TRIM":
                    pacer_bloat_trims += 1
                else:
                    pacer_drops += 1
                pacer_total_drops_max = max(pacer_total_drops_max, int(m_pt.group("tot")))

    if not session_id:
        session_id = os.path.basename(os.path.dirname(log_path)) or os.path.basename(log_path)

    imu_frames: Optional[int] = None
    sync_grade: Optional[str] = None
    meta_path = os.path.join(os.path.dirname(log_path), "session_metadata.json")
    if os.path.isfile(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as mf:
                meta = json.load(mf)
            if radar_frames is None:
                radar_frames = meta.get("radar", {}).get("totalFrames")
            if radar_drops is None:
                radar_drops = meta.get("radar", {}).get("sequenceDrops")
            if camera_frames is None:
                camera_frames = meta.get("camera", {}).get("totalFrames")
            imu_frames = meta.get("imu", {}).get("totalFrames")
            sync_grade = meta.get("crossSensorSync", {}).get("certificationGrade")
        except Exception:
            pass

    label = custom_label or f"{build_version} {build_type} ({build_commit})"

    span_seconds = 0.0
    if len(scoped_timestamps) >= 2:
        span_seconds = max(0.0, (scoped_timestamps[-1] - scoped_timestamps[0]).total_seconds())

    summary = PerfSummary(
        source_path=log_path,
        label=label,
        session_id=session_id,
        build_version=build_version,
        build_type=build_type,
        build_commit=build_commit,
        phase_scope=phase_scope,
        min_window_frames=min_window_frames,
        total_lines=len(lines),
        error_count=error_count,
        non_ui_warn_count=non_ui_warn_count,
        error_samples=error_samples,
        window_count=len(windows),
        jank_frame_logs=jank_logs_scoped,
        recomp_totals=dict(recomp_totals.most_common()),
        pacer_bloat_trims=pacer_bloat_trims,
        pacer_drops=pacer_drops,
        pacer_total_drops_max=pacer_total_drops_max,
        radar_frames=radar_frames,
        radar_drops=radar_drops,
        camera_frames=camera_frames,
        imu_frames=imu_frames,
        sync_grade=sync_grade,
        audit_ms=audit_ms,
        span_seconds=span_seconds,
    )

    if windows:
        tot_f = sum(w.frames for w in windows)
        tot_j = sum(w.jank for w in windows)
        tot_s = sum(w.slow33 for w in windows)
        summary.total_ui_frames = tot_f
        summary.total_jank_frames = tot_j
        summary.total_slow33_frames = tot_s
        summary.avg_ui_fps = tot_f / (len(windows) * 5.0)
        summary.jank_pct = (tot_j / tot_f * 100.0) if tot_f else 0.0
        summary.slow33_pct = (tot_s / tot_f * 100.0) if tot_f else 0.0

        steady = [w for w in windows if w.frames >= min_window_frames]
        summary.steady_window_count = len(steady)
        if not steady:
            steady = windows
            summary.steady_used_fallback = True

        st_f = sum(w.frames for w in steady)
        st_j = sum(w.jank for w in steady)
        st_s = sum(w.slow33 for w in steady)
        summary.steady_ui_frames = st_f
        summary.steady_avg_fps = st_f / (len(steady) * 5.0)
        summary.steady_jank_pct = (st_j / st_f * 100.0) if st_f else 0.0
        summary.steady_slow33_pct = (st_s / st_f * 100.0) if st_f else 0.0

        summary.p50_median_ms = statistics.median(w.p50 for w in steady)
        summary.p95_median_ms = statistics.median(w.p95 for w in steady)
        summary.p95_max_ms = max(w.p95 for w in steady)
        summary.max_frame_ms = max(w.max_ms for w in steady)

        summary.anim_p50_median_ms = statistics.median(w.anim_p50 for w in steady)
        summary.anim_p95_median_ms = statistics.median(w.anim_p95 for w in steady)
        summary.draw_p50_median_ms = statistics.median(w.draw_p50 for w in steady)
        summary.draw_p95_median_ms = statistics.median(w.draw_p95 for w in steady)
        summary.layout_p95_median_ms = statistics.median(w.layout_p95 for w in steady)
        summary.sync_p95_median_ms = statistics.median(w.sync_p95 for w in steady)
        summary.gpu_p95_median_ms = statistics.median(w.gpu_p95 for w in steady)
        summary.unk_p95_median_ms = statistics.median(w.unk_p95 for w in steady)
        summary.swap_p95_median_ms = statistics.median(w.swap_p95 for w in steady)

    if spikes:
        stage_counts: Counter[str] = Counter()
        for sp in spikes:
            stage_counts[sp.primary_stage()] += 1 + sp.suppressed

        summary.slow_spike_logs = len(spikes)
        summary.slow_spike_total_incl_suppressed = sum(1 + sp.suppressed for sp in spikes)
        summary.slow_spike_worst_ms = max(sp.total_ms for sp in spikes)
        summary.slow_spike_p95_ms = _percentile([sp.total_ms for sp in spikes], 95.0)
        summary.slow_spike_stage_counts = dict(stage_counts.most_common())
        summary.sf_drops_sum = sum(sp.drops for sp in spikes)
        top_sorted = sorted(spikes, key=lambda s: s.total_ms, reverse=True)[:5]
        summary.top_spikes = [
            {
                "ts": s.ts,
                "total_ms": s.total_ms,
                "primary": s.primary_stage(),
                "anim": s.anim_ms,
                "layout": s.layout_ms,
                "draw": s.draw_ms,
                "gpu": s.gpu_ms,
                "unk": s.unk_ms,
                "suppressed": s.suppressed,
            }
            for s in top_sorted
        ]

    return summary


# ---------------------------------------------------------------------------
# Reporting & A/B Comparison
# ---------------------------------------------------------------------------

def _fmt_delta(a: float, b: float, unit: str = "", lower_is_better: bool = True, decimals: int = 2) -> str:
    diff = b - a
    if a == 0.0 and b == 0.0:
        return f"0{unit}"
    pct_str = ""
    if abs(a) > 1e-6:
        pct = (diff / a) * 100.0
        pct_str = f" ({pct:+.1f}%)"
    sign_val = f"{diff:+.{decimals}f}{unit}{pct_str}"
    if abs(diff) < 1e-6:
        return sign_val
    improved = (diff < 0) if lower_is_better else (diff > 0)
    color = ANSI_GREEN if improved else ANSI_RED
    return f"{color}{sign_val}{ANSI_RESET}"


def print_single_report(s: PerfSummary) -> None:
    print("=" * 84)
    print(f"{ANSI_BOLD}ROADSENSE UI & LOG PERFORMANCE REPORT{ANSI_RESET}")
    print(f"  Source   : {s.source_path}")
    print(f"  Session  : {s.session_id} | Scope: {s.phase_scope} ({s.span_seconds:.1f}s)")
    print(f"  Build    : {s.build_version} | Type: {s.build_type} | Commit: {s.build_commit}")
    print("=" * 84)

    if s.window_count == 0:
        print(f"  {ANSI_YELLOW}No [WINDOW_5S] UI windows captured in '{s.phase_scope}' phase "
              f"(duration < 5s). Re-run with `--phase all` or record >= 15s.{ANSI_RESET}")
    else:
        steady_note = (
            f"steady-state ({s.steady_window_count}/{s.window_count} windows >= {s.min_window_frames}f)"
            if not s.steady_used_fallback
            else f"all {s.window_count} windows (none >= {s.min_window_frames}f)"
        )
        print(f"\n{ANSI_CYAN}[1/4] UI FRAME PACING ({steady_note}){ANSI_RESET}")
        print(f"  Total UI Frames       : {s.total_ui_frames} ({s.avg_ui_fps:.1f} FPS overall, {s.steady_avg_fps:.1f} FPS active)")
        print(f"  Jank Rate (>16.67ms)  : {s.steady_jank_pct:.1f}% (active) | {s.jank_pct:.1f}% (overall)")
        print(f"  Slow33 Rate (>33.3ms) : {s.steady_slow33_pct:.2f}% (active) | {s.slow33_pct:.2f}% (overall)")
        print(f"  Frame Time            : P50={s.p50_median_ms:.2f}ms | P95={s.p95_median_ms:.2f}ms (peak P95={s.p95_max_ms:.2f}ms) | Max={s.max_frame_ms:.2f}ms")
        print(f"  Stage P95 Medians     : anim={s.anim_p95_median_ms:.2f}ms | draw={s.draw_p95_median_ms:.2f}ms | "
              f"gpu={s.gpu_p95_median_ms:.2f}ms | layout={s.layout_p95_median_ms:.2f}ms | "
              f"sync={s.sync_p95_median_ms:.2f}ms | swap={s.swap_p95_median_ms:.2f}ms | unk={s.unk_p95_median_ms:.2f}ms")
        print(f"  Stage P50 Medians     : anim={s.anim_p50_median_ms:.2f}ms | draw={s.draw_p50_median_ms:.2f}ms")

    print(f"\n{ANSI_CYAN}[2/4] SLOW-33MS SPIKE ATTRIBUTION{ANSI_RESET}")
    print(f"  Slow Spikes (>33.3ms) : {s.slow_spike_total_incl_suppressed} total ({s.slow_spike_logs} logged) | Worst={s.slow_spike_worst_ms:.2f}ms | P95={s.slow_spike_p95_ms:.2f}ms | SF drops={s.sf_drops_sum}")
    if s.slow_spike_stage_counts:
        stage_str = ", ".join(f"{k}={v}" for k, v in s.slow_spike_stage_counts.items())
        print(f"  Primary Bottlenecks   : {stage_str}")
    if s.top_spikes:
        print("  Top Worst Frames:")
        for sp in s.top_spikes[:3]:
            print(
                f"    - {sp['ts']} total={sp['total_ms']:.2f}ms [{sp['primary']}] "
                f"(anim={sp['anim']:.1f}, draw={sp['draw']:.1f}, gpu={sp['gpu']:.1f}, layout={sp['layout']:.1f}, unk={sp['unk']:.1f})"
            )

    print(f"\n{ANSI_CYAN}[3/4] RECOMPOSITION & DISPLAY PACER{ANSI_RESET}")
    print(f"  DisplayPacer          : trims={s.pacer_bloat_trims}, drops={s.pacer_drops}, maxTotalDrops={s.pacer_total_drops_max}")
    if s.recomp_totals:
        recomp_str = ", ".join(f"{k}={v}" for k, v in list(s.recomp_totals.items())[:8])
        print(f"  [RECOMP_5S] Totals    : {recomp_str}")
    elif s.jank_frame_logs:
        print(f"  [JANK_FRAME] Logs     : {s.jank_frame_logs}")
    else:
        print("  [RECOMP_5S] Totals    : N/A (enable SET_UI_PROFILING for composable attribution)")

    print(f"\n{ANSI_CYAN}[4/4] SYSTEM & PIPELINE HEALTH{ANSI_RESET}")
    print(f"  Errors / Non-UI Warns : errors={s.error_count} | warns={s.non_ui_warn_count}")
    cap_parts = []
    if s.radar_frames is not None:
        drop_txt = f" (drops={s.radar_drops})" if s.radar_drops is not None else ""
        cap_parts.append(f"radar={s.radar_frames}{drop_txt}")
    if s.camera_frames is not None:
        cap_parts.append(f"camera={s.camera_frames}")
    if s.imu_frames is not None:
        cap_parts.append(f"imu={s.imu_frames}")
    if s.sync_grade:
        cap_parts.append(f"grade={s.sync_grade}")
    if s.audit_ms is not None:
        cap_parts.append(f"audit={s.audit_ms}ms")
    if cap_parts:
        print(f"  Capture Summary       : {' | '.join(cap_parts)}")
    for err in s.error_samples:
        print(f"    {ANSI_RED}{err}{ANSI_RESET}")
    print("=" * 84)


def print_comparison_report(a: PerfSummary, b: PerfSummary) -> None:
    print("=" * 98)
    print(f"{ANSI_BOLD}ROADSENSE A/B PERFORMANCE COMPARISON ({a.phase_scope.upper()} PHASE){ANSI_RESET}")
    print(f"  [A] {a.label:<30} -> {a.session_id} ({a.span_seconds:.1f}s, windows={a.window_count}, steady={a.steady_window_count})")
    print(f"  [B] {b.label:<30} -> {b.session_id} ({b.span_seconds:.1f}s, windows={b.window_count}, steady={b.steady_window_count})")
    print("=" * 98)

    if a.window_count == 0 or b.window_count == 0:
        print(f"{ANSI_YELLOW}Warning: One or both logs have 0 [WINDOW_5S] windows in '{a.phase_scope}' phase.{ANSI_RESET}")
        print(f"Tip: Record >= 15s per session, or re-run with `--phase all` to compare pre-session + active windows.\n")

    col_m = 30
    col_v = 16
    print(f"{'Metric':<{col_m}} | {'[A] ' + a.build_type:<{col_v}} | {'[B] ' + b.build_type:<{col_v}} | Delta (B vs A)")
    print("-" * 98)

    rows = [
        ("Active UI FPS", f"{a.steady_avg_fps:.1f}", f"{b.steady_avg_fps:.1f}", _fmt_delta(a.steady_avg_fps, b.steady_avg_fps, " fps", lower_is_better=False, decimals=1)),
        ("Steady Jank Rate (>16.7ms)", f"{a.steady_jank_pct:.1f}%", f"{b.steady_jank_pct:.1f}%", _fmt_delta(a.steady_jank_pct, b.steady_jank_pct, " pp", lower_is_better=True, decimals=1)),
        ("Steady Slow33 Rate (>33.3ms)", f"{a.steady_slow33_pct:.2f}%", f"{b.steady_slow33_pct:.2f}%", _fmt_delta(a.steady_slow33_pct, b.steady_slow33_pct, " pp", lower_is_better=True, decimals=2)),
        ("Frame P50 Median", f"{a.p50_median_ms:.2f} ms", f"{b.p50_median_ms:.2f} ms", _fmt_delta(a.p50_median_ms, b.p50_median_ms, " ms", lower_is_better=True)),
        ("Frame P95 Median", f"{a.p95_median_ms:.2f} ms", f"{b.p95_median_ms:.2f} ms", _fmt_delta(a.p95_median_ms, b.p95_median_ms, " ms", lower_is_better=True)),
        ("Worst Frame Max", f"{a.max_frame_ms:.2f} ms", f"{b.max_frame_ms:.2f} ms", _fmt_delta(a.max_frame_ms, b.max_frame_ms, " ms", lower_is_better=True)),
        ("  animP50 / animP95", f"{a.anim_p50_median_ms:.2f} / {a.anim_p95_median_ms:.2f}", f"{b.anim_p50_median_ms:.2f} / {b.anim_p95_median_ms:.2f}", _fmt_delta(a.anim_p95_median_ms, b.anim_p95_median_ms, " ms (P95)", lower_is_better=True)),
        ("  drawP50 / drawP95", f"{a.draw_p50_median_ms:.2f} / {a.draw_p95_median_ms:.2f}", f"{b.draw_p50_median_ms:.2f} / {b.draw_p95_median_ms:.2f}", _fmt_delta(a.draw_p95_median_ms, b.draw_p95_median_ms, " ms (P95)", lower_is_better=True)),
        ("  gpuP95 Median", f"{a.gpu_p95_median_ms:.2f} ms", f"{b.gpu_p95_median_ms:.2f} ms", _fmt_delta(a.gpu_p95_median_ms, b.gpu_p95_median_ms, " ms", lower_is_better=True)),
        ("  layoutP95 Median", f"{a.layout_p95_median_ms:.2f} ms", f"{b.layout_p95_median_ms:.2f} ms", _fmt_delta(a.layout_p95_median_ms, b.layout_p95_median_ms, " ms", lower_is_better=True)),
        ("  swapP95 / unkP95", f"{a.swap_p95_median_ms:.2f} / {a.unk_p95_median_ms:.2f}", f"{b.swap_p95_median_ms:.2f} / {b.unk_p95_median_ms:.2f}", _fmt_delta(a.unk_p95_median_ms, b.unk_p95_median_ms, " ms (unk)", lower_is_better=True)),
        ("Slow-33ms Spikes (incl suppr)", f"{a.slow_spike_total_incl_suppressed}", f"{b.slow_spike_total_incl_suppressed}", _fmt_delta(float(a.slow_spike_total_incl_suppressed), float(b.slow_spike_total_incl_suppressed), "", lower_is_better=True, decimals=0)),
        ("DisplayPacer Drops / Trims", f"{a.pacer_drops} / {a.pacer_bloat_trims}", f"{b.pacer_drops} / {b.pacer_bloat_trims}", _fmt_delta(float(a.pacer_drops + a.pacer_bloat_trims), float(b.pacer_drops + b.pacer_bloat_trims), "", lower_is_better=True, decimals=0)),
        ("Logged [ERROR] Count", f"{a.error_count}", f"{b.error_count}", _fmt_delta(float(a.error_count), float(b.error_count), "", lower_is_better=True, decimals=0)),
    ]

    for metric, va, vb, delta in rows:
        print(f"{metric:<{col_m}} | {va:<{col_v}} | {vb:<{col_v}} | {delta}")

    # Bottleneck explanation
    print("-" * 98)
    stage_deltas = {
        "animP95": b.anim_p95_median_ms - a.anim_p95_median_ms,
        "drawP95": b.draw_p95_median_ms - a.draw_p95_median_ms,
        "gpuP95": b.gpu_p95_median_ms - a.gpu_p95_median_ms,
        "layoutP95": b.layout_p95_median_ms - a.layout_p95_median_ms,
        "unkP95": b.unk_p95_median_ms - a.unk_p95_median_ms,
    }
    top_stage, top_diff = max(stage_deltas.items(), key=lambda kv: abs(kv[1]))
    direction = "higher" if top_diff > 0 else "lower"
    print(f"Primary UI Difference : [B] vs [A] largest shift is in {ANSI_BOLD}{top_stage}{ANSI_RESET} ({top_diff:+.2f} ms, {direction} in B).")
    if a.build_type != b.build_type:
        print("Build Note            : Release builds include R8 shrinking/optimization + Compose runtime stripping, whereas Debug builds retain Compose source-info & debug checks.")
    print("=" * 98)


# ---------------------------------------------------------------------------
# ADB auto-pull helper (--pull-latest)
# ---------------------------------------------------------------------------

def find_adb() -> str:
    env_adb = os.environ.get("ADB_PATH")
    if env_adb and os.path.isfile(env_adb):
        return env_adb
    win_default = r"C:\Users\rakadu1.AHEAD\AppData\Local\Android\Sdk\platform-tools\adb.exe"
    if os.path.isfile(win_default):
        return win_default
    return "adb"


def pull_latest_session_log(adb: str, package_name: str, dest_root: str) -> Optional[str]:
    remote_sessions = f"/sdcard/Android/data/{package_name}/files/sessions"
    res = subprocess.run(
        [adb, "shell", f"ls -1 {remote_sessions} 2>/dev/null"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if res.returncode != 0 or not res.stdout.strip():
        return None
    sessions = sorted(
        s.strip() for s in res.stdout.splitlines() if s.strip().startswith("session_")
    )
    if not sessions:
        return None
    latest = sessions[-1]
    local_dir = os.path.join(dest_root, f"{package_name}_{latest}")
    os.makedirs(local_dir, exist_ok=True)
    remote_log = f"{remote_sessions}/{latest}/session_debug.log"
    local_log = os.path.join(local_dir, "session_debug.log")
    pull_res = subprocess.run(
        [adb, "pull", remote_log, local_log],
        capture_output=True,
        text=True,
        timeout=20,
    )
    if pull_res.returncode != 0 or not os.path.isfile(local_log):
        return None
    return local_log


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(
        description="Analyze and compare RoadSense session_debug.log UI & system performance."
    )
    parser.add_argument(
        "targets",
        nargs="*",
        help="1 log/session dir to inspect, or 2 logs/session dirs (A B) to compare.",
    )
    parser.add_argument(
        "--pull-latest",
        action="store_true",
        help=f"Pull latest session_debug.log from {RELEASE_PKG} and {DEBUG_PKG} via ADB and compare.",
    )
    parser.add_argument(
        "--phase",
        choices=("active", "pre", "all"),
        default="active",
        help="Which part of session_debug.log to score (default: active recording only).",
    )
    parser.add_argument(
        "--min-window-frames",
        type=int,
        default=25,
        help="Minimum UI frames per 5s window to count as active UI steady-state (default: 25 = >=5 FPS).",
    )
    parser.add_argument(
        "--labels",
        nargs=2,
        metavar=("LABEL_A", "LABEL_B"),
        help="Custom display labels for A/B comparison.",
    )
    parser.add_argument(
        "--json",
        dest="json_out",
        help="Optional path to save machine-readable JSON metrics.",
    )
    args = parser.parse_args()

    resolved_targets: List[str] = list(args.targets)

    if args.pull_latest:
        adb = find_adb()
        pull_dir = os.path.join(REPO_ROOT, "logs", "perf_compare")
        rel_log = pull_latest_session_log(adb, RELEASE_PKG, pull_dir)
        dbg_log = pull_latest_session_log(adb, DEBUG_PKG, pull_dir)
        if not rel_log or not dbg_log:
            print(f"{ANSI_RED}Error: Need both {RELEASE_PKG} and {DEBUG_PKG} sessions on device "
                  f"(found release={rel_log is not None}, debug={dbg_log is not None}).{ANSI_RESET}")
            return 1
        resolved_targets = [rel_log, dbg_log]

    if not resolved_targets or len(resolved_targets) > 2:
        parser.print_help()
        return 1

    if len(resolved_targets) == 1:
        summary = analyze_log(
            resolved_targets[0],
            phase_scope=args.phase,
            min_window_frames=args.min_window_frames,
            custom_label=args.labels[0] if args.labels else None,
        )
        print_single_report(summary)
        payload: Any = summary.to_dict()
    else:
        lbl_a = args.labels[0] if args.labels else None
        lbl_b = args.labels[1] if args.labels else None
        sum_a = analyze_log(
            resolved_targets[0],
            phase_scope=args.phase,
            min_window_frames=args.min_window_frames,
            custom_label=lbl_a,
        )
        sum_b = analyze_log(
            resolved_targets[1],
            phase_scope=args.phase,
            min_window_frames=args.min_window_frames,
            custom_label=lbl_b,
        )
        print_comparison_report(sum_a, sum_b)
        payload = {"a": sum_a.to_dict(), "b": sum_b.to_dict()}

    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as jf:
            json.dump(payload, jf, indent=2)
        print(f"Saved JSON report: {args.json_out}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
