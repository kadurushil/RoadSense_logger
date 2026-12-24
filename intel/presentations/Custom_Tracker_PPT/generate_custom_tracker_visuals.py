#!/usr/bin/env python3
"""
Generate high-DPI light-theme engineering diagrams and empirical charts for the
RoadSense Custom Tracker, DOGMa & Scene Classifier Presentation.

Matches the established RoadSense crisp white (#FFFFFF) executive visual style.
Zero AI-generated images — 100% deterministic Matplotlib & verified PIL crops.
"""

import json
import os
import numpy as np
from PIL import Image
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch, Polygon

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(SCRIPT_DIR, "..", "..", ".."))
ASSETS_DIR = os.path.join(SCRIPT_DIR, "assets")
os.makedirs(ASSETS_DIR, exist_ok=True)

plt.rcParams["font.family"] = "sans-serif"
plt.rcParams["font.sans-serif"] = ["Segoe UI", "DejaVu Sans", "Arial"]

# Exact RoadSense Update 4 Executive Palette
C_BG = "#FFFFFF"
C_SLATE = "#F8FAFC"
C_BORDER = "#CBD5E1"
C_BLUE = "#1D4ED8"
C_BLUE_BG = "#EFF6FF"
C_CYAN = "#0284C7"
C_CYAN_BG = "#F0F9FF"
C_GREEN = "#15803D"
C_GREEN_BG = "#F0FDF4"
C_AMBER = "#D97706"
C_AMBER_BG = "#FFFBEB"
C_PURPLE = "#7E22CE"
C_PURPLE_BG = "#FAF5FF"
C_INDIGO = "#4338CA"
C_INDIGO_BG = "#EEF2FF"
C_ROSE = "#BE123C"
C_ROSE_BG = "#FFF1F2"
C_TEXT = "#0F172A"
C_MUTED = "#475569"
C_SUBTLE = "#64748B"


def draw_box(ax, x, y, w, h, title, subtitle="", badge=None, border=C_BLUE, fill=C_BLUE_BG,
             title_fs=8.8, sub_fs=7.3, badge_color=None):
    box = FancyBboxPatch(
        (x, y), w, h,
        boxstyle="round,pad=0.0,rounding_size=0.08",
        linewidth=1.6, edgecolor=border, facecolor=fill, zorder=3
    )
    ax.add_patch(box)
    if subtitle and badge:
        ty, sy = y + h * 0.72, y + h * 0.42
    elif subtitle:
        ty, sy = y + h * 0.64, y + h * 0.30
    else:
        ty, sy = y + h * 0.50, y + h * 0.25

    ax.text(x + w / 2, ty, title, ha="center", va="center",
            fontsize=title_fs, fontweight="bold", color=C_TEXT, zorder=4)
    if subtitle:
        ax.text(x + w / 2, sy, subtitle, ha="center", va="center",
                fontsize=sub_fs, color=C_MUTED, zorder=4)
    if badge:
        bc = badge_color or border
        bw, bh = w * 0.88, min(0.26, h * 0.23)
        bx, by = x + (w - bw) / 2, y + 0.06
        bpatch = FancyBboxPatch(
            (bx, by), bw, bh,
            boxstyle="round,pad=0.0,rounding_size=0.04",
            linewidth=0, facecolor=bc, zorder=4
        )
        ax.add_patch(bpatch)
        ax.text(bx + bw / 2, by + bh / 2, badge, ha="center", va="center",
                fontsize=6.5, fontweight="bold", color="#FFFFFF", zorder=5)


def draw_arrow(ax, x1, y1, x2, y2, color=C_MUTED, label=None, lx_off=0.0, ly_off=0.10, ls="-"):
    arr = FancyArrowPatch(
        (x1, y1), (x2, y2),
        arrowstyle="-|>,head_length=5,head_width=3.2",
        linewidth=1.5, linestyle=ls, color=color, zorder=2
    )
    ax.add_patch(arr)
    if label:
        ax.text((x1 + x2) / 2 + lx_off, (y1 + y2) / 2 + ly_off, label,
                ha="center", va="center", fontsize=6.6, fontweight="bold", color=color,
                bbox=dict(boxstyle="round,pad=0.15", facecolor=C_BG, edgecolor="none", alpha=0.85),
                zorder=5)


