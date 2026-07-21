"""Hochwertige Fahrzeug-Freistellung (Alpha-Matte) via ISNet-general-use (ONNX, Apache-2.0).
Läuft vollständig lokal auf der CPU (onnxruntime), kein PyTorch/Cloud.
Liefert eine weiche Alpha-Maske (0..1) in Originalauflösung — inkl. sauberer Kanten an
Felgen, Spiegeln, Scheiben und Konturen."""
import os
import logging
import threading
from pathlib import Path

import cv2
import numpy as np

logger = logging.getLogger("mrautohaus.segment")

ROOT = Path(__file__).parent
ISNET_PATH = Path(os.environ.get("ISNET_MODEL_PATH", str(ROOT / "assets" / "isnet-general-use.onnx")))
ISNET_URL = os.environ.get(
    "ISNET_MODEL_URL",
    "https://github.com/danielgatis/rembg/releases/download/v0.0.0/isnet-general-use.onnx",
)
ORT_THREADS = int(os.environ.get("ORT_THREADS", os.environ.get("CV2_THREADS", "1")))
_INPUT = 1024

_sess = None
_lock = threading.Lock()


def ensure_model():
    global ISNET_PATH
    if ISNET_PATH.exists() and ISNET_PATH.stat().st_size > 1_000_000:
        return ISNET_PATH
    with _lock:
        if ISNET_PATH.exists() and ISNET_PATH.stat().st_size > 1_000_000:
            return ISNET_PATH
        target = ISNET_PATH
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            t = target.parent / ".w_test"; t.write_text("x"); t.unlink()
        except Exception:
            target = Path("/tmp") / "isnet-general-use.onnx"
        if target.exists() and target.stat().st_size > 1_000_000:
            ISNET_PATH = target
            return ISNET_PATH
        import httpx
        tmp = target.with_suffix(".part")
        logger.info("ISNet-Modell fehlt — lade herunter nach %s", target)
        with httpx.stream("GET", ISNET_URL, timeout=600, follow_redirects=True) as r:
            r.raise_for_status()
            with open(tmp, "wb") as f:
                for chunk in r.iter_bytes(1 << 20):
                    f.write(chunk)
        tmp.rename(target)
        ISNET_PATH = target
        logger.info("ISNet-Modell geladen (%d Bytes)", ISNET_PATH.stat().st_size)
    return ISNET_PATH


def _get_sess():
    global _sess
    if _sess is None:
        with _lock:
            if _sess is None:
                import onnxruntime as ort
                path = ensure_model()
                so = ort.SessionOptions()
                so.intra_op_num_threads = ORT_THREADS
                so.inter_op_num_threads = 1
                _sess = ort.InferenceSession(str(path), so, providers=["CPUExecutionProvider"])
    return _sess


