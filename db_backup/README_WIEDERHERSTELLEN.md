# Datenbank-Export – MR Autohaus

Erstellt am: 2026-07-31 · DB: `test_database` · 102 Fahrzeuge, 2 Verkäufer

## Inhalt
- `mrautohaus_db.archive.gz`  → kompletter MongoDB-Dump (für exakte Wiederherstellung)
- `cars.json`, `sellers.json`, `meta.json`, `sync_logs.json` → lesbare JSON-Exporte (einzeln importierbar)

> **Nicht enthalten:** `apify_keys` (enthält geheime API-Tokens – bewusst weggelassen).
> Deine Apify-Tokens musst du im Admin unter „Einstellungen/Apify" wieder eintragen.

## Wiederherstellen (empfohlen – kompletter Dump)
Voraussetzung: lokale MongoDB läuft (z. B. `mongodb://localhost:27017`).

```bash
mongorestore --uri="mongodb://localhost:27017" \
  --gzip --archive=mrautohaus_db.archive.gz \
  --nsFrom="test_database.*" --nsTo="test_database.*" --drop
```
`--drop` überschreibt vorhandene Collections. Zieldatenbank kannst du über `--nsTo` ändern,
z. B. `--nsTo="mrautohaus.*"` (dann in `backend/.env` `DB_NAME="mrautohaus"` setzen).

## Alternative (einzelne JSON-Collections)
```bash
mongoimport --uri="mongodb://localhost:27017" --db=test_database --collection=cars     --jsonArray --file=cars.json --drop
mongoimport --uri="mongodb://localhost:27017" --db=test_database --collection=sellers  --jsonArray --file=sellers.json --drop
mongoimport --uri="mongodb://localhost:27017" --db=test_database --collection=meta     --jsonArray --file=meta.json --drop
mongoimport --uri="mongodb://localhost:27017" --db=test_database --collection=sync_logs --jsonArray --file=sync_logs.json --drop
```

## Wichtig: Bilder
Die bearbeiteten Fahrzeugbilder liegen NICHT in der DB, sondern als Dateien im Ordner
`/app/media/cars/` (~523 MB). In der DB steht nur der Bildpfad (`media`).
Optionen lokal:
1. Ordner `media/cars` separat mitkopieren (falls vorhanden), ODER
2. im Admin „Bilder neu bearbeiten (KI)" ausführen – die App lädt die Original-Bilder
   erneut über die gespeicherten `source_images`-URLs und erzeugt die bearbeiteten Bilder neu.
