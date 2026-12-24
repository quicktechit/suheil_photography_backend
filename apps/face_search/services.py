"""In-memory InsightFace inference singleton loaded once per worker process."""
import importlib
import logging
from pathlib import Path
import threading
import cv2
import numpy as np
from django.conf import settings

logger = logging.getLogger(__name__)
_model_lock = threading.Lock()
_infer_lock = threading.Lock()
_face_app = None

_MAX_INDEX_LONG_SIDE = 2560
_MULTI_SCALE_MIN_LONG_SIDE = 800
_NMS_IOU_THRESHOLD = 0.45


class InvalidImageError(ValueError):
    """Raised when uploaded image bytes cannot be decoded."""


class FaceSearchUnavailableError(RuntimeError):
    """Raised when the InsightFace runtime or model is unavailable."""


def _flatten_nested_model_dir(model_name: str, root: str = "~/.insightface") -> bool:
    """
    Some InsightFace model zips (notably antelopev2) extract into a double-nested
    `models/<name>/<name>/*.onnx` directory where FaceAnalysis fails to find models.
    Move those `.onnx` files up one level when needed.
    """
    model_dir = Path(root).expanduser() / "models" / model_name
    nested_dir = model_dir / model_name
    if not nested_dir.is_dir() or any(model_dir.glob("*.onnx")):
        return False
    nested_files = list(nested_dir.glob("*.onnx"))
    if not nested_files:
        return False
    for onnx_file in nested_files:
        target = model_dir / onnx_file.name
        if not target.exists():
            onnx_file.replace(target)
    try:
        nested_dir.rmdir()
    except OSError:
        pass
    logger.info("Flattened nested InsightFace model directory for %s", model_name)
    return True


def get_face_app():
    global _face_app
    if _face_app is None:
        with _model_lock:
            if _face_app is None:
                try:
                    face_app_cls = importlib.import_module("insightface.app").FaceAnalysis
                    ort = importlib.import_module("onnxruntime")
                except ImportError as exc:
                    raise FaceSearchUnavailableError(
                        "Face search is unavailable because insightface is not installed on this server."
                    ) from exc

                try:
                    available_providers = set(ort.get_available_providers())
                    providers = [
                        provider
                        for provider in ("CUDAExecutionProvider", "CPUExecutionProvider")
                        if provider in available_providers
                    ] or ["CPUExecutionProvider"]
                    ctx_id = 0 if "CUDAExecutionProvider" in providers else -1

                    _flatten_nested_model_dir(settings.FACE_MODEL_NAME)
                    try:
                        app = face_app_cls(
                            name=settings.FACE_MODEL_NAME,
                            providers=providers,
                        )
                    except AssertionError:
                        # Fresh download of antelopev2 extracts nested; flatten and retry once
                        if not _flatten_nested_model_dir(settings.FACE_MODEL_NAME):
                            raise
                        app = face_app_cls(
                            name=settings.FACE_MODEL_NAME,
                            providers=providers,
                        )

                    det_size = settings.FACE_DET_SIZE
                    det_thresh = float(getattr(settings, "FACE_DET_THRESH", 0.50))
                    app.prepare(ctx_id=ctx_id, det_size=(det_size, det_size), det_thresh=det_thresh)
                except Exception as exc:
                    raise FaceSearchUnavailableError(
                        f"Face search model '{settings.FACE_MODEL_NAME}' failed to initialize."
                    ) from exc

                _face_app = app
                logger.info("Loaded InsightFace model %s", settings.FACE_MODEL_NAME)
    return _face_app


def _bbox_iou(box_a: list[float], box_b: list[float]) -> float:
    x1 = max(box_a[0], box_b[0])
    y1 = max(box_a[1], box_b[1])
    x2 = min(box_a[2], box_b[2])
    y2 = min(box_a[3], box_b[3])
    inter_w = max(0.0, x2 - x1)
    inter_h = max(0.0, y2 - y1)
    inter = inter_w * inter_h
    if inter <= 0.0:
        return 0.0
    area_a = max(0.0, box_a[2] - box_a[0]) * max(0.0, box_a[3] - box_a[1])
    area_b = max(0.0, box_b[2] - box_b[0]) * max(0.0, box_b[3] - box_b[1])
    union = area_a + area_b - inter
    return inter / union if union > 0.0 else 0.0


