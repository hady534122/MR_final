#!/usr/bin/env python3
"""Baut Vorher/Nachher-Montagen (Original links, bearbeitet rechts) zur Sichtpruefung."""
import json
from pathlib import Path
from PIL import Image, ImageDraw

QA = Path("/app/qa_out")
res = json.loads((QA / "results.json").read_text())
pairs = [(r["ad_id"], r["idx"], r) for r in res]

CW, CH = 520, 360  # Zellgroesse pro Bild
def load(p):
    try:
        im = Image.open(p).convert("RGB"); im.thumbnail((CW, CH)); return im
    except Exception:
        return None

# Gruppen von je 5 Paaren pro Montage
groups = [pairs[i:i+5] for i in range(0, len(pairs), 5)]
for gi, grp in enumerate(groups):
    rows = len(grp)
    W = CW*2 + 30
    H = rows*(CH+34) + 10
    canvas = Image.new("RGB", (W, H), (24,24,24))
    d = ImageDraw.Draw(canvas)
    y = 10
    for ad, idx, r in grp:
        o = load(QA / f"{ad}_{idx}_ORIG.jpg")
        p = load(QA / f"{ad}_{idx}_OUT.jpg")
        label = f"{ad} idx{idx} | plate_repl={r['plate_replaced']} text_rm={r['text_removed']} | {r['title'][:30]}"
        d.text((12, y), label, fill=(255,215,0))
        yy = y+22
        if o: canvas.paste(o, (10, yy))
        if p: canvas.paste(p, (CW+20, yy))
        y += CH+34
    out = QA / f"montage_{gi}.jpg"
    canvas.save(out, quality=82)
    print("saved", out)
