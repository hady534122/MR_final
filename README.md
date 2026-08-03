# MR Autohaus Germany — Auto-Import & Admin-Portal

Web-App, die Fahrzeugangebote von **mobile.de**-Händlerseiten automatisch über **Apify**
importiert, die Bilder mit lokaler KI von **fremden Logos/Schildern/Werbung** bereinigt
(ohne das Fahrzeug oder den Hintergrund zu verändern) und auf einer öffentlichen Seite +
Admin-Portal ausspielt.

---

## 1. Architektur (Überblick)

```
Browser ──► React-Frontend (Port 3000)
                │  ruft REACT_APP_BACKEND_URL/api/... auf
                ▼
          FastAPI-Backend (Port 8001)  ──►  MongoDB (Fahrzeuge, Verkäufer, Einstellungen)
                │                        └►  /app/media/cars  (bearbeitete Bilder als Dateien)
                ├─ Apify  (mobile.de-Scraping)
                └─ Lokale KI (ONNX): Bildbereinigung (kein PyTorch, keine Cloud)
```

- **Frontend:** React (Single-File-App in `frontend/src/App.js`) — öffentliche Seite (`/`,
  `/fahrzeug/:id`) + Admin-Portal (`/admin`, passwortgeschützt).
- **Backend:** FastAPI (`backend/server.py`). Alle API-Routen unter Präfix **`/api`**.
- **Datenbank:** MongoDB. Collections: `cars`, `sellers`, `apify_keys`, `sync_logs`,
  `notifications`, `meta` (settings/schedule/smtp/dealer).
- **Bilder:** liegen als Dateien in **`/app/media/cars/`** (NICHT in der DB — die DB
  speichert nur den Pfad). Ausgeliefert über `GET /api/media/...`.
- **Scheduler:** automatischer Import täglich 10/15/21 Uhr (Europe/Berlin), im Admin änderbar.

---

## 2. Ordnerstruktur (wichtigste Dateien)

```
/app
├── backend
│   ├── server.py            ← FastAPI: alle Endpunkte, Import-Logik, Scheduler, Admin-Login
│   ├── apify_scraper.py      ← Apify-Aufruf (mobile.de-Scraping, Multi-Token-Rotation)
│   ├── scraper.py            ← sid/URL-Auflösung (Playwright) + Such-URL-Bau
│   ├── image_processor.py    ← Bild-Pipeline (Download → Bereinigung → MR-Logo → speichern)
│   ├── ai_clean.py           ← KI: LaMa-Inpainting, u²-Net-Fahrzeugmaske, PP-OCR, EAST
│   ├── logo_clean.py         ← Fremd-Händler-Schild-Erkennung + Kennzeichen-Werbung entfernen
│   ├── car_segment.py        ← (optionaler Studio-Modus, standardmäßig AUS)
│   ├── ppocr_det.py / ppocr_rec.py ← lokale Texterkennung/-lesung (ONNX)
│   ├── notifier.py           ← E-Mail-Benachrichtigung nach Import (SMTP)
│   ├── assets/               ← ONNX-Modelle + MR-Logo (mr_logo.png)
│   ├── requirements.txt
│   └── .env                  ← MUSS selbst angelegt werden (siehe unten)
├── frontend
│   ├── src/App.js            ← komplette React-App (öffentlich + Admin, 1 Datei)
│   ├── src/App.css, index.css
│   ├── package.json
│   └── .env                  ← MUSS selbst angelegt werden (siehe unten)
├── media/cars/               ← bearbeitete Fahrzeugbilder (Dateien)
└── db_backup/                ← DB-Export + Wiederherstellungs-Anleitung
```

---

## 3. Integrationen

