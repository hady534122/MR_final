"""Fremdmarken-Bereinigung mit fester Qualitätsprüfung (QA-Gate).

Ablauf (Wunsch des Nutzers):
  1. Scanne das Bild auf fremde Händlerlogos/Wasserzeichen/Schriftzüge (alles, was NICHT
     zu "MR Autohaus" gehört, z. B. "AB", "Autozentrum Bestwig").
  2. Entferne alle fremden Markierungen vollständig (LaMa-Inpainting). MR-Logo bleibt.
  3. Scanne erneut. Sind noch fremde Marken da -> wiederhole. Erst wenn sauber -> fertig.

Text wird real GELESEN (RapidOCR / PP-OCRv4 ONNX, lokal, CPU), damit "fremd vs. MR"
zuverlässig unterschieden wird.
"""
import re
import threading
import logging

import cv2
import numpy as np

logger = logging.getLogger("mrautohaus.logoclean")

_ocr = None
_lock = threading.Lock()

# MR-Eigenmarke — wird NIE entfernt
_MR_WORDS = ["MR", "AUTOHAUS", "GERMANY", "JOBCENTER", "KAUFEN", "VERKAUFEN",
             "FINANZIERUNG", "WHATSAPP", "WHATSAP"]
_MR_PHONE = "015561625876"

# Standard-Hinweise auf fremde Händler (für Innenraum + zur Sicherheit)
DEFAULT_BLACKLIST = ["AB", "AUTOZENTRUM", "BESTWIG", "AUTOEUROPA", "AUTOSCOUT",
                     "MOBILEDE", "GEBRAUCHTWAGEN"]


def read_texts(bgr):
    """Liest Textregionen: [{box(4x2 int32), text, score}] — vendored PP-OCR (lokal)."""
    try:
        import ppocr_rec
        return ppocr_rec.read(bgr)
    except Exception:
        logger.exception("OCR-Fehler")
        return []


def _norm(t):
    return re.sub(r"[^A-Z0-9]", "", (t or "").upper())


def is_mr(text):
    """Gehört der Text zur MR-Autohaus-Eigenmarke? (nie entfernen)"""
    n = _norm(text)
    if not n:
        return True
    if n in ("MR", "MRAUTOHAUS"):
        return True
    for w in _MR_WORDS:
        if w in n:
            return True
    digits = re.sub(r"\D", "", text or "")
    if len(digits) >= 6 and (digits in _MR_PHONE or _MR_PHONE in digits):
        return True
    return False


def is_dealer_mark(text, blacklist):
    """Sieht der Text nach einer fremden Händlermarke/Werbung aus? (Innenraum-Modus)"""
    n = _norm(text)
    if len(n) < 2:
        return False
    if n in blacklist:
        return True
    for k in blacklist:
        if len(k) >= 4 and k in n:
            return True
    low = (text or "").lower()
    if any(s in low for s in ("www", "http", ".de", ".com", ".net")):
        return True
    digits = re.sub(r"\D", "", text or "")
    if len(digits) >= 8 and digits not in _MR_PHONE:
        return True
    return False


def _in_region(box, region):
    if region is None:
        return False
    rx0, ry0, rx1, ry1 = region
    cx = float(box[:, 0].mean()); cy = float(box[:, 1].mean())
    return (rx0 <= cx <= rx1) and (ry0 <= cy <= ry1)


def scan_foreign(bgr, mode="exterior", blacklist=None, mr_region=None, min_score=None):
    """Liefert die Liste fremder Markierungen (Text-Regionen)."""
    blacklist = [_norm(b) for b in (blacklist or []) + DEFAULT_BLACKLIST]
    if min_score is None:
        min_score = 0.6 if mode == "exterior" else 0.5
    foreign = []
    for t in read_texts(bgr):
        if t["score"] < min_score:
            continue
        if _in_region(t["box"], mr_region):
            continue
        if is_mr(t["text"]):
            continue
        if mode == "exterior":
            foreign.append(t)
        else:  # interior: nur klare Händlermarken, Rest (Cockpit-Text) unangetastet
            if is_dealer_mark(t["text"], blacklist):
                foreign.append(t)
    return foreign


