"""Memory-efficient high-resolution image processor using libvips (pyvips) with Pillow fallback."""
import io
import logging
from pathlib import Path
from PIL import Image, ImageOps

try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:
    pass

logger = logging.getLogger(__name__)

try:
    import pyvips
    HAS_PYVIPS = True
except Exception:
    HAS_PYVIPS = False

WATERMARK_PATH = Path(__file__).resolve().parent.parent.parent.parent / "assets" / "watermark-star.png"


def generate_webp_derivatives(
    raw_bytes: bytes,
    *,
    apply_watermark: bool = True,
    preview_max_px: int = 1600,
    thumb_max_px: int = 600,
) -> tuple[bytes, bytes, int, int]:
    """
    Returns (preview_webp_bytes, thumb_webp_bytes, original_width, original_height).
    Uses pyvips when installed (~5x faster & ~8x lower RAM than Pillow on 50MP+ RAW/JPEG files).
    """
    if HAS_PYVIPS and not apply_watermark:
        try:
            image = pyvips.Image.new_from_buffer(raw_bytes, "", access="sequential")
            orig_w, orig_h = image.width, image.height

            preview = pyvips.Image.thumbnail_buffer(raw_bytes, preview_max_px, height=preview_max_px)
            thumb = pyvips.Image.thumbnail_buffer(raw_bytes, thumb_max_px, height=thumb_max_px)

            preview_bytes = preview.write_to_buffer(".webp", Q=82, strip=True)
            thumb_bytes = thumb.write_to_buffer(".webp", Q=76, strip=True)
            return preview_bytes, thumb_bytes, orig_w, orig_h
        except Exception as exc:
            logger.warning("pyvips fallback to Pillow: %s", exc)

    with Image.open(io.BytesIO(raw_bytes)) as img:
        img = ImageOps.exif_transpose(img)
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGB")
        orig_w, orig_h = img.size

        # 1600px optimized web preview
        preview = img.copy()
        preview.thumbnail((preview_max_px, preview_max_px), Image.Resampling.LANCZOS)
        if apply_watermark and WATERMARK_PATH.exists():
            preview = _overlay_watermark(preview)

        preview_buf = io.BytesIO()
        preview.convert("RGB").save(preview_buf, format="WEBP", quality=82, method=4)

        # 600px grid thumbnail
        thumb = img.copy()
        thumb.thumbnail((thumb_max_px, thumb_max_px), Image.Resampling.LANCZOS)
        thumb_buf = io.BytesIO()
        thumb.convert("RGB").save(thumb_buf, format="WEBP", quality=76, method=4)

        return preview_buf.getvalue(), thumb_buf.getvalue(), orig_w, orig_h


def _overlay_watermark(base: Image.Image) -> Image.Image:
    wm = Image.open(WATERMARK_PATH).convert("RGBA")
    target_w = max(80, int(base.width * 0.12))
    ratio = target_w / wm.width
    wm = wm.resize((target_w, int(wm.height * ratio)), Image.Resampling.LANCZOS)

    # Lower watermark opacity subtly (28%)
    alpha = wm.getchannel("A").point(lambda p: int(p * 0.28))
    wm.putalpha(alpha)

    canvas = base.convert("RGBA")
    margin = int(min(base.width, base.height) * 0.035)
    canvas.alpha_composite(wm, (base.width - wm.width - margin, base.height - wm.height - margin))
    return canvas