| Integration | Zweck | Konfiguration |
|---|---|---|
| **Apify (mobile.de)** | mobile.de-Händlerangebote scrapen | Token im Admin (Collection `apify_keys`) ODER `backend/.env` → `APIFY_TOKEN`. Actor: `3x1t~mobile-de-scraper-ppr` |
| **Apify (Kleinanzeigen)** | kleinanzeigen.de Verkäufer-/Store-Profile scrapen | Gleiche Apify-Tokens. Actor: `beatanalytics~kleinanzeigen-seller-scraper` (`KLEINANZEIGEN_ACTOR`). Beim Verkäufer-Anlegen Plattform „Kleinanzeigen" wählen + Profil-URL mit `userId=…` oder Store-URL `/pro/NAME` |
| **MongoDB** | Datenspeicher | `backend/.env` → `MONGO_URL`, `DB_NAME` |
| **Lokale ONNX-KI** | Bildbereinigung, komplett on-device | Modelle in `backend/assets/`; große Modelle (EAST ~96 MB, LaMa ~199 MB) werden beim ersten Start automatisch heruntergeladen |
| **Optional: GPU/Torch** | Beschleunigung + YOLO-Kennzeichen | Nur Server mit NVIDIA-GPU: `requirements-gpu.txt` (onnxruntime-gpu, optional ultralytics) + `YOLO_PLATE_MODEL`. Ohne GPU läuft alles per CPU/ONNX weiter |
| **SMTP (optional)** | E-Mail nach jedem Import | Im Admin → E-Mail konfigurierbar |

> Es werden KEINE kostenpflichtigen Cloud-Bild-APIs verwendet. Alle Bild-KI läuft lokal.
>
> **Bildbereinigung (inhaltsbasiert):** Entfernt automatisch Kennzeichen, Händlerlogos,
> Fußmatten-Logos/-Texte, Werbung, Telefonnummern, QR-Codes, Wasserzeichen und Schriftzüge
> per Multi-Scale-OCR + LaMa-Inpainting. Das Fahrzeug (Karosserie, Sitze, Armaturen, Lenkrad,
> Konsole, Türen, Teppich, Bedienelemente, Modell-Schriftzüge) bleibt unverändert. Findet ein
> Bild im ersten Durchlauf nichts, laufen automatisch Fallback-/Multi-Scale-Durchläufe.

---

## 3a. Eigenständige Version (Produktivserver) — WICHTIG

Dieses Repository **IST** exakt der Code, der die Review/Preview erzeugt — es gibt KEINE
vereinfachte Parallelversion. Was nach einem frischen `git clone` „fehlt", sind ausschließlich:

1. **Daten (Verkäufer + Fahrzeuge)** — liegen in der **MongoDB**, nicht im Code.
   → aus `db_backup/` wiederherstellen (siehe Abschnitt 7). Dort sind **beide Verkäufer** enthalten.
2. **Die `.env`-Dateien** — sind git-ignoriert (Secrets). → selbst anlegen (Abschnitt 5).
3. **Die großen KI-Modelle** (`lama_fp32.onnx` ~199 MB, `east.pb` ~96 MB, `isnet` ~171 MB) —
   zu groß für Git, werden automatisch von öffentlichen URLs geladen (oder vorab per
   `python download_models.py`). Die kleineren Modelle (u²-Net, PP-OCR, MobileNet, MR-Logo)
   sind im Git enthalten.

**Keine Cloud-/Plattform-Abhängigkeiten:** `requirements.txt` enthält keine
proprietären Pakete. Die App installiert sich mit reinem
`python -m venv venv && pip install -r requirements.txt` auf jedem normalen Linux-Server.
`numpy` ist bewusst auf `1.26.4` gepinnt (numpy 2.x bricht `opencv-python-headless`).

---

## 4. Voraussetzungen

- **Python 3.11+**
- **Node.js 18+** und **Yarn**
- **MongoDB 5+** (lokal installiert oder MongoDB Atlas / Cloud)
- Für das Hinzufügen neuer Verkäufer per URL wird **Playwright/Chromium** genutzt:
  `python -m playwright install chromium`
- ~1 GB freier Speicher für die automatisch geladenen KI-Modelle.

---

## 5. Umgebungsvariablen (.env) — MÜSSEN selbst angelegt werden

Diese Dateien stehen in `.gitignore` und sind daher **nicht** im Download enthalten.