def _is_avia(text):
    """AVIA-Tankstelle (Wunsch: stehen lassen). OCR liest 'AVIA','AV/A' -> 'AVIA','AVA'."""
    n = _norm(text)
    return n in ("AVIA", "AVA", "AVLA", "AIA") or (n.startswith("AV") and len(n) <= 5)


def remove_dealer_signage(bgr, blacklist=None, max_iter=2, top_frac=0.52, mr_region=None):
    """Entfernt die Marken des FREMD-Händlers am GEBÄUDE (oberer Bildbereich, oberhalb
    des Autos). Robust: JEDER lesbare Text im oberen Hintergrund, der NICHT zur MR-
    Eigenmarke und NICHT zu AVIA (Tankstelle -> bleibt) gehört, ist Händler-Beschriftung
    (WERKSTATT/AUTOZENTRUM/BESTWIG/AB usw.) und wird entfernt — unabhängig von OCR-
    Lesefehlern ('BESTVG','ALOZE','NIRUM'). Zusätzlich das stilisierte ROTE 3D-Logo per
    entsättigter Rot-Erkennung. Beides NUR auf glatter Gebäudewand (kein Fenster/Struktur)
    und NIE auf dem Auto (u²-Net-Maske). Rückgabe: (bgr, removed[])."""
    import ai_clean
    H, W = bgr.shape[:2]
    ylimit = int(H * top_frac)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    try:
        cm = ai_clean.car_mask(bgr)
    except Exception:
        cm = np.zeros((H, W), np.uint8)
    removed = []
    for _ in range(max_iter):
        mask = np.zeros((H, W), np.uint8)
        found = False
        avia_zones = []
        texts = read_texts(bgr)
        # AVIA-Schutzzonen zuerst sammeln (Rot-Erkennung darf sie nicht anfassen)
        for t in texts:
            if _is_avia(t["text"]):
                b = t["box"].astype(np.int32)
                ax0, ay0 = b[:, 0].min(), b[:, 1].min()
                ax1, ay1 = b[:, 0].max(), b[:, 1].max()
                px = int((ax1 - ax0) * 1.6) + 40
                py = int((ay1 - ay0) * 2.2) + 40
                avia_zones.append((ax0 - px, ay0 - py, ax1 + px, ay1 + py))

        def _in_avia(cx, cy):
            return any(zx0 <= cx <= zx1 and zy0 <= cy <= zy1 for (zx0, zy0, zx1, zy1) in avia_zones)

        # 1) lesbarer FREMD-Text im oberen Hintergrund (alles außer MR & AVIA)
        for t in texts:
            box = t["box"].astype(np.int32)
            x0, y0 = int(box[:, 0].min()), int(box[:, 1].min())
            x1, y1 = int(box[:, 0].max()), int(box[:, 1].max())
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            if cy > ylimit or t["score"] < 0.35:
                continue
            if is_mr(t["text"]) or _is_avia(t["text"]) or _in_avia(cx, cy):
                continue
            if _in_region(box, mr_region):
                continue
            bw, bh = max(1, x1 - x0), max(1, y1 - y0)
            comp = np.zeros((H, W), np.uint8)
            cv2.rectangle(comp, (x0, y0), (x1, y1), 255, -1)
            # nicht auf dem Auto
            if (comp.astype(bool) & (cm > 0)).sum() / float(bw * bh) > 0.25:
                continue
            # nur auf glatter Wand (Fenster/Struktur auslassen)
            if ai_clean._ring_flat(gray, comp) >= 0.18:
                continue
            pad_x = int(bw * 0.18) + 8
            pad_y = int(bh * 0.45) + 8
            cv2.rectangle(mask, (max(0, x0 - pad_x), max(0, y0 - pad_y)),
                          (min(W, x1 + pad_x), min(H, y1 + pad_y)), 255, -1)
            removed.append(t["text"]); found = True

        # 2) stilisiertes ROTES Händlerlogo (entsättigtes Dunkelrot) im oberen Hintergrund
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
        red = (((hsv[:, :, 0] <= 14) | (hsv[:, :, 0] >= 163)) &
               (hsv[:, :, 1] > 40) & (hsv[:, :, 2] > 45)).astype(np.uint8) * 255
        red[cm > 0] = 0
        red[ylimit:] = 0
        # verstreute Buchstaben-Pixel zu Schild-Regionen verbinden
        dens = cv2.morphologyEx(red, cv2.MORPH_CLOSE, np.ones((23, 65), np.uint8))
        dens = cv2.dilate(dens, np.ones((9, 9), np.uint8), 1)
        n, lbl, st, _ = cv2.connectedComponentsWithStats(dens, 8)
        for i in range(1, n):
            a = int(st[i, cv2.CC_STAT_AREA])
            x = int(st[i, cv2.CC_STAT_LEFT]); y = int(st[i, cv2.CC_STAT_TOP])
            ww = int(st[i, cv2.CC_STAT_WIDTH]); hh = int(st[i, cv2.CC_STAT_HEIGHT])
            cx, cy = x + ww / 2, y + hh / 2
            if a < 0.0006 * W * H or a > 0.10 * W * H:
                continue
            if _in_avia(cx, cy) or _in_region(np.array([[x, y], [x + ww, y + hh]]), mr_region):
                continue
            comp = (lbl == i).astype(np.uint8) * 255
            if ai_clean._ring_flat(gray, comp) >= 0.20:
                continue  # nur glatte Wand
            px = int(ww * 0.10) + 8; py = int(hh * 0.20) + 8
            cv2.rectangle(mask, (max(0, x - px), max(0, y - py)),
                          (min(W, x + ww + px), min(H, y + hh + py)), 255, -1)
            found = True
        if not found or mask.sum() == 0:
            break
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((25, 25), np.uint8))
        mask[cm > 0] = 0  # niemals ins Auto inpainten
        if mask.sum() == 0:
            break
        ai_clean.lama_inpaint(bgr, mask, dilate=5)
    return bgr, removed


