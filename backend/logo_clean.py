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


def remove_dealer_signage(bgr, blacklist=None, max_iter=2, top_frac=0.45):
    """Entfernt die Marken des FREMD-Händlers am GEBÄUDE (oberer Bildbereich, oberhalb
    des Autos): lesbarer Händlertext (AB/AUTOZENTRUM/BESTWIG/WERKSTATT) via OCR + das
    stilisierte ROTE 3D-Logo via Rot-Erkennung. Der Bereich über dem Auto ist Gebäude/
    Himmel -> keine Auto-Schutzmaske nötig (die Wand wird sonst fälschlich geschützt).
    Rückgabe: (bgr, removed[])."""
    import ai_clean
    bl = [_norm(b) for b in (blacklist or []) + DEFAULT_BLACKLIST + ["WERKSTATT", "ALFONS", "SOHN"]]
    H, W = bgr.shape[:2]
    ylimit = int(H * top_frac)
    removed = []
    for _ in range(max_iter):
        mask = np.zeros((H, W), np.uint8)
        found = False
        # 1) lesbarer Händlertext im oberen Bereich
        for t in read_texts(bgr):
            cy = float(t["box"][:, 1].mean())
            if cy > ylimit or t["score"] < 0.35 or is_mr(t["text"]):
                continue
            if is_dealer_mark(t["text"], bl):
                box = t["box"].astype(np.int32)
                x0, y0 = box[:, 0].min(), box[:, 1].min()
                x1, y1 = box[:, 0].max(), box[:, 1].max()
                pad = int((x1 - x0) * 0.12) + 6
                cv2.rectangle(mask, (max(0, x0 - pad), max(0, y0 - pad)),
                              (min(W, x1 + pad), min(H, y1 + pad)), 255, -1)
                removed.append(t["text"]); found = True
        # 2) stilisiertes ROTES Händlerlogo im oberen Bereich (z. B. „AB")
        hsv = cv2.cvtColor(bgr[:ylimit], cv2.COLOR_BGR2HSV)
        red = (((hsv[:, :, 0] <= 12) | (hsv[:, :, 0] >= 168)) &
               (hsv[:, :, 1] > 80) & (hsv[:, :, 2] > 55)).astype(np.uint8) * 255
        red = cv2.morphologyEx(red, cv2.MORPH_CLOSE, np.ones((13, 13), np.uint8))
        n, lbl, st, _ = cv2.connectedComponentsWithStats(red, 8)
        for i in range(1, n):
            a = int(st[i, cv2.CC_STAT_AREA])
            if 0.0002 * W * H < a < 0.06 * W * H:
                comp = cv2.dilate((lbl == i).astype(np.uint8) * 255, np.ones((13, 13), np.uint8), 1)
                full = np.zeros((H, W), np.uint8); full[:ylimit] = comp
                mask = cv2.bitwise_or(mask, full)
                found = True
        if not found or mask.sum() == 0:
            break
        ai_clean.lama_inpaint(bgr, mask, dilate=5)
    return bgr, removed


def wipe_plate_ad(bgr, y0=0.70, y1=0.98, x0=0.20, x1=0.80, max_iter=2):
    """Leert das Kennzeichen zuverlässig: entfernt im engen Kennzeichenbereich (unten mittig)
    fremde Händlerwerbung — sowohl lesbaren Text als auch stilisierte ROTE Schrift/Logos.
    Auto-Embleme (GTI/TDI am Grill) liegen höher und bleiben unberührt. Hintergrund bleibt.
    Rückgabe: (bgr, removed[])."""
    import ai_clean
    import ppocr_rec
    H, W = bgr.shape[:2]
    rx0, ry0, rx1, ry1 = int(W * x0), int(H * y0), int(W * x1), int(H * y1)
    removed = []
    for _ in range(max_iter):
        sub = bgr[ry0:ry1, rx0:rx1]
        if sub.size == 0:
            break
        mask = np.zeros((H, W), np.uint8)
        found = False
        # 1) lesbarer Fremdtext (z. B. BESTWIG, AUTOZENTRUM, ALFONS, Bank-/Werbetext)
        try:
            for t in ppocr_rec.read(sub, box_thresh=0.25, unclip_ratio=1.8, limit_side=1280):
                if t["score"] < 0.35 or is_mr(t["text"]):
                    continue
                box = t["box"].copy(); box[:, 0] += rx0; box[:, 1] += ry0
                cv2.fillPoly(mask, [box], 255)
                removed.append(t["text"]); found = True
        except Exception:
            pass
        # 2) stilisierte ROTE Händlerschrift/Logos (die OCR oft verfehlt)
        hsv = cv2.cvtColor(sub, cv2.COLOR_BGR2HSV)
        red = (((hsv[:, :, 0] <= 12) | (hsv[:, :, 0] >= 168)) &
               (hsv[:, :, 1] > 90) & (hsv[:, :, 2] > 60)).astype(np.uint8) * 255
        red = cv2.morphologyEx(red, cv2.MORPH_CLOSE, np.ones((5, 17), np.uint8))
        n, lbl, st, _ = cv2.connectedComponentsWithStats(red, 8)
        area_sub = sub.shape[0] * sub.shape[1]
        for i in range(1, n):
            a = int(st[i, cv2.CC_STAT_AREA])
            if 50 < a < 0.45 * area_sub:
                comp = (lbl == i).astype(np.uint8) * 255
                full = np.zeros((H, W), np.uint8)
                full[ry0:ry1, rx0:rx1] = comp
                mask = cv2.bitwise_or(mask, full)
                found = True
        if not found:
            break
        # Gesamten betroffenen Kennzeichenbereich als EIN Rechteck überstreichen
        # (verhindert rötliche LaMa-Rekonstruktion bei dünnen Buchstabenmasken).
        ys, xs = np.where(mask > 0)
        if len(xs) == 0:
            break
        bx0, bx1 = int(xs.min()), int(xs.max())
        by0, by1 = int(ys.min()), int(ys.max())
        bw = max(1, bx1 - bx0); bh = max(1, by1 - by0)
        px = int(bw * 0.35) + 18; py = int(bh * 0.6) + 16
        rect = np.zeros((H, W), np.uint8)
        rect[max(0, by0 - py):min(H, by1 + py), max(0, bx0 - px):min(W, bx1 + px)] = 255
        ai_clean.lama_inpaint(bgr, rect, dilate=4)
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
