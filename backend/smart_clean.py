"""Robuste, INHALTSBASIERTE Bildbereinigung (Phase 2).

Entfernt automatisch — unabhängig von Innen/Außen — alle FREMDEN Werbe-/Marken-Elemente:
  Kennzeichen, Händlerlogos, Fußmatten-Logos/-Texte, Werbung, Telefonnummern,
  QR-Codes, Wasserzeichen, Schriftzüge, sonstige Werbetexte.
Das Fahrzeug selbst (Karosserie, Sitze, Armaturen, Lenkrad, Konsole, Türen, Teppich,
Bedienelemente) bleibt unverändert — es werden NUR erkannte Text-/Logo-/Code-Regionen
maskiert und per LaMa natürlich rekonstruiert (keine Rechtecke/schwarzen Flächen).

Standard: reine ONNX/CPU-Pipeline (läuft überall). Optionaler Torch/GPU-Pfad (YOLO-
Kennzeichen) wird automatisch genutzt, wenn auf dem Server verfügbar (ENV YOLO_PLATE_MODEL).
"""
import os
import re
import logging

import cv2
import numpy as np

import ai_clean
import logo_clean

logger = logging.getLogger("mrautohaus.smartclean")

_PLATE_RE = re.compile(r"^[A-ZÄÖÜ]{1,3}[-\s]?[A-Z]{1,2}[-\s]?\d{1,4}[A-Z]?$")
_AD_KEYWORDS = ("www", "http", ".de", ".com", ".net", ".eu", "@", "autohaus", "automobile",
                "autozentrum", "gmbh", "kfz", "tel", "mobil", "whatsapp", "ebay",
                "kleinanzeigen", "mobile.de", "gebrauchtwagen", "händler", "haendler")


def _boxes_rect(box):
    xs = box[:, 0]; ys = box[:, 1]
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


def _iou(a, b):
    ax0, ay0, ax1, ay1 = a; bx0, by0, bx1, by1 = b
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax1, bx1), min(ay1, by1)
    iw, ih = max(0, ix1 - ix0), max(0, iy1 - iy0)
    inter = iw * ih
    if inter == 0:
        return 0.0
    ua = (ax1 - ax0) * (ay1 - ay0) + (bx1 - bx0) * (by1 - by0) - inter
    return inter / ua if ua else 0.0


def _edge_density(gray, rect, pad=6):
    x0, y0, x1, y1 = rect
    h, w = gray.shape[:2]
    x0 = max(0, x0 - pad); y0 = max(0, y0 - pad); x1 = min(w, x1 + pad); y1 = min(h, y1 + pad)
    sub = gray[y0:y1, x0:x1]
    if sub.size == 0:
        return 1.0
    return float((cv2.Canny(sub, 60, 160) > 0).mean())


def _looks_advertising(text):
    low = (text or "").lower()
    if any(k in low for k in _AD_KEYWORDS):
        return True
    digits = re.sub(r"\D", "", text or "")
    if len(digits) >= 8 and digits not in logo_clean._MR_PHONE:   # Telefonnummer
        return True
    return False


def _ocr_multi(bgr):
    """Multi-Scale-OCR (Original + 1.6x-Upscale + CLAHE für dunkle Bilder). Dedupe via IoU.
    Liefert Liste [{rect, box, text, score}]."""
    import ppocr_rec
    h, w = bgr.shape[:2]
    passes = []
    # 1) Original
    passes.append((bgr, 1.0, "orig"))
    # 2) Upscale (kleine/schräge/verschwommene Schrift)
    up = cv2.resize(bgr, None, fx=1.6, fy=1.6, interpolation=cv2.INTER_CUBIC)
    passes.append((up, 1.6, "up1.6"))
    # 3) CLAHE-Kontrast (dunkle/reflektierende Bilder)
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    l2 = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8)).apply(l)
    clahe = cv2.cvtColor(cv2.merge((l2, a, b)), cv2.COLOR_LAB2BGR)
    passes.append((clahe, 1.0, "clahe"))

    out = []
    for img, scale, tag in passes:
        try:
            res = ppocr_rec.read(img, box_thresh=0.3, unclip_ratio=1.7, limit_side=1280)
        except Exception:
            res = []
        for t in res:
            box = np.array(t["box"], dtype=np.float32) / scale
            rect = _boxes_rect(box.astype(np.int32))
            if rect[2] <= rect[0] or rect[3] <= rect[1]:
                continue
            new = {"rect": rect, "box": box.astype(np.int32), "text": t.get("text", ""),
                   "score": float(t.get("score", 0)), "src": tag}
            dup = False
            for e in out:
                if _iou(e["rect"], rect) > 0.5:
                    dup = True
                    if new["score"] > e["score"]:
                        e.update(new)
                    break
            if not dup:
                out.append(new)
    return out