### `backend/.env`
```
MONGO_URL="mongodb://localhost:27017"
DB_NAME="test_database"
CORS_ORIGINS="*"
PLAYWRIGHT_BROWSERS_PATH="/app/.pw-browsers"
APIFY_TOKEN="HIER_DEIN_APIFY_TOKEN"
APIFY_ACTOR="3x1t~mobile-de-scraper-ppr"
APIFY_MAX_ITEMS="500"
MAX_IMAGES_PER_CAR="40"
ADMIN_PASSWORD="dein-sicheres-passwort-hier-setzen"
JWT_SECRET="ein-langes-zufaelliges-geheimnis-min-32-zeichen"
```
- **APIFY_TOKEN**: dein persönlicher Apify-Token (apify.com → Settings → Integrations → API token).
  Alternativ kannst du Tokens auch im Admin unter „Import → Apify-Konten" verwalten.
- **ADMIN_PASSWORD**: Passwort für den Login unter `/admin` (bitte ändern!).
- **JWT_SECRET**: langer Zufallswert, z. B. mit `python -c "import secrets;print(secrets.token_hex(32))"`.
- **PLAYWRIGHT_BROWSERS_PATH**: lokal ggf. weglassen oder auf einen eigenen Pfad setzen.

### `frontend/.env`
```
REACT_APP_BACKEND_URL=http://localhost:8001
WDS_SOCKET_PORT=3000
```
- **REACT_APP_BACKEND_URL**: Adresse deines Backends (lokal `http://localhost:8001`; auf einem
  Server deine öffentliche Backend-URL). Das Frontend hängt selbst `/api` an.

---

## 6. Lokal starten

```bash
# 1) MongoDB starten (Beispiel Linux)
sudo systemctl start mongod         # oder: mongod --dbpath /pfad/zu/daten

# 2) Backend
cd backend
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium          # nur nötig für Verkäufer-URL-Auflösung
python download_models.py                       # lädt große Modelle vorab (LaMa/EAST) — empfohlen
uvicorn server:app --host 0.0.0.0 --port 8001 --reload
#  → falls download_models übersprungen: Modelle werden beim 1. Verarbeiten automatisch geladen

# 3) Frontend (neues Terminal)
cd frontend
yarn install
yarn start                                      # öffnet http://localhost:3000
```

Öffentliche Seite: `http://localhost:3000/`  ·  Admin: `http://localhost:3000/admin`

---

## 7. Datenbank wiederherstellen (aus `db_backup/`)

```bash
cd db_backup
mongorestore --uri="mongodb://localhost:27017" --gzip \
  --archive=mrautohaus_db.archive.gz --drop
```
Details & JSON-Alternative: siehe `db_backup/README_WIEDERHERSTELLEN.md`.
> Der Export enthält **keine** Apify-Tokens (Sicherheit) — diese im Admin neu eintragen.

---

## 8. Admin-Portal benutzen (`/admin`)

1. **Login** mit dem `ADMIN_PASSWORD`.
2. **Import → Apify-Konten**: echtes Apify-Token hinzufügen (sonst `401` beim Import).
3. **Verkäufer**: mobile.de-Händler-URL hinzufügen (z. B. `https://home.mobile.de/SEYREKAUTOHAUS`),
   Preis-Aufschlag %, sowie Optionen:
   - `remove_bg_text` = Fremd-Schilder/Logos im Hintergrund entfernen (AN für Bestwig-Bilder)
   - `replace_plate` = Kennzeichen-Werbung entfernen
   - `studio_bg` = künstlicher Studio-Hintergrund (standardmäßig AUS — Original bleibt)
4. **Import** starten (Test-Import 1/3/5 Autos oder Voll-Import). Live-Fortschritt + Log sichtbar.
5. **Bilder neu bearbeiten (KI)**: verarbeitet vorhandene Autos mit der aktuellen Pipeline neu
   (ohne erneuten Apify-Abruf).
6. **Fahrzeuge**: Preis überschreiben, ausblenden, einzelne Bilder sperren/freigeben,
   **Retusche-Tool** (Rechteck über störende Stelle ziehen → wird per KI entfernt).
