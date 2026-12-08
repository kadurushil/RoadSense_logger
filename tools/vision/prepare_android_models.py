"""
prepare_android_models.py
-------------------------
Downloads and exports the 3 Phase 0 candidate INT8 TFLite object detection models
into `app/src/main/assets/models/` and generates `models_manifest.json` with
exact tensor shapes, dtypes, quantization parameters, and embedded label info.

Usage:
    python tools/vision/prepare_android_models.py
"""

from __future__ import annotations

import json
import os
import shutil
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[2]
ASSETS_MODELS_DIR = REPO_ROOT / "app" / "src" / "main" / "assets" / "models"
YOLO_PT_PATH = REPO_ROOT / "tools" / "vision" / "models" / "yolo26n.pt"
YOLOV8_PT_PATH = REPO_ROOT / "tools" / "vision" / "models" / "yolov8n.pt"
MANIFEST_PATH = ASSETS_MODELS_DIR / "models_manifest.json"

EFFICIENTDET_URL = (
    "https://storage.googleapis.com/download.tensorflow.org/models/tflite/"
    "task_library/object_detection/rpi/lite-model_efficientdet_lite0_detection_metadata_1.tflite"
)
MOBILENET_V3_URL = (
    "http://download.tensorflow.org/models/object_detection/"
    "ssd_mobilenet_v3_small_coco_2020_01_14.tar.gz"
)
MOBILENET_V1_QUANT_URL = (
    "https://storage.googleapis.com/download.tensorflow.org/models/tflite/"
    "coco_ssd_mobilenet_v1_1.0_quant_2018_06_29.zip"
)


def prepare_mobilenet_v1_quant() -> Dict[str, Any]:
    dest = ASSETS_MODELS_DIR / "ssd_mobilenet_v1_quant.tflite"
    labels: List[str] = []
    if not dest.exists() or dest.stat().st_size < 100_000:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            q_zip = tmp / "coco_ssd_mobilenet_v1_quant.zip"
            download_file(MOBILENET_V1_QUANT_URL, q_zip)
            with zipfile.ZipFile(q_zip, "r") as zf:
                zf.extractall(tmp / "quant")
            q_candidates = list((tmp / "quant").rglob("*.tflite"))
            if not q_candidates:
                raise RuntimeError("No .tflite found in coco_ssd_mobilenet_v1_1.0_quant zip")
            shutil.copy2(q_candidates[0], dest)
            lbl_candidates = list((tmp / "quant").rglob("*label*.txt"))
            if lbl_candidates:
                labels = [
                    ln.strip()
                    for ln in lbl_candidates[0].read_text(encoding="utf-8", errors="ignore").splitlines()
                    if ln.strip()
                ]
    info = inspect_tflite(dest)
    if labels and not info["embedded_labels_preview"]:
        info["embedded_labels_preview"] = labels[:12]
        info["embedded_labels_count"] = len(labels)
    info["source"] = MOBILENET_V1_QUANT_URL
    info["architecture"] = "SSD-MobileNetV1 Quantized UINT8 (300x300)"
    return info


def download_file(url: str, dest: Path) -> None:
    print(f"[Download] {url} -> {dest}")
    req = urllib.request.Request(url, headers={"User-Agent": "RoadSense-ModelPrep/1.0"})
    with urllib.request.urlopen(req, timeout=120) as resp, open(dest, "wb") as out:
        shutil.copyfileobj(resp, out)


