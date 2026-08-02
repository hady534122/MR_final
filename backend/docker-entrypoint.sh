#!/usr/bin/env bash
set -e

# Grosse KI-Modelle vorab laden (LaMa/EAST/ISNet). Best-effort: wenn schon vorhanden -> schnell.
echo "[entrypoint] Pruefe/lade KI-Modelle ..."
python download_models.py || echo "[entrypoint] WARN: Modell-Prefetch nicht vollstaendig (werden sonst beim 1. Bild geladen)."

echo "[entrypoint] Starte Backend auf 0.0.0.0:8001 ..."
exec uvicorn server:app --host 0.0.0.0 --port 8001
