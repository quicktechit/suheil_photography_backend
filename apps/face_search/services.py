"""In-memory InsightFace inference singleton loaded once per worker process."""
import logging
import threading
import cv2
import numpy as np
from django.conf import settings

logger = logging.getLogger(__name__)
_model_lock = threading.Lock()
_face_app = None


def get_face_app():
    global _face_app
    if _face_app is None:
        with _model_lock:
            if _face_app is None:
                from insightface.app import FaceAnalysis

                app = FaceAnalysis(
                    name=settings.FACE_MODEL_NAME,
                    providers=["CUDAExecutionProvider", "CPUExecutionProvider"],
                )
                det_size = settings.FACE_DET_SIZE
                app.prepare(ctx_id=0, det_size=(det_size, det_size))
                _face_app = app
                logger.info("Loaded InsightFace model %s", settings.FACE_MODEL_NAME)
    return _face_app


def extract_faces_from_bytes(image_bytes: bytes) -> list[dict]:
    """Decode image strictly in RAM and return normalized 512-d embeddings."""
    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if bgr is None:
        raise ValueError("Unable to decode image bytes.")

    app = get_face_app()
    faces = app.get(bgr)
    results = []
    for face in faces:
        results.append({
            "embedding": face.normed_embedding.astype(float).tolist(),
            "bbox": [float(v) for v in face.bbox.tolist()],
            "confidence": float(face.det_score),
        })
    return results
