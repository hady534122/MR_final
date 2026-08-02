# MR Autohaus Germany — Auto-Import & Admin-Portal

## Stand 2026-06 (Fork) — FINALE RELEASE-VERIFIKATION durchgeführt
Vor dem GitHub-Push wurde die Standalone-/Release-Version verifiziert (Details in CHANGELOG.md):
- ✅ DB-Restore in saubere Test-DB `clean_verify`: 102 Autos, 2 Verkäufer (Karimpour + Bestwig), 6 Meta, 40 Logs, **0 apify_keys** (keine Secrets im Backup).
- ✅ Modell-Download-URLs (LaMa/EAST/ISNet/MobileNet) alle HTTP 200 erreichbar → `download_models.py` funktioniert im leeren Clone. 3 große Modelle gitignored, 9 kleine Assets getrackt.
- ✅ docker-compose.yml + Dockerfiles + nginx.conf (SPA-Fallback `/admin`) validiert. **Docker-Runtime im Preview-Container NICHT installiert → voller `docker compose`-Build muss auf dem Ubuntu-Server erfolgen (dokumentiert in INSTALL.md).**
- ✅ Auth (curl + testing_agent iter 14): Falsch-PW→401 mit sichtbarer Fehlermeldung (iter-13-Bug behoben), Korrekt→Token, `/api/admin/*` & `/api/sync*` ohne Token 401 / mit Token 200, Public offen.
- ✅ Bildpipeline-Qualität: 38 repräsentative Bilder aus 19 Fahrzeugen (Front/Heck/Innen, div. Perspektiven) verarbeitet — 0 blockiert, 0 Fehler. Visuell verifiziert: AUTOZENTRUM-BESTWIG-Gebäudeschild + WERKSTATT-Text sauber via LaMa entfernt, Händler-Kennzeichen durch MR-Kennzeichen ersetzt, MR-Logo oben rechts, **Fahrzeug/Innenraum unbeschädigt (GTI-Front-Bug behoben)**, Karimpour-Gold-Logo+URL entfernt. Grenze: AVIA-Totem (Fremdmarke) bleibt, gelegentlich minimale rote Kennzeichen-Restspur.
- ✅ Echter Apify-Test-Import (limit=1, Karimpour): success in 14,2 s, kein Datenverlust (103 Autos konstant), Auto auf pipeline_version=11 neu bearbeitet.
- ⚠️ Empfehlungen vor Public-GitHub (nicht blockierend): Brute-Force-/Rate-Limit an `/api/admin/login`; App.js (1052 Zeilen) in Module aufteilen.
- **GitHub-Push:** vom Agent NICHT durchgeführt — Nutzer über „Save to GitHub" ausführen.

## Stand 2026-07-31
- ✅ Marken-Filter (öffentlich): Dropdown „Alle Marken" auf der Fahrzeugseite. Backend `GET /api/makes` + `GET /api/cars?make=`; Marke aus Titel abgeleitet (`apify_scraper.extract_make`, z. B. Volkswagen->VW, Mercedes-Benz->Mercedes), 102 Bestandsautos migriert.
- ✅ Admin-Login (einfacher Passwortschutz, `ADMIN_PASSWORD`, JWT) — backend-erzwungen für alle `/api/admin/*` + `/api/sync*`. Frontend-Gate + Logout. (getestet iter 13)
- ✅ Bildbereinigung v10: AB/AUTOZENTRUM/BESTWIG-Schilder + Kennzeichen-Werbung sicher entfernen, Fahrzeug/Hintergrund unverändert, AVIA bleibt, Innenraum unberührt. Kein Studio-BG. `PIPELINE_VERSION=10`.
- ✅ Vollständige `/app/README.md` (Setup/Deploy/Troubleshooting) + DB-Export in `/app/db_backup/`.
- Offen: Nutzer-Freigabe für 85er-Massen-Neubearbeitung; Hersteller-/Markenfilter (P1); optional Innenraum-Fußmatte / „BANK 11"-Heckwerbung entfernen.
- Hinweis Produktion: Login-Feature erfordert Redeploy; bei Self-Hosting SPA-Fallback (nginx `try_files … /index.html`) für `/admin`.


