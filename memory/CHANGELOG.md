# Changelog

## 2026-07-31 — Release-Version (Clean-Install getestet, 100% Emergent-frei)
- Frontend `public/index.html` bereinigt: externes `assets.emergent.sh/emergent-main.js` UND kompletter PostHog-Tracking-Block entfernt; Titel/Meta auf „MR Autohaus Germany" (lang=de).
- Tote Dateien `frontend/src/constants/testIds/*` gelöscht (nirgends importiert, enthielten „emergent"-Strings). craco visual-edits-Block entfernt.
- requirements.txt weiter entschlackt: `jq` (bricht C-Build auf frischem Ubuntu), `boto3`, `requests-oauthlib`, `passlib`, `python-jose`, `pandas`, `typer` entfernt (alle nicht importiert). 32 Zeilen, reines PyPI.
- Neue Release-Artefakte: `backend/.env.example`, `frontend/.env.example`, `.env.example` (root/compose), `backend/Dockerfile` + `docker-entrypoint.sh` + `.dockerignore`, `frontend/Dockerfile` + `nginx.conf` (SPA-Fallback + /api-Proxy) + `.dockerignore`, `docker-compose.yml` (mongo+backend+frontend + einmaliger db-restore), `INSTALL.md`.
- CLEAN-INSTALL VERIFIZIERT: frisches venv `pip install -r requirements.txt` → EXIT 0 (kein Emergent-Index, kein jq-Fehler); alle Backend-Module importieren im sauberen venv; `yarn build` → EXIT 0; Build-Output enthält NULL emergent/posthog-Referenzen; Preview weiterhin voll funktionsfähig.
- Verbleibende „emergent"-Strings nur in internen Notizen (`memory/`, `test_reports/`), Doku (README/INSTALL) und `.gitconfig` (Commit-Autor) — KEINE Pakete/Imports/Runtime-Configs.


## 2026-07-31 — Eigenständige/produktionsfähige Version (keine Emergent-Abhängigkeiten)
- `backend/requirements.txt`: `emergentintegrations==0.2.0` entfernt (war nirgends importiert, blockierte Standard-pip-Install). `numpy` auf `==1.26.4` gepinnt (numpy 2.x bricht opencv-python-headless). Duplikat entfernt.
- `frontend`: `@emergentbase/visual-edits` (dev-only) via `yarn remove` entfernt — Build kompiliert weiterhin (craco lädt es in try/catch, no-op wenn fehlend). Keine proprietären Pakete mehr.
- Neu: `backend/download_models.py` — lädt die großen Modelle (LaMa ~199MB, EAST ~96MB, ISNet ~171MB) vorab von öffentlichen URLs (GitHub/HuggingFace/rembg). Kleine Modelle liegen im Git.
- README erweitert (Abschnitt „3a. Eigenständige Version"): Repo IST der Review-Code; Verkäufer/Autos kommen aus `db_backup/` (DB-Daten, nicht Code); .env selbst anlegen; Modelle auto-download.
- Verifiziert: backend healthy, alle Module importieren, Frontend kompiliert & rendert (Marken-Filter sichtbar). Installierbar mit reinem `python -m venv venv && pip install -r requirements.txt`.


## 2026-07-31 — Kennzeichen-Entfernung: Diagnose + robuster + Debug-Logs
- Diagnose: Für Seyrek (remove_bg_text=True) entfernt NUR `wipe_plate_ad` (OCR→LaMa) das Kennzeichen; der EU-Streifen-Pfad (`_detect_plates`/`_overlay_mr_plate`) im else-Zweig greift bei roten Händler-Werbeschildern (ohne blauen EU-Streifen) nicht. `_detect_plate_yolo` existiert nicht.
- Preview verifiziert: 4/4 echte Front-Bilder (GLC/A250/Touran/Polo) → Kennzeichen entfernt, Auto unbeschädigt.
- Verbesserung `wipe_plate_ad`: kleine/entfernte Kennzeichen werden vor OCR hochskaliert (bis 1000px Breite) → deutlich bessere Texterkennung. Bewährte Caps/Schwellen beibehalten (cy≥0.74, Breite<0.22W, Höhe<0.05H).
- Debug-Logs ergänzt (logger.info): `wipe_plate_ad: N OCR-Boxen, davon M Kennzeichen-Werbetext [...]` und `PLATE-Pfad (bild): wipe_plate_ad entfernt=... -> plate_replaced=...`.
- `PIPELINE_VERSION=11`.


## 2026-07-31 — Admin-Passwortschutz (einfacher Login) + vollständige README

- FEATURE (Nutzerwunsch): einfacher Passwortschutz für `/admin` (ein Admin-Passwort, keine User-DB).
  - Backend (server.py): `ADMIN_PASSWORD` + `JWT_SECRET` aus `.env`; `POST /api/admin/login` (prüft Passwort via `secrets.compare_digest`, gibt 30-Tage-JWT zurück); `GET /api/admin/me`; Middleware `admin_guard` schützt ALLE `/api/admin/*` UND `/api/sync*` mit `Authorization: Bearer <token>` (401 sonst). Ausgenommen: `/admin/login`, `/admin/me`, OPTIONS. CORS-Middleware nach dem Guard hinzugefügt → CORS bleibt äußerste Schicht.
  - Frontend (App.js): axios-Default-Auth-Header aus `localStorage['mr_admin_token']`; 401-Interceptor (reload/logout, aber NICHT beim Login-Request); `AdminLogin`-Gate + `Admin`-Wrapper (prüft `/admin/me`), `AdminInner` = bisheriges Admin mit „Abmelden"-Button.
  - Verifiziert: testing_agent iter 13 — Backend 9/9 pass; Frontend Login-Gate/Dashboard/Tabs/Logout/Public-Seite ok. Fix: Falsch-Passwort-Fehlermeldung erscheint jetzt (Interceptor ignoriert `/admin/login`).
  - Passwort-Default: `mrautohaus2026` (in `/app/memory/test_credentials.md`).
- DOKU: vollständige `/app/README.md` (Architektur, Ordner, Integrationen, .env-Vorlagen, lokaler Start, DB-Restore, Admin-Bedienung, Deployment/SPA-Fallback, Troubleshooting, Endpunkte).
- DB-Export in `/app/db_backup/` (mongodump-Archiv + JSON + Anleitung; ohne `apify_keys`).

## 2026-07-31 — Bildbereinigung überarbeitet: AB-Schild sicher entfernen, KEIN Fahrzeugschaden

- ENTSCHEIDUNG (final): nur Fremd-Logos/Texte/Werbung/Kennzeichen-Werbung entfernen, Original-Hintergrund + Fahrzeug 100% unverändert. Kein Studio-Hintergrund, keine Bildgenerierung.
- ROOT CAUSE gefunden: das rote „AB/AUTOZENTRUM/BESTWIG"-Gebäudeschild ist entsättigtes Dunkelrot (S≈65); alte Rot-Erkennung verlangte S>80 → 0 Treffer → Schild überlebte komplett.
- FIX logo_clean.py `remove_dealer_signage`: JEDER Nicht-MR/Nicht-AVIA-Text im oberen Hintergrund (OCR, cy<0.52, auf glatter Wand, nicht auf Auto-Maske) + rote Logo-Region (entsättigt, dichtebasiert verbunden) → LaMa-Inpainting. AVIA bleibt (Flat-Wall-Gate + Textfilter).
- FIX logo_clean.py `wipe_plate_ad`: KEINE breite Rot-Erkennung mehr (fing rote GTI-Zierstreifen/Bremssättel → zerstörte die ganze Front). Jetzt nur OCR-Fremdtext im tiefen Kennzeichenbereich (cy>0.76), Fahrzeug-Embleme (GTI/TDI…) per Whitelist+Position ausgeschlossen, Boxen zu EINEM Rechteck vereint, harte Caps (Breite<0.32W, Höhe<0.12H, Fläche<4.5%) → sonst NICHTS entfernen (Fahrzeugschutz vor Vollständigkeit). `remove_plate_text` aus dem Pfad entfernt (redundant/riskant).
- image_processor.py: Kennzeichen-Pfad nutzt nur noch das sichere `wipe_plate_ad`. `PIPELINE_VERSION=10`.
- Verifiziert an echten Seyrek-Roh-Bildern (schwarze Golf R vor AB-Bestwig, GTI Front/Seite, Innenraum): AB-Schild sauber weg, Wand rekonstruiert, AVIA bleibt, Kennzeichen-Werbung entfernt, Innenraum unberührt, Auto in ALLEN Fällen unbeschädigt (agent/visuell getestet, Nutzer-Freigabe für 85er-Massenlauf noch offen).


## 2026-06 — Bild-Vergleich AB-Logo: getestet, NICHT zuverlässig (Doku)

- Nutzer wünschte Template-/Bildvergleich für das stilisierte rote „AB"-3D-Logo.
- Ehrlich getestet (Template aus Quellfoto extrahiert, /tmp/ab_tpl.jpg):
  * Multi-Scale kantenbasiertes Template-Matching: ex0 (gleiche Ansicht) 0.94, ABER
    Seitenansicht ex2 nur 0.25 -> versagt bei anderen Blickwinkeln.
  * ORB-Feature-Matching: 0 Merkmale (glattes, texturarmes Logo) -> unbrauchbar.
- FAZIT: Bild-Vergleich für dieses Logo unzuverlässig. Zuverlässige Entfernung = kompletter
  Hintergrund-Ersatz (Studio), der das AB-Logo bei allen normalen Außenbildern entfernt.
- Kein Bildvergleich integriert (keine falsche Sicherheit). Residual: Heckklappe-offen-Fotos
  (als "innen" klassifiziert) behalten den echten Hintergrund inkl. Gebäudeschild.

## 2026-06 — QA-Gate: Fremdmarken-Erkennung + Verify-Schleife (OCR-Recognition)

- Neues Modul `logo_clean.py`: Scan -> fremde Marken entfernen -> erneut scannen -> wiederholen
  bis sauber (max 2 Durchläufe + finaler Check). Bericht: iterations/removed/remaining/clean.
- Neues Modul `ppocr_rec.py`: vendored PP-OCRv4 RECOGNITION (ONNX, lokal, CPU). Liest echten
  Textinhalt (CTC-Decode, Zeichensatz aus ONNX-Metadaten) -> "fremd vs. MR Autohaus" zuverlässig.
  Nutzt vorhandenen Detektor `ppocr_det.detect` (jetzt mit box_thresh/unclip/limit_side Parametern).
- `ppocr_det.detect()` um aggressive Parameter erweitert; asset `ppocr_rec.onnx` (10.8MB) hinzugefügt.
- MR-Eigenmarke (MR/AUTOHAUS/GERMANY/Telefon/WhatsApp/jobcenter...) wird nie entfernt.
- Integration in `image_processor.process_image` (studio_bg-Zweig):
  * AUSSEN: Studio-Composite -> Kennzeichen-Werbung weg -> clean_until_verified(exterior:
    entfernt ALLE Nicht-MR-Texte, score>=0.6) -> MR-Logo stempeln.
  * INNEN: Original -> clean_until_verified(interior: NUR Händler-Blacklist/URL/Telefon,
    Cockpit-Text bleibt) -> MR-Logo. Rückgabe enthält clean_verified/foreign_removed/remaining.
- Startup-Warmup für OCR-Recognition. rapidocr-Paket wieder ENTFERNT (vendored) -> kein
  opencv-python-Konflikt beim Deploy; Stack bleibt headless (numpy 1.26.4, opencv-headless 4.10).
- Verifiziert an 5 Bildern + End-to-End (Touran): Aussen sauber (AB-Schild weg, "BESTWIG"
  am Kennzeichen entfernt), Innen unangetastet.
- GRENZE: Aufnahmen mit offener Heckklappe werden als "innen" klassifiziert -> echter
  Gebäude-Hintergrund bleibt; stilisierte 3D-Bausschilder werden per OCR nicht immer gelesen.

## 2026-06 — FINAL: Showroom-Hintergrund + Innenraum unangetastet

- Entscheidung (mit Nutzer bestätigt): kompletter **Hintergrund-Ersatz** statt Logo-Retusche.
- `composite_studio` = echter **Showroom** (dunkle Wand + diagonales Lichtpanel + heller
  Boden + Boden-Spiegelung + Kontaktschatten), angelehnt an Referenz-Verkäufer (Karimpour).
- `refine_alpha`: Kern-Erosion 25 / Rückwachstum 33 -> freischwebende Bodenobjekte
  (Gullideckel/Bodenreste) werden zuverlässig abgetrennt; Auto bleibt voll intakt (Spiegel/Felgen).
- **Innenraum-/Detailfotos: KOMPLETT unangetastet** (nur MR-Logo). Kein remove_bg_text mehr
  auf Innenbildern (Wunsch: Innenraum nie verändern/abschneiden).
- Studio-Modus für Seyrek (6613596d) aktiv; Karimpour bleibt (echter Showroom im Original).
- Verifiziert: weißer Golf GTI, schwarzer Golf R, Touran (Front/Seite/Heck) — sauber & professionell.
- OFFEN: Händlerlogo IM Innenraum (Sitze/Matten) entfernen -> braucht Logo-Template/OCR-Recognition.

## 2026-06 — Studio-Hintergrund-Pipeline (Freistellen + BG-Ersatz)

### Neuer Ansatz (Nutzerwunsch: professionelle mobile.de/AS24-Qualität)
Selektives Logo-Entfernen war unzuverlässig (AB-Gebäudelogo blieb stehen). Neu:
AUSSEN-Vollbild-Fahrzeuge werden freigestellt und auf einen sauberen Studio-Verlauf
(hellgrau→weiß) mit weichem Kontaktschatten gesetzt → ALLE fremden Logos/Schilder weg,
Auto bleibt pixelgenau erhalten. Innen-/Detailfotos bleiben unangetastet.

### Neue Module/Modelle (alle lokal, onnxruntime, kommerziell nutzbar)
- `car_segment.py` (NEU): ISNet-general-use (Apache-2.0, 178MB) = präzise Alpha-Matte;
  `refine_alpha` (Löcher füllen, lose Bodenreste/Gullideckel kappen, größte Komponente,
  gefederte Kante); `composite_studio` (Verlauf + Schatten); `studio_from_bgr`.
- Szenen-Klassifikator: MobileNetV2 (ImageNet, 14MB). Regel (an echten Bildern getestet,
  11/11 + Zusatzfälle korrekt): `vehicle_mass ≥ 0.55 AND coverage < 0.86` → Aussenaufnahme.
  vehicle_mass = Summe der Wahrscheinlichkeiten über NICHT-mehrdeutige Vollfahrzeug-Klassen
  (convertible/sports car/racer/grille/car wheel/cab AUSGESCHLOSSEN — feuern auf Cockpits).
- assets: `isnet-general-use.onnx`, `mobilenetv2.onnx`, `imagenet_classes.txt`.

### Integration
- `image_processor.process_image(..., studio_bg=bool)`: Studio-Zweig läuft VOR dem
  Werbe-Scanner-Block; Aussenaufnahme → composite_studio (+ optional remove_plate_text bei
  replace_plate); sonst Original + konservative remove_bg_text. MR-Logo wie gehabt gestempelt.
- `process_from_url` + alle 3 Aufrufstellen in server.py um `studio_bg` erweitert.
- Seller-Feld `studio_bg` (SellerIn/SellerUpdate/create + list); Admin-Toggle im Frontend
  (`seller-studio-bg`, `seller-studio-{id}`). Startup-Warmup für ISNet + MobileNet.
- ppocr_det.detect() akzeptiert jetzt box_thresh/unclip_ratio/limit_side/thresh (aggressiver Pass).

### Verifiziert (visuell, echte mobile.de-Quellbilder, Seyrek Touran 456382872)
- Aussen (Front/Seite/¾/Heck) → sauberer Studio-BG, AB-Gebäudelogo & Gebäude komplett weg.
- Innen (Cockpit/Sitze/Lenkrad-Nah) → Original erhalten, nur MR-Logo. Werbebild → geblockt.
- ISNet-Inferenz ~7s/Bild (CPU) — ok für Hintergrund-Job.

### OFFEN / NÄCHSTES
- Innenraum-Händlerlogo-Entfernung (Logo auf Sitzen/Matten) NICHT implementiert — braucht
  Logo-Template pro Verkäufer ODER OCR-Recognition (aktuell nur Detektion). Best-effort/Next.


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

## 2026-07-18 (2) — Stop, Multi-Apify, Einzel-Löschen, Logo-Fix

### Neue Admin-Funktionen (getestet iter 10 + 11, Frontend 100%)
- **Manuelles Stoppen**: POST /api/admin/stop + _cancel Event; Stop-Button auf Dashboard & Import-Tab. Bricht Import/Neubearbeitung sauber ab (kein Datenverlust).
- **Mehrere Apify-Konten mit Rotation**: DB-Collection apify_keys; UI (Import-Tab) zum Hinzufügen/Prüfen/Sortieren/Löschen. scrape(tokens) probiert Konten der Reihenfolge nach, wechselt bei 402 (kein Guthaben)/401/403 zum nächsten, scheitert nur wenn ALLE erschöpft. check_token() zeigt Gültigkeit/Plan/Nutzung. .env-Token wird beim Start als „Konto 1" übernommen.
- **Einzel-Auto löschen**: DELETE /api/admin/cars/{ad_id} + „Löschen"-Button pro Auto.
- Stärkere Bestätigung bei „Alle Fahrzeuge löschen" (Wort LÖSCHEN eintippen).

### Bild-Pipeline
- **Fremdes rotes Gebäude-Logo („AB"/AUTOZENTRUM BESTWIG)** wird jetzt entfernt: remove_bg_text erkennt zusätzlich satt-rote Logo-Flächen im oberen Hintergrund (abseits Auto, flach, Größen-/Flächen-Caps). Visuell verifiziert.
- **download_image**: 3 Versuche mit Backoff -> keine „Kein Bild"-Autos mehr bei kurzzeitigen Netzfehlern.
- **BUGFIX run_seller_sync**: übergibt jetzt remove_bg_text an die Bildverarbeitung (vorher fehlte es -> falsches MR-Banner + Schilder blieben beim Import).
- **SICHERHEIT**: leerer Scrape (len(cars)==0) löscht NIE mehr alle Autos des Verkäufers.

### Vorfälle/Stand
- Seyrek-Autos wurden 2× versehentlich gelöscht (1× manueller Reset, 1× „Nur Autos löschen" während Auto-Test da Playwright confirm auto-bestätigt). Wiederhergestellt per Import: aktuell ~89 Seyrek + 17 Karimpour.
- 5 Seyrek-Inserate haben nur Händler-Banner als Quelle -> keine echten Fotos (kein Katalogbild).
- Offen (Idee des Nutzers): separate 2. QA-KI. Aktuell als leichte In-Pipeline-Prüfung (Text + rotes Logo) gelöst; eigenes 2. Modell = mögliche spätere Erweiterung.

## 2026-07-21 — Fix: OpenCV DNN Crash (EAST-Modell)
- BUG: `OpenCV(4.10) layer_internals.hpp:309 (-215) inputs.size()==requiredOutputs in getMemoryShapes` — trat auf, wenn das EAST-Textmodell fehlte/defekt war (frischer Pod/Produktion; alter Download-URL lieferte einen Git-LFS-Zeiger statt der 96-MB-Datei).
- FIX ai_clean.py: EAST bringt die Pipeline NIE mehr zum Absturz. `_get_net()` + `detect_text_boxes()` fangen Lade-/Inferenzfehler ab, geben [] zurück und deaktivieren EAST für den Lauf (PP-OCR bleibt aktiv). `ensure_east_model()` validiert den Download (>1 MB, sonst verwerfen). EAST_MODEL_URL auf funktionierenden Nicht-LFS-Mirror (ZER-0-NE-Repo, per Range-Check als echte Binärdatei bestätigt) umgestellt.
- Verifiziert vom testing_agent (iter 12, 100%) unter absichtlich defektem EAST-Modell: Neubearbeitung läuft durch, Auto behält Bild, kein Crash, 0 bildlose Autos, Katalog ok.
- Hinweis: Produktion neu deployen, damit der Fix live ist (dort lädt der Pod das Modell dann korrekt bzw. degradiert sicher).

## 2026-06 (Fork) — Finale Release-Verifikation vor GitHub-Push
Alle Selbsttests + testing_agent (iter 14) grün. Kein GitHub-Push durch Agent (Nutzer: „Save to GitHub").

**Clean-Deploy-Simulation**
- DB-Restore aus `db_backup/mrautohaus_db.archive.gz` in Scratch-DB `clean_verify`: 102 Autos, 2 Verkäufer (Karimpour Autohandel + Autozentrum Bestwig), 6 Meta, 40 Logs, 0 apify_keys (Secrets bewusst nicht im Backup). Scratch-DB nach Prüfung gelöscht. (Der frühere `KeyError: 'MONGO_URL'` lag am fehlenden Env-Load → jetzt via `set -a; source backend/.env`.)
- Modell-URLs geprüft (HEAD, kein Volldownload): LaMa (HF Carve), EAST (ZER-0-NE), ISNet (rembg release), MobileNetV2 (onnx/models) → alle HTTP 200. `download_models.py` lädt im leeren Clone. Gitignored: east.pb, lama_fp32.onnx, isnet-general-use.onnx. Getrackt: 9 kleine Assets (u2netp, ppocr_det/rec, mobilenetv2, mr_logo/plate, cascade, keys).
- docker-compose.yml (mongo/backend/frontend/db-restore-init-Profil), Dockerfiles, nginx.conf (SPA `try_files … /index.html` für `/admin`) inhaltlich validiert. Docker-Runtime im Preview-Container NICHT vorhanden → echter Build/Start nur auf dem Ubuntu-Server möglich (Blocker ehrlich dokumentiert, kein Codefehler).

**Funktionstests**
- Auth (curl): Falsch-PW→401, Korrekt→JWT (147 B), `/api/admin/sellers` ohne Token 401 / mit Token 200, `/api/cars` 200, `/api/makes` sortiert.
- testing_agent iter 14 (frontend): 6/6 Szenarien PASS. Iter-13-HIGH-Bug behoben — Falsch-PW zeigt jetzt `[data-testid=admin-login-error]` „Falsches Passwort." ohne Reload. Beide Verkäufer sichtbar, Tabs ohne Auth-Fehler, Logout ok, Public-Home + Markenfilter ok, `/api/media`-Bilder HTTP 200. React-`<span> in <option>`-Warning weg.
- Bildpipeline: 38 Bilder / 19 Fahrzeuge durch die echte Pipeline (isolierter Temp-Ordner, Live-Katalog unberührt). 0 blockiert, 0 Fehler. Visuell: Gebäudeschilder (AUTOZENTRUM BESTWIG / WERKSTATT 2) via LaMa sauber entfernt, Händler-Kennzeichen → MR-Kennzeichen, MR-Logo oben rechts, Fahrzeug + Innenraum unbeschädigt (GTI-Front intakt = früherer Schaden-Bug bestätigt behoben), Karimpour Gold-Logo + www-URL entfernt. Grenze: AVIA-Totem bleibt, minimale rote Kennzeichen-Restspur möglich.
- Echter Apify-Import (limit=1, Karimpour): status=success, 14,2 s, 1 aktualisiert, 0 entfernt; cars bleibt 103 (kein Verlust); Test-Import löscht nie (server.py Z. 262 `if limit is None`).

**Offene Empfehlungen (nicht blockierend):** Rate-Limit/Brute-Force an POST /api/admin/login; App.js in Module splitten; Fahrzeugkarten als echte `<Link>` (SEO/Barrierefreiheit).
