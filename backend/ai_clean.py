"""KI-Bildbereinigung: EAST-Texterkennung (Deep Learning) + Inpainting.
Entfernt fremde Texte/Logos/Kennzeichen-Werbung sauber (ohne schwarze Balken)."""
import os
import cv2
import threading
import logging
import numpy as np
import httpx
from pathlib import Path

logger = logging.getLogger("mrautohaus.ai")

ROOT = Path(__file__).parent
EAST_PATH = Path(os.environ.get("EAST_MODEL_PATH", str(ROOT / "assets" / "east.pb")))
# Fallback-Download: east.pb (~96 MB) ist zu groß für Git -> in Produktion automatisch laden.
EAST_URL = os.environ.get(
    "EAST_MODEL_URL",
    "https://github.com/ZER-0-NE/EAST-Detector-for-text-detection-using-OpenCV/raw/master/frozen_east_text_detection.pb",
)
_local = threading.local()
_EAST_DISABLED = False  # wird gesetzt, wenn das EAST-Modell fehlt/ungültig ist -> Pipeline läuft trotzdem
_download_lock = threading.Lock()


def _writable_east_path():
    """Zielpfad fürs EAST-Modell; weicht auf /tmp aus, falls assets/ nicht beschreibbar ist."""
    try:
        EAST_PATH.parent.mkdir(parents=True, exist_ok=True)
        t = EAST_PATH.parent / ".w_test"
        t.write_text("x"); t.unlink()
        return EAST_PATH
    except Exception:
        fb = Path("/tmp") / "east.pb"
        return fb


def ensure_east_model():
    """Lädt das EAST-Modell herunter, falls es fehlt (z. B. in der Produktion, wo es
    nicht in Git eingecheckt ist). Gibt den tatsächlich nutzbaren Pfad zurück."""
    global EAST_PATH
    if EAST_PATH.exists() and EAST_PATH.stat().st_size > 1_000_000:
        return EAST_PATH
    with _download_lock:
        if EAST_PATH.exists() and EAST_PATH.stat().st_size > 1_000_000:
            return EAST_PATH
        target = _writable_east_path()
        if target.exists() and target.stat().st_size > 1_000_000:
            EAST_PATH = target
            return EAST_PATH
        tmp = target.with_suffix(".part")
        logger.info("EAST-Modell fehlt — lade herunter nach %s von %s", target, EAST_URL)
        with httpx.stream("GET", EAST_URL, timeout=180, follow_redirects=True) as r:
            r.raise_for_status()
            with open(tmp, "wb") as f:
                for chunk in r.iter_bytes(1 << 20):
                    f.write(chunk)
        # Validieren: eine echte .pb ist ~96 MB; ein Git-LFS-Zeiger/Fehlerseite ist winzig.
        if tmp.stat().st_size < 1_000_000:
            try:
                tmp.unlink()
            except Exception:
                pass
            raise RuntimeError(f"EAST-Download ungültig ({EAST_URL} lieferte < 1 MB — evtl. Git-LFS-Zeiger)")
        tmp.rename(target)
        EAST_PATH = target
        logger.info("EAST-Modell geladen (%d Bytes)", EAST_PATH.stat().st_size)
    return EAST_PATH