# =============================================================================
# 1. Slide 02: Crop Panels 1 & 2 from vision_locked_corner_reflector_analysis.png
# =============================================================================
def crop_corner_reflector_panels12():
    src = os.path.join(REPO_ROOT, "reports", "corner_reflector_20261223", "vision_locked_corner_reflector_analysis.png")
    im = Image.open(src)
    w, h = im.size  # 2250 x 1500
    # Top row (Title + Panel 1 + Panel 2 including x-axis labels) ends cleanly around y=800
    cropped = im.crop((0, 0, w, 796))
    out = os.path.join(ASSETS_DIR, "slide02_corner_reflector_panels12.png")
    cropped.save(out, dpi=(300, 300))
    print(f"[OK] Saved {out} ({cropped.size})")


# =============================================================================
# 2. Slide 03: Dual-Path Perception Architecture (5-Stage Flow)
# =============================================================================
def generate_dual_path_pipeline():
    fig, ax = plt.subplots(figsize=(11.73, 3.05), dpi=300)
    fig.patch.set_facecolor(C_BG)
    ax.set_facecolor(C_SLATE)
    ax.set_xlim(0, 12.0)
    ax.set_ylim(0, 3.55)
    ax.axis("off")

    # Subtle outer frame
    frame = FancyBboxPatch((0.04, 0.04), 11.92, 3.47, boxstyle="round,pad=0,rounding_size=0.10",
                           linewidth=1.1, edgecolor=C_BORDER, facecolor=C_SLATE, zorder=0)
    ax.add_patch(frame)

    # Input & Stage 0 & Stage 1
    draw_box(ax, 0.20, 1.15, 1.55, 1.45,
             "Raw TLV 1\nPoint Cloud", "x, y, z, vr, SNR\n@ 20 Hz (50 ms)",
             badge="AWR1843", border=C_SUBTLE, fill=C_BG, title_fs=8.5, sub_fs=7.1)
    draw_arrow(ax, 1.78, 1.88, 2.08, 1.88, color=C_BLUE)

    draw_box(ax, 2.11, 1.15, 1.75, 1.45,
             "Stage 0:\nEgo Motion", "4-Tier Kinematics\nVCU->IMU->RANSAC",
             badge="GRADE-SAFE ZUPT", border=C_BLUE, fill=C_BLUE_BG, title_fs=8.5, sub_fs=7.1)
    draw_arrow(ax, 3.89, 1.88, 4.19, 1.88, color=C_BLUE)

    draw_box(ax, 4.22, 1.15, 1.85, 1.45,
             "Stage 1:\nPhysics & Tags", "z_sign=-1, Excess SNR\nworld_vr + 6 Ghosts",
             badge="3-WAY SPLIT", border=C_CYAN, fill=C_CYAN_BG, title_fs=8.5, sub_fs=7.1)

    # Fork arrows to Stage 2A (top) and Stage 2B (bottom)
    draw_arrow(ax, 6.10, 2.20, 6.52, 2.65, color=C_PURPLE, label="Static + Ambig", lx_off=-0.02, ly_off=0.22)
    draw_arrow(ax, 6.10, 1.55, 6.52, 1.00, color=C_GREEN, label="Dynamic + Unasgn", lx_off=0.05, ly_off=-0.22)

    # Top Branch: Stage 2A Static DOGMa + SceneAnalyzer
    draw_box(ax, 6.55, 1.98, 2.35, 1.32,
             "Stage 2A: DOGMa + SceneAnalyzer",
             "120x160 Grid (0.5m) -> 6-Class PCA\nWALL/BLDG/FOLIAGE/POLE + S10001+",
             badge="STATIC PATH", border=C_PURPLE, fill=C_PURPLE_BG, title_fs=8.1, sub_fs=6.8)

    # Bottom Branch: Stage 2B Dynamic IMM-EKF
    draw_box(ax, 6.55, 0.28, 2.35, 1.32,
             "Stage 2B: Dynamic IMM-EKF",
             "Polar 2D DBSCAN + 6D CV/CA EKF\nBayesian Existence + D1..9999",
             badge="DYNAMIC PATH", border=C_GREEN, fill=C_GREEN_BG, title_fs=8.1, sub_fs=6.8)

    # Cross-path arbitration arrows between 2A and 2B
    draw_arrow(ax, 7.45, 1.96, 7.45, 1.62, color=C_ROSE, label="6B Veto", lx_off=-0.42, ly_off=0.0)
    draw_arrow(ax, 8.05, 1.62, 8.05, 1.96, color=C_AMBER, label="OBB Carve", lx_off=0.48, ly_off=0.0)

    # Converge to Stage 2D
    draw_arrow(ax, 8.93, 2.60, 9.35, 2.08, color=C_PURPLE)
    draw_arrow(ax, 8.93, 0.96, 9.35, 1.65, color=C_GREEN)

    draw_box(ax, 9.38, 1.15, 2.40, 1.45,
             "Stage 2D + 2C:\nTrackPromotionGate",
             "1:1 Merge, Wall Veto, ADAS Zones\n/custom_tracks + /road_corridor",
             badge="ADAS CONTRACT", border=C_INDIGO, fill=C_INDIGO_BG, title_fs=8.3, sub_fs=6.9)

    out = os.path.join(ASSETS_DIR, "slide03_dual_path_pipeline.png")
    plt.tight_layout(pad=0.05)
    plt.savefig(out, dpi=300, facecolor=C_BG)
    plt.close(fig)
    print(f"[OK] Saved {out}")


