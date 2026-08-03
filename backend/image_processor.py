"""Bildbearbeitung (Open-Source):
- Fremde Branding-Zone (oben) abdecken + MR-Logo einfügen
- Kennzeichen automatisch erkennen (OpenCV) und verpixeln
Gibt Metadaten zur Nachvollziehbarkeit zurück."""
import io
import os
import logging
import threading
import time
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter
import numpy as np
import cv2
import httpx

logger = logging.getLogger("mrautohaus.imgproc")

# Produktion: OpenCV-interne Threads begrenzen -> weniger CPU-Spitzen/Speicher,
# verhindert OOM/Liveness-Neustarts während paralleler Bildverarbeitung.
cv2.setNumThreads(int(os.environ.get("CV2_THREADS", "1")))

ROOT_DIR = Path(__file__).parent
LOGO_PATH = ROOT_DIR / "assets" / "mr_logo.png"
MR_PLATE_PATH = ROOT_DIR / "assets" / "mr_plate.png"
# WICHTIG: außerhalb von /app/backend, sonst löst jeder Bild-Schreibvorgang
# den Uvicorn-Hot-Reload aus und bricht den laufenden Import ab.
MEDIA_DIR = Path(os.environ.get("MEDIA_DIR", "/app/media/cars"))
MEDIA_DIR.mkdir(parents=True, exist_ok=True)

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Referer": "https://home.mobile.de/",
}

_logo_cache = None
_cascade_local = threading.local()


def _get_cascades():
    cascades = getattr(_cascade_local, "cascades", None)
    if cascades is None:
        paths = [
            os.path.join(os.path.dirname(cv2.__file__), "data", "haarcascade_russian_plate_number.xml"),
            os.path.join(os.path.dirname(cv2.__file__), "data", "haarcascade_license_plate_rus_16stages.xml"),
            str(ROOT_DIR / "assets" / "haarcascade_russian_plate_number.xml"),
        ]
        cascades = []
        for p in paths:
            if os.path.exists(p):
                c = cv2.CascadeClassifier(p)
                if not c.empty():
                    cascades.append(c)
        _cascade_local.cascades = cascades
    return cascades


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


import ipaddress as _ipaddress
import socket as _socket
from urllib.parse import urlparse as _urlparse

# SSRF-Schutz: optionale Host-Allowlist (Env, kommagetrennt). Leer = alle ÖFFENTLICHEN Hosts erlaubt,
# private/loopback/link-local/reserved IPs werden immer blockiert.
_IMG_ALLOW = [h.strip().lower() for h in os.environ.get("IMAGE_HOST_ALLOWLIST", "").split(",") if h.strip()]


def _host_is_public(host: str) -> bool:
    try:
        infos = _socket.getaddrinfo(host, None)
    except Exception:
        return False
    for info in infos:
        try:
            ip = _ipaddress.ip_address(info[4][0])
        except Exception:
            return False
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return False
    return True


def _url_allowed(url: str) -> bool:
    try:
        p = _urlparse(url)
    except Exception:
        return False
    if p.scheme not in ("http", "https") or not p.hostname:
        return False
    host = p.hostname.lower()
    if _IMG_ALLOW and not any(host == a or host.endswith("." + a) for a in _IMG_ALLOW):
        return False
    return _host_is_public(host)


def download_image(url: str, timeout: int = 25) -> bytes | None:
    # Mehrere Versuche: verhindert, dass ein Auto bei kurzzeitigem Netzfehler ohne Bild bleibt.
    # Redirects werden manuell (max. 4) verfolgt und JEDE Ziel-URL gegen den SSRF-Schutz geprüft.
    for attempt in range(3):
        try:
            cur = url
            for _hop in range(4):
                if not _url_allowed(cur):
                    logger.warning("Bild-URL abgelehnt (SSRF-Schutz): %s", _urlparse(cur).hostname)
                    return None
                r = httpx.get(cur, headers=_HEADERS, timeout=timeout, follow_redirects=False)
                if r.is_redirect and r.headers.get("location"):
                    cur = str(r.url.join(r.headers["location"]))
                    continue
                if r.status_code == 200 and r.content:
                    return r.content
                break
        except Exception:
            pass
        time.sleep(0.8 * (attempt + 1))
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