## Problem Statement
Website/Programm, das Autos automatisch von der mobile.de-Händlerseite
https://home.mobile.de/KARIMPOURAUTOHANDEL holt: neue Fahrzeuge hinzufügen, verkaufte
löschen, mit allen Infos & Bildern. Bilder komplett bearbeitet: fremde Logos/Texte +
Kennzeichen entfernt, nur MR-Logo (oben rechts). Vollständiges professionelles Admin-Portal
mit Live-Import, Logs/Verlauf, Preis-Aufschlag (z. B. +20 %). Open-Source/kostenlos. Wird
mehrtausendfach verkauft → muss top & professionell sein.

## Architektur
- **Backend** FastAPI + MongoDB + APScheduler (Cron 10/15/21 Europe/Berlin)
- **Scraper** Playwright (echter Chromium + Xvfb via pyvirtualdisplay + stealth) umgeht Akamai-Bot-Schutz
  auf home.mobile.de. Parser: BeautifulSoup. Browser in /app/.pw-browsers (persistent).
- **Bildbearbeitung — KI (Open-Source, kostenlos)** ai_clean.py:
  - **EAST** Deep-Learning-Texterkennung (OpenCV DNN, east.pb) findet fremde Texte/„www."/Kennzeichen-Werbung
  - **Inpainting** (cv2.inpaint TELEA) entfernt sie sauber OHNE schwarze Balken (Hintergrund/Wand bleibt natürlich)
  - Feste Inpaint-Zonen oben-links (fremdes Grafik-Logo/Pferd) + oben-mitte (www-Wasserzeichen)
  - Kennzeichen zusätzlich via Haar-Cascade + EU-Blau-Streifen
  - MR-Logo (kreisförmig) oben rechts, dezent
  - **[NEU 2026-06] Studio-Hintergrund-Modus (car_segment.py)**: pro Verkäufer via Feld
    `studio_bg`. Aussen-Vollbild-Fahrzeuge (MobileNetV2-Klassifikator: vehicle_mass≥0.55 &
    coverage<0.86) werden per ISNet freigestellt und auf sauberen Studio-Verlauf + Schatten
    gesetzt → ALLE fremden Logos/Gebäudeschilder garantiert weg. Innen-/Detailfotos werden
    erkannt und NICHT freigestellt (Original bleibt, nur MR-Logo). Werbebilder weiter geblockt.
    Modelle lokal: isnet-general-use.onnx (Apache), mobilenetv2.onnx. Admin-Toggle vorhanden.
    OFFEN: Händlerlogo-Entfernung IM Innenraum (Sitze/Matten) — braucht Logo-Template/OCR-Recognition.
- **Frontend** React (Schwarz/Gold, Oswald/Barlow Fonts)

## Implementiert (Stand: Juni 2026)
- Auto-Scraping 20 Fahrzeuge (Titel, Preis, EZ, km, kW/PS, Kraftstoff, Zustandsflags, NEU-Badge, Bild)
- Auto-Sync 3×/Tag + manuell; neue hinzufügen / verkaufte löschen
- Bildbearbeitung: Fremd-Branding abgedeckt + MR-Logo + Kennzeichen-Blur
- Preis-Aufschlag global (%) + Rundung + Preis-Override pro Fahrzeug
- Admin-Portal: Dashboard, Fahrzeuge (Preis/Ausblenden), Import (Live-Fortschritt + Live-Log),
  Verlauf (alle Import-Läufe mit Events), Einstellungen (Aufschlag)
- Öffentliche Seite: Hero, Fahrzeug-Grid, Filter (Kraftstoff/Sortierung), Detailseite, WhatsApp/Anruf

## Bekannte Grenzen / Backlog
- **Nur 1 Bild pro Fahrzeug** (Händlerseite liefert nur Thumbnail; Detailseiten suchen.mobile.de
  sind stärker bot-geschützt). P1: vollständige Foto-Galerie über Detailseiten/Proxy.
- Logo-Erkennung ist zonenbasiert (oberer Balken), keine generische ML-Logo-Erkennung.
- Kein Auth am Admin-Portal (P1: Login hinzufügen).

## API
- GET /api/cars, /api/cars/{ad_id}, /api/dealer
- GET/PUT /api/admin/settings (markup_percent, round_to)
- GET /api/admin/cars, PATCH /api/admin/cars/{ad_id} (price_override, hidden)
- GET /api/admin/logs, /api/admin/progress
- GET /api/sync/status, POST /api/sync