def alpha_matte(bgr):
    """Weiche Alpha-Maske (float32 0..1, HxW) des Vordergrunds (Auto).
    ISNet-Preprocessing: 1024x1024, /255, Normalisierung mean=0.5 std=1.0."""
    H, W = bgr.shape[:2]
    im = cv2.resize(bgr, (_INPUT, _INPUT), interpolation=cv2.INTER_LINEAR)
    rgb = cv2.cvtColor(im, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    rgb = (rgb - 0.5) / 1.0
    x = rgb.transpose(2, 0, 1)[None].astype(np.float32)
    sess = _get_sess()
    out = sess.run(None, {sess.get_inputs()[0].name: x})[0]
    d = out[0, 0]
    d = (d - d.min()) / (d.max() - d.min() + 1e-8)
    a = cv2.resize(d.astype(np.float32), (W, H), interpolation=cv2.INTER_LINEAR)
    return np.clip(a, 0, 1)


def _fill_holes(m):
    """Innere Löcher füllen (Scheiben/dunkle Bereiche im Auto), Kontur bleibt erhalten."""
    h, w = m.shape
    ff = m.copy()
    mask = np.zeros((h + 2, w + 2), np.uint8)
    cv2.floodFill(ff, mask, (0, 0), 255)
    holes = cv2.bitwise_not(ff)
    return cv2.bitwise_or(m, holes)


def refine_alpha(a, bgr=None):
    """Robuste, fast-binäre Maske mit weicher Kante:
    - inklusive Schwelle (fängt blasse Dächer/Backlight)
    - Öffnen kappt dünne Brücken (Schatten/Gullideckel/Bodenreste)
    - Kern-Erosion + Rückwachstum: NUR der mit dem Auto-Kern verbundene Bereich bleibt
      (löst freischwebende Bodenobjekte wie Gullideckel zuverlässig ab)
    - innere Löcher füllen -> Auto komplett deckend
    - Kante federn für nahtlosen Übergang."""
    m = (a > 0.35).astype(np.uint8) * 255
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((13, 13), np.uint8))
    # größte zusammenhängende Komponente
    n, lbl, stats, _ = cv2.connectedComponentsWithStats((m > 0).astype(np.uint8), 8)
    if n > 1:
        biggest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        m = (lbl == biggest).astype(np.uint8) * 255
    # Kern-Erosion (bricht dünne Hälse zu Gullideckeln/Bodenresten), größten Kern behalten,
    # dann kontrolliert zurückwachsen und mit der Originalmaske schneiden.
    core = cv2.erode(m, np.ones((25, 25), np.uint8), 1)
    nc, lblc, statsc, _ = cv2.connectedComponentsWithStats((core > 0).astype(np.uint8), 8)
    if nc > 1:
        big = 1 + int(np.argmax(statsc[1:, cv2.CC_STAT_AREA]))
        core = (lblc == big).astype(np.uint8) * 255
        grown = cv2.dilate(core, np.ones((33, 33), np.uint8), 1)
        m = cv2.bitwise_and(m, grown)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    m = _fill_holes(m)
    soft = cv2.GaussianBlur(m.astype(np.float32) / 255.0, (0, 0), 1.6)
    return np.clip(soft, 0, 1)


def car_bbox(a, thr=0.5):
    ys, xs = np.where(a > thr)
    if len(xs) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


# ---------------------------------------------------------------------------
# Szenen-Klassifikation (MobileNetV2, ImageNet, ONNX) — trennt zuverlässig
# AUSSEN-Vollbild-Fahrzeug vs. Innenraum/Detail. Nur bei sicherer Aussenaufnahme
# wird der Hintergrund getauscht; sonst Originalbild (sicher, nie zerstört).
# ---------------------------------------------------------------------------
MNET_PATH = Path(os.environ.get("MNET_MODEL_PATH", str(ROOT / "assets" / "mobilenetv2.onnx")))
CLASSES_PATH = ROOT / "assets" / "imagenet_classes.txt"
MNET_URL = os.environ.get(
    "MNET_MODEL_URL",
    "https://github.com/onnx/models/raw/main/validated/vision/classification/mobilenet/model/mobilenetv2-12.onnx",
)
_mnet = None
_mnet_lock = threading.Lock()
_CLASSES = None
_MN_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_MN_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)

# Alle „Vollfahrzeug"-Klassen (Karosserie aus jeder Perspektive). Die Summe der
# Wahrscheinlichkeiten über diese Klassen ("vehicle mass") ist ein robustes Maß dafür,
# ob ein ganzes Auto im Bild ist — funktioniert auch für Heckaufnahmen (niedrige Top-1).
VEHICLE_ALL = {
    "passenger car", "minivan", "minibus", "beach wagon", "moving van",
    "recreational vehicle", "police van", "ambulance", "school bus",
    "trolleybus", "streetcar", "limousine", "jeep", "pickup",
    "station wagon", "tow truck", "trailer truck", "fire engine",
    "garbage truck",
}


def _load_classes():
    global _CLASSES
    if _CLASSES is None:
        try:
            _CLASSES = [l.strip() for l in open(CLASSES_PATH)]
        except Exception:
            _CLASSES = []
    return _CLASSES


def ensure_mnet_model():
    global MNET_PATH
    if MNET_PATH.exists() and MNET_PATH.stat().st_size > 1_000_000:
        return MNET_PATH
    with _mnet_lock:
        if MNET_PATH.exists() and MNET_PATH.stat().st_size > 1_000_000:
            return MNET_PATH
        target = MNET_PATH
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
        except Exception:
            target = Path("/tmp") / "mobilenetv2.onnx"
        import httpx
        tmp = target.with_suffix(".part")
        with httpx.stream("GET", MNET_URL, timeout=300, follow_redirects=True) as r:
            r.raise_for_status()
            with open(tmp, "wb") as f:
                for chunk in r.iter_bytes(1 << 20):
                    f.write(chunk)
        tmp.rename(target)
        MNET_PATH = target
    return MNET_PATH


