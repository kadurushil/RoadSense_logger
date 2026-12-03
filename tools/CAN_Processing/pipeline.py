"""Sequential CAN Processing orchestrator & MCAP ingestion bridge (Stage 6)."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from . import load_can_config
from .completeness_auditor import (
    CompletenessReport,
    _read_session_metadata,
    audit_can_completeness,
)
from .mf4_loader import CanLoadResult, load_can_session
from .proto_builder import _sanitize_proto_ident, build_can_protobuf_classes
from .time_aligner import CanAlignmentResult, align_can_timeline


_UNSET: Any = object()

_CAN_PREP_PHASE_MAP: Dict[str, Tuple[float, str]] = {
    "continuity": (0.05, "Inspecting CAN MF4 Chunks"),
    "concat": (0.35, "Concatenating CAN MF4 Chunks..."),
    "dbc_decode": (0.50, "DBC Decoding CAN Bus..."),
    "extract_groups": (0.55, "Decoding CAN Signals..."),
    "align": (0.90, "Aligning CAN Timeline to Master Clock..."),
    "audit": (0.98, "Auditing CAN Coverage & Continuity..."),
}


def format_can_prep_progress(
    ev: Dict[str, Any],
    pct_lo: float,
    pct_hi: float,
    prefix: str = "",
) -> Dict[str, Any]:
    """Format a CAN pre-processing event dict into a Web Dashboard `[PROGRESS]` payload."""
    phase = ev.get("phase", "")
    cur = ev.get("current")
    tot = ev.get("total")
    frac, desc = _CAN_PREP_PHASE_MAP.get(phase, (0.5, "Processing CANedge2 MF4 Logs..."))
    if phase == "continuity" and cur is not None and tot:
        frac = (cur / max(tot, 1)) * 0.30
        desc = f"Inspecting CAN MF4 Chunk ({cur}/{tot})"
    elif phase == "concat" and tot:
        desc = f"Concatenating {tot} CAN MF4 Chunks..."
    elif phase == "dbc_decode" and tot:
        desc = f"DBC Decoding CAN Bus ({tot} chunks)..."
    elif phase == "extract_groups":
        if cur is not None and tot:
            frac = 0.55 + (cur / max(tot, 1)) * 0.30
        msg_name = ev.get("msg_name", "")
        if msg_name:
            desc = f"Decoding CAN Signals ({msg_name})"
    pct = round(pct_lo + max(0.0, min(1.0, frac)) * max(pct_hi - pct_lo, 0.0), 1)
    payload: Dict[str, Any] = {"step": "can_prepare", "desc": f"{prefix}{desc}", "pct": pct}
    if cur is not None and tot is not None:
        payload["current"] = cur
        payload["total"] = tot
    return payload


@dataclass
class CanSessionBundle:
    session_dir: str
    load_result: CanLoadResult
    alignment: CanAlignmentResult
    completeness: CompletenessReport
    aligned_utc_ns_by_msg: Dict[str, np.ndarray]
    audit_dict: Dict[str, Any]
    mcap_max_lead_sec: Optional[float] = 10.0
    mcap_max_tail_sec: Optional[float] = 10.0


def prepare_can_bundle(
    session_dir: str | Path,
    time_offset_ns: Optional[int] = None,
    config_path: Optional[str] = None,
    can_mode: Optional[str] = None,
    strict_can: bool = False,
    progress_cb: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> CanSessionBundle:
    """
    Execute the complete CAN post-processing chain sequentially:
      1. Non-destructive MDF4 load + VCU.dbc decode + chunk continuity check (`mf4_loader`)
      2. Rolling 30-60s 3-tier time alignment onto primary UTC ns (`time_aligner`)
      3. Drive-window completeness & dropout audit (`completeness_auditor`)
    """
    cfg = load_can_config(config_path)
    align_cfg = cfg.get("alignment", {})
    window_sec = float(align_cfg.get("window_sec", 45.0))
    step_sec = float(align_cfg.get("step_sec", 30.0))
    min_pairs = int(align_cfg.get("min_tier1_pairs_per_window", 10))
    tier2_window_sec = float(align_cfg.get("tier2_window_sec", 240.0))
    tier2_step_sec = float(align_cfg.get("tier2_step_sec", 90.0))
    tier2_max_lag_s = float(align_cfg.get("tier2_max_search_lag_s", 120.0))
    raw_lead = align_cfg.get("mcap_max_lead_sec", 10.0)
    raw_tail = align_cfg.get("mcap_max_tail_sec", 10.0)
    mcap_max_lead_sec = None if raw_lead is None else float(raw_lead)
    mcap_max_tail_sec = None if raw_tail is None else float(raw_tail)

    sess_path = Path(session_dir)
    meta = _read_session_metadata(sess_path)
    load_res = load_can_session(sess_path, config=cfg, can_mode=can_mode, progress_cb=progress_cb)

    if progress_cb is not None:
        progress_cb({"phase": "align", "total": len(load_res.messages)})

    alignment = align_can_timeline(
        load_res,
        session_meta=meta,
        time_offset_ns=time_offset_ns,
        window_sec=window_sec,
        step_sec=step_sec,
        min_tier1_pairs_per_window=min_pairs,
        tier2_window_sec=tier2_window_sec,
        tier2_step_sec=tier2_step_sec,
        tier2_max_search_lag_s=tier2_max_lag_s,
    )

    if progress_cb is not None:
        progress_cb({"phase": "audit", "total": len(load_res.messages)})

    aligned_utc_ns_by_msg: Dict[str, np.ndarray] = {}
    aligned_span_utc_sec: Optional[Tuple[float, float]] = None
    if load_res.has_data:
        min_ns: Optional[int] = None
        max_ns: Optional[int] = None
        for msg_name, msg in load_res.messages.items():
            utc_ns = alignment.map_raw_sec_to_utc_ns(msg.raw_can_sec)
            aligned_utc_ns_by_msg[msg_name] = utc_ns
            if len(utc_ns) > 0:
                m0 = int(utc_ns[0])
                m1 = int(utc_ns[-1])
                min_ns = m0 if min_ns is None else min(min_ns, m0)
                max_ns = m1 if max_ns is None else max(max_ns, m1)
        if min_ns is not None and max_ns is not None:
            aligned_span_utc_sec = (min_ns / 1e9, max_ns / 1e9)

    completeness = audit_can_completeness(
        load_res,
        session_meta=meta,
        aligned_span_utc_sec=aligned_span_utc_sec,
        strict_can=strict_can,
    )

    audit_dict: Dict[str, Any] = {
        "session_id": completeness.session_id,
        "ingest_mode": load_res.ingest_mode,
        "dbc_path": load_res.dbc_path,
        "completeness": completeness.to_dict(),
        "alignment": alignment.to_audit_dict(),
        "chunks": [
            {
                "filename": c.filename,
                "size_bytes": c.size_bytes,
                "folder_id": c.folder_id,
                "split_seq": c.split_seq,
                "hd_start_time_ns": c.hd_start_time_ns,
                "raw_min_sec": c.raw_min_sec,
                "raw_max_sec": c.raw_max_sec,
            }
            for c in load_res.chunks
        ],
    }

    return CanSessionBundle(
        session_dir=str(sess_path),
        load_result=load_res,
        alignment=alignment,
        completeness=completeness,
        aligned_utc_ns_by_msg=aligned_utc_ns_by_msg,
        audit_dict=audit_dict,
        mcap_max_lead_sec=mcap_max_lead_sec,
        mcap_max_tail_sec=mcap_max_tail_sec,
    )


def _compute_mcap_clip_bounds_ns(
    bundle: CanSessionBundle,
    start_wall_ms: Optional[int],
    max_lead_sec: Optional[float],
    max_tail_sec: Optional[float],
) -> Tuple[Optional[int], Optional[int]]:
    """Compute [min_ns, max_ns] UTC bounds around the active drive for MCAP emission."""
    comp = bundle.completeness
    drive_start_s: Optional[float] = (
        float(comp.drive_start_utc_sec)
        if comp.drive_start_utc_sec and comp.drive_start_utc_sec > 0.0
        else (float(start_wall_ms) / 1000.0 if start_wall_ms else None)
    )
    drive_stop_s: Optional[float] = (
        float(comp.drive_stop_utc_sec)
        if comp.drive_stop_utc_sec and comp.drive_stop_utc_sec > 0.0
        else None
    )

    min_allowed_ns: Optional[int] = None
    max_allowed_ns: Optional[int] = None
    if drive_start_s is not None and max_lead_sec is not None:
        min_allowed_ns = int(round((drive_start_s - max(0.0, float(max_lead_sec))) * 1_000_000_000.0))
    if drive_stop_s is not None and max_tail_sec is not None:
        if drive_start_s is None or drive_stop_s >= drive_start_s:
            max_allowed_ns = int(round((drive_stop_s + max(0.0, float(max_tail_sec))) * 1_000_000_000.0))
    return min_allowed_ns, max_allowed_ns


def write_can_bundle_to_mcap(
    writer: Any,
    bundle: CanSessionBundle,
    count_msg: Optional[Callable[[str], None]] = None,
    start_wall_ms: Optional[int] = None,
    bucket_sec: float = 5.0,
    max_lead_sec: Any = _UNSET,
    max_tail_sec: Any = _UNSET,
    progress_cb: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> int:
    """
    Write aligned `/can/<MessageName>` topics and `/can/sync_audit` into an open
    `mcap_protobuf.writer.Writer` in 5-second time-interleaved buckets for fast seeking,
    bounded by default to at most 10 s pre-roll / post-roll around the phone session
    so Foxglove playback does not stall waiting for other sensors.
    """
    load_res = bundle.load_result
    comp = bundle.completeness
    align = bundle.alignment

    audit_wall_ns = int((start_wall_ms or int(comp.drive_start_utc_sec * 1000.0)) * 1_000_000)
    if not load_res.has_data:
        writer._writer.add_attachment(
            create_time=audit_wall_ns,
            log_time=audit_wall_ns,
            name="can_sync_audit.json",
            media_type="application/json",
            data=json.dumps(bundle.audit_dict, indent=2).encode("utf-8"),
        )
        return 0

    cls_map, audit_cls = build_can_protobuf_classes(load_res.messages)

    eff_lead = bundle.mcap_max_lead_sec if max_lead_sec is _UNSET else max_lead_sec
    eff_tail = bundle.mcap_max_tail_sec if max_tail_sec is _UNSET else max_tail_sec
    min_allowed_ns, max_allowed_ns = _compute_mcap_clip_bounds_ns(
        bundle, start_wall_ms=start_wall_ms, max_lead_sec=eff_lead, max_tail_sec=eff_tail
    )

    # Precompute clean field lists and Python lists once per topic
    if progress_cb is not None:
        progress_cb({"phase": "prepare_topics", "current": 0, "total": len(load_res.messages)})
    prepared_topics: List[Tuple[str, Any, np.ndarray, List[int], Tuple[str, ...], List[List[Any]]]] = []
    global_min_ns: Optional[int] = None
    global_max_ns: Optional[int] = None
    trimmed_pre_count = 0
    trimmed_post_count = 0

    for msg_name in sorted(load_res.messages.keys()):
        decoded = load_res.messages[msg_name]
        utc_ns_arr = bundle.aligned_utc_ns_by_msg[msg_name]
        if len(utc_ns_arr) == 0:
            continue
        raw_can_arr = decoded.raw_can_sec
        signals_to_emit = decoded.signals

        # Guard np.searchsorted and MCAP monotonicity if chunks slightly overlap at seams
        if len(utc_ns_arr) > 1 and not np.all(utc_ns_arr[:-1] <= utc_ns_arr[1:]):
            sort_order = np.argsort(utc_ns_arr, kind="stable")
            utc_ns_arr = utc_ns_arr[sort_order]
            raw_can_arr = raw_can_arr[sort_order]
            signals_to_emit = {k: v[sort_order] for k, v in signals_to_emit.items()}

        # Trim excessive CAN lead/tail outside [drive_start - eff_lead, drive_stop + eff_tail]
        if min_allowed_ns is not None or max_allowed_ns is not None:
            lo = int(np.searchsorted(utc_ns_arr, min_allowed_ns, side="left")) if min_allowed_ns is not None else 0
            hi = int(np.searchsorted(utc_ns_arr, max_allowed_ns, side="right")) if max_allowed_ns is not None else len(utc_ns_arr)
            if lo > 0:
                trimmed_pre_count += lo
            if hi < len(utc_ns_arr):
                trimmed_post_count += len(utc_ns_arr) - hi
            if hi <= lo:
                continue
            if lo > 0 or hi < len(utc_ns_arr):
                utc_ns_arr = utc_ns_arr[lo:hi]
                raw_can_arr = raw_can_arr[lo:hi]
                signals_to_emit = {k: v[lo:hi] for k, v in signals_to_emit.items()}

        raw_ns_arr = np.round(raw_can_arr * 1_000_000_000.0).astype(np.int64)
        off_ms_arr = (utc_ns_arr - raw_ns_arr) / 1_000_000.0

        m0, m1 = int(utc_ns_arr[0]), int(utc_ns_arr[-1])
        global_min_ns = m0 if global_min_ns is None else min(global_min_ns, m0)
        global_max_ns = m1 if global_max_ns is None else max(global_max_ns, m1)

        used_fields = {"raw_can_ts_ns", "applied_offset_ms"}
        field_names: List[str] = []
        col_lists: List[List[Any]] = []
        for sig_name, arr in signals_to_emit.items():
            clean_sig = _sanitize_proto_ident(sig_name, fallback_prefix="sig")
            while clean_sig in used_fields:
                clean_sig = f"{clean_sig}_f"
            used_fields.add(clean_sig)
            field_names.append(clean_sig)
            col_lists.append(arr.tolist())

        field_names.append("raw_can_ts_ns")
        col_lists.append(raw_ns_arr.tolist())
        field_names.append("applied_offset_ms")
        col_lists.append(off_ms_arr.tolist())

        topic = f"/can/{_sanitize_proto_ident(msg_name, fallback_prefix='CANMsg')}"
        prepared_topics.append((topic, cls_map[msg_name], utc_ns_arr, utc_ns_arr.tolist(), tuple(field_names), col_lists))

    # Write in time-localized buckets so MCAP chunks stay temporally coherent across all CAN topics.
    # Reuse a single Protobuf message per topic and append serialized bytes directly to the channel
    # once registered, avoiding millions of object allocations and time.time_ns() syscalls.
    total_to_write = sum(len(item[3]) for item in prepared_topics)
    total_written = 0
    has_direct_channel_writer = hasattr(writer, "_writer") and hasattr(writer, "_channels")
    if global_min_ns is not None and global_max_ns is not None and prepared_topics:
        bucket_ns = max(1_000_000_000, int(bucket_sec * 1_000_000_000))
        b_start = global_min_ns
        n_topics = len(prepared_topics)
        topic_cursors = [0] * n_topics
        topic_msgs = [item[1]() for item in prepared_topics]
        topic_channel_ids: List[Optional[int]] = [None] * n_topics

        t_write_start = time.monotonic()
        last_report_t = t_write_start
        if progress_cb is not None:
            progress_cb({
                "phase": "write",
                "current": 0,
                "total": total_to_write,
                "rate": 0.0,
                "eta_s": 0.0,
            })

        def _maybe_report(force: bool = False) -> None:
            nonlocal last_report_t
            if progress_cb is None:
                return
            now = time.monotonic()
            if not force and (now - last_report_t) < 0.4:
                return
            last_report_t = now
            elapsed = max(now - t_write_start, 0.001)
            rate = total_written / elapsed
            rem = max(total_to_write - total_written, 0)
            eta_s = (rem / rate) if rate > 0 else 0.0
            progress_cb({
                "phase": "write",
                "current": total_written,
                "total": total_to_write,
                "rate": rate,
                "eta_s": eta_s,
            })

        while b_start <= global_max_ns:
            b_end = b_start + bucket_ns
            for t_idx, (topic, _, utc_np, utc_list, field_names, col_lists) in enumerate(prepared_topics):
                i0 = topic_cursors[t_idx]
                if i0 >= len(utc_np):
                    continue
                if utc_list[i0] >= b_end:
                    continue
                i1 = i0 + int(np.searchsorted(utc_np[i0:], b_end, side="left"))
                if i1 <= i0:
                    continue
                topic_cursors[t_idx] = i1

                msg = topic_msgs[t_idx]
                cid = topic_channel_ids[t_idx]
                row_iter = zip(utc_list[i0:i1], *(c[i0:i1] for c in col_lists))
                raw_w = writer._writer if has_direct_channel_writer else None
                ser_fn = msg.SerializeToString

                for row in row_iter:
                    ts_ns = row[0]
                    for fn, val in zip(field_names, row[1:]):
                        setattr(msg, fn, val)
                    if cid is not None and raw_w is not None:
                        raw_w.add_message(
                            channel_id=cid,
                            log_time=ts_ns,
                            data=ser_fn(),
                            publish_time=ts_ns,
                        )
                    else:
                        writer.write_message(topic, msg, log_time=ts_ns, publish_time=ts_ns)
                        if has_direct_channel_writer:
                            cid = writer._channels.get(topic)
                            topic_channel_ids[t_idx] = cid
                    total_written += 1
                    if count_msg is not None:
                        count_msg(topic)

                _maybe_report(force=False)
            b_start = b_end

        _maybe_report(force=True)

    # Emit /can/sync_audit summary message + embed JSON attachment
    audit_msg = audit_cls(
        primary_tier=align.primary_tier,
        completeness_status=comp.status,
        coverage_pct=float(comp.coverage_pct),
        global_median_offset_ms=float(align.global_median_offset_sec * 1000.0),
        estimated_drift_ppm=float(align.estimated_drift_ppm),
        residual_before_ms=float(align.residual_p95_p05_ms_before or 0.0),
        residual_after_ms=float(align.residual_p95_p05_ms_after or 0.0),
        matched_pairs=int(align.total_matched_pairs),
    )
    audit_ts = global_min_ns if global_min_ns is not None else audit_wall_ns
    writer.write_message("/can/sync_audit", audit_msg, log_time=audit_ts)
    if count_msg is not None:
        count_msg("/can/sync_audit")
    total_written += 1

    if trimmed_pre_count > 0 or trimmed_post_count > 0:
        lead_lbl = f"-{float(eff_lead):.1f}s" if eff_lead is not None else "-inf"
        tail_lbl = f"+{float(eff_tail):.1f}s" if eff_tail is not None else "+inf"
        print(
            f"      [+] Clipped CAN MCAP window to [{lead_lbl}, {tail_lbl}] around drive "
            f"(dropped {trimmed_pre_count:,} pre-roll, {trimmed_post_count:,} post-roll msgs)."
        )

    writer._writer.add_attachment(
        create_time=audit_wall_ns,
        log_time=audit_wall_ns,
        name="can_sync_audit.json",
        media_type="application/json",
        data=json.dumps(bundle.audit_dict, indent=2).encode("utf-8"),
    )
    return total_written