## Update (Apify + KI-Regeln + Galerie)
- **Scraper: Apify** (apify_scraper.py, Actor 3x1t/mobile-de-scraper-ppr) statt Playwright.
  Liefert ALLE Bilder pro Fahrzeug + volle Attribute. Token/Actor/SellerURL in .env.
  Voll-Import: 18 Fahrzeuge × 10 Bilder (MAX_IMAGES_PER_CAR).
- **KI-Regeln (ai_clean.py) gegen Fehler/Schlieren:**
  1. Text-Inpainting NUR im oberen Marken-Band (top 27%) — nie mitten im Auto/Rad/Innenraum.
  2. Zusätzliche Kennzeichen-Zone (unten-mittig, nur kleiner Text) inkl. 2×-Upscale-Pass für Halter-Werbetext.
  3. Kennzeichen verpixeln nur klein & plausibel; große Boxen (Fehltreffer) werden verworfen.
  4. Feste Inpaint-Zonen: oben-links (Fremd-Grafiklogo) + oben-mitte (www).
- **Frontend Detailseite:** Galerie (Hauptbild + Thumbnails) + technische Daten-Tabelle (attributes, DE-Labels).
- Getestet: iteration_2.json 10/10 Backend + alle Frontend-Flows.

## Bekannte Grenze
- Winziger, kontrastarmer Werbetext auf dem Kennzeichenhalter (v. a. Heckbilder) wird von freier KI
  (EAST) nicht immer erkannt. Dominante Fremd-Branding-Zone wird zuverlässig entfernt.
  Empfehlung P1: manuelles Retusche-Tool im Admin (Box ziehen -> inpainten) für perfekte Edge-Cases.

## Update 2 (Multi-Verkäufer, Scanner, SMTP, alle Bilder)
- **Alle Bilder pro Fahrzeug** (Cap entfernt, bis 40). 1-Auto-Test lieferte 20 Bilder.
- **Bild-Scanner** (ai_clean.scan_image): blockiert Werbe-/Grafikbilder automatisch
  (Textfläche>=9% ODER >=6% & >=25 Boxen ODER Footer+3 Drittel). Verifiziert an echtem
  Banner (Fläche 0.113 -> block) vs Cockpit(0.023)/Außen(0.036) -> kein Block.
  Manuelles Sperren/Freigeben einzelner Bilder im Admin (PATCH /api/admin/cars/{id}/images/{idx}).
- **Multi-Verkäufer** (Collection sellers): hinzufügen per mobile.de-URL (sid via Playwright
  aufgelöst), pro Verkäufer Aufschlag, Test-Import (1/3/5) & Voll-Import, Löschen.
- **SMTP** (meta._id=smtp) im Admin konfigurierbar + Test-Mail; **Benachrichtigung nach jedem
  Import** (notifier.build_import_html) mit Fahrzeugliste (neu/aktual./entfernt, Bilder, gesperrt,
  Kennzeichen). Log unter notifications.
- **Reset**: POST /api/admin/reset + Button "Alle Fahrzeuge löschen".
- Scheduler: run_all_sellers 10/15/21.

## Update 3 (P0-Fix: Import-Absturz durch Hot-Reload) — Juli 2026
- **Ursache:** Bilder wurden nach `/app/backend/media/cars` gespeichert. Uvicorn läuft mit
  `--reload` und Verzeichnis `/app/backend` → jeder Bild-Schreibvorgang löste einen
  Server-Neustart aus und brach den laufenden Import mitten in der Verarbeitung ab.
- **Fix:** Medien-Verzeichnis aus dem Reload-Ordner verschoben nach `/app/media/cars`.
  - `image_processor.py`: `MEDIA_DIR = Path(os.environ.get("MEDIA_DIR", "/app/media/cars"))`
  - `server.py`: `MEDIA_ROOT = Path(os.environ.get("MEDIA_ROOT", "/app/media"))` (StaticFiles-Mount `/api/media`)
  - Vorhandene 11 Bilder migriert; `/app/backend/media` entfernt.
- **Verifiziert (Backend-curl + Screenshot):** Test-Import (1 Auto) lief komplett durch,
  Uvicorn-PID blieb konstant (KEIN Reload-Loop), 20 Bilder verarbeitet & über `/api/media`
  ausgeliefert (HTTP 200). Öffentliche Galerie zeigt Fahrzeug korrekt.

## Update 4 (KI fasst das Auto nicht mehr an) — Juli 2026
- **Problem:** KI beschädigte das Fahrzeug (Innenraum/Karosserie verschmiert), weil blinde feste
  Inpaint-Zonen + aggressive Kennzeichen-/Text-Logik unabhängig vom Inhalt angewandt wurden.
