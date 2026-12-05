from __future__ import annotations

import io
from typing import Any

from PIL import ExifTags, Image


def inspect_and_strip_exif(image_bytes: bytes) -> tuple[dict[str, Any], bytes]:
    """Inspects EXIF metadata of an image and returns (metadata_dict, clean_bytes_without_exif)."""
    with Image.open(io.BytesIO(image_bytes)) as img:
        fmt = (img.format or "JPEG").upper()
        width, height = img.size
        mode = img.mode
        exif_raw = img.getexif()
        tags: dict[str, str] = {}
        has_gps = False
        if exif_raw:
            for tag_id, val in exif_raw.items():
                name = ExifTags.TAGS.get(tag_id, str(tag_id))
                if "GPS" in str(name).upper() or tag_id == 34853:
                    has_gps = True
                sval = str(val).strip()
                if sval and len(sval) <= 120:
                    tags[str(name)] = sval

        # Rebuild pixel data cleanly without EXIF/ICC/comment metadata
        clean_img = Image.new(img.mode, img.size)
        clean_img.putdata(list(img.getdata()))
        if fmt == "JPEG" and clean_img.mode not in ("RGB", "L"):
            clean_img = clean_img.convert("RGB")
        out = io.BytesIO()
        save_fmt = fmt if fmt in ("JPEG", "PNG", "WEBP") else "PNG"
        clean_img.save(out, format=save_fmt, quality=94)
        clean_bytes = out.getvalue()

    info = {
        "format": fmt,
        "width": width,
        "height": height,
        "mode": mode,
        "exif_count": len(tags),
        "has_gps": has_gps,
        "make": tags.get("Make", ""),
        "model": tags.get("Model", ""),
        "software": tags.get("Software", ""),
        "datetime": tags.get("DateTimeOriginal") or tags.get("DateTime", ""),
        "tags": tags,
        "orig_kb": round(len(image_bytes) / 1024, 1),
        "clean_kb": round(len(clean_bytes) / 1024, 1),
    }
    return info, clean_bytes
