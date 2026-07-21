"""Vendored PP-OCRv4 Text-Detektion (DBNet) via onnxruntime.
Läuft headless (opencv-python-headless + pyclipper + shapely) — kein PaddlePaddle,
kein rapidocr-Paket, kein volles opencv. Basiert auf PaddleOCR/RapidOCR (Apache-2.0).
Erkennt Text-/Schild-Regionen deutlich zuverlässiger als EAST."""
import os
import logging
import threading
from pathlib import Path

import cv2
import numpy as np
import pyclipper
from shapely.geometry import Polygon

logger = logging.getLogger("mrautohaus.ppocr")

ROOT = Path(__file__).parent
DET_PATH = Path(os.environ.get("PPOCR_DET_PATH", str(ROOT / "assets" / "ppocr_det.onnx")))
ORT_THREADS = int(os.environ.get("ORT_THREADS", os.environ.get("CV2_THREADS", "1")))
LIMIT_SIDE_LEN = int(os.environ.get("PPOCR_LIMIT_SIDE", "736"))

_sess = None
_lock = threading.Lock()


def _get_sess():
    global _sess
    if _sess is None:
        with _lock:
            if _sess is None:
                import onnxruntime as ort
                so = ort.SessionOptions()
                so.intra_op_num_threads = ORT_THREADS
                so.inter_op_num_threads = 1
                _sess = ort.InferenceSession(str(DET_PATH), so, providers=["CPUExecutionProvider"])
    return _sess


def _preprocess(img, limit_side_len=LIMIT_SIDE_LEN):
    """Skaliert auf ein Vielfaches von 32 (limit_type='min') und normalisiert (mean/std 0.5)."""
    h, w = img.shape[:2]
    ratio = float(limit_side_len) / (h if h < w else w) if min(h, w) < limit_side_len else 1.0
    rh = int(round(int(h * ratio) / 32) * 32)
    rw = int(round(int(w * ratio) / 32) * 32)
    if rw <= 0 or rh <= 0:
        return None
    r = cv2.resize(img, (rw, rh))
    r = (r.astype("float32") / 255.0 - 0.5) / 0.5
    r = r.transpose((2, 0, 1))
    return np.expand_dims(r, 0).astype(np.float32)