- **Neue Regel — Inpainting NUR bei glatter Wand UND vorhandenem Fremd-Branding:**
  - `image_processor._zone_is_flat()` (Canny-Kantenanteil < 0.10) → nur glatte Studio-Wand.
  - `image_processor._has_foreign_branding()` (goldener HSV-Anteil > 0.4%) → nur wenn das goldene
    Fremd-Logo/Slogan wirklich in der Zone ist. Beide Gates müssen erfüllt sein.
  - Feste Blind-Zonen entfernt; `ai_clean.ai_clean()` inpaintet nur schmalen oberen Rand,
    kleine Text-Höhen; Kennzeichen-Zonen-Inpaint & 2×-Upscale-Pass entfernt.
  - `_detect_plates()` nur noch EU-Blau-Streifen (Haar-Cascade entfernt → keine Fehltreffer an Rad/Grill).
  - Verifiziert an Exterieur (Branding entfernt, Auto unberührt) + Innenraum (komplett unangetastet).
- **Neu:** `POST /api/admin/reprocess` + Admin-Button „Bilder neu bearbeiten (KI)" — bearbeitet alle
  vorhandenen Autos aus gespeicherten Quell-URLs neu, OHNE Apify-Abruf. `pipeline_version` erzwingt
  außerdem Neuverarbeitung beim nächsten Import.
- Getestet: iteration_4.json — Reprocess-Flow + Bild-Anzeige 100%.

## Update 5 (Fehlendes Auto — Schadensfahrzeug-Filter) — Juli 2026
- **Ursache gefunden:** Ein Auto fehlte (16 statt 17), weil die Such-URL den Filter `dam=false`
  enthielt → schloss Schadens-/Unfallfahrzeuge aus. Konkret fehlte „Jaguar F-Pace … *Motorschaden*".
- **Fix:** `scraper.build_search_url()` ohne `dam`-Filter → holt ALLE Inserate (jeder Zustand).
  `server.run_seller_sync` baut die Such-URL jetzt bei jedem Import frisch (ignoriert alte gespeicherte URL).
- **Verifiziert:** Apify-Zählprüfung liefert 17 (inkl. Jaguar); Voll-Import Preview = 17 Fahrzeuge,
  Jaguar-Bilder sauber bearbeitet.

## Update 6 (Zeitplan konfigurierbar + Verkäufer-URL-Erkennung) — Juli 2026
- **Feature — Auto-Import-Zeiten im Admin änderbar:** meta `_id="schedule"` {hours:[…], minute}.
  `GET/PUT /api/admin/schedule` (Dedupe+Sortierung, leere Liste → 400). `apply_schedule()` setzt die
  APScheduler-Cron-Jobs live neu; Startup liest die Zeiten aus der DB. Admin → Einstellungen: Zeit-Chips
  hinzufügen/entfernen + Minute; Dashboard zeigt Zeiten dynamisch.
- **Bugfix — „Verkäufer-URL wird nicht erkannt":** `scraper.resolve_sid` suchte nur `sid=`. Moderne
  mobile.de-Händlerseiten liefern die ID als `customerId` (= dieselbe Nummer). Jetzt erkannt:
  `sid|customerId|dealerId|sellerId` in der URL, reine Zahl, sowie `customerId` aus dem Seiten-HTML
  (Playwright). Verifiziert: customerId-URL, sid-URL, Zahl, home.mobile.de → alle liefern die ID.
- Getestet: iteration_5.json — Backend 6/6, Frontend 100%.

## Update 7 (Werbkennzeichen-Ersatz pro Verkäufer) — Juli 2026
- **Feature:** Neuer Verkäufer „Khorand Motors" hat Werbkennzeichen (Fremd-Schild „…khorand-motors.de")
  auf den Autos. Pipeline erkennt das Kennzeichen (EAST-Textcluster im unteren Bereich + Upscale-Pass,
  Union-Find-Clustering) und überdeckt es mit dem MR-Autohaus-Schild (`assets/mr_plate.png`, KI-generiert).
- **Per-Verkäufer-Schalter `replace_plate`** (SellerIn default True → neue Verkäufer automatisch an;
  Karimpour bleibt False = EU-Kennzeichen weichzeichnen). UI: Checkbox im Formular + pro Verkäufer.
  `PIPELINE_VERSION=3` erzwingt Neuverarbeitung.