# =============================================================================
# 3. Slide 04: Modular Codebase Overview (Light-theme version of Custom_tracker_Overview.svg)
# =============================================================================
def generate_module_overview():
    fig, ax = plt.subplots(figsize=(7.25, 4.95), dpi=300)
    fig.patch.set_facecolor(C_BG)
    ax.set_facecolor(C_BG)
    ax.set_xlim(0, 10.0)
    ax.set_ylim(0, 7.0)
    ax.axis("off")

    # Top: tuning.py SSOT
    draw_box(ax, 2.50, 6.18, 5.00, 0.68,
             "tuning.py  +  profile.py",
             "Single Source of Truth: RadarSensorProfile + SceneStructureProfile (JSON)",
             border=C_AMBER, fill=C_AMBER_BG, title_fs=8.8, sub_fs=7.1)

    # Facade: engine.py
    draw_box(ax, 2.85, 5.10, 4.30, 0.72,
             "engine.py — RadarPerceptionEngine",
             "Orchestrates Stages 0 -> 2D  |  Exact C++17 Mirror (0.245 ms/fr)",
             border=C_BLUE, fill=C_BLUE_BG, title_fs=8.7, sub_fs=7.0)
    draw_arrow(ax, 5.00, 6.16, 5.00, 5.84, color=C_AMBER, ls="--")

    # Row of 4 stage groups
    # Stage 0: ego/
    grp0 = FancyBboxPatch((0.15, 2.72), 2.15, 1.95, boxstyle="round,pad=0,rounding_size=0.08",
                          linewidth=1.3, edgecolor=C_BLUE, facecolor=C_SLATE, zorder=1)
    ax.add_patch(grp0)
    ax.text(1.225, 4.48, "ego/ (Stage 0)", ha="center", va="center", fontsize=8.0, fontweight="bold", color=C_BLUE)
    draw_box(ax, 0.28, 3.62, 1.89, 0.62, "ego_motion", "4-Tier + ZUPT", border=C_BLUE, fill=C_BG, title_fs=7.8, sub_fs=6.6)
    draw_box(ax, 0.28, 2.86, 1.89, 0.56, "doppler_ransac", "Static Consensus", border=C_BLUE, fill=C_BG, title_fs=7.6, sub_fs=6.5)
    draw_arrow(ax, 1.225, 3.60, 1.225, 3.44, color=C_BLUE)

    # Stage 1: physics/
    grp1 = FancyBboxPatch((2.55, 2.72), 2.25, 1.95, boxstyle="round,pad=0,rounding_size=0.08",
                          linewidth=1.3, edgecolor=C_CYAN, facecolor=C_SLATE, zorder=1)
    ax.add_patch(grp1)
    ax.text(3.675, 4.48, "physics/ (Stage 1)", ha="center", va="center", fontsize=8.0, fontweight="bold", color=C_CYAN)
    draw_box(ax, 2.68, 3.62, 1.99, 0.62, "physics_preprocessor", "z_sign, Excess SNR", border=C_CYAN, fill=C_BG, title_fs=7.6, sub_fs=6.6)
    draw_box(ax, 2.68, 2.86, 1.99, 0.56, "multipath_tagger", "6 Ghost Artifact Tags", border=C_CYAN, fill=C_BG, title_fs=7.6, sub_fs=6.5)
    draw_arrow(ax, 3.675, 3.60, 3.675, 3.44, color=C_CYAN)

    # Stage 2B: tracking/
    grp2b = FancyBboxPatch((5.05, 2.72), 2.35, 1.95, boxstyle="round,pad=0,rounding_size=0.08",
                           linewidth=1.3, edgecolor=C_GREEN, facecolor=C_SLATE, zorder=1)
    ax.add_patch(grp2b)
    ax.text(6.225, 4.48, "tracking/ (Stage 2B)", ha="center", va="center", fontsize=8.0, fontweight="bold", color=C_GREEN)
    draw_box(ax, 5.18, 3.62, 2.09, 0.62, "gtrack_manager", "D1..9999 Lifecycle", border=C_GREEN, fill=C_BG, title_fs=7.8, sub_fs=6.6)
    draw_box(ax, 5.18, 2.86, 0.99, 0.56, "imm_ekf", "6D CV/CA", border=C_GREEN, fill=C_BG, title_fs=7.2, sub_fs=6.2)
    draw_box(ax, 6.26, 2.86, 1.01, 0.56, "dbscan+arb", "Polar & 6B", border=C_GREEN, fill=C_BG, title_fs=7.2, sub_fs=6.2)
    draw_arrow(ax, 5.68, 3.60, 5.68, 3.44, color=C_GREEN)
    draw_arrow(ax, 6.76, 3.60, 6.76, 3.44, color=C_GREEN)

    # Stage 2A: grid/
    grp2a = FancyBboxPatch((7.65, 2.72), 2.20, 1.95, boxstyle="round,pad=0,rounding_size=0.08",
                           linewidth=1.3, edgecolor=C_PURPLE, facecolor=C_SLATE, zorder=1)
    ax.add_patch(grp2a)
    ax.text(8.75, 4.48, "grid/ (Stage 2A)", ha="center", va="center", fontsize=8.0, fontweight="bold", color=C_PURPLE)
    draw_box(ax, 7.78, 3.62, 1.94, 0.62, "occupancy_grid", "7-Layer DOGMa", border=C_PURPLE, fill=C_BG, title_fs=7.8, sub_fs=6.6)
    draw_box(ax, 7.78, 2.86, 1.94, 0.56, "static_tracker", "S10001+ Slots", border=C_PURPLE, fill=C_BG, title_fs=7.8, sub_fs=6.5)
    draw_arrow(ax, 8.75, 3.60, 8.75, 3.44, color=C_PURPLE)

    # Arrows from engine to all 4 groups
    for gx in [1.225, 3.675, 6.225, 8.75]:
        draw_arrow(ax, 5.00, 5.08, gx, 4.70, color=C_MUTED)

    # Bottom wide group: scene/ (Stage 2A-2, 2C, 2D)
    grp_sc = FancyBboxPatch((0.45, 0.25), 9.10, 2.02, boxstyle="round,pad=0,rounding_size=0.08",
                            linewidth=1.5, edgecolor=C_INDIGO, facecolor=C_INDIGO_BG, zorder=1)
    ax.add_patch(grp_sc)
    ax.text(5.00, 2.06, "scene/ (Stages 2A-2, 2C, 2D — Scene Classification, Road Corridor & ADAS Promotion)",
            ha="center", va="center", fontsize=8.1, fontweight="bold", color=C_INDIGO)

    draw_box(ax, 0.65, 0.48, 2.02, 1.32, "connected_components", "Multi-Scale CCL\n+ 2x2 PCA & Shadow",
             border=C_INDIGO, fill=C_BG, title_fs=7.5, sub_fs=6.6)
    draw_box(ax, 2.88, 0.48, 2.05, 1.32, "structure_classifier", "6-Class Rulebook\nWALL/BLDG/FOLIAGE/POLE",
             border=C_INDIGO, fill=C_BG, title_fs=7.5, sub_fs=6.6)
    draw_box(ax, 5.14, 0.48, 2.02, 1.32, "road_corridor", "Curved Centerline\nZONE_BEYOND + FreeSpace",
             border=C_INDIGO, fill=C_BG, title_fs=7.5, sub_fs=6.6)
    draw_box(ax, 7.37, 0.48, 1.98, 1.32, "track_promoter", "Stage 2D Arbiter\nFinal ADAS Contract",
             border=C_ROSE, fill=C_ROSE_BG, title_fs=7.7, sub_fs=6.6)

    draw_arrow(ax, 2.69, 1.14, 2.86, 1.14, color=C_INDIGO)
    draw_arrow(ax, 4.95, 1.14, 5.12, 1.14, color=C_INDIGO)
    draw_arrow(ax, 7.18, 1.14, 7.35, 1.14, color=C_ROSE)

    # Links down into scene/
    draw_arrow(ax, 8.75, 2.70, 8.35, 2.30, color=C_PURPLE)
    draw_arrow(ax, 6.225, 2.70, 6.225, 2.30, color=C_GREEN)

    out = os.path.join(ASSETS_DIR, "slide04_module_overview.png")
    plt.tight_layout(pad=0.05)
    plt.savefig(out, dpi=300, facecolor=C_BG)
    plt.close(fig)
    print(f"[OK] Saved {out}")