class _DBPostProcess:
    def __init__(self, thresh=0.3, box_thresh=0.5, max_candidates=1000, unclip_ratio=1.6, use_dilation=True):
        self.thresh = thresh
        self.box_thresh = box_thresh
        self.max_candidates = max_candidates
        self.unclip_ratio = unclip_ratio
        self.min_size = 3
        self.dilation_kernel = np.array([[1, 1], [1, 1]]) if use_dilation else None

    def __call__(self, pred, ori_shape):
        src_h, src_w = ori_shape
        pred = pred[:, 0, :, :]
        segmentation = pred > self.thresh
        mask = segmentation[0]
        if self.dilation_kernel is not None:
            mask = cv2.dilate(np.array(segmentation[0]).astype(np.uint8), self.dilation_kernel)
        return self._boxes_from_bitmap(pred[0], mask, src_w, src_h)

    def _boxes_from_bitmap(self, pred, bitmap, dest_width, dest_height):
        height, width = bitmap.shape
        outs = cv2.findContours((bitmap * 255).astype(np.uint8), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        contours = outs[0] if len(outs) == 2 else outs[1]
        num = min(len(contours), self.max_candidates)
        boxes = []
        for i in range(num):
            points, sside = self._get_mini_boxes(contours[i])
            if sside < self.min_size:
                continue
            score = self._box_score_fast(pred, points.reshape(-1, 2))
            if self.box_thresh > score:
                continue
            box = self._unclip(points)
            if box is None:
                continue
            box, sside = self._get_mini_boxes(box)
            if sside < self.min_size + 2:
                continue
            box[:, 0] = np.clip(np.round(box[:, 0] / width * dest_width), 0, dest_width)
            box[:, 1] = np.clip(np.round(box[:, 1] / height * dest_height), 0, dest_height)
            boxes.append(box.astype(np.int32))
        return boxes

    def _get_mini_boxes(self, contour):
        bounding_box = cv2.minAreaRect(contour)
        points = sorted(list(cv2.boxPoints(bounding_box)), key=lambda x: x[0])
        i1, i4 = (0, 1) if points[1][1] > points[0][1] else (1, 0)
        i2, i3 = (2, 3) if points[3][1] > points[2][1] else (3, 2)
        box = np.array([points[i1], points[i2], points[i3], points[i4]])
        return box, min(bounding_box[1])

    @staticmethod
    def _box_score_fast(bitmap, _box):
        h, w = bitmap.shape[:2]
        box = _box.copy()
        xmin = np.clip(np.floor(box[:, 0].min()).astype(np.int32), 0, w - 1)
        xmax = np.clip(np.ceil(box[:, 0].max()).astype(np.int32), 0, w - 1)
        ymin = np.clip(np.floor(box[:, 1].min()).astype(np.int32), 0, h - 1)
        ymax = np.clip(np.ceil(box[:, 1].max()).astype(np.int32), 0, h - 1)
        mask = np.zeros((ymax - ymin + 1, xmax - xmin + 1), dtype=np.uint8)
        box[:, 0] -= xmin
        box[:, 1] -= ymin
        cv2.fillPoly(mask, box.reshape(1, -1, 2).astype(np.int32), 1)
        return cv2.mean(bitmap[ymin:ymax + 1, xmin:xmax + 1], mask)[0]

    def _unclip(self, box):
        try:
            poly = Polygon(box)
            distance = poly.area * self.unclip_ratio / poly.length
            offset = pyclipper.PyclipperOffset()
            offset.AddPath(box, pyclipper.JT_ROUND, pyclipper.ET_CLOSEDPOLYGON)
            expanded = np.array(offset.Execute(distance)).reshape((-1, 1, 2))
            return expanded
        except Exception:
            return None


_post = _DBPostProcess()


def _order_clockwise(pts):
    x_sorted = pts[np.argsort(pts[:, 0]), :]
    left, right = x_sorted[:2, :], x_sorted[2:, :]
    left = left[np.argsort(left[:, 1]), :]
    (tl, bl) = left
    right = right[np.argsort(right[:, 1]), :]
    (tr, br) = right
    return np.array([tl, tr, br, bl], dtype="float32")


def detect(bgr, box_thresh=None, unclip_ratio=None, limit_side=None, thresh=None):
    """Gibt eine Liste von Text-Boxen zurück (jeweils 4 Eckpunkte, np.int32).
    Optionale Parameter erlauben einen aggressiveren Durchlauf (niedrigere Schwelle,
    höhere Auflösung) — z. B. für schwer erkennbare Gebäudeschilder/Logos."""
    if bgr is None or bgr.size == 0:
        return []
    ori = (bgr.shape[0], bgr.shape[1])
    x = _preprocess(bgr, limit_side or LIMIT_SIDE_LEN)
    if x is None:
        return []
    if box_thresh is None and unclip_ratio is None and thresh is None:
        post = _post
    else:
        post = _DBPostProcess(
            thresh=thresh if thresh is not None else 0.3,
            box_thresh=box_thresh if box_thresh is not None else 0.5,
            unclip_ratio=unclip_ratio if unclip_ratio is not None else 1.6,
        )
    sess = _get_sess()
    preds = sess.run(None, {sess.get_inputs()[0].name: x})[0]
    raw = _post(preds, ori)
    out = []
    for b in raw:
        b = _order_clockwise(np.array(b, dtype="float32"))
        b[:, 0] = np.clip(b[:, 0], 0, ori[1] - 1)
        b[:, 1] = np.clip(b[:, 1], 0, ori[0] - 1)
        rw = int(np.linalg.norm(b[0] - b[1]))
        rh = int(np.linalg.norm(b[0] - b[3]))
        if rw <= 3 or rh <= 3:
            continue
        out.append(b.astype(np.int32))
    return out