def _detect_eu_plates(bgr) -> list:
    """EU-Kennzeichen über den markanten blauen EU-Streifen (links) erkennen.
    Sehr zuverlässig, da dieses Blau sonst kaum am Fahrzeug vorkommt."""
    h, w = bgr.shape[:2]
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    # EU-Blau
    mask = cv2.inRange(hsv, np.array([100, 90, 40]), np.array([128, 255, 230]))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 3), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes = []
    cand = []
    for cnt in contours:
        x, y, ww, hh = cv2.boundingRect(cnt)
        if hh < h * 0.022 or hh > h * 0.14:
            continue
        if ww > hh * 0.9:
            continue
        ar = hh / float(ww) if ww else 0
        if not (1.4 <= ar <= 6.0):
            continue
        cy = (y + hh / 2) / h
        cx = (x + ww / 2) / w
        if not (0.5 <= cy <= 0.93):      # Platten liegen unten (nicht Windschutzscheibe)
            continue
        if not (0.06 <= cx <= 0.72):     # nicht am rechten Rad-Rand
            continue
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        bx0 = x + ww
        bx1 = min(w, bx0 + int(hh * 4.2))
        by0, by1 = max(0, y), min(h, y + hh)
        if bx1 - bx0 < hh * 2 or by1 <= by0:
            continue
        body = gray[by0:by1, bx0:bx1]
        if body.size == 0 or body.mean() < 120:
            continue
        cand.append((hh, x, y, ww, hh))
    # nur der beste Kandidat (größter Blaustreifen)
    cand.sort(reverse=True)
    for _, x, y, ww, hh in cand[:1]:
        plate_w = int(hh * 5.4)
        px = int(hh * 0.15)
        bxs = max(0, x - px)
        bw = min(w - bxs, plate_w + px)
        # Höhe nach unten erweitern, um Werbe-Text unter der Platte abzudecken
        top = max(0, y - int(hh * 0.18))
        bh_box = int(hh * 1.95)
        boxes.append((bxs, top, bw, min(h - top, bh_box)))
    return boxes


def _detect_plates(bgr) -> list:
    """Kennzeichen NUR über den markanten EU-Blau-Streifen erkennen — sehr zuverlässig
    und kaum Fehltreffer am Fahrzeug. Haar-Cascade wurde entfernt (verpixelte fälschlich
    Räder/Grill/Karosserie)."""
    return _iou_merge(_detect_eu_plates(bgr))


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


def _zone_is_flat(bgr, box, thresh=0.10):
    """True, wenn die Zone überwiegend glatte Studio-Wand ist (wenig Kanten/Textur).
    Nur dann ist Inpainting unsichtbar — so werden texturierte Auto-/Innenraum-Bereiche
    zuverlässig geschützt und nur das Fremd-Branding auf der Wand entfernt."""
    x, y, w, h = box
    H, W = bgr.shape[:2]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(W, x + w), min(H, y + h)
    roi = bgr[y0:y1, x0:x1]
    if roi.size == 0:
        return False
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 40, 120)
    return float((edges > 0).mean()) < thresh


def _has_foreign_branding(bgr, box, thresh=0.004):
    """True, wenn die Zone das goldene Fremd-Branding (Logo/Slogan) enthält.
    So wird NUR bei tatsächlich vorhandenem Branding inpaintet — Innenraum/Karosserie
    ohne Branding bleibt komplett unberührt."""
    x, y, w, h = box
    H, W = bgr.shape[:2]
    roi = bgr[max(0, y):min(H, y + h), max(0, x):min(W, x + w)]
    if roi.size == 0:
        return False
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    gold = cv2.inRange(hsv, np.array([12, 70, 110]), np.array([40, 255, 255]))
    return float((gold > 0).mean()) > thresh


_mr_plate_cache = None


def _get_mr_plate():
    global _mr_plate_cache
    if _mr_plate_cache is None and MR_PLATE_PATH.exists():
        _mr_plate_cache = Image.open(MR_PLATE_PATH).convert("RGBA")
    return _mr_plate_cache