- Verifiziert: iteration_6.json (Flow 100%), Overlay-Qualität manuell an Front-/Heck-Bildern geprüft.
- **Offen/Hinweis:** Das Beachflag-Branding an der Wand (blau, kein Gold) wird NICHT entfernt (anderer Stil
  als Karimpour-Gold-Gate). Bei Bedarf separat lösen.

## Update 8 (Produktions-Import-Absturz — OOM-Fix) — Juli 2026
- **Diagnose (über öffentliche Live-API + /api/admin/progress):** Live-Import startete, Apify lieferte
  17 Fahrzeuge, danach Absturz bei Auto 1 → Phase sprang auf „Bereit" (=Startup) → **Pod-Neustart**.
  Ursache: Bildverarbeitung lief mit **6 parallelen Threads**, jeder mit eigener EAST-DNN-Kopie →
  Speicher überschritt das kleinere RAM-Limit der Produktion → **OOM-Kill**.
- **Fix (env-steuerbar, kein Deploy-Config-Zwang):**
  - `_img_executor` Worker: `IMG_WORKERS` default **2** (statt 6) → ~2 EAST-Kopien statt 6.
  - `cv2.setNumThreads(CV2_THREADS default 1)` → weniger CPU-Spitzen/Liveness-Neustarts.
  - `sellers_map()` mit `.limit(500)` (Deployment-Warnung).
- Es ist NICHT die Code-Weiterleitung/Routing (Apify + Bild-Speichern funktionieren live).
- Verifiziert: iteration_7.json — Reprocess (17/17) bei 2 Workern in ~2,5 Min, kein Regressionsfehler.
  Endgültige OOM-Bestätigung erst nach Redeploy in Produktion.

## Update 9 (ECHTE Ursache Produktions-Import: fehlendes east.pb) — Juli 2026
- **Diagnose (Deployment-Logs + Git-Check):** `backend/assets/east.pb` (96 MB EAST-Modell) ist in
  `.gitignore` (Zeile 84) → NICHT in Git → in der Produktion NICHT vorhanden. `cv2.dnn.readNet`
  lädt ein leeres/fehlendes Modell → Absturz beim ersten Bild → Pod-Neustart → Import stirbt bei Auto 1.
  (Preview hat die 96 MB lokal, deshalb lief es dort.) Das war die eigentliche Ursache — NICHT OOM/Routing.
- **Fix:** `ai_clean.ensure_east_model()` lädt das Modell automatisch herunter, falls es fehlt
  (`EAST_MODEL_URL`, Standard = oyyd GitHub-Raw, exakt gleiche 96662756 Bytes), mit `/tmp`-Fallback,
  falls `assets/` nicht beschreibbar. `_get_net()` ruft es vor `readNet`; Startup wärmt es im Daemon-Thread.
- Zusätzlich beibehalten: `IMG_WORKERS=2` + `cv2.setNumThreads(1)` (Speicher/CPU-Schonung).
- Verifiziert: Download standalone (96662756 Bytes, readNet OK); Reprocess 17/17 (iteration_8.json, 100%).
  Endgültige Bestätigung nach Redeploy (erster Import lädt das Modell einmalig ~20–30 s nach).

## Update 10 (Apify-Guthaben 402 + neuer Token) — Juli 2026
- **Symptom:** Import ging nicht mehr (Preview & Live), Katalog leer, „Link kaputt".
- **Ursache:** Apify-Konto ohne Guthaben → `402 Payment Required` (der ppr-Actor rechnet pro Ergebnis ab).
  Preview-Pod war zudem über die Zeit neu erstellt → ephemere Daten/Medien weg → 0 Autos.
  App/Frontend waren NIE defekt — nur leer.
- **Fix:** Neuer Apify-Token in `backend/.env` (`APIFY_TOKEN`) eingetragen. Zusätzlich klare Fehlermeldung
  bei 402/401/403 in `apify_scraper.scrape()` (statt Roh-Traceback).
- **Verifiziert:** Voll-Import Preview = 17 Fahrzeuge, alle Bilder HTTP 200.
- **Live:** Der neue Token liegt in `.env` → wird beim nächsten **Redeploy** live. Danach Voll-Import starten.

## Offene Punkte (P2, noch nicht angegangen)
- Verkäufer-Fahrzeuganzahl: Apify liefert aktuell 18 für sid 35340088 (Nutzer nennt 19).
  Vermutlich 1 Inserat anderer Fahrzeugklasse/reserviert. Bei konkreter fehlender Anzeige
  gezielt nachziehbar (Apify-Filter/vc-Parameter).
