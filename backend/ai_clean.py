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


def ai_clean(bgr, extra_boxes=None, top_frac=0.15, full_boxes=None):
    """Entfernt NUR fremde Overlay-Texte / Wasserzeichen im schmalen oberen Rand.
    Das Fahrzeug selbst wird NICHT angefasst: keine festen Zonen, keine Kennzeichen-
    Inpaints, kein Upscale-Pass — das verhindert Schlieren/Beschädigung am Auto.
    Nur kleine, textartige Boxen ganz oben (Händler-Banner/„www"-Wasserzeichen)."""
    H, W = bgr.shape[:2]
    band = int(H * top_frac)
    mask = np.zeros((H, W), dtype=np.uint8)
    n = 0
    boxes = full_boxes if full_boxes is not None else detect_text_boxes(bgr)
    for (x, y, w, h) in boxes:
        cy = y + h / 2
        # NUR im schmalen oberen Rand (fremdes Overlay-Branding / Wasserzeichen)
        if cy > band:
            continue
        # nur kleine Text-Höhen; große Flächen (Dach/Himmel/Auto) NICHT anfassen
        if h > H * 0.05 or w > W * 0.5:
            continue
        pad_x = int(w * 0.12) + 3
        pad_y = int(h * 0.25) + 3
        x0, y0 = max(0, x - pad_x), max(0, y - pad_y)
        x1, y1 = min(W, x + w + pad_x), min(H, y + h + pad_y)
        cv2.rectangle(mask, (x0, y0), (x1, y1), 255, -1)
        n += 1
    for b in (extra_boxes or []):
        x, y, w, h = b
        cv2.rectangle(mask, (max(0, x), max(0, y)), (min(W, x + w), min(H, y + h)), 255, -1)

    if mask.sum() == 0:
        return bgr, 0
    mask = cv2.dilate(mask, np.ones((3, 3), np.uint8), 1)
    result = cv2.inpaint(bgr, mask, 3, cv2.INPAINT_TELEA)
    return result, n