# =============================================================================
# 4. Slide 05: Programmatic 3D Isometric 7-Layer DOGMa Stack Illustration
# =============================================================================
def generate_dogma_7_layers_stack():
    fig, ax = plt.subplots(figsize=(6.35, 5.05), dpi=300)
    fig.patch.set_facecolor(C_BG)
    ax.set_facecolor(C_BG)
    ax.set_xlim(-0.2, 10.6)
    ax.set_ylim(-0.3, 8.8)
    ax.axis("off")

    ax.text(5.2, 8.55, "120 x 160 Rolling Grid (0.5 m Cells) = 7 Stacked Transparent Sheets",
            ha="center", va="center", fontsize=9.8, fontweight="bold", color=C_TEXT)

    # Isometric parallelogram helper
    def iso_poly(x0, y0, w=4.3, dx=1.35, dy=0.58):
        return np.array([
            [x0, y0],
            [x0 + w, y0],
            [x0 + w + dx, y0 + dy],
            [x0 + dx, y0 + dy]
        ])

    # Base road sheet
    base_y = 0.25
    road = iso_poly(0.35, base_y, w=4.3, dx=1.35, dy=0.62)
    ax.add_patch(Polygon(road, closed=True, facecolor="#E2E8F0", edgecolor="#64748B", linewidth=1.4, zorder=1))
    # Draw subtle 0.5m grid lines on road base
    for i in range(1, 8):
        f = i / 8.0
        p1 = road[0] + f * (road[1] - road[0])
        p2 = road[3] + f * (road[2] - road[3])
        ax.plot([p1[0], p2[0]], [p1[1], p2[1]], color="#CBD5E1", lw=0.6, zorder=2)
    for j in range(1, 4):
        f = j / 4.0
        p1 = road[0] + f * (road[3] - road[0])
        p2 = road[1] + f * (road[2] - road[1])
        ax.plot([p1[0], p2[0]], [p1[1], p2[1]], color="#CBD5E1", lw=0.6, zorder=2)
    # Center dashed road lane
    c1 = 0.5 * (road[0] + road[1])
    c2 = 0.5 * (road[3] + road[2])
    ax.plot([c1[0], c2[0]], [c1[1], c2[1]], color="#475569", lw=1.6, ls="--", zorder=3)
    ax.text(3.00, base_y - 0.22, "Road Plane: X [-30, +30 m]  x  Y [0, 80 m]",
            ha="center", va="center", fontsize=7.4, fontweight="bold", color="#334155", zorder=4)

    layers = [
        ("1. log_odds",     "Occupancy belief (-3..+8)",          "#1D4ED8", "#DBEAFE"),
        ("2. hits",         "Persistence count (0..50)",          "#0284C7", "#E0F2FE"),
        ("3. snr_mean",     "Metal (+dB) vs Nature (-dB)",        "#D97706", "#FEF3C7"),
        ("4. snr_var",      "Brightness flicker (speckle)",       "#EA580C", "#FFEDD5"),
        ("5. micro_dop_sq", "Swaying leaf wiggle (vr^2)",         "#15803D", "#DCFCE7"),
        ("6. z_w_sum",      "Height trust weight (<12m)",         "#7E22CE", "#F3E8FF"),
        ("7. z_val_sum",    "Weighted height (overhead >=3.85m)", "#BE123C", "#FFE4E6"),
    ]

    start_y = 1.32
    step_y = 0.96
    for idx, (name, desc, edge_c, fill_c) in enumerate(layers):
        ly = start_y + idx * step_y
        poly = iso_poly(0.35, ly, w=4.3, dx=1.35, dy=0.58)
        ax.add_patch(Polygon(poly, closed=True, facecolor=fill_c, edgecolor=edge_c,
                             linewidth=1.5, alpha=0.84, zorder=10 + idx * 2))

        # Mini grid texture + representative active cells inside each sheet
        for g in [0.25, 0.5, 0.75]:
            p1 = poly[0] + g * (poly[1] - poly[0])
            p2 = poly[3] + g * (poly[2] - poly[3])
            ax.plot([p1[0], p2[0]], [p1[1], p2[1]], color=edge_c, lw=0.4, alpha=0.35, zorder=11 + idx * 2)

        # Representative highlighted feature cells (wall on left, car center, tree right)
        for u, v, c_cell in [(0.14, 0.45, edge_c), (0.48, 0.55, edge_c), (0.82, 0.40, edge_c)]:
            pt = poly[0] + u * (poly[1] - poly[0]) + v * (poly[3] - poly[0])
            ax.scatter([pt[0]], [pt[1]], s=26, color=c_cell, alpha=0.75, zorder=11 + idx * 2)

        # Sheet label cleanly inside left side
        ax.text(0.95, ly + 0.16, f"L{idx+1}", fontsize=7.8, fontweight="bold", color=edge_c, zorder=12 + idx * 2)

        # Callout connector to right-hand clean label pill
        rx = 6.28
        ry = ly + 0.28
        ax.plot([poly[2][0] - 0.10, rx - 0.08], [poly[2][1] - 0.28, ry],
                color=edge_c, lw=1.2, ls="-", zorder=9)
        ax.scatter([poly[2][0] - 0.10], [poly[2][1] - 0.28], s=14, color=edge_c, zorder=12 + idx * 2)

        pill = FancyBboxPatch((rx, ry - 0.30), 4.15, 0.62,
                              boxstyle="round,pad=0,rounding_size=0.07",
                              linewidth=1.2, edgecolor=edge_c, facecolor=fill_c, zorder=15)
        ax.add_patch(pill)
        ax.text(rx + 0.14, ry + 0.08, name, ha="left", va="center",
                fontsize=8.3, fontweight="bold", color=C_TEXT, zorder=16)
        ax.text(rx + 0.14, ry - 0.14, desc, ha="left", va="center",
                fontsize=7.2, color=C_MUTED, zorder=16)

    # Vertical dashed alignment pillar through one cell column
    col_x = 2.85
    ax.plot([col_x, col_x], [base_y + 0.35, start_y + 6 * step_y + 0.32],
            color="#334155", lw=1.1, ls=":", zorder=30)

    out = os.path.join(ASSETS_DIR, "slide05_dogma_7_layers_stack.png")
    plt.tight_layout(pad=0.05)
    plt.savefig(out, dpi=300, facecolor=C_BG)
    plt.close(fig)
    print(f"[OK] Saved {out}")


