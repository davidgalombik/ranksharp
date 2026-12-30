"""A detected product's picture, wherever this process runs (2026-12-30).

The worker cuts each hero/main product out of its shelf photo and saves the
crop on ITS disk; the uploaded shelf photos live on the API's disk. Neither
can see the other's files, so on the API every crop was "missing" and the
card tiles fell back to the whole shelf photo, and the example-photo check
found nothing to look at. This cuts the product out of whichever file is
here: the saved crop if present, else the shelf photo using the item's
bbox, with the same 8% padding the worker uses.
"""
from __future__ import annotations

import io
from pathlib import Path
from typing import Optional

CROP_PADDING = 0.08


def _open(path: str, file_type: Optional[str]):
    from PIL import Image
    ft = (file_type or Path(path).suffix.lstrip(".")).lower()
    if ft in ("heic", "heif"):
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except ImportError:
            pass
    if ft == "pdf":
        return None
    return Image.open(path)


def product_image(cropped_file_path: Optional[str], image_file_path: Optional[str],
                  image_file_type: Optional[str], bbox) -> "Optional[object]":
    """The product as an RGB PIL image, or None when neither the crop nor
    the shelf photo (with a usable bbox) is on this machine."""
    try:
        if cropped_file_path and Path(cropped_file_path).exists():
            return _open(cropped_file_path, "jpeg").convert("RGB")
        if not (image_file_path and Path(image_file_path).exists() and bbox and len(bbox) == 4):
            return None
        src = _open(image_file_path, image_file_type)
        if src is None:
            return None
        src = src.convert("RGB")
        W, H = src.size
        x, y, w, h = (float(v) for v in bbox)
        px, py = w * CROP_PADDING, h * CROP_PADDING
        x, y, w, h = max(0.0, x - px), max(0.0, y - py), w + 2 * px, h + 2 * py
        w, h = min(1.0 - x, w), min(1.0 - y, h)
        if w <= 0 or h <= 0:
            return None
        box = (int(round(x * W)), int(round(y * H)), int(round((x + w) * W)), int(round((y + h) * H)))
        if box[2] - box[0] < 24 or box[3] - box[1] < 24:
            return None
        return src.crop(box)
    except Exception:  # noqa: BLE001 - unreadable file
        return None


def product_jpeg(cropped_file_path, image_file_path, image_file_type, bbox, *, max_side: int = 800,
                 quality: int = 85) -> Optional[bytes]:
    img = product_image(cropped_file_path, image_file_path, image_file_type, bbox)
    if img is None:
        return None
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return buf.getvalue()