def inspect_tflite(tflite_path: Path) -> Dict[str, Any]:
    try:
        import tensorflow as tf  # type: ignore
        interpreter = tf.lite.Interpreter(model_path=str(tflite_path))
    except ImportError:
        from ai_edge_litert.interpreter import Interpreter  # type: ignore
        interpreter = Interpreter(model_path=str(tflite_path))

    interpreter.allocate_tensors()

    def _fmt_details(d: Dict[str, Any]) -> Dict[str, Any]:
        q_params = d.get("quantization_parameters", {})
        scales = [float(x) for x in q_params.get("scales", [])]
        zero_points = [int(x) for x in q_params.get("zero_points", [])]
        q_legacy = d.get("quantization", (0.0, 0))
        return {
            "index": int(d["index"]),
            "name": str(d["name"]),
            "shape": [int(x) for x in d["shape"]],
            "dtype": str(d["dtype"].__name__ if hasattr(d["dtype"], "__name__") else d["dtype"]),
            "quantization_scale": float(scales[0]) if scales else float(q_legacy[0]),
            "quantization_zero_point": int(zero_points[0]) if zero_points else int(q_legacy[1]),
        }

    inputs = [_fmt_details(d) for d in interpreter.get_input_details()]
    outputs = [_fmt_details(d) for d in interpreter.get_output_details()]

    embedded_labels = extract_tflite_labels(tflite_path)

    return {
        "file": tflite_path.name,
        "size_bytes": tflite_path.stat().st_size,
        "size_mb": round(tflite_path.stat().st_size / (1024 * 1024), 3),
        "inputs": inputs,
        "outputs": outputs,
        "embedded_labels_preview": embedded_labels[:12] if embedded_labels else [],
        "embedded_labels_count": len(embedded_labels),
    }


def extract_tflite_labels(tflite_path: Path) -> List[str]:
    """TFLite Task/MediaPipe models bundle labelmap.txt inside the zip-appended metadata."""
    try:
        with zipfile.ZipFile(tflite_path, "r") as zf:
            for name in zf.namelist():
                if "label" in name.lower() and name.lower().endswith(".txt"):
                    raw = zf.read(name).decode("utf-8", errors="ignore")
                    return [line.strip() for line in raw.splitlines() if line.strip()]
    except zipfile.BadZipFile:
        pass
    return []


def prepare_efficientdet_lite0() -> Dict[str, Any]:
    dest = ASSETS_MODELS_DIR / "efficientdet_lite0_int8.tflite"
    if not dest.exists() or dest.stat().st_size < 100_000:
        download_file(EFFICIENTDET_URL, dest)
    info = inspect_tflite(dest)
    info["source"] = EFFICIENTDET_URL
    info["architecture"] = "EfficientDet-Lite0 INT8"
    return info


def prepare_mobilenet_ssd() -> Dict[str, Any]:
    dest = ASSETS_MODELS_DIR / "ssd_mobilenet_v3_int8.tflite"
    source_used = ""
    arch = ""
    fallback_labels: List[str] = []

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        v3_tar = tmp / "ssd_mobilenet_v3_small.tar.gz"
        v3_ok_int8 = False
        try:
            download_file(MOBILENET_V3_URL, v3_tar)
            with tarfile.open(v3_tar, "r:gz") as tf_arc:
                tf_arc.extractall(tmp)
            candidates = list(tmp.rglob("*.tflite"))
            if candidates:
                v3_tflite = candidates[0]
                probe = inspect_tflite(v3_tflite)
                in_dtype = probe["inputs"][0]["dtype"]
                print(f"[Probe] MobileNetV3 tarball tflite input dtype={in_dtype}, size={probe['size_mb']} MB")
                if "uint8" in in_dtype or "int8" in in_dtype:
                    shutil.copy2(v3_tflite, dest)
                    source_used = MOBILENET_V3_URL
                    arch = "SSD-MobileNetV3-Small INT8/UINT8"
                    v3_ok_int8 = True
        except Exception as exc:
            print(f"[Warn] MobileNetV3 download/probe failed: {exc}")

        if not v3_ok_int8:
            print("[Fallback] MobileNetV3 tarball is not quantized INT8/UINT8; fetching official quantized SSD-MobileNet-v1 COCO INT8...")
            q_zip = tmp / "coco_ssd_mobilenet_quant.zip"
            download_file(MOBILENET_V1_QUANT_URL, q_zip)
            with zipfile.ZipFile(q_zip, "r") as zf:
                zf.extractall(tmp / "quant")
            q_candidates = list((tmp / "quant").rglob("*.tflite"))
            if not q_candidates:
                raise RuntimeError("No .tflite found in quantized SSD-MobileNet fallback zip")
            shutil.copy2(q_candidates[0], dest)
            lbl_candidates = list((tmp / "quant").rglob("*label*.txt"))
            if lbl_candidates:
                fallback_labels = [
                    ln.strip()
                    for ln in lbl_candidates[0].read_text(encoding="utf-8", errors="ignore").splitlines()
                    if ln.strip()
                ]
            source_used = MOBILENET_V1_QUANT_URL
            arch = "SSD-MobileNetV1 Quantized UINT8 (Official TF Zoo INT8 Baseline)"

    info = inspect_tflite(dest)
    if fallback_labels and not info["embedded_labels_preview"]:
        info["embedded_labels_preview"] = fallback_labels[:12]
        info["embedded_labels_count"] = len(fallback_labels)
    info["source"] = source_used
    info["architecture"] = arch
    return info