- Testing-Agent für diese große Iteration NICHT gelaufen (Voll-Import kostet Apify-Credits &
  ~20 Min). Kernflows manuell verifiziert (Test-Import 20 Bilder, alle Admin-Endpunkte, Scanner-Logik).

## Update 11 (Open-Source-KI: Gebäudeschilder entfernen + manuelles Retusche-Tool) — Juni 2026
- **Ziel:** Autos vor Gebäuden mit großen Fremd-Leuchtschriften (z. B. „AUTOZENTRUM BESTWIG",
  Seyrek Autohaus) — Schilder/Logos komplett & professionell entfernen. Nutzerwahl: **Option D**
  (automatische KI-Erkennung + manuelles Retusche-Tool). 100 % Open-Source/on-device, KEIN PyTorch.
- **Neue KI-Bausteine (ai_clean.py):**
  - **LaMa (lama_fp32.onnx, 199 MB) via onnxruntime** — hochwertiges Inpainting (rekonstruiert Fassade/
    Himmel nahtlos, keine schwarzen Balken/Schlieren). WICHTIGER FIX: Modell gibt **0–255** aus (nicht
    0–1); regionsweise (Crop→512→zurück) je zusammenhängender Maskenregion → volle Auflösung bleibt.
    Auto-Download bei fehlendem Modell (`LAMA_MODEL_URL`, HF Carve/LaMa-ONNX, exakt 208.044.816 Bytes),
    Startup-Warmup im Daemon-Thread (wie EAST). Eine geteilte, thread-sichere Session (Speicher niedrig).
  - **PP-OCRv4-Texterkennung (DBNet) — vendored** (`ppocr_det.py` + `assets/ppocr_det.onnx`, 4.6 MB, in
    Git). Deutlich bessere Schild-/Logo-Erkennung als EAST. Läuft rein über onnxruntime + opencv-headless
    + pyclipper + shapely. Das `rapidocr-onnxruntime`-Paket + volles `opencv-python` wurden bewusst wieder
    ENTFERNT (rapidocr zog volles opencv mit libGL-Abhängigkeit → Produktions-Risiko).
- **Auto-Hintergrund-Schild-Entfernung (`remove_bg_text`, pro Verkäufer):** PP-OCR erkennt Text →
  nur GROSSE Cluster (Breite ≥ 13 % ODER Höhe ≥ 8 %) im OBEREN Bildbereich (cy < 0.5) auf GLATTEM
  Hintergrund (Ring-Kantendichte < 0.13) werden via LaMa entfernt. KONSERVATIV: schützt Innenraum-
  Cockpits/Karosserie zu 100 % (kleiner/unruhiger Text bleibt unangetastet). Läuft ZUERST auf dem
  Originalbild (vor der ai_clean-Top-Band-Retusche) — beste OCR-Qualität. Seyrek Autohaus = an.
  Karimpour = aus (Studio-Bilder, Gold-Gate weiterhin aktiv, unverändert).
- **Manuelles Retusche-Tool (alle Verkäufer):** Admin → Fahrzeuge → „Bilder" → Button „Retusche" pro
  Bild → Modal: Rechtecke über störende Schilder/Logos ziehen → „Entfernen" → LaMa entfernt sie sauber.
  Endpunkt `POST /api/admin/cars/{ad_id}/images/{idx}/retouch` {boxes:[[x,y,w,h] normalisiert]}.
  Cache-Buster `?v=<rev>` (`_media_v`) zeigt sofort das neue Bild.
- **Sonstiges:** `PIPELINE_VERSION=4` (erzwingt Neuverarbeitung beim nächsten Import/Reprocess).
  requirements.txt ergänzt: onnxruntime, pyclipper, shapely (onnxruntime fehlte zuvor → Prod-Risiko behoben).
- **Getestet:** iteration_9.json — Backend 7/7 (Retusche-Endpunkt + Validierung 400/404, remove_bg_text
  persistiert), Frontend 100 % (Modal, Box-Zeichnen, Anwenden, Undo/Clear, Verkäufer-Toggles). Qualität
  manuell verifiziert: Bestwig-Schild komplett entfernt, 4 Innenraum-Bilder unangetastet.