def _plate_text_boxes(bgr, ai_clean):
    """Textboxen für die Kennzeichen-Erkennung: Vollbild + hochskalierter unterer Bereich
    (kleine/schräge Werbkennzeichen werden sonst nicht erkannt)."""
    H, W = bgr.shape[:2]
    out = list(ai_clean.detect_text_boxes(bgr, conf=0.3))
    zy0, zy1 = int(0.45 * H), int(0.95 * H)
    zx0, zx1 = int(0.02 * W), int(0.98 * W)
    crop = bgr[zy0:zy1, zx0:zx1]
    if crop.size:
        up = cv2.resize(crop, None, fx=2.2, fy=2.2, interpolation=cv2.INTER_CUBIC)
        for (x, y, w, h) in ai_clean.detect_text_boxes(up, conf=0.3):
            out.append((zx0 + int(x / 2.2), zy0 + int(y / 2.2), int(w / 2.2), int(h / 2.2)))
    return out


def _detect_ad_plate(bgr, ai_clean):
    """Findet das (Werbe-)Kennzeichen als horizontales Textcluster im unteren Fahrzeugbereich."""
    H, W = bgr.shape[:2]
    cand = [(x, y, w, h) for (x, y, w, h) in _plate_text_boxes(bgr, ai_clean)
            if 0.48 <= (y + h / 2) / H <= 0.96 and 0.06 <= (x + w / 2) / W <= 0.94
            and h < 0.06 * H and w < 0.35 * W]
    n = len(cand)
    if not n:
        return None
    par = list(range(n))

    def find(a):
        while par[a] != a:
            par[a] = par[par[a]]
            a = par[a]
        return a

    for i in range(n):
        xi, yi, wi, hi = cand[i]
        cyi = yi + hi / 2
        for j in range(i + 1, n):
            xj, yj, wj, hj = cand[j]
            gap_x = max(0, max(xi, xj) - min(xi + wi, xj + wj))
            if gap_x < 0.045 * W and abs(cyi - (yj + hj / 2)) < 0.05 * H:
                par[find(i)] = find(j)
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(cand[i])
    best = None
    for g in groups.values():
        xs0 = min(b[0] for b in g)
        ys0 = min(b[1] for b in g)
        xs1 = max(b[0] + b[2] for b in g)
        ys1 = max(b[1] + b[3] for b in g)
        ww, hh = xs1 - xs0, ys1 - ys0
        ar = ww / max(1, hh)
        if ww < 0.05 * W or ww > 0.42 * W or ar < 1.4 or ar > 9:
            continue
        score = ww * (1.0 if hh >= 0.028 * H else 0.7)
        if best is None or score > best[0]:
            best = (score, (xs0, ys0, ww, hh))
    return best[1] if best else None


def _overlay_mr_plate(bgr, box):
    """Ersetzt den erkannten Kennzeichen-Bereich durch das MR-Werbschild."""
    plate = _get_mr_plate()
    if plate is None:
        return bgr, False
    H, W = bgr.shape[:2]
    x, y, w, h = box
    ar = plate.size[0] / plate.size[1]
    cx = x + w / 2
    cy = y + h / 2 + h * 0.10
    pw = int(max(w * 1.55, 0.11 * W))
    ph = int(pw / ar)
    p = plate.resize((pw, ph), Image.LANCZOS)
    base = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)).convert("RGBA")
    base.alpha_composite(p, (int(cx - pw / 2), int(cy - ph / 2)))
    return cv2.cvtColor(np.array(base.convert("RGB")), cv2.COLOR_RGB2BGR), True


def _lama_remove_box(bgr, box, pad=0.15):
    """Entfernt den (Werbe-)Kennzeichen-Bereich sauber via LaMa (kein Ersatzschild)."""
    import ai_clean
    H, W = bgr.shape[:2]
    x, y, w, h = box
    px = int(w * pad) + 4
    py = int(h * pad) + 4
    x0 = max(0, x - px); y0 = max(0, y - py)
    x1 = min(W, x + w + px); y1 = min(H, y + h + py)
    mask = np.zeros((H, W), np.uint8)
    mask[y0:y1, x0:x1] = 255
    ai_clean.lama_inpaint(bgr, mask, dilate=3)
    return bgr