def _deduplicate_faces(faces: list[dict], iou_threshold: float = _NMS_IOU_THRESHOLD) -> list[dict]:
    """Keep the highest-confidence detection for each overlapping face across scales."""
    kept: list[dict] = []
    for candidate in sorted(faces, key=lambda item: item["confidence"], reverse=True):
        if all(_bbox_iou(candidate["bbox"], existing["bbox"]) < iou_threshold for existing in kept):
            kept.append(candidate)
    return kept


def _detect_at_scale(app, bgr: np.ndarray, det_size: int, det_thresh: float, coord_scale: float) -> list[dict]:
    """Run InsightFace detection at a specific input size and threshold under a lock."""
    with _infer_lock:
        det_model = app.det_model
        prev_size = det_model.input_size
        prev_thresh = det_model.det_thresh
        det_model.input_size = (det_size, det_size)
        det_model.det_thresh = det_thresh
        try:
            faces = app.get(bgr)
        finally:
            det_model.input_size = prev_size
            det_model.det_thresh = prev_thresh

    results = []
    for face in faces:
        bbox = [float(v) * coord_scale for v in face.bbox.tolist()]
        results.append({
            "embedding": face.normed_embedding.astype(float).tolist(),
            "bbox": bbox,
            "confidence": float(face.det_score),
        })
    return results


def extract_faces_from_bytes(image_bytes: bytes, *, multi_scale: bool = False) -> list[dict]:
    """
    Decode image strictly in RAM and return normalized 512-d embeddings.

    When `multi_scale=True` (used for indexing event photos), runs both base and
    high-resolution detection passes with a lower threshold and merges results via
    IoU NMS so small or partially turned faces in crowded group photos are kept.
    """
    if not image_bytes:
        raise InvalidImageError("Uploaded image is empty.")

    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    try:
        bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    except cv2.error as exc:
        raise InvalidImageError("Unable to decode image bytes.") from exc
    if bgr is None:
        raise InvalidImageError("Unable to decode image bytes.")

    app = get_face_app()
    base_det_size = int(getattr(settings, "FACE_DET_SIZE", 640))

    if not multi_scale:
        det_thresh = float(getattr(settings, "FACE_DET_THRESH", 0.50))
        return _detect_at_scale(app, bgr, base_det_size, det_thresh, coord_scale=1.0)

    # Cap extreme image dimensions only when indexing very large photos so memory stays bounded
    h, w = int(bgr.shape[0]), int(bgr.shape[1])
    long_side = h if h >= w else w
    coord_scale = 1.0
    if long_side > _MAX_INDEX_LONG_SIDE:
        scale = _MAX_INDEX_LONG_SIDE / float(long_side)
        bgr = cv2.resize(bgr, (int(round(w * scale)), int(round(h * scale))), interpolation=cv2.INTER_AREA)
        coord_scale = 1.0 / scale
        long_side = _MAX_INDEX_LONG_SIDE

    index_det_size = int(getattr(settings, "FACE_INDEX_DET_SIZE", 1280))
    index_det_thresh = float(getattr(settings, "FACE_INDEX_DET_THRESH", 0.35))
    min_bbox_px = float(getattr(settings, "FACE_MIN_BBOX_PX", 20))

    det_sizes = [base_det_size]
    if long_side > _MULTI_SCALE_MIN_LONG_SIDE and index_det_size > base_det_size:
        det_sizes.append(index_det_size)

    candidates: list[dict] = []
    for size in det_sizes:
        candidates.extend(_detect_at_scale(app, bgr, size, index_det_thresh, coord_scale=coord_scale))

    filtered = []
    for face in candidates:
        bbox = face["bbox"]
        bbox_w = bbox[2] - bbox[0]
        bbox_h = bbox[3] - bbox[1]
        if (bbox_w if bbox_w <= bbox_h else bbox_h) >= min_bbox_px:
            filtered.append(face)
    return _deduplicate_faces(filtered)