- **HINWEIS für Nutzer:** Bestehende Seyrek-Bilder tragen noch die ALTE Bearbeitung → einmal
  „Bilder neu bearbeiten (KI)" im Dashboard klicken (Seyrek-Außenbilder ~10–30 s/Bild wg. LaMa).
- **Grenze/Backlog:** Kleine/entfernte Schilder (z. B. „AVIA"-Totem, „WERKSTATT") werden vom Auto-Pfad
  bewusst NICHT erfasst (Sicherheit vor Vollständigkeit) → per Retusche-Tool entfernbar. Erster
  LaMa-Aufruf lädt das Modell (~20–40 s), danach ~5–15 s/Bild.

## Update 12 (Innen/Außen-Erkennung + u²-Net-Auto-Freistellung + Kennzeichen sauber entfernen) — Juni 2026
- **Nutzer-Feedback:** (1) Kennzeichen NICHT ersetzen, sondern **sauber entfernen** (keine fremden Logos).
  (2) Gebäudeschilder waren noch sichtbar / Auto wurde beschädigt (schwarzer Schmierer auf Haube durch
  Schild-Spiegelung). (3) **Innenraum-Fotos: NICHTS bearbeiten — nur MR-Logo drauf.**
- **Neue Logik (ai_clean.py + image_processor.py):**
  - **u²-Net-Freistellung** (`assets/u2netp.onnx`, 4.4 MB, in Git, on-device): erkennt das Auto als
    Vordergrund. Es wird NUR Text entfernt, der (a) NICHT auf dem Auto liegt UND (b) auf glattem
    Hintergrund sitzt → Karosserie, Haubenspiegelungen, Cockpit & eigenes Kennzeichen bleiben unberührt.
    `remove_bg_text` komplett neu (car_mask + Overlap + Flatness statt Größen-/Top-Band-Heuristik).
  - **Innen/Außen-Klassifizierung** `is_interior(bgr)`: dark_frac (Anteil sehr dunkler Pixel V<45) ≥ 0.16
    → Innenraum. Getrennt sauber: Außen ≤0.13, Innen ≥0.17. Innenraum → NICHTS außer Logo.
  - **Kennzeichen:** `remove_plate_text(bgr)` entfernt fremde Beschriftung im Kennzeichenbereich
    (unteres Mittelfeld) via LaMa — KEIN Ersatz-Kennzeichen mehr (statt `_overlay_mr_plate`).
    Nur für `remove_bg_text`-Verkäufer; Karimpour-Studio-Pipeline unverändert.
  - `PIPELINE_VERSION=5`. Seyrek (3 Autos, 51 Bilder) neu bearbeitet & verifiziert.
- **Ergebnis (verifiziert an echten Seyrek-Bildern):** Innenräume 100 % unangetastet + Logo; große
  Gebäudeschilder von Wänden entfernt (Auto unberührt); Werbe-Kennzeichen fast sauber weg.
- **Bekannte Grenzen (per Retusche-Tool lösbar):** (a) Spiegelungen von Schildern auf glänzender
  Haube/Scheibe bleiben (liegen AUF dem Auto — Entfernen würde den Lack beschädigen). (b) weit entfernte
  kleine Schilder (AVIA-Totem) bleiben teils. (c) minimale rote Restspuren am Kennzeichen möglich.
- **Perf:** Außenbild ~20–34 s (u²-Net + PP-OCR + mehrere LaMa-Regionen), Innenbild ~1 s.

---
## Update 2026-07-18 (Fork)
- Siehe **CHANGELOG.md** für Details. PIPELINE_VERSION=9.
- Behoben: KI zerstörte Fahrzeugfront/Boden (remove_plate_text riesiger Block) → jetzt sichere
  Cluster-Erkennung; Front- (2-zeilig) + Heck-Kennzeichen werden sauber gewischt; is_interior-Gate
  entfernt; orange mobile.de-Werbebilder geblockt; kein falsches MR-Banner mehr.
- NEU Admin-Steuerung: KI-Neubearbeitung pro Auto & pro Verkäufer, „Nur Autos löschen" pro Verkäufer,
  Verkäufer-Filter in Fahrzeug-Liste. Backend-Endpunkte live getestet, Frontend kompiliert.
- Offen: 4 Seyrek-Autos ohne echte Fotos (nur Banner) → Reimport nötig. Scheduler macht Voll-Import
  (alle 91 Seyrek). Produktion muss neu deployt werden, damit Fixes live sind.
