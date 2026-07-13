"""Bildbearbeitung (Open-Source):
- Fremde Branding-Zone (oben) abdecken + MR-Logo einfügen
- Kennzeichen automatisch erkennen (OpenCV) und verpixeln
Gibt Metadaten zur Nachvollziehbarkeit zurück."""
import io
import os
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter
import numpy as np
import cv2
import httpx

ROOT_DIR = Path(__file__).parent
LOGO_PATH = ROOT_DIR / "assets" / "mr_logo.png"
MEDIA_DIR = ROOT_DIR / "media" / "cars"
MEDIA_DIR.mkdir(parents=True, exist_ok=True)

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Referer": "https://home.mobile.de/",
}

_logo_cache = None
_cascades = None


def _get_cascades():
    global _cascades
    if _cascades is None:
        paths = [
            os.path.join(os.path.dirname(cv2.__file__), "data", "haarcascade_russian_plate_number.xml"),
            os.path.join(os.path.dirname(cv2.__file__), "data", "haarcascade_license_plate_rus_16stages.xml"),
            str(ROOT_DIR / "assets" / "haarcascade_russian_plate_number.xml"),
        ]
        _cascades = []
        for p in paths:
            if os.path.exists(p):
                c = cv2.CascadeClassifier(p)
                if not c.empty():
                    _cascades.append(c)
    return _cascades


def _circular_logo(size: int) -> Image.Image:
    global _logo_cache
    if _logo_cache is None:
        _logo_cache = Image.open(LOGO_PATH).convert("RGBA")
    logo = _logo_cache.copy().resize((size, size), Image.LANCZOS)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(1))
    logo.putalpha(mask)
    return logo


def download_image(url: str, timeout: int = 25) -> bytes | None:
    try:
        r = httpx.get(url, headers=_HEADERS, timeout=timeout, follow_redirects=True)
        if r.status_code == 200 and r.content:
            return r.content
    except Exception:
        return None
    return None


def _iou_merge(boxes, thr=0.2):
    """Überlappende Boxen zusammenführen."""
    if not boxes:
        return []
    boxes = [list(b) for b in boxes]
    merged = []
    used = [False] * len(boxes)
    for i in range(len(boxes)):
        if used[i]:
            continue
        x, y, w, h = boxes[i]
        for j in range(i + 1, len(boxes)):
            if used[j]:
                continue
            x2, y2, w2, h2 = boxes[j]
            ax1, ay1, ax2, ay2 = x, y, x + w, y + h
            bx1, by1, bx2, by2 = x2, y2, x2 + w2, y2 + h2
            ix1, iy1 = max(ax1, bx1), max(ay1, by1)
            ix2, iy2 = min(ax2, bx2), min(ay2, by2)
            iw, ih = max(0, ix2 - ix1), max(0, iy2 - iy1)
            inter = iw * ih
            union = w * h + w2 * h2 - inter
            if union > 0 and inter / union > thr:
                nx1, ny1 = min(ax1, bx1), min(ay1, by1)
                nx2, ny2 = max(ax2, bx2), max(ay2, by2)
                x, y, w, h = nx1, ny1, nx2 - nx1, ny2 - ny1
                used[j] = True
        merged.append((x, y, w, h))
        used[i] = True
    return merged


def _detect_plates(bgr) -> list:
    """Kennzeichen konservativ erkennen (nur Haar-Cascade, strenge Filter).
    Vermeidet Fehltreffer, die das Foto zerstören."""
    h, w = bgr.shape[:2]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    scored = []
    for c in _get_cascades():
        try:
            found = c.detectMultiScale(
                gray, scaleFactor=1.05, minNeighbors=12,
                minSize=(int(w * 0.07), int(h * 0.02)),
                maxSize=(int(w * 0.32), int(h * 0.14)),
            )
            for (x, y, ww, hh) in found:
                ar = ww / float(hh) if hh else 0
                cy = y + hh / 2
                # Kennzeichen liegen im unteren Fahrzeugbereich, Seitenverhältnis ~4:1
                if 3.0 <= ar <= 6.0 and cy > h * 0.35:
                    scored.append((ww * hh, (int(x), int(y), int(ww), int(hh))))
        except Exception:
            pass
    scored.sort(reverse=True)
    boxes = [b for _, b in scored[:2]]
    return _iou_merge(boxes)


def _pixelate_region(bgr, box, pad=0.12):
    x, y, w, h = box
    H, W = bgr.shape[:2]
    px = int(w * pad)
    py = int(h * pad)
    x0, y0 = max(0, x - px), max(0, y - py)
    x1, y1 = min(W, x + w + px), min(H, y + h + py)
    if x1 <= x0 or y1 <= y0:
        return
    roi = bgr[y0:y1, x0:x1]
    k = max(15, ((x1 - x0) // 6) | 1)
    blurred = cv2.GaussianBlur(roi, (k, k), 0)
    bgr[y0:y1, x0:x1] = blurred


def process_image(image_bytes: bytes, out_name: str) -> dict | None:
    try:
        img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    except Exception:
        return None

    w, h = img.size
    max_w = 1600
    if w > max_w:
        nh = int(h * max_w / w)
        img = img.resize((max_w, nh), Image.LANCZOS)
        w, h = img.size

    # --- Kennzeichen verpixeln (OpenCV) ---
    bgr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
    plates = _detect_plates(bgr)
    for box in plates:
        _pixelate_region(bgr, box)
    img = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))

    base = img.convert("RGBA")

    # --- Fremde Branding-Zone oben abdecken ---
    solid_h = int(h * 0.225)
    fade_h = int(h * 0.06)
    bh = solid_h + fade_h
    alpha = np.zeros(bh, dtype=np.uint8)
    alpha[:solid_h] = 255
    if fade_h > 0:
        alpha[solid_h:] = (255 * (1 - np.arange(fade_h) / fade_h)).astype(np.uint8)
    banner_arr = np.zeros((bh, w, 4), dtype=np.uint8)
    banner_arr[..., 0:3] = 10
    banner_arr[..., 3] = alpha[:, None]
    base.alpha_composite(Image.fromarray(banner_arr, "RGBA"), (0, 0))

    line = Image.new("RGBA", (w, max(2, int(h * 0.004))), (198, 160, 74, 235))
    base.alpha_composite(line, (0, bh))

    # --- MR-Logo oben rechts ---
    logo_size = max(90, int(h * 0.17))
    logo = _circular_logo(logo_size)
    margin = int(w * 0.02)
    pos = (w - logo_size - margin, max(4, int(solid_h * 0.5 - logo_size * 0.5) + int(h * 0.01)))
    base.alpha_composite(logo, pos)

    final = base.convert("RGB")
    (MEDIA_DIR / out_name).parent.mkdir(parents=True, exist_ok=True)
    final.save(MEDIA_DIR / out_name, "JPEG", quality=88, optimize=True)
    return {
        "path": f"cars/{out_name}",
        "plates_blurred": len(plates),
        "branding_covered": True,
    }


def process_from_url(url: str, ad_id: str, idx: int = 0) -> dict | None:
    data = download_image(url)
    if not data:
        return None
    return process_image(data, f"{ad_id}_{idx}.jpg")


def delete_car_images(ad_id: str):
    for f in MEDIA_DIR.glob(f"{ad_id}_*.jpg"):
        try:
            f.unlink()
        except Exception:
            pass
