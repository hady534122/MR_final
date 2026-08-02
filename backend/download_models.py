#!/usr/bin/env python3
"""Lädt die großen KI-Modelle vorab herunter (die aus Größengründen NICHT im Git liegen).

Aufruf:
    python download_models.py

Ohne dieses Skript werden die Modelle beim ersten Verarbeiten automatisch geladen.
Das Skript ist nur zur Vorab-Prüfung/Offline-Vorbereitung gedacht.
Alle Quellen sind öffentlich (GitHub / HuggingFace / rembg-Releases).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def main():
    ok = True
    # LaMa (~199 MB) + EAST (~96 MB) — Kern der Bildbereinigung
    try:
        import ai_clean
        p = ai_clean.ensure_lama_model()
        print(f"[OK] LaMa: {p} ({p.stat().st_size // (1024*1024)} MB)")
    except Exception as e:
        ok = False
        print(f"[FEHLER] LaMa-Download: {e}")
    try:
        import ai_clean
        p = ai_clean.ensure_east_model()
        print(f"[OK] EAST: {p} ({p.stat().st_size // (1024*1024)} MB)")
    except Exception as e:
        print(f"[WARN] EAST-Download (optional, Fallback vorhanden): {e}")
    # ISNet (~171 MB) — NUR für den optionalen Studio-Hintergrund (standardmäßig AUS)
    try:
        import car_segment
        p = car_segment.ensure_model()
        print(f"[OK] ISNet (optional/Studio): {p} ({p.stat().st_size // (1024*1024)} MB)")
    except Exception as e:
        print(f"[WARN] ISNet-Download (nur Studio-Modus nötig): {e}")

    print("\nFertig." if ok else "\nMit Fehlern beendet — bitte Internetzugang/URLs prüfen.")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