# =============================================================================
# 5. Slide 06: Log-Odds Scorecard & Ray Carving Visual
# =============================================================================
def generate_log_odds_scorecard():
    fig, ax = plt.subplots(figsize=(6.40, 3.05), dpi=300)
    fig.patch.set_facecolor(C_BG)
    ax.set_facecolor(C_SLATE)
    ax.set_xlim(-3.6, 8.8)
    ax.set_ylim(-0.35, 3.85)
    ax.axis("off")

    frame = FancyBboxPatch((-3.55, -0.30), 12.30, 4.10, boxstyle="round,pad=0,rounding_size=0.12",
                           linewidth=1.1, edgecolor=C_BORDER, facecolor=C_SLATE, zorder=0)
    ax.add_patch(frame)

    ax.text(2.60, 3.50, "Log-Odds Scorecard: Fast Addition & Subtraction Instead of Slow Bayes Multiplies",
            ha="center", va="center", fontsize=8.8, fontweight="bold", color=C_TEXT)

    # Colored segmented bar from -3 to +8
    y_bar, h_bar = 1.48, 0.58
    segs = [
        (-3.0, 0.0,  "#E2E8F0", "#64748B", "Free Air\n(<50%)"),
        (0.0,  0.20, "#FEF3C7", "#D97706", ""),
        (0.20, 2.0,  "#DBEAFE", "#0284C7", "Drawn\n(55-88%)"),
        (2.0,  8.0,  "#DCFCE7", "#15803D", "Solid Obstacle (88% -> 99.97%)"),
    ]
    for x1, x2, fc, ec, lbl in segs:
        rect = FancyBboxPatch((x1, y_bar), x2 - x1, h_bar,
                              boxstyle="round,pad=0,rounding_size=0.04",
                              linewidth=1.3, edgecolor=ec, facecolor=fc, zorder=2)
        ax.add_patch(rect)
        if lbl:
            ax.text((x1 + x2) / 2, y_bar + h_bar / 2, lbl, ha="center", va="center",
                    fontsize=7.3, fontweight="bold", color=C_TEXT, zorder=3)

    # Milestone ticks below bar
    milestones = [
        (-3.0, "-3.0\nMin", C_SUBTLE),
        (0.0,  "0.0\n50%", C_MUTED),
        (0.20, "+0.2\n55% Draw", C_CYAN),
        (2.0,  "+2.0\n88% Solid", C_GREEN),
        (8.0,  "+8.0\n99.97%", C_GREEN),
    ]
    for mx, mlbl, mc in milestones:
        ax.plot([mx, mx], [y_bar - 0.10, y_bar], color=mc, lw=1.4, zorder=4)
        off_y = -0.36 if mx != 0.20 else -0.62
        ax.text(mx, y_bar + off_y, mlbl, ha="center", va="top", fontsize=6.8, fontweight="bold", color=mc)

    # Action arrows above bar
    # Ray carve left
    draw_arrow(ax, 1.5, 2.55, -1.8, 2.55, color=C_ROSE)
    ax.text(-0.15, 2.88, "Ray Passes Through:  -0.14 / ray\n(Carves open road & erases ghosts)",
            ha="center", va="center", fontsize=7.0, fontweight="bold", color=C_ROSE,
            bbox=dict(boxstyle="round,pad=0.25", facecolor=C_ROSE_BG, edgecolor=C_ROSE, lw=0.9))

    # Hit boost right
    draw_arrow(ax, 2.3, 2.55, 7.6, 2.55, color=C_GREEN)
    ax.text(4.95, 2.88, "Hit Boost scaled by Excess SNR:\nMetal +2.8  |  Wall +1.45  |  Foliage +0.75",
            ha="center", va="center", fontsize=7.0, fontweight="bold", color=C_GREEN,
            bbox=dict(boxstyle="round,pad=0.25", facecolor=C_GREEN_BG, edgecolor=C_GREEN, lw=0.9))

    # Bottom takeaway strip
    ax.text(2.60, 0.05, "Bright metal clears +2.0 in 1-2 hits; weak leaves need 3+ hits (1-frame noise never solidifies)",
            ha="center", va="center", fontsize=7.2, style="italic", color=C_MUTED)

    out = os.path.join(ASSETS_DIR, "slide06_log_odds_scorecard.png")
    plt.tight_layout(pad=0.05)
    plt.savefig(out, dpi=300, facecolor=C_BG)
    plt.close(fig)
    print(f"[OK] Saved {out}")