def _get_net():
    """EAST-Netz pro Thread. Bei fehlendem/ungültigem Modell wird EAST dauerhaft deaktiviert
    (Rückgabe None) — die Bildverarbeitung läuft dann ohne EAST weiter (PP-OCR bleibt aktiv)."""
    global _EAST_DISABLED
    if _EAST_DISABLED:
        return None
    net = getattr(_local, "net", None)
    if net is None:
        try:
            path = ensure_east_model()
            if not path or not Path(path).exists() or Path(path).stat().st_size < 1_000_000:
                raise RuntimeError("EAST-Modell nicht verfügbar oder ungültig")
            net = cv2.dnn.readNet(str(path))
            # Sanity-Check: leeres/kaputtes Modell hat keine Layer -> würde bei forward() crashen.
            if not net.getLayerNames():
                raise RuntimeError("EAST-Modell hat keine Layer (defekt)")
            _local.net = net
        except Exception as e:
            _EAST_DISABLED = True
            logger.warning("EAST deaktiviert (%s) — Texterkennung via EAST übersprungen, PP-OCR bleibt aktiv.", e)
            return None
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
    net = _get_net()
    if net is None:
        return []
    try:
        H, W = bgr.shape[:2]
        newW = (W // 32) * 32 or 32
        newH = (H // 32) * 32 or 32
        newW = min(newW, 640)
        newH = min(newH, 640)
        rW, rH = W / float(newW), H / float(newH)
        blob = cv2.dnn.blobFromImage(bgr, 1.0, (newW, newH), (123.68, 116.78, 103.94), True, False)
        net.setInput(blob)
        scores, geometry = net.forward(["feature_fusion/Conv_7/Sigmoid", "feature_fusion/concat_3"])
    except Exception as e:
        global _EAST_DISABLED
        _EAST_DISABLED = True
        logger.warning("EAST-Inferenz fehlgeschlagen (%s) — EAST deaktiviert, PP-OCR bleibt aktiv.", e)
        return []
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
    # Orange mobile.de-„Partner von"-Werbebild: großflächig flaches Orange -> sperren.
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    orange = cv2.inRange(hsv, np.array([5, 120, 120]), np.array([25, 255, 255]))
    orange_frac = float((orange > 0).mean())
    is_ad = orange_frac >= 0.35
    block = is_ad or area >= 0.09 or (area >= 0.06 and n >= 25) or (footer and area >= 0.05 and len(thirds) == 3)
    return {
        "block": block,
        "reason": ("Werbebild (mobile.de) erkannt" if is_ad else "Werbe-/Grafikbild erkannt") if block else None,
        "text_area": round(area, 3),
        "text_boxes": n,
        "orange_frac": round(orange_frac, 3),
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


# =====================================================================
# LaMa (Open-Source ONNX) Inpainting + RapidOCR-Texterkennung
# Entfernt große fremde Schilder/Logos (z. B. Gebäudefassaden) sauber,
# ohne schwarze Balken/Schlieren. Alles on-device, kostenlos, kein PyTorch.
# =====================================================================
LAMA_PATH = Path(os.environ.get("LAMA_MODEL_PATH", str(ROOT / "assets" / "lama_fp32.onnx")))
# Fallback-Download: lama_fp32.onnx (~199 MB) ist zu groß für Git -> Produktion lädt es automatisch.
LAMA_URL = os.environ.get(
    "LAMA_MODEL_URL",
    "https://huggingface.co/Carve/LaMa-ONNX/resolve/main/lama_fp32.onnx",
)
ORT_THREADS = int(os.environ.get("ORT_THREADS", os.environ.get("CV2_THREADS", "1")))
_lama_sess = None
_lama_lock = threading.Lock()

# u2netp (Freistellung/Salienz) — erkennt das AUTO als Vordergrund, damit Karosserie,
# Reflexe (z. B. Schild-Spiegelung auf der Motorhaube) und das eigene Kennzeichen
# NIE angetastet werden. 4.4 MB ONNX, on-device.
U2NET_PATH = Path(os.environ.get("U2NET_MODEL_PATH", str(ROOT / "assets" / "u2netp.onnx")))
INTERIOR_DARK_THR = float(os.environ.get("INTERIOR_DARK_THR", "0.16"))
BG_FLAT_THR = float(os.environ.get("BG_FLAT_THR", "0.20"))
_u2_sess = None
_u2_lock = threading.Lock()
_U2_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_U2_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


def ensure_lama_model():
    """Lädt das LaMa-Modell herunter, falls es fehlt (z. B. in der Produktion)."""
    global LAMA_PATH
    if LAMA_PATH.exists() and LAMA_PATH.stat().st_size > 1_000_000:
        return LAMA_PATH
    with _lama_lock:
        if LAMA_PATH.exists() and LAMA_PATH.stat().st_size > 1_000_000:
            return LAMA_PATH
        target = LAMA_PATH
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            t = target.parent / ".w_test"; t.write_text("x"); t.unlink()
        except Exception:
            target = Path("/tmp") / "lama_fp32.onnx"
        if target.exists() and target.stat().st_size > 1_000_000:
            LAMA_PATH = target
            return LAMA_PATH
        tmp = target.with_suffix(".part")
        logger.info("LaMa-Modell fehlt — lade herunter nach %s von %s", target, LAMA_URL)
        with httpx.stream("GET", LAMA_URL, timeout=600, follow_redirects=True) as r:
            r.raise_for_status()
            with open(tmp, "wb") as f:
                for chunk in r.iter_bytes(1 << 20):
                    f.write(chunk)
        tmp.rename(target)
        LAMA_PATH = target
        logger.info("LaMa-Modell geladen (%d Bytes)", LAMA_PATH.stat().st_size)
    return LAMA_PATH


def _get_lama():
    """Eine einzige, geteilte ONNX-Session (thread-safe .run) — hält den Speicher niedrig."""
    global _lama_sess
    if _lama_sess is None:
        with _lama_lock:
            if _lama_sess is None:
                import onnxruntime as ort
                path = ensure_lama_model()
                so = ort.SessionOptions()
                so.intra_op_num_threads = ORT_THREADS
                so.inter_op_num_threads = 1
                _lama_sess = ort.InferenceSession(str(path), so, providers=["CPUExecutionProvider"])
    return _lama_sess


def _lama_fill_region(bgr, region_mask):
    """LaMa-Inpaint EINER zusammenhängenden Maskenregion (Crop -> 512 -> zurück).
    So bleibt die Gesamtauflösung des Bildes erhalten (nur die Region wird ersetzt)."""
    H, W = bgr.shape[:2]
    ys, xs = np.where(region_mask > 0)
    if len(xs) == 0:
        return
    x0, x1, y0, y1 = int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max())
    pad = int(0.45 * max(x1 - x0, y1 - y0)) + 16
    x0 = max(0, x0 - pad); y0 = max(0, y0 - pad); x1 = min(W, x1 + pad); y1 = min(H, y1 + pad)
    side = max(x1 - x0, y1 - y0, 48)
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    sx0 = max(0, min(cx - side // 2, W - side)); sy0 = max(0, min(cy - side // 2, H - side))
    sx0 = max(0, sx0); sy0 = max(0, sy0); sx1 = min(W, sx0 + side); sy1 = min(H, sy0 + side)
    crop = bgr[sy0:sy1, sx0:sx1]; cm = region_mask[sy0:sy1, sx0:sx1]
    ch, cw = crop.shape[:2]
    ci = cv2.resize(crop, (512, 512)); cmi = cv2.resize(cm, (512, 512))
    rgb = cv2.cvtColor(ci, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    m = (cmi > 127).astype(np.float32)
    sess = _get_lama()
    out = sess.run(None, {"image": rgb.transpose(2, 0, 1)[None], "mask": m[None, None]})[0][0]
    out = np.clip(out.transpose(1, 2, 0), 0, 255).astype(np.uint8)  # Modell gibt 0-255 aus
    of = cv2.resize(cv2.cvtColor(out, cv2.COLOR_RGB2BGR), (cw, ch))
    # Weicher Übergang (Feather) statt harter Kante -> keine sichtbare Retusche-Kante.
    a = cv2.GaussianBlur((cm > 127).astype(np.float32), (0, 0), 8)[..., None]
    bgr[sy0:sy1, sx0:sx1] = (a * of + (1 - a) * crop).astype(np.uint8)


def lama_inpaint(bgr, mask, dilate=5):
    """Entfernt die Maske via LaMa — jede zusammenhängende Region einzeln."""
    if mask is None or mask.sum() == 0:
        return bgr
    if dilate:
        mask = cv2.dilate(mask, np.ones((dilate, dilate), np.uint8), 1)
    n, lbl = cv2.connectedComponents((mask > 127).astype(np.uint8))
    for i in range(1, n):
        _lama_fill_region(bgr, (lbl == i).astype(np.uint8) * 255)
    return bgr


def detect_text_ocr(bgr):
    """Text-/Schild-Regionen via vendored PP-OCRv4 (DBNet, ONNX) — deutlich besser als
    EAST bei Schildern/Logos. Gibt Polygone (Liste von je 4 Eckpunkten) zurück."""
    try:
        import ppocr_det
        return ppocr_det.detect(bgr)
    except Exception:
        logger.exception("PP-OCR-Det-Fehler")
        return []


def _ring_flat(gray, cm):
    """Kantendichte im Ring UM eine Maskenregion (ohne die Region selbst).
    Niedrig = glatte Fassade/Himmel (Schild) · hoch = unruhiges Cockpit/Karosserie."""
    ys, xs = np.where(cm > 0)
    x0, x1, y0, y1 = int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max())
    H, W = gray.shape
    mx = int((x1 - x0) * 0.5) + 10; my = int((y1 - y0) * 0.7) + 10
    ox0, oy0 = max(0, x0 - mx), max(0, y0 - my); ox1, oy1 = min(W, x1 + mx), min(H, y1 + my)
    e = cv2.Canny(gray[oy0:oy1, ox0:ox1], 40, 120)
    sub = cm[oy0:oy1, ox0:ox1]; e[sub > 0] = 0
    return float((e > 0).sum()) / max(1, int((sub == 0).sum()))


def _get_u2net():
    global _u2_sess
    if _u2_sess is None:
        with _u2_lock:
            if _u2_sess is None:
                import onnxruntime as ort
                so = ort.SessionOptions()
                so.intra_op_num_threads = ORT_THREADS
                so.inter_op_num_threads = 1
                _u2_sess = ort.InferenceSession(str(U2NET_PATH), so, providers=["CPUExecutionProvider"])
    return _u2_sess


def car_mask(bgr, thr=90):
    """Vordergrund-/Auto-Maske via u2netp (0/255). Großzügig dilatiert, damit die
    Auto-Kanten inkl. Reflexe/Kennzeichen geschützt sind."""
    try:
        H, W = bgr.shape[:2]
        im = cv2.cvtColor(cv2.resize(bgr, (320, 320)), cv2.COLOR_BGR2RGB).astype(np.float32)
        im = im / max(float(im.max()), 1e-6)
        im = (im - _U2_MEAN) / _U2_STD
        x = im.transpose(2, 0, 1)[None].astype(np.float32)
        sess = _get_u2net()
        d = sess.run(None, {sess.get_inputs()[0].name: x})[0][0, 0]
        d = (d - d.min()) / (d.max() - d.min() + 1e-8)
        m = (cv2.resize((d * 255).astype(np.uint8), (W, H)) > thr).astype(np.uint8) * 255
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((35, 35), np.uint8))
        m = cv2.dilate(m, np.ones((15, 15), np.uint8), 1)
        return m
    except Exception:
        logger.exception("u2net-Fehler")
        return np.zeros(bgr.shape[:2], np.uint8)


def is_interior(bgr):
    """True, wenn das Bild ein Innenraum-Foto ist (viel dunkles Cockpit).
    Innenräume werden NICHT bearbeitet — nur das Logo kommt drauf."""
    V = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)[:, :, 2]
    dark = float((V < 45).mean())
    return dark >= INTERIOR_DARK_THR


def remove_bg_text(bgr, flat_thr=None, car_overlap=0.2):
    """Entfernt ALLE fremden Schilder/Logos/Texte im HINTERGRUND (Gebäude, andere Autos,
    Tankstelle) via PP-OCR + LaMa. Sicherheitsnetz: es wird NUR Text entfernt, der
    (a) NICHT auf dem Auto liegt (u2net-Maske) UND (b) auf glattem Hintergrund sitzt.
    So bleiben Karosserie, Haubenspiegelungen, Cockpit & eigenes Kennzeichen unberührt."""
    if flat_thr is None:
        flat_thr = BG_FLAT_THR
    H, W = bgr.shape[:2]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    cm = car_mask(bgr)
    cm_bin = (cm > 0).astype(np.uint8)
    polys = detect_text_ocr(bgr)
    m = np.zeros((H, W), np.uint8)
    kept = 0
    for box in polys:
        pts = np.array(box).astype(np.int32)
        bm = np.zeros((H, W), np.uint8)
        cv2.fillPoly(bm, [pts], 1)
        area = int(bm.sum())
        if area == 0:
            continue
        cy = (int(pts[:, 1].min()) + int(pts[:, 1].max())) / 2 / H
        if cy > 0.62:
            continue  # Hintergrund-Schilder liegen oben -> unten (Boden/Kennzeichen) NICHT anfassen
        if (bm & cm_bin).sum() / area >= car_overlap:
            continue  # auf dem Auto -> nie anfassen
        if _ring_flat(gray, bm * 255) >= flat_thr:
            continue  # unruhige Umgebung (z. B. Cockpit) -> auslassen
        cv2.fillPoly(m, [pts], 255)
        kept += 1
    # Fremde ROTE Logo-Flächen (z. B. das „AB"-Gebäudelogo) im OBEREN Hintergrund mitentfernen —
    # OCR erkennt stilisierte Logos nicht. Streng: nur satt-rot, abseits des Autos, oben, flach.
    red = (((hsv[:, :, 0] <= 10) | (hsv[:, :, 0] >= 170)) & (hsv[:, :, 1] > 120) & (hsv[:, :, 2] > 70)).astype(np.uint8) * 255
    red[cm > 0] = 0            # rote Autos/Rücklichter schützen
    red[int(H * 0.52):] = 0     # nur oberer Hintergrund (Gebäude), nie unten
    nlbl, lbls, stats, _ = cv2.connectedComponentsWithStats(red, 8)
    for li in range(1, nlbl):
        ca = int(stats[li, cv2.CC_STAT_AREA])
        if ca < 0.0005 * W * H or ca > 0.04 * W * H:
            continue  # sinnvolle Logo-Größe
        comp = (lbls == li).astype(np.uint8) * 255
        if _ring_flat(gray, comp) >= flat_thr * 1.8:
            continue  # sehr unruhige Umgebung auslassen
        m = cv2.bitwise_or(m, cv2.dilate(comp, np.ones((7, 7), np.uint8), 1))
        kept += 1
    if kept == 0:
        return bgr, 0
    # Farbausdehnung: farbige Panel-/Glow-Pixel NAHE den Schildern mitnehmen (z. B. das rote
    # Schild-Panel um die Buchstaben) -> keine roten Restspuren. KONSERVATIV begrenzt, damit
    # weder Boden noch Karosserie mitgefressen werden.
    near = cv2.dilate(m, np.ones((21, 21), np.uint8), 1)
    colored = ((hsv[:, :, 1] > 90) & (hsv[:, :, 2] > 60)).astype(np.uint8) * 255
    m = cv2.bitwise_or(m, cv2.bitwise_and(near, colored))
    m = cv2.dilate(m, np.ones((9, 9), np.uint8), 1)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((21, 21), np.uint8))
    m[cm > 0] = 0  # niemals in die Auto-Maske hineininpainten
    if m.sum() == 0:
        return bgr, 0
    # Sicherheits-Cap: wenn die Maske zu groß wäre (> 16 % Bildfläche), lieber NICHTS entfernen
    # (verhindert großflächiges Verschmieren des Hintergrunds/Bodens).
    if float((m > 0).mean()) > 0.16:
        return bgr, 0
    lama_inpaint(bgr, m, dilate=0)
    return bgr, kept


def remove_plate_text(bgr, y0=0.55, y1=0.97, x0=0.12, x1=0.88):
    """Entfernt NUR ein kompaktes, KENNZEICHEN-FÖRMIGES Fremd-Werbeschild im unteren
    Mittelbereich sauber via LaMa (kein Ersatzschild). STRIKTE Größen-/Form-/Flächen-
    grenzen verhindern, dass große Flächen (Boden/Pflaster/Karosserie) verschmiert werden.
    Frühere Version nahm die Hülle ALLER Textteile -> riesiger Block -> Boden zerstört."""
    H, W = bgr.shape[:2]
    polys = detect_text_ocr(bgr)
    cand = []
    for box in polys:
        pts = np.array(box).astype(np.int32)
        ax0, ax1 = int(pts[:, 0].min()), int(pts[:, 0].max())
        ay0, ay1 = int(pts[:, 1].min()), int(pts[:, 1].max())
        cx = (ax0 + ax1) / 2 / W
        cy = (ay0 + ay1) / 2 / H
        bw = (ax1 - ax0) / W
        bh = (ay1 - ay0) / H
        if not (y0 <= cy <= y1 and x0 <= cx <= x1):
            continue
        if bh > 0.065 or bw > 0.40:  # einzelne Textzeile, nicht riesig
            continue
        cand.append((ax0, ay0, ax1, ay1))
    if not cand:
        return bgr, 0
    # horizontal benachbarte Textteile zu Clustern verbinden (Union-Find)
    n = len(cand)
    par = list(range(n))

    def find(a):
        while par[a] != a:
            par[a] = par[par[a]]
            a = par[a]
        return a

    for i in range(n):
        ax0, ay0, ax1, ay1 = cand[i]
        acy = (ay0 + ay1) / 2
        ah = ay1 - ay0
        for j in range(i + 1, n):
            bx0, by0, bx1, by1 = cand[j]
            bcy = (by0 + by1) / 2
            bhh = by1 - by0
            gap = max(0, max(ax0, bx0) - min(ax1, bx1))
            hr = min(ah, bhh) / max(ah, bhh, 1)
            # nur Boxen ÄHNLICHER Höhe verbinden -> ein hohes Logo verkettet sich nicht mit
            # dünnen Textzeilen (sonst entsteht ein quadratischer Block, der verworfen würde).
            if gap < 0.06 * W and abs(acy - bcy) < 0.05 * H and hr >= 0.45:
                par[find(i)] = find(j)
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(cand[i])
    # ALLE kennzeichen-förmigen Cluster einsammeln (mehrteilige Werbe-Plaketten: Text + Logo).
    m = np.zeros((H, W), np.uint8)
    filled = 0
    total_area = 0.0
    for g in sorted(groups.values(), key=lambda gg: -(max(b[2] for b in gg) - min(b[0] for b in gg))):
        gx0 = min(b[0] for b in g); gy0 = min(b[1] for b in g)
        gx1 = max(b[2] for b in g); gy1 = max(b[3] for b in g)
        gw, gh = gx1 - gx0, gy1 - gy0
        ar = gw / max(1, gh)
        if gw < 0.045 * W or gw > 0.34 * W:
            continue
        if gh < 0.008 * H or gh > 0.085 * H:
            continue
        if not (1.3 <= ar <= 9):
            continue
        if gw * gh > 0.05 * W * H:
            continue
        px = int(gw * 0.10) + 6
        py = int(gh * 0.30) + 6
        bx0 = max(0, gx0 - px); by0 = max(0, gy0 - py)
        bx1 = min(W, gx1 + px); by1 = min(H, gy1 + py)
        a = (bx1 - bx0) * (by1 - by0)
        # Sicherheits-Cap: pro Fleck < 6 %, insgesamt < 12 % der Bildfläche
        if a > 0.06 * W * H or total_area + a > 0.12 * W * H:
            continue
        m[by0:by1, bx0:bx1] = 255
        total_area += a
        filled += 1
    if filled == 0:
        return bgr, 0
    lama_inpaint(bgr, m, dilate=0)
    return bgr, filled


def retouch(bgr, boxes):
    """Manuelles Retusche-Tool: entfernt benutzergezogene Rechtecke via LaMa.
    boxes: Liste normalisierter [x, y, w, h] (0..1)."""
    H, W = bgr.shape[:2]
    mask = np.zeros((H, W), np.uint8)
    for b in boxes:
        try:
            bx, by, bw, bh = float(b[0]), float(b[1]), float(b[2]), float(b[3])
        except Exception:
            continue
        x0 = int(min(bx, bx + bw) * W); y0 = int(min(by, by + bh) * H)
        x1 = int(max(bx, bx + bw) * W); y1 = int(max(by, by + bh) * H)
        x0 = max(0, x0); y0 = max(0, y0); x1 = min(W, x1); y1 = min(H, y1)
        if x1 > x0 and y1 > y0:
            cv2.rectangle(mask, (x0, y0), (x1, y1), 255, -1)
    if mask.sum() == 0:
        return bgr
    return lama_inpaint(bgr, mask, dilate=5)