7. **Abmelden** oben rechts.

---

## 9. Bildbereinigung — was die KI macht

Ziel: **nur Fremd-Elemente entfernen, Fahrzeug + Hintergrund unverändert lassen** (Inpainting).
- Erkennt & entfernt: fremde Händler-Logos/-Schilder (z. B. „AB / AUTOZENTRUM / BESTWIG",
  „WERKSTATT 1/2"), Wasserzeichen, Werbetexte, Kennzeichen-Werbung.
- Bleibt erhalten: Fahrzeugform/Farbe/Felgen, Hersteller-Logos (VW/BMW/Mercedes/Audi),
  Licht/Schatten, Perspektive, Originalhintergrund (Gebäude, Himmel, AVIA-Tankstelle).
- Fahrzeug ist per **u²-Net-Maske** geschützt; Kennzeichen-Werbung wird mit **harten
  Größen-/Flächen-Caps** entfernt (verhindert Beschädigung der Fahrzeugfront).
- Das eigene **MR-Logo** wird oben rechts eingefügt.
- Innenraum-Fotos bleiben unangetastet (nur Logo).

---

## 10. Produktion / Deployment — wichtig

- **`/admin` liefert 404?** Das ist ein SPA-Routing-Problem beim Ausliefern, KEIN fehlender
  Code. React-Router macht Client-Routing → der Webserver muss ALLE Pfade auf `index.html`
  umleiten. Beispiel **nginx**:
  ```nginx
  location / {
      try_files $uri /index.html;
  }
  location /api/ {
      proxy_pass http://127.0.0.1:8001;
  }
  ```
- **CORS**: In Produktion `CORS_ORIGINS` auf deine echte Frontend-Domain setzen (statt `*`).
- **Backend-Prozess**: mit einem Prozessmanager laufen lassen (z. B. supervisor/systemd),
  `uvicorn server:app --host 0.0.0.0 --port 8001`.
- **Frontend**: `yarn build` erzeugt statische Dateien in `frontend/build/` → über nginx
  (mit SPA-Fallback oben) ausliefern.

---

## 11. Fehlerbehebung (Troubleshooting)

| Symptom | Ursache | Lösung |
|---|---|---|
| `/admin` → 404 | SPA-Routing fehlt | Dev: `yarn start`. Prod: nginx `try_files … /index.html;` |
| Import: `401 Unauthorized` | kein/ungültiges Apify-Token | Echtes Token im Admin → Apify-Konten (oder `.env`) |
| Admin-API `401` | nicht eingeloggt / Token abgelaufen | Auf `/admin` neu anmelden |
| Bilder fehlen lokal | `media/cars` nicht mitkopiert | Ordner kopieren ODER Admin → „Bilder neu bearbeiten (KI)" |
| Backend startet langsam beim 1. Mal | KI-Modelle werden geladen (~300 MB) | einmalig abwarten (Log beachten) |
| Fahrzeuge werden 0 | leerer Scrape/Guthaben | Apify-Guthaben/Token prüfen; App löscht bei leerem Scrape NICHTS |

---

## 12. Wichtige API-Endpunkte (Auszug)

- Öffentlich: `GET /api/cars`, `GET /api/cars/{ad_id}`, `GET /api/dealer`, `GET /api/media/...`
- Login: `POST /api/admin/login {password}` → `{token}` · `GET /api/admin/me`
- Alle `/api/admin/*` benötigen Header `Authorization: Bearer <token>`
- Verkäufer: `GET/POST/PUT/DELETE /api/admin/sellers[...]`, `POST /api/admin/sellers/{id}/sync`
- Fahrzeuge: `GET /api/admin/cars`, `PATCH /api/admin/cars/{id}`, Retusche `.../images/{idx}/retouch`
- Import/Status: `POST /api/sync`, `GET /api/admin/progress`, `GET /api/admin/logs`
- Apify-Keys: `GET/POST/DELETE /api/admin/apify-keys[...]`