# =============================================================================
# 6. Slide 07: Weak-Supervision Training Workflow (4-Step L->R)
# =============================================================================
def generate_weak_supervision_flow():
    fig, ax = plt.subplots(figsize=(11.73, 2.30), dpi=300)
    fig.patch.set_facecolor(C_BG)
    ax.set_facecolor(C_SLATE)
    ax.set_xlim(0, 12.0)
    ax.set_ylim(0, 2.65)
    ax.axis("off")

    frame = FancyBboxPatch((0.04, 0.04), 11.92, 2.57, boxstyle="round,pad=0,rounding_size=0.10",
                           linewidth=1.1, edgecolor=C_BORDER, facecolor=C_SLATE, zorder=0)
    ax.add_patch(frame)

    y, h = 0.30, 2.02
    draw_box(ax, 0.22, y, 2.58, h,
             "1. Driver Bookmarks",
             "EVENT -> BRAKE clicks during\nreal urban test drives\n(walls, alleys, poles, trees)",
             badge="ZERO POINT-CLICKING", border=C_BLUE, fill=C_BLUE_BG, title_fs=8.8, sub_fs=7.2)
    draw_arrow(ax, 2.83, y + h / 2, 3.18, y + h / 2, color=C_BLUE)

    draw_box(ax, 3.21, y, 2.58, h,
             "2. Region Manifest",
             "Spatial boxes per window:\nLeft [-8,-2m] = WALL\nRight [3.5,8m] = FOLIAGE",
             badge="W1 - W11 MANIFEST", border=C_CYAN, fill=C_CYAN_BG, title_fs=8.8, sub_fs=7.2)
    draw_arrow(ax, 5.82, y + h / 2, 6.17, y + h / 2, color=C_CYAN)

    draw_box(ax, 6.20, y, 2.62, h,
             "3. 6-Feature Physics",
             "PCA shape, hits/log_odds,\nbehind-wall ray shadow,\nSNR texture & road angle",
             badge="EMPIRICAL P10/P50/P90", border=C_PURPLE, fill=C_PURPLE_BG, title_fs=8.8, sub_fs=7.2)
    draw_arrow(ax, 8.85, y + h / 2, 9.20, y + h / 2, color=C_GREEN)

    draw_box(ax, 9.23, y, 2.55, h,
             "4. Rulebook + Score",
             "Exports 40 thresholds to\nscene_structure_profile.json\nCross-validated on 20261209",
             badge="11 / 11 SCENARIOS PASS", border=C_GREEN, fill=C_GREEN_BG, title_fs=8.8, sub_fs=7.2)

    out = os.path.join(ASSETS_DIR, "slide07_weak_supervision_flow.png")
    plt.tight_layout(pad=0.05)
    plt.savefig(out, dpi=300, facecolor=C_BG)
    plt.close(fig)
    print(f"[OK] Saved {out}")