def prepare_yolo26n_variants() -> tuple[Dict[str, Any], Dict[str, Any]]:
    dest_int8 = ASSETS_MODELS_DIR / "yolo26n_int8.tflite"
    dest_fp16 = ASSETS_MODELS_DIR / "yolo26n_fp16.tflite"

    need_int8 = not dest_int8.exists() or dest_int8.stat().st_size < 100_000
    need_fp16 = not dest_fp16.exists() or dest_fp16.stat().st_size < 100_000

    if need_int8 or need_fp16:
        if not YOLO_PT_PATH.exists():
            raise FileNotFoundError(f"Missing local YOLO checkpoint: {YOLO_PT_PATH}")

        import cv2  # type: ignore
        import numpy as np  # type: ignore
        import onnx2tf  # type: ignore
        import onnx2tf.onnx2tf as o2t_mod  # type: ignore
        import tensorflow as tf  # type: ignore
        import ultralytics  # type: ignore
        from ultralytics import YOLO  # type: ignore

        print(f"[Export] Exporting {YOLO_PT_PATH} -> ONNX -> TFLite INT8 & FP16 (imgsz=320)...")
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            tmp_pt = tmp / YOLO_PT_PATH.name
            shutil.copy2(YOLO_PT_PATH, tmp_pt)
            model = YOLO(str(tmp_pt))
            onnx_path = Path(str(model.export(format="onnx", imgsz=320, simplify=True)))
            if not onnx_path.exists():
                raise RuntimeError(f"ONNX export failed: {onnx_path}")

            assets_dir = Path(ultralytics.__file__).parent / "assets"
            base_imgs = []
            for img_file in sorted(assets_dir.glob("*.jpg")):
                bgr = cv2.imread(str(img_file))
                if bgr is not None:
                    base_imgs.append(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
            rng = np.random.default_rng(42)
            calib_arr = np.stack(
                [cv2.resize(base_imgs[i % len(base_imgs)], (320, 320)).astype(np.float32) / 255.0 for i in range(16)],
                axis=0,
            )
            if hasattr(o2t_mod, "download_test_image_data"):
                o2t_mod.download_test_image_data = lambda: calib_arr

            sm_dir = tmp / "saved_model"
            onnx2tf.convert(
                input_onnx_file_path=str(onnx_path),
                output_folder_path=str(sm_dir),
                output_signaturedefs=True,
                not_use_opname_auto_generate=True,
                non_verbose=True,
            )

            if need_int8:
                conv = tf.lite.TFLiteConverter.from_saved_model(str(sm_dir))
                conv.optimizations = [tf.lite.Optimize.DEFAULT]
                tb = conv.convert()
                dest_int8.write_bytes(tb)
                print(f"[Export] Wrote {dest_int8} ({len(tb) / (1024 * 1024):.2f} MB)")

            if need_fp16:
                conv_fp16 = tf.lite.TFLiteConverter.from_saved_model(str(sm_dir))
                conv_fp16.optimizations = [tf.lite.Optimize.DEFAULT]
                conv_fp16.target_spec.supported_types = [tf.float16]
                tb_fp16 = conv_fp16.convert()
                dest_fp16.write_bytes(tb_fp16)
                print(f"[Export] Wrote {dest_fp16} ({len(tb_fp16) / (1024 * 1024):.2f} MB)")

    info_int8 = inspect_tflite(dest_int8)
    info_int8["source"] = str(YOLO_PT_PATH.relative_to(REPO_ROOT)).replace("\\", "/")
    info_int8["architecture"] = "YOLO26n Dynamic-Range INT8 Weights (320x320, FP32 I/O)"

    info_fp16 = inspect_tflite(dest_fp16)
    info_fp16["source"] = str(YOLO_PT_PATH.relative_to(REPO_ROOT)).replace("\\", "/")
    info_fp16["architecture"] = "YOLO26n FP16 Weights (320x320, FP32 I/O)"

    return info_int8, info_fp16


def prepare_yolov8n_fp16() -> Dict[str, Any]:
    dest_fp16 = ASSETS_MODELS_DIR / "yolov8n_fp16.tflite"
    if not dest_fp16.exists() or dest_fp16.stat().st_size < 100_000:
        if not YOLOV8_PT_PATH.exists():
            raise FileNotFoundError(f"Missing local YOLOv8 checkpoint: {YOLOV8_PT_PATH}")

        import cv2  # type: ignore
        import numpy as np  # type: ignore
        import onnx2tf  # type: ignore
        import onnx2tf.onnx2tf as o2t_mod  # type: ignore
        import tensorflow as tf  # type: ignore
        import ultralytics  # type: ignore
        from ultralytics import YOLO  # type: ignore

        print(f"[Export] Exporting {YOLOV8_PT_PATH} -> ONNX -> TFLite FP16 (imgsz=320, zero BATCH_MATMUL)...")
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            tmp_pt = tmp / YOLOV8_PT_PATH.name
            shutil.copy2(YOLOV8_PT_PATH, tmp_pt)
            model = YOLO(str(tmp_pt))
            onnx_path = Path(str(model.export(format="onnx", imgsz=320, simplify=True)))
            if not onnx_path.exists():
                raise RuntimeError(f"ONNX export failed: {onnx_path}")

            assets_dir = Path(ultralytics.__file__).parent / "assets"
            base_imgs = []
            for img_file in sorted(assets_dir.glob("*.jpg")):
                bgr = cv2.imread(str(img_file))
                if bgr is not None:
                    base_imgs.append(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
            calib_arr = np.stack(
                [cv2.resize(base_imgs[i % len(base_imgs)], (320, 320)).astype(np.float32) / 255.0 for i in range(16)],
                axis=0,
            )
            if hasattr(o2t_mod, "download_test_image_data"):
                o2t_mod.download_test_image_data = lambda: calib_arr

            sm_dir = tmp / "saved_model"
            onnx2tf.convert(
                input_onnx_file_path=str(onnx_path),
                output_folder_path=str(sm_dir),
                output_signaturedefs=True,
                not_use_opname_auto_generate=True,
                non_verbose=True,
            )

            conv_fp16 = tf.lite.TFLiteConverter.from_saved_model(str(sm_dir))
            conv_fp16.optimizations = [tf.lite.Optimize.DEFAULT]
            conv_fp16.target_spec.supported_types = [tf.float16]
            tb_fp16 = conv_fp16.convert()
            dest_fp16.write_bytes(tb_fp16)
            print(f"[Export] Wrote {dest_fp16} ({len(tb_fp16) / (1024 * 1024):.2f} MB)")

    info = inspect_tflite(dest_fp16)
    info["source"] = str(YOLOV8_PT_PATH.relative_to(REPO_ROOT)).replace("\\", "/")
    info["architecture"] = "YOLOv8n FP16 Weights (320x320, FP32 I/O, Attention-Free)"
    return info


def main() -> None:
    ASSETS_MODELS_DIR.mkdir(parents=True, exist_ok=True)
    manifest: Dict[str, Any] = {
        "generated_by": "tools/vision/prepare_android_models.py",
        "models": {},
    }

    manifest["models"]["efficientdet_lite0"] = prepare_efficientdet_lite0()
    manifest["models"]["mobilenet_ssd"] = prepare_mobilenet_ssd()
    manifest["models"]["mobilenet_v1_quant"] = prepare_mobilenet_v1_quant()
    manifest["models"]["yolo26n"], manifest["models"]["yolo26n_fp16"] = prepare_yolo26n_variants()
    manifest["models"]["yolov8n_fp16"] = prepare_yolov8n_fp16()

    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"[Done] Wrote model manifest -> {MANIFEST_PATH}")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