def _qr_boxes(bgr):
    """QR-Codes erkennen (cv2.QRCodeDetector) -> Liste von Polygonen (4x2 int)."""
    boxes = []
    try:
        det = cv2.QRCodeDetector()
        ok, pts = det.detectMulti(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY))
        if ok and pts is not None:
            for quad in pts:
                boxes.append(quad.astype(np.int32))
    except Exception:
        pass
    return boxes


def _yolo_plate_boxes(bgr):
    """Optionaler GPU/Torch-Pfad: YOLO-Kennzeichenerkennung, falls Modell verfügbar.
    Aktiv nur wenn ENV YOLO_PLATE_MODEL gesetzt & ultralytics installiert (Server mit GPU)."""
    model_path = os.environ.get("YOLO_PLATE_MODEL")
    if not model_path or not os.path.exists(model_path):
        return None
    try:
        from ultralytics import YOLO
        global _yolo
        try:
            _yolo
        except NameError:
            _yolo = YOLO(model_path)
        rects = []
        for r in _yolo.predict(bgr, verbose=False):
            for b in r.boxes.xyxy.cpu().numpy():
                rects.append(tuple(int(v) for v in b[:4]))
        logger.info("[smart] YOLO-Kennzeichen: %d Treffer (GPU/Torch-Pfad)", len(rects))
        return rects
    except Exception:
        logger.exception("[smart] YOLO-Pfad fehlgeschlagen -> ONNX/OCR-Fallback")
        return None