_CAR_BADGES = {"GTI", "GTD", "GTE", "TDI", "TSI", "TFSI", "FSI", "VR6", "VW", "R",
               "RLINE", "4MOTION", "DSG", "BLUEMOTION", "BLUETEC", "AMG", "QUATTRO",
               "HYBRID", "GT", "SLINE", "MHEV"}


def _is_car_badge(text):
    n = _norm(text)
    return n in _CAR_BADGES


def wipe_plate_ad(bgr, y0=0.55, y1=0.98, x0=0.12, x1=0.88, max_iter=1):
    """Entfernt Händler-Werbetext AUF dem Kennzeichen (z. B. „AUTOZENTRUM BESTWIG").
    SICHER: nur lesbarer Fremdtext (OCR) im TIEFEN Kennzeichenbereich (cy>0.76) wird
    gesammelt, Fahrzeug-Embleme (GTI/TDI am Grill, höher) per Position + Whitelist
    ausgeschlossen. Die Text-Boxen werden zu EINEM Rechteck vereint (dünne Einzelmasken
    lassen LaMa das Rot rekonstruieren) und mit harten Größen-/Flächen-Caps entfernt.
    KEINE breite Rot-Erkennung (zerstörte früher rote Fahrzeugteile). Rückgabe: (bgr, removed[])."""
    import ai_clean
    import ppocr_rec
    H, W = bgr.shape[:2]
    rx0, ry0, rx1, ry1 = int(W * x0), int(H * y0), int(W * x1), int(H * y1)
    sub = bgr[ry0:ry1, rx0:rx1]
    if sub.size == 0:
        return bgr, []
    # Kleine/entfernte Kennzeichen hochskalieren -> OCR liest den Werbetext deutlich besser
    scale = 1.0
    if 0 < sub.shape[1] < 1000:
        scale = 1000.0 / sub.shape[1]
        sub_ocr = cv2.resize(sub, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    else:
        sub_ocr = sub
    try:
        texts = ppocr_rec.read(sub_ocr, box_thresh=0.3, unclip_ratio=1.6, limit_side=1280)
    except Exception:
        logger.exception("wipe_plate_ad OCR-Fehler")
        texts = []
    removed = []
    boxes = []
    for t in texts:
        if t["score"] < 0.45 or is_mr(t["text"]) or _is_car_badge(t["text"]):
            continue
        if len(_norm(t["text"])) < 2:
            continue
        box = (t["box"].astype(np.float32) / scale).astype(np.int32)
        box[:, 0] += rx0; box[:, 1] += ry0
        bx0, bx1 = int(box[:, 0].min()), int(box[:, 0].max())
        by0, by1 = int(box[:, 1].min()), int(box[:, 1].max())
        cy = (by0 + by1) / 2 / H
        bw, bh = bx1 - bx0, by1 - by0
        # nur AUF dem Kennzeichen (tief), nicht am Grill (Embleme); nur kleine Textzeilen
        if cy < 0.74:
            continue
        if bw > 0.22 * W or bh > 0.05 * H:
            continue
        boxes.append((bx0, by0, bx1, by1))
        removed.append(t["text"])
    logger.info("wipe_plate_ad: %d OCR-Boxen, davon %d Kennzeichen-Werbetext %s",
                len(texts), len(boxes), removed)
    if not boxes:
        return bgr, []
    # Vereintes Rechteck (nur aus OCR-Text abgeleitet -> keine Fahrzeugteile enthalten)
    ux0 = min(b[0] for b in boxes); uy0 = min(b[1] for b in boxes)
    ux1 = max(b[2] for b in boxes); uy1 = max(b[3] for b in boxes)
    uw, uh = ux1 - ux0, uy1 - uy0
    px = int(uw * 0.20) + 8; py = int(uh * 0.30) + 6
    ux0 = max(0, ux0 - px); uy0 = max(0, uy0 - py)
    ux1 = min(W, ux1 + px); uy1 = min(H, uy1 + py)
    # harte Sicherheits-Caps: das Kennzeichen ist schmal -> niemals die halbe Front.
    # Höhe bis 0.12H erlaubt (2-zeilige Werbung „AUTOZENTRUM/BESTWIG"), Breite < 0.32W.
    if (ux1 - ux0) > 0.32 * W or (uy1 - uy0) > 0.12 * H:
        return bgr, []
    if (ux1 - ux0) * (uy1 - uy0) > 0.045 * W * H:
        return bgr, []
    mask = np.zeros((H, W), np.uint8)
    mask[uy0:uy1, ux0:ux1] = 255
    ai_clean.lama_inpaint(bgr, mask, dilate=2)
    return bgr, removed


def clean_until_verified(bgr, mode="exterior", blacklist=None, mr_region=None, max_iter=2):
    """Scan -> Entfernen -> erneut Scannen -> Wiederholen bis sauber.
    Rückgabe: (bgr, report). report: iterations, removed[], remaining[], clean(bool)."""
    import ai_clean
    report = {"mode": mode, "iterations": 0, "removed": [], "remaining": [], "clean": False}
    for it in range(max_iter):
        foreign = scan_foreign(bgr, mode=mode, blacklist=blacklist, mr_region=mr_region)
        report["iterations"] = it + 1
        if not foreign:
            break
        mask = np.zeros(bgr.shape[:2], np.uint8)
        for t in foreign:
            cv2.fillPoly(mask, [t["box"]], 255)
            report["removed"].append(t["text"])
        mask = cv2.dilate(mask, np.ones((9, 9), np.uint8), 1)
        ai_clean.lama_inpaint(bgr, mask, dilate=6)
    # finale Qualitätsprüfung
    final = scan_foreign(bgr, mode=mode, blacklist=blacklist, mr_region=mr_region)
    report["remaining"] = [t["text"] for t in final]
    report["clean"] = len(final) == 0
    if not report["clean"]:
        logger.warning("Bild nach %d Durchläufen NICHT sauber, Rest: %s",
                       report["iterations"], report["remaining"])
    return bgr, report