def _get_mnet():
    global _mnet
    if _mnet is None:
        with _mnet_lock:
            if _mnet is None:
                import onnxruntime as ort
                path = ensure_mnet_model()
                so = ort.SessionOptions()
                so.intra_op_num_threads = ORT_THREADS
                so.inter_op_num_threads = 1
                _mnet = ort.InferenceSession(str(path), so, providers=["CPUExecutionProvider"])
    return _mnet


def scene_topk(bgr, k=5):
    """Top-k ImageNet-Vorhersagen [(name, prob), ...]."""
    classes = _load_classes()
    im = cv2.resize(bgr, (224, 224), interpolation=cv2.INTER_LINEAR)
    rgb = cv2.cvtColor(im, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    rgb = (rgb - _MN_MEAN) / _MN_STD
    x = rgb.transpose(2, 0, 1)[None].astype(np.float32)
    sess = _get_mnet()
    o = sess.run(None, {sess.get_inputs()[0].name: x})[0][0]
    e = np.exp(o - o.max()); p = e / e.sum()
    idx = p.argsort()[::-1][:k]
    return [(classes[i] if i < len(classes) else str(i), float(p[i])) for i in idx]


def classify_shot(bgr, a=None):
    """(is_exterior, info) — nur sichere Aussen-Vollbild-Fahrzeuge -> True.

    Robuste Regel (an echten mobile.de-Bildern getestet, inkl. Heckaufnahmen):
    - vehicle_mass = Summe der Wahrscheinlichkeiten über alle Vollfahrzeug-Klassen
      >= 0.55  (ein ganzes Auto ist im Bild), UND
    - coverage < 0.86 (Kamera nicht IM Auto / Bild nicht komplett von Kabine gefüllt).
    Innenraum/Detail (Lenkrad, Sitze, Gurt, Cockpit) -> vehicle_mass niedrig ODER
    coverage sehr hoch -> False -> Original bleibt erhalten (nie zerstört)."""
    top = scene_topk(bgr, 8)
    name, conf = top[0]
    vmass = float(sum(p for n, p in top if n in VEHICLE_ALL))
    cov = float((a > 0.5).mean()) if a is not None else 0.4
    is_ext = (vmass >= 0.55) and (0.05 < cov < 0.86)
    return is_ext, {"top1": name, "conf": round(conf, 3),
                    "vehicle_mass": round(vmass, 3), "coverage": round(cov, 3)}


def showroom_background(H, W, horizon):
    """Professioneller Showroom-Hintergrund (angelehnt an den Referenz-Look):
    dunkelgraue Wand mit diagonalem, helleren Licht-Panel oben + heller
    Fliesenboden unten. `horizon` = y-Position der Wand/Boden-Kante."""
    bg = np.zeros((H, W, 3), np.float32)
    # --- Wand (0..horizon) ---
    wall_top = np.array([40, 40, 42], np.float32)      # dunkles Anthrazit (BGR)
    wall_bot = np.array([58, 57, 58], np.float32)
    t = np.linspace(0, 1, max(1, horizon))[:, None, None]
    wall = wall_top[None, None, :] * (1 - t) + wall_bot[None, None, :] * t
    bg[:horizon] = np.repeat(wall, W, axis=1)
    # diagonales, helleres Licht-Panel (weiches Dreieck oben rechts)
    panel = np.zeros((H, W), np.float32)
    pts = np.array([[int(W * 0.30), 0], [W, 0], [W, int(horizon * 0.9)],
                    [int(W * 0.62), int(horizon * 0.55)]], np.int32)
    cv2.fillPoly(panel, [pts], 1.0)
    panel = cv2.GaussianBlur(panel, (0, 0), 60)
    bg[:horizon] += (panel[:horizon, :, None] * np.array([26, 25, 24], np.float32))
    # zweites, dezentes Panel unten links
    panel2 = np.zeros((H, W), np.float32)
    pts2 = np.array([[0, int(horizon * 0.35)], [int(W * 0.42), int(horizon)],
                     [0, int(horizon)]], np.int32)
    cv2.fillPoly(panel2, [pts2], 1.0)
    panel2 = cv2.GaussianBlur(panel2, (0, 0), 55)
    bg[:horizon] += (panel2[:horizon, :, None] * np.array([10, 10, 10], np.float32))
    # --- Boden (horizon..H) ---
    if horizon < H:
        fh = H - horizon
        floor_near = np.array([208, 208, 210], np.float32)   # hell an der Kante
        floor_far = np.array([176, 176, 180], np.float32)     # etwas dunkler vorne
        tf = np.linspace(0, 1, fh)[:, None, None]
        floor = floor_near[None, None, :] * (1 - tf) + floor_far[None, None, :] * tf
        bg[horizon:] = np.repeat(floor, W, axis=1)
        # weicher Übergang an der Kante (Schattenlinie Wand/Boden)
        edge = np.zeros((H, W), np.float32)
        edge[max(0, horizon - 3):horizon + 3] = 1.0
        edge = cv2.GaussianBlur(edge, (0, 0), 6)
        bg *= (1 - 0.18 * edge[..., None])
    return np.clip(bg, 0, 255).astype(np.float32)


def composite_studio(bgr, a):
    """Setzt das freigestellte Auto auf einen Showroom-Hintergrund (Wand+Boden) mit
    Boden-Spiegelung und weichem Kontaktschatten. Auto bleibt pixelgenau erhalten."""
    H, W = bgr.shape[:2]
    ys, xs = np.where(a > 0.5)
    if len(xs) == 0:
        return bgr
    x0, x1 = int(xs.min()), int(xs.max())
    ybot = int(ys.max())
    cx = (x0 + x1) // 2
    # Horizont knapp unter dem Radaufstandspunkt -> Auto steht auf dem Boden
    horizon = int(min(H - 4, max(H * 0.45, ybot - (x1 - x0) * 0.02)))
    bg = showroom_background(H, W, horizon)

    # Boden-Spiegelung des Autos (vertikal gespiegelt, unter dem Kontaktpunkt, ausfadend)
    fbgr = cv2.flip(bgr, 0).astype(np.float32)
    fa = cv2.flip(a, 0)
    src_top = max(0, H - ybot)                # Zeile in der gespiegelten Version = ybot
    refl = np.zeros_like(bg)
    ra = np.zeros((H, W), np.float32)
    avail = H - ybot
    if avail > 8:
        seg = fbgr[src_top:src_top + avail]
        sega = fa[src_top:src_top + avail]
        refl[ybot:ybot + seg.shape[0]] = seg
        ra[ybot:ybot + sega.shape[0]] = sega
        # Ausblenden nach unten + Grunddämpfung
        fade = np.linspace(0.28, 0.0, H)[:, None]
        ra = ra * fade
        ra = cv2.GaussianBlur(ra, (0, 0), 2)
        bg = ra[..., None] * refl + (1 - ra[..., None]) * bg

    # Kontaktschatten
    sw = int((x1 - x0) * 0.58)
    sh = int((x1 - x0) * 0.07) + 8
    shadow = np.zeros((H, W), np.float32)
    cv2.ellipse(shadow, (cx, min(H - 1, ybot)), (sw, sh), 0, 0, 360, 1.0, -1)
    shadow = cv2.GaussianBlur(shadow, (0, 0), 22) * 0.45
    bg = bg * (1 - shadow[..., None])

    a3 = a[..., None]
    out = a3 * bgr.astype(np.float32) + (1 - a3) * bg
    return np.clip(out, 0, 255).astype(np.uint8)


def studio_from_bgr(bgr):
    """Komplett-Pipeline für EIN Bild: Freistellen + Klassifizieren.
    Rückgabe: (out_bgr_or_None, is_exterior, info).
    out ist None, wenn keine sichere Aussenaufnahme -> Aufrufer behält Original."""
    a0 = alpha_matte(bgr)
    is_ext, info = classify_shot(bgr, refine_alpha(a0))
    if not is_ext:
        return None, False, info
    a = refine_alpha(a0)
    return composite_studio(bgr, a), True, info