# =============================================================================
# 7. Slide 10: Fresh 3-Way Benchmark Chart on session_20261218_143022
# =============================================================================
def generate_benchmark_20261218_chart():
    bench_path = os.path.join(ASSETS_DIR, "bench_20261218_143022.json")
    with open(bench_path, "r", encoding="utf-8") as f:
        b = json.load(f)

    ob = b["onboard_tlv3"]
    cu = b["custom_dual_path"]

    labels = [
        "Stationary\nRecall",
        "0-20 m\nRecall",
        "Overall\nRecall",
        "Moving\nRecall",
        "Dynamic FP\n(Lower=Better)",
    ]
    ob_vals = [
        ob["vision_recall_stationary_pct"],
        ob["vision_recall_by_range_pct"]["0-20m"],
        ob["vision_recall_overall_pct"],
        ob["vision_recall_moving_pct"],
        ob["in_fov_dynamic_unmatched_pct"],
    ]
    cu_vals = [
        cu["vision_recall_stationary_pct"],
        cu["vision_recall_by_range_pct"]["0-20m"],
        cu["vision_recall_overall_pct"],
        cu["vision_recall_moving_pct"],
        cu["in_fov_dynamic_unmatched_pct"],
    ]

    fig, ax = plt.subplots(figsize=(5.72, 3.20), dpi=300)
    fig.patch.set_facecolor(C_BG)
    ax.set_facecolor(C_SLATE)

    x = np.arange(len(labels))
    w = 0.35

    rects1 = ax.bar(x - w / 2, ob_vals, w, label="Legacy Onboard TLV 3", color="#94A3B8", edgecolor="#475569", linewidth=0.9, zorder=3)
    rects2 = ax.bar(x + w / 2, cu_vals, w, label="Custom Dual-Path (C++17)", color=C_BLUE, edgecolor="#1E3A8A", linewidth=0.9, zorder=3)

    for r in rects1:
        h = r.get_height()
        ax.text(r.get_x() + r.get_width() / 2, h + 1.3, f"{h:.1f}%", ha="center", va="bottom",
                fontsize=7.0, fontweight="bold", color="#475569")
    deltas = ["+22.1 pts", "+4.4 pts", "+3.8 pts", "-4.3 pts", "-4.9 pts"]
    delta_colors = [C_GREEN, C_GREEN, C_GREEN, C_AMBER, C_GREEN]
    for idx, r in enumerate(rects2):
        h = r.get_height()
        ax.text(r.get_x() + r.get_width() / 2, h + 1.3, f"{h:.1f}%", ha="center", va="bottom",
                fontsize=7.3, fontweight="bold", color=C_BLUE)
        ax.text(r.get_x() + r.get_width() / 2, h + 6.2, deltas[idx], ha="center", va="bottom",
                fontsize=6.5, fontweight="bold", color=delta_colors[idx],
                bbox=dict(boxstyle="round,pad=0.15", facecolor=C_BG, edgecolor=delta_colors[idx], lw=0.7))

    ax.set_ylabel("Percentage (%)", fontsize=8.3, fontweight="bold", color=C_TEXT)
    ax.set_title("Fresh 3-Way Eval: session_20261218_143022 (36,022 fr vs. YOLO26 Vision)",
                 fontsize=8.6, fontweight="bold", color=C_TEXT, pad=8)
    ax.set_xticks(x)
    ax.set_xticklabels(labels, fontsize=7.6, fontweight="bold", color=C_TEXT)
    ax.set_ylim(0, 92)
    ax.grid(axis="y", linestyle="--", alpha=0.55, color="#CBD5E1", zorder=0)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#94A3B8")
    ax.spines["bottom"].set_color("#94A3B8")
    ax.legend(loc="upper left", fontsize=7.3, frameon=True, facecolor=C_BG, edgecolor=C_BORDER)

    out = os.path.join(ASSETS_DIR, "slide10_benchmark_20261218.png")
    plt.tight_layout(pad=0.35)
    plt.savefig(out, dpi=300, facecolor=C_BG)
    plt.close(fig)
    print(f"[OK] Saved {out}")


if __name__ == "__main__":
    crop_corner_reflector_panels12()
    generate_dual_path_pipeline()
    generate_module_overview()
    generate_dogma_7_layers_stack()
    generate_log_odds_scorecard()
    generate_weak_supervision_flow()
    generate_benchmark_20261218_chart()
    print("[ALL VISUALS GENERATED SUCCESSFULLY]")