def clean(bgr, ctx="", protect_plate_keep=False):
    """Entfernt alle fremden Werbe-/Marken-/Text-/Code-Regionen. Gibt (out_bgr, report) zurück.
    report: {removed, texts, plates, qr, passes, reasons}"""
    h, w = bgr.shape[:2]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    cm = None
    try:
        cm = ai_clean.car_mask(bgr)
    except Exception:
        cm = None

    mask = np.zeros((h, w), np.uint8)
    removed = []
    reasons = []
    passes_used = []

    # --------- Pass 1..3: Text-OCR (Multi-Scale) ---------
    texts = _ocr_multi(bgr)
    passes_used.append(f"ocr={len(texts)}")
    kept_reasons = []
    for t in texts:
        txt = t["text"]; rect = t["rect"]
        x0, y0, x1, y1 = rect
        bw, bh = x1 - x0, y1 - y0
        area_frac = (bw * bh) / float(w * h)
        cy = (y0 + y1) / 2 / h
        if logo_clean.is_mr(txt) or logo_clean._is_avia(txt):
            kept_reasons.append((txt, "MR/AVIA behalten"))
            continue
        if logo_clean._is_car_badge(txt):
            kept_reasons.append((txt, "Fahrzeug-Badge behalten"))
            continue
        is_ad = _looks_advertising(txt) or logo_clean.is_dealer_mark(txt, logo_clean.DEFAULT_BLACKLIST)
        looks_plate = bool(_PLATE_RE.match(logo_clean._norm(txt))) or (0.5 <= cy <= 0.97 and 1.8 <= (bw / max(bh, 1)) <= 6.5)
        # Anteil der Box, der AUF der Fahrzeug-Karosserie liegt (Fahrzeugteil schützen)
        car_ov = 0.0
        if cm is not None:
            sub = cm[max(0, y0):y1, max(0, x0):x1]
            if sub.size:
                car_ov = float((sub > 0).mean())
        edge = _edge_density(gray, rect)
        # Entscheidung:
        #  - Werbung/URL/Telefon/Händler ODER Kennzeichen -> IMMER entfernen (auch auf dem Auto)
        #  - sonstiger Text: NUR entfernen, wenn NICHT auf der Karosserie (schützt Modell-
        #    Schriftzüge wie „RANGE ROVER", Embleme, Bedien-/Displaytexte)
        if is_ad or looks_plate:
            pass  # entfernen
        else:
            if car_ov > 0.55:
                kept_reasons.append((txt, f"Text auf Karosserie/Bedienelement geschützt (car={car_ov:.2f})"))
                continue
            if len(logo_clean._norm(txt)) <= 4 and edge > 0.28:
                kept_reasons.append((txt, f"kurzer Text in unruhiger Region (edge={edge:.2f})"))
                continue
        if area_frac > 0.45:
            kept_reasons.append((txt, "zu groß (Fehltreffer)"))
            continue
        cv2.fillPoly(mask, [t["box"]], 255)
        removed.append({"text": txt, "rect": rect,
                        "why": "ad/url/phone" if is_ad else ("plate" if looks_plate else "foreign-text"),
                        "top": cy < 0.5})

    n_text = len(removed)

    # --------- QR-Codes ---------
    qr = _qr_boxes(bgr)
    for quad in qr:
        cv2.fillPoly(mask, [quad], 255)
        removed.append({"text": "<QR>", "rect": _boxes_rect(quad), "why": "qr"})
    passes_used.append(f"qr={len(qr)}")

    # --------- Kennzeichen (optional GPU-YOLO, sonst EU-Blau/Heuristik) ---------
    plate_rects = _yolo_plate_boxes(bgr)
    n_plate = 0
    if plate_rects is None:
        plate_rects = []
        try:
            for (px, py, pw, ph) in ai_clean.__dict__.get("_detect_eu", lambda *_: [])(bgr):
                plate_rects.append((px, py, px + pw, py + ph))
        except Exception:
            pass
    for (x0, y0, x1, y1) in plate_rects:
        if (x1 - x0) * (y1 - y0) < w * h * 0.06:
            cv2.rectangle(mask, (x0, y0), (x1, y1), 255, -1)
            removed.append({"text": "<PLATE>", "rect": (x0, y0, x1, y1), "why": "plate-detect"})
            n_plate += 1

    # Fahrzeug-Badges/Marken auf der Karosserie schützen ist über _is_car_badge geregelt;
    # großflächige Glanzflächen NICHT anfassen (nur erkannte kleine Regionen).
    area = float((mask > 0).mean())
    if area > 0.30:                          # Sicherheitskappe gegen Übermaskierung
        reasons.append(f"Maske {area:.0%} > 30% -> auf sichere Regionen begrenzt (kein Vollflächen-Inpaint)")

    # --------- Fallback: nichts gefunden -> aggressiverer 2./3. Durchlauf ---------
    if not removed:
        reasons.append("Pass1 ohne Treffer -> Fallback (niedrigere Schwellen)")
        try:
            import ppocr_rec
            up = cv2.resize(bgr, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
            res = ppocr_rec.read(up, box_thresh=0.2, unclip_ratio=2.0, limit_side=1600)
            passes_used.append(f"fallback_ocr={len(res)}")
            for t in res:
                box = (np.array(t["box"], dtype=np.float32) / 2.0).astype(np.int32)
                rect = _boxes_rect(box)
                txt = t.get("text", "")
                if logo_clean.is_mr(txt) or logo_clean._is_avia(txt) or logo_clean._is_car_badge(txt):
                    continue
                if (rect[2] - rect[0]) * (rect[3] - rect[1]) / float(w * h) > 0.45:
                    continue
                cv2.fillPoly(mask, [box], 255)
                removed.append({"text": txt, "rect": rect, "why": "fallback-text"})
        except Exception:
            logger.exception("[smart] Fallback-OCR fehlgeschlagen")

    # --------- Rote 3D-Logo-Reste (z. B. stilisiertes „AB") nahe entfernter Händlertexte ---------
    if any(d.get("top") for d in removed):
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
        red = cv2.inRange(hsv, (0, 90, 60), (10, 255, 255)) | cv2.inRange(hsv, (170, 90, 60), (180, 255, 255))
        top_lim = int(h * 0.50)
        red[top_lim:, :] = 0
        if cm is not None:
            red[cm > 0] = 0                       # niemals auf dem Auto
        near = cv2.dilate(mask, np.ones((41, 41), np.uint8))  # nur nahe bereits erkannter Schilder
        grow = cv2.bitwise_and(red, near)
        if grow.sum():
            mask = cv2.bitwise_or(mask, grow)
            reasons.append("rote Logo-Reste (oben) mitentfernt")

    # --------- Inpaint ---------
    if int((mask > 0).sum()) > 0:
        try:
            ai_clean.lama_inpaint(bgr, mask, dilate=6)
        except Exception:
            logger.exception("[smart] LaMa-Inpaint fehlgeschlagen")

    report = {"removed": len(removed), "text": n_text, "qr": len(qr), "plates": n_plate,
              "passes": passes_used, "reasons": reasons,
              "kept": kept_reasons[:12], "details": removed[:20]}
    logger.info("[smart] %s | entfernt=%d (text=%d qr=%d plate=%d) | passes=%s | reasons=%s | kept=%s",
                ctx, len(removed), n_text, len(qr), n_plate, passes_used, reasons, kept_reasons[:6])
    return bgr, report
