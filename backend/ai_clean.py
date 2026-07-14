"""KI-Bildbereinigung: EAST-Texterkennung (Deep Learning) + Inpainting.
Entfernt fremde Texte/Logos/Kennzeichen-Werbung sauber (ohne schwarze Balken)."""
import os
import cv2
import threading
import numpy as np
from pathlib import Path

ROOT = Path(__file__).parent
EAST_PATH = ROOT / "assets" / "east.pb"
_local = threading.local()


def _get_net():
    """EAST-Netz pro Thread (thread-safe für parallele Verarbeitung)."""
    net = getattr(_local, "net", None)
    if net is None:
        net = cv2.dnn.readNet(str(EAST_PATH))
        _local.net = net
    return net


def _decode(scores, geometry, conf):
    boxes, confs = [], []
    h = scores.shape[2]
    w = scores.shape[3]
    for y in range(h):
        s = scores[0, 0, y]
        x0, x1, x2, x3 = geometry[0, 0, y], geometry[0, 1, y], geometry[0, 2, y], geometry[0, 3, y]
        ang = geometry[0, 4, y]
        for x in range(w):
            sc = s[x]
            if sc < conf:
                continue
            ox, oy = x * 4.0, y * 4.0
            a = ang[x]
            cos, sin = np.cos(a), np.sin(a)
            hh = x0[x] + x2[x]
            ww = x1[x] + x3[x]
            ex = int(ox + cos * x1[x] + sin * x2[x])
            ey = int(oy - sin * x1[x] + cos * x2[x])
            sx = int(ex - ww)
            sy = int(ey - hh)
            boxes.append([sx, sy, int(ww), int(hh)])
            confs.append(float(sc))
    return boxes, confs


def detect_text_boxes(bgr, conf=0.5):
    H, W = bgr.shape[:2]
    newW = (W // 32) * 32 or 32
    newH = (H // 32) * 32 or 32
    newW = min(newW, 640)
    newH = min(newH, 640)
    rW, rH = W / float(newW), H / float(newH)
    blob = cv2.dnn.blobFromImage(bgr, 1.0, (newW, newH), (123.68, 116.78, 103.94), True, False)
    net = _get_net()
    net.setInput(blob)
    scores, geometry = net.forward(["feature_fusion/Conv_7/Sigmoid", "feature_fusion/concat_3"])
    boxes, confs = _decode(scores, geometry, conf)
    if not boxes:
        return []
    idxs = cv2.dnn.NMSBoxes(boxes, confs, conf, 0.3)
    out = []
    if len(idxs) > 0:
        for i in np.array(idxs).flatten():
            x, y, w, h = boxes[i]
            out.append((int(x * rW), int(y * rH), int(w * rW), int(h * rH)))
    return out


def scan_image(bgr, full_boxes=None):
    """Scanner: erkennt Werbe-/Grafikbilder (viel Text über die ganze Fläche) → sperren."""
    H, W = bgr.shape[:2]
    boxes = full_boxes if full_boxes is not None else detect_text_boxes(bgr, conf=0.4)
    m = np.zeros((H, W), dtype=np.uint8)
    thirds = set()
    footer = False
    for (x, y, w, h) in boxes:
        cv2.rectangle(m, (x, y), (x + w, y + h), 1, -1)
        cy = (y + h / 2) / H
        thirds.add(0 if cy < 0.33 else (1 if cy < 0.66 else 2))
        if w > 0.40 * W and cy > 0.85:
            footer = True
    area = float(m.sum()) / (H * W)
    n = len(boxes)
    block = area >= 0.09 or (area >= 0.06 and n >= 25) or (footer and area >= 0.05 and len(thirds) == 3)
    return {
        "block": block,
        "reason": "Werbe-/Grafikbild erkannt" if block else None,
        "text_area": round(area, 3),
        "text_boxes": n,
    }


def ai_clean(bgr, extra_boxes=None, top_frac=0.27, full_boxes=None):
    """Entfernt fremde Texte per Inpainting — NUR im oberen Marken-Band (top_frac).
    Mitten im Fahrzeug (Rad, Motor, Innenraum) wird NICHT bereinigt (vermeidet Schlieren)."""
    H, W = bgr.shape[:2]
    band = int(H * top_frac)
    mask = np.zeros((H, W), dtype=np.uint8)
    n = 0
    boxes = full_boxes if full_boxes is not None else detect_text_boxes(bgr)
    for (x, y, w, h) in boxes:
        cy = y + h / 2
        cx = x + w / 2
        in_top = cy <= band
        in_plate = (0.60 * H <= cy <= 0.93 * H and 0.20 * W <= cx <= 0.80 * W
                    and w < 0.38 * W and h < 0.055 * H)
        if not (in_top or in_plate):        # Regel: nur oberes Band ODER Kennzeichen-Zone
            continue
        if w > W * 0.6 or h > H * 0.12:
            continue
        pad_x = int(w * 0.18) + 4
        pad_y = int(h * 0.35) + 4
        x0, y0 = max(0, x - pad_x), max(0, y - pad_y)
        x1, y1 = min(W, x + w + pad_x), min(H, y + h + pad_y)
        cv2.rectangle(mask, (x0, y0), (x1, y1), 255, -1)
        n += 1
    for b in (extra_boxes or []):
        x, y, w, h = b
        cv2.rectangle(mask, (max(0, x), max(0, y)), (min(W, x + w), min(H, y + h)), 255, -1)

    # 2. Durchlauf: Kennzeichenhalter-Werbetext (klein) — Zone ausschneiden, 2x hochskalieren
    try:
        zy0, zy1 = int(0.58 * H), int(0.95 * H)
        zx0, zx1 = int(0.15 * W), int(0.85 * W)
        crop = bgr[zy0:zy1, zx0:zx1]
        if crop.size:
            up = cv2.resize(crop, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
            for (x, y, w, h) in detect_text_boxes(up, conf=0.3):
                if w > up.shape[1] * 0.7:
                    continue
                bx = zx0 + int(x / 2) - 4
                by = zy0 + int(y / 2) - 3
                bw = int(w / 2) + 8
                bh = int(h / 2) + 6
                cv2.rectangle(mask, (max(0, bx), max(0, by)),
                              (min(W, bx + bw), min(H, by + bh)), 255, -1)
                n += 1
    except Exception:
        pass

    if mask.sum() == 0:
        return bgr, 0
    mask = cv2.dilate(mask, np.ones((5, 5), np.uint8), 1)
    result = cv2.inpaint(bgr, mask, 3, cv2.INPAINT_TELEA)
    return result, n
