"""Vendored PP-OCRv4 Text-RECOGNITION (ONNX, lokal, CPU).
Liest den tatsächlichen Textinhalt erkannter Boxen (CTC-Decode), damit
"fremde Marke" vs. "MR Autohaus" zuverlässig unterschieden werden kann.
Zeichensatz stammt aus den ONNX-Metadaten (PP-OCRv4). Kein Cloud/PyTorch.
"""
import os
import math
import threading
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).parent
REC_PATH = Path(os.environ.get("PPOCR_REC_PATH", str(ROOT / "assets" / "ppocr_rec.onnx")))
ORT_THREADS = int(os.environ.get("ORT_THREADS", os.environ.get("CV2_THREADS", "1")))
_H = 48

_sess = None
_chars = None
_lock = threading.Lock()


def _load():
    global _sess, _chars
    if _sess is None:
        with _lock:
            if _sess is None:
                import onnxruntime as ort
                so = ort.SessionOptions()
                so.intra_op_num_threads = ORT_THREADS
                so.inter_op_num_threads = 1
                s = ort.InferenceSession(str(REC_PATH), so, providers=["CPUExecutionProvider"])
                meta = s.get_modelmeta().custom_metadata_map
                chars = meta["character"].split("\n")
                # PaddleOCR CTC: index0='blank', 1..N=dict, letztes=' '
                _chars = ["blank"] + chars + [" "]
                _sess = s
    return _sess, _chars


def _resize_norm(img, max_wh_ratio):
    imgW = int(_H * max_wh_ratio)
    h, w = img.shape[:2]
    ratio = w / float(h)
    rw = imgW if math.ceil(_H * ratio) > imgW else int(math.ceil(_H * ratio))
    rw = max(1, rw)
    r = cv2.resize(img, (rw, _H)).astype("float32")
    r = r.transpose(2, 0, 1) / 255.0
    r -= 0.5
    r /= 0.5
    pad = np.zeros((3, _H, imgW), np.float32)
    pad[:, :, :rw] = r
    return pad


def recognize(crops):
    """crops: Liste von BGR-Text-Ausschnitten -> [(text, score)]."""
    if not crops:
        return []
    sess, chars = _load()
    results = [("", 0.0)] * len(crops)
    widths = [c.shape[1] / float(max(1, c.shape[0])) for c in crops]
    order = np.argsort(widths)
    batch = 6
    inp = sess.get_inputs()[0].name
    for b in range(0, len(crops), batch):
        sub = order[b:b + batch]
        max_wh = 320.0 / _H
        for i in sub:
            max_wh = max(max_wh, crops[i].shape[1] / float(max(1, crops[i].shape[0])))
        arr = np.concatenate([_resize_norm(crops[i], max_wh)[None] for i in sub]).astype(np.float32)
        preds = sess.run(None, {inp: arr})[0]
        pidx = preds.argmax(2)
        pprob = preds.max(2)
        for k, i in enumerate(sub):
            ti = pidx[k]; tp = pprob[k]
            sel = np.ones(len(ti), bool)
            sel[1:] = ti[1:] != ti[:-1]
            sel &= ti != 0
            if sel.any():
                txt = "".join(chars[t] for t in ti[sel])
                conf = float(np.mean(tp[sel]))
            else:
                txt, conf = "", 0.0
            results[i] = (txt, conf)
    return results


def get_rotate_crop_image(img, points):
    """Perspektivisch entzerrter Ausschnitt einer 4-Punkt-Textbox (PaddleOCR-Standard)."""
    points = points.astype(np.float32)
    w = int(max(np.linalg.norm(points[0] - points[1]), np.linalg.norm(points[2] - points[3])))
    h = int(max(np.linalg.norm(points[0] - points[3]), np.linalg.norm(points[1] - points[2])))
    w = max(1, w); h = max(1, h)
    dst = np.array([[0, 0], [w, 0], [w, h], [0, h]], np.float32)
    M = cv2.getPerspectiveTransform(points, dst)
    crop = cv2.warpPerspective(img, M, (w, h), borderMode=cv2.BORDER_REPLICATE, flags=cv2.INTER_CUBIC)
    if h / float(w) >= 1.5:
        crop = np.rot90(crop)
    return crop


def read(bgr, box_thresh=0.3, unclip_ratio=1.6, limit_side=960):
    """Detektion (vendored DBNet) + Recognition. -> [{box, text, score}]."""
    import ppocr_det
    boxes = ppocr_det.detect(bgr, box_thresh=box_thresh, unclip_ratio=unclip_ratio, limit_side=limit_side)
    if not boxes:
        return []
    crops = []
    valid = []
    for b in boxes:
        pts = np.array(b).astype(np.float32).reshape(4, 2)
        crop = get_rotate_crop_image(bgr, pts)
        if crop.size == 0 or crop.shape[0] < 4 or crop.shape[1] < 4:
            continue
        crops.append(crop)
        valid.append(np.array(b).astype(np.int32).reshape(4, 2))
    recs = recognize(crops)
    return [{"box": valid[i], "text": recs[i][0], "score": recs[i][1]} for i in range(len(valid))]
