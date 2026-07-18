# Changelog

## 2026-07-18 — Seyrek Bildbearbeitung: Zerstörung behoben + Admin-Steuerung

### Bildpipeline (ai_clean.py, image_processor.py) — PIPELINE_VERSION 9
- **Kritischer Fix**: `remove_plate_text` nahm früher die Hülle ALLER Textteile im
  unteren Bereich → riesiger LaMa-Block → Boden/Pflaster & Fahrzeugfront zerstört.
  Neu: Union-Find-Clustering NUR ähnlich hoher Boxen, strikte Form-/Größen-/Flächen-Caps
  (ar 1.3–9, gh < 0.085·H, Fleck < 6 %, gesamt < 12 %). Entfernt jetzt alle qualifizierten
  kennzeichen-förmigen Cluster (Front 2-zeilig + Heck) sauber, ohne Schmieren.
- `remove_bg_text` abgesichert: nur cy < 0.62 (Boden geschützt), reduzierte Farbausdehnung,
  Flächen-Cap 16 % (sonst nichts entfernen).
- **is_interior-Gate entfernt**: stufte dunkle Außenbilder falsch als „Innenraum" ein →
  Schilder/Kennzeichen blieben. Verifiziert: konservative Funktionen beschädigen Innenräume
  NICHT (Armaturenbrett/Radio/Regler bleiben, nur echter Hintergrund durch Fenster berührt).
- Orange „Partner von mobile.de"-Werbebilder werden geblockt (scan_image orange_frac ≥ 0.35).
- Kein falsches rechteckiges „MR AUTOHAUS"-Banner mehr bei remove_bg_text-Verkäufern
  (alte Bilder stammten aus früherem Stand; Neubearbeitung behebt es).

### Admin-Steuerung (server.py + App.js)
- NEU `POST /api/admin/sellers/{seller_id}/reprocess` — KI-Neubearbeitung pro Verkäufer.
- NEU `POST /api/admin/cars/{ad_id}/reprocess` — KI-Neubearbeitung pro Auto.
- NEU `POST /api/admin/sellers/{seller_id}/cars/delete` — nur Autos eines Verkäufers löschen.
- `run_reprocess(trigger, car_query)` gefiltert (alle / Verkäufer / einzelnes Auto).
- UI: Fahrzeug-Liste hat Verkäufer-Filter + „KI neu"-Button pro Auto; Verkäufer-Karten
  haben „KI neu bearbeiten" + „Nur Autos löschen".

### Vorfall
- „Alle Fahrzeuge löschen" (reset, `db.cars.delete_many({})`) wurde ausgelöst → gesamte
  Fahrzeug-DB leer (Medien blieben als Waisen). Wiederhergestellt per Neu-Import.
- Seyrek hat 91 Inserate (vorher nur 3 als Test). Voll-Import abgebrochen bei 69 Autos.
- 4 Fahrzeuge (Tiguan, Beetle, 2× GLC) haben nur Händler-Werbebanner als Quelle
  (unvollständiger Scrape) → 0 echte Fotos, brauchen erneuten Import.

### Hinweise für nächsten Agenten
- Lange Reprocess-Läufe: Backend uvicorn --reload überwacht NUR /app/backend → Edits an
  backend/*.py killen laufende Hintergrund-Tasks. /app/memory und /app/frontend sind sicher.
- Alternativ Standalone-Skript /app/backend/reprocess_seyrek.py (nohup) für robuste Bulk-Läufe.
- Scheduler (run_all_sellers, 10/15/21 Berlin) macht VOLL-Import → holt alle 91 Seyrek erneut.