def process_image(image_bytes: bytes, out_name: str, scan: bool = True,
                  replace_plate: bool = False, remove_bg_text: bool = False,
                  studio_bg: bool = False) -> dict | None:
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

    import ai_clean

    bgr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)

    bg_removed = 0
    n_text = 0
    plate_count = 0
    plate_replaced = False
    studio_applied = False

    # ---- Studio-Modus: Auto freistellen + auf sauberen Hintergrund setzen ----
    # Nur bei sicherer AUSSEN-Vollbild-Aufnahme (MobileNetV2-Klassifikator). Innen-/
    # Detailfotos werden NICHT freigestellt -> dort konservative Logo-/Textentfernung,
    # Originalhintergrund bleibt erhalten (nie zerstört).
    if studio_bg:
        # Werbe-/Grafikbild (z. B. Bank-Werbung) weiterhin blockieren
        try:
            full_boxes = ai_clean.detect_text_boxes(bgr, conf=0.4)
            scan_res = ai_clean.scan_image(bgr, full_boxes=full_boxes)
        except Exception:
            scan_res = {"block": False, "reason": None, "text_area": 0.0, "text_boxes": 0}
        if scan and scan_res.get("block"):
            return {"blocked": True, "reason": scan_res["reason"],
                    "text_area": scan_res["text_area"], "text_boxes": scan_res["text_boxes"]}
        try:
            import car_segment
            out, is_ext, _info = car_segment.studio_from_bgr(bgr)
        except Exception:
            out, is_ext = None, False
        import logo_clean
        mr_logo_size = max(90, int(w * 0.13))
        mr_margin = int(w * 0.02)
        mr_region = (w - mr_logo_size - mr_margin - 8, mr_margin - 8, w - mr_margin + 8, mr_margin + mr_logo_size + 8)
        clean_report = {"clean": True, "iterations": 0, "removed": [], "remaining": []}
        if is_ext and out is not None:
            bgr = out
            studio_applied = True
            if replace_plate:
                try:
                    bgr, _pc = ai_clean.remove_plate_text(bgr)
                except Exception:
                    pass
            # QA-Gate: fremde Marken scannen -> entfernen -> erneut scannen bis sauber
            try:
                bgr, clean_report = logo_clean.clean_until_verified(
                    bgr, mode="exterior", mr_region=mr_region, max_iter=2)
            except Exception:
                logger.exception("Fremdmarken-Bereinigung (Aussen) fehlgeschlagen")
            cleaned = bgr
        else:
            # Innen-/Detailfoto: standardmäßig unverändert; NUR fremde Händlermarken
            # (z. B. Logo auf Sitzen/Matten) werden erkannt und entfernt.
            try:
                bgr, clean_report = logo_clean.clean_until_verified(
                    bgr, mode="interior", mr_region=mr_region, max_iter=2)
            except Exception:
                logger.exception("Fremdmarken-Bereinigung (Innen) fehlgeschlagen")
            cleaned = bgr
        bg_removed = len(clean_report.get("removed", []))
        base = Image.fromarray(cv2.cvtColor(cleaned, cv2.COLOR_BGR2RGB)).convert("RGBA")
        logo = _circular_logo(mr_logo_size)
        base.alpha_composite(logo, (w - mr_logo_size - mr_margin, mr_margin))
        final = base.convert("RGB")
        (MEDIA_DIR / out_name).parent.mkdir(parents=True, exist_ok=True)
        final.save(MEDIA_DIR / out_name, "JPEG", quality=88, optimize=True)
        return {
            "blocked": False, "path": f"cars/{out_name}",
            "plates_blurred": 0, "plate_replaced": False,
            "text_removed": 0, "bg_text_removed": bg_removed,
            "studio_bg": studio_applied, "text_area": 0.0,
            "clean_verified": clean_report.get("clean", True),
            "foreign_removed": clean_report.get("removed", []),
            "foreign_remaining": clean_report.get("remaining", []),
        }

    # Scanner: EAST einmal berechnen, Werbe-/Grafikbild erkennen
    full_boxes = ai_clean.detect_text_boxes(bgr, conf=0.4)
    scan_res = ai_clean.scan_image(bgr, full_boxes=full_boxes)
    if scan and scan_res["block"]:
        return {"blocked": True, "reason": scan_res["reason"],
                "text_area": scan_res["text_area"], "text_boxes": scan_res["text_boxes"]}

    if remove_bg_text:
        # ROBUSTE, inhaltsbasierte Bereinigung (Phase 2): Kennzeichen, Händlerlogos,
        # Fußmatten-Logos/-Texte, Werbung, Telefonnummern, QR-Codes, Wasserzeichen,
        # Schriftzüge — Multi-Scale-OCR + QR + (optional GPU-YOLO) -> eine Maske -> LaMa.
        # Fahrzeug bleibt unverändert. Fällt bei Fehler auf die alte Logik zurück.
        import smart_clean
        try:
            bgr, _rep = smart_clean.clean(bgr, ctx=out_name, protect_plate_keep=not replace_plate)
            n_text = _rep.get("text", 0)
            bg_removed = _rep.get("removed", 0)
            if _rep.get("plates", 0) or any(d.get("why") in ("plate", "plate-detect") for d in _rep.get("details", [])):
                plate_replaced = True
        except Exception:
            logger.exception("smart_clean fehlgeschlagen -> Fallback (logo_clean)")
            import logo_clean
            try:
                bgr, _dealer = logo_clean.remove_dealer_signage(bgr)
                bg_removed = len(_dealer)
            except Exception:
                logger.exception("Händler-Logo-Entfernung fehlgeschlagen")
            if replace_plate:
                try:
                    bgr, _plate_removed = logo_clean.wipe_plate_ad(bgr)
                    if _plate_removed:
                        plate_replaced = True
                except Exception:
                    logger.exception("Kennzeichen-Bereinigung fehlgeschlagen")
        cleaned = bgr
    else:
        # Bestehende Studio-Pipeline (z. B. Karimpour) — unverändert.
        brand_zones = [
            (0, 0, int(w * 0.20), int(h * 0.26)),
            (int(w * 0.20), int(h * 0.03), int(w * 0.46), int(h * 0.21)),
        ]
        extra = [z for z in brand_zones if _zone_is_flat(bgr, z) and _has_foreign_branding(bgr, z)]
        try:
            cleaned, n_text = ai_clean.ai_clean(bgr, extra_boxes=extra, full_boxes=full_boxes)
        except Exception:
            cleaned, n_text = bgr, 0
        if replace_plate:
            adbox = _detect_ad_plate(cleaned, ai_clean)
            if adbox:
                cleaned, plate_replaced = _overlay_mr_plate(cleaned, adbox)
        if not plate_replaced:
            for (px, py, pw, ph) in _detect_plates(cleaned):
                area = pw * ph
                cy = (py + ph / 2) / h
                if area > w * h * 0.03 or pw > w * 0.30 or ph > h * 0.09:
                    continue
                if not (0.55 <= cy <= 0.93):
                    continue
                _pixelate_region(cleaned, (px, py, pw, ph))
                plate_count += 1

    base = Image.fromarray(cv2.cvtColor(cleaned, cv2.COLOR_BGR2RGB)).convert("RGBA")
    logo_size = max(90, int(w * 0.13))
    logo = _circular_logo(logo_size)
    margin = int(w * 0.02)
    base.alpha_composite(logo, (w - logo_size - margin, margin))

    final = base.convert("RGB")
    (MEDIA_DIR / out_name).parent.mkdir(parents=True, exist_ok=True)
    final.save(MEDIA_DIR / out_name, "JPEG", quality=88, optimize=True)
    return {
        "blocked": False,
        "path": f"cars/{out_name}",
        "plates_blurred": plate_count,
        "plate_replaced": plate_replaced,
        "text_removed": n_text,
        "bg_text_removed": bg_removed,
        "text_area": scan_res["text_area"],
    }


def process_from_url(url: str, ad_id: str, idx: int = 0, scan: bool = True,
                     replace_plate: bool = False, remove_bg_text: bool = False,
                     studio_bg: bool = False) -> dict | None:
    data = download_image(url)
    if not data:
        return None
    return process_image(data, f"{ad_id}_{idx}.jpg", scan=scan,
                         replace_plate=replace_plate, remove_bg_text=remove_bg_text,
                         studio_bg=studio_bg)


def retouch_image(ad_id: str, idx: int, boxes: list) -> dict | None:
    """Manuelle Retusche: entfernt benutzergezogene Bereiche im bereits bearbeiteten Bild via LaMa."""
    path = MEDIA_DIR / f"{ad_id}_{idx}.jpg"
    if not path.exists():
        return None
    img = cv2.imread(str(path))
    if img is None:
        return None
    import ai_clean
    try:
        out = ai_clean.retouch(img, boxes)
    except Exception:
        return None
    cv2.imwrite(str(path), out, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
    return {"path": f"cars/{ad_id}_{idx}.jpg"}


def delete_car_images(ad_id: str):
    for f in MEDIA_DIR.glob(f"{ad_id}_*.jpg"):
        try:
            f.unlink()
        except Exception:
            pass
