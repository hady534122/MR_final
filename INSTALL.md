# INSTALL — MR Autohaus auf eigenem Ubuntu-Server

Zwei Wege: **A) Docker (empfohlen, quasi 1 Befehl)** oder **B) manuell**.
Beide ergeben exakt dieselbe Version — keine Cloud-/Plattform-Abhaengigkeiten.

---

## A) Docker-Compose (empfohlen)

Voraussetzung: Docker + Docker Compose Plugin.

```bash
git clone <DEIN_REPO> mrautohaus && cd mrautohaus

# 1) Konfiguration
cp .env.example .env
#   -> in .env mindestens ADMIN_PASSWORD, JWT_SECRET, APIFY_TOKEN setzen
#      (JWT_SECRET erzeugen: openssl rand -hex 32)

# 2) Bauen & starten (Backend laedt beim 1. Start die grossen Modelle automatisch)
docker compose up -d --build

# 3) EINMALIG die Datenbank importieren (bringt beide Verkaeufer + alle Autos)
docker compose --profile init run --rm db-restore
```

Fertig. Aufruf:
- Oeffentliche Seite: `http://SERVER_IP/`
- Admin:              `http://SERVER_IP/admin`  (Login = ADMIN_PASSWORD)

Hinweise:
- Bilder & Modelle liegen in Docker-Volumes (`backend_media`, `backend_models`) und bleiben bei Neustarts erhalten.
- Fuer eine Domain + HTTPS einen Reverse-Proxy (Caddy/Traefik/nginx) vor `frontend:80` setzen.
- `docker compose logs -f backend` zeigt u. a. die Kennzeichen-Debug-Logs (`wipe_plate_ad: ...`, `PLATE-Pfad ...`).

---

## B) Manuelle Installation (ohne Docker)

Voraussetzungen: Python 3.11+, Node.js 18+ & Yarn, MongoDB 5+, nginx.

### 1. Backend
```bash
cd backend
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
python download_models.py            # laedt LaMa/EAST (+ISNet) von oeffentlichen URLs
cp .env.example .env                 # dann ADMIN_PASSWORD/JWT_SECRET/APIFY_TOKEN/MONGO_URL setzen
uvicorn server:app --host 0.0.0.0 --port 8001
```
Als Dienst (systemd) dauerhaft laufen lassen.

### 2. Datenbank importieren (bringt beide Verkaeufer + Autos)
```bash
cd db_backup
mongorestore --uri="mongodb://localhost:27017" --gzip \
  --archive=mrautohaus_db.archive.gz --drop
```

### 3. Frontend
```bash
cd frontend
cp .env.example .env
#  -> fuer getrenntes Backend REACT_APP_BACKEND_URL auf die Backend-URL setzen,
#     bei gleicher Domain via nginx: REACT_APP_BACKEND_URL leer lassen
yarn install
REACT_APP_BACKEND_URL="" yarn build   # erzeugt frontend/build/
```

### 4. nginx (SPA-Fallback + /api-Proxy) — behebt /admin -> 404
```nginx
server {
    listen 80;
    server_name deine-domain.de;
    client_max_body_size 30M;
    root /pfad/zu/frontend/build;

    location /api/ { proxy_pass http://127.0.0.1:8001; proxy_set_header Host $host; }
    location /     { try_files $uri /index.html; }
}
```

---

## Was du NICHT manuell im Code aendern musst
Nichts. Der Code ist vollstaendig. Die einzigen Schritte sind Standard-Deployment:
`.env` anlegen, DB importieren, Frontend bauen, Modelle laden (automatisch).

## Modelle
- Im Git enthalten (klein): u²-Net, PP-OCR (det/rec), MobileNet, MR-Logo, MR-Kennzeichen, Haarcascade.
- Automatisch geladen (gross, oeffentliche URLs): LaMa (~199 MB), EAST (~96 MB), ISNet (~171 MB, nur Studio-Modus).
- Vorab pruefen/laden: `python backend/download_models.py`.

## Fehlerbehebung
- `/admin` 404  -> nginx SPA-Fallback fehlt (`try_files $uri /index.html;`).
- Import `401`  -> gueltiges Apify-Token im Admin (Import -> Apify-Konten) oder in .env.
- Admin `401`  -> auf `/admin` mit ADMIN_PASSWORD anmelden.
