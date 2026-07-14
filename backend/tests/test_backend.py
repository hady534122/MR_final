"""Backend API tests for MR Autohaus Germany."""
import os
import pytest
import requests

BASE = os.environ.get("REACT_APP_BACKEND_URL", "").rstrip("/")
if not BASE:
    # fallback to reading frontend .env
    with open("/app/frontend/.env") as f:
        for line in f:
            if line.startswith("REACT_APP_BACKEND_URL="):
                BASE = line.split("=", 1)[1].strip().rstrip("/")
API = f"{BASE}/api"


@pytest.fixture(scope="session")
def s():
    return requests.Session()


# ---------- Public cars ----------
def test_get_cars(s):
    r = s.get(f"{API}/cars", timeout=30)
    assert r.status_code == 200
    data = r.json()
    assert "cars" in data and "count" in data
    assert data["count"] >= 1
    car = data["cars"][0]
    for f in ["title", "price", "display_price", "display_price_raw",
              "image", "gallery", "attributes",
              "first_registration", "mileage_km", "power_ps", "fuel", "ad_id"]:
        assert f in car, f"Missing field {f}"
    assert car["hidden"] is False or car.get("hidden") is False
    assert isinstance(car["gallery"], list) and len(car["gallery"]) >= 1
    assert isinstance(car["attributes"], dict)


def test_get_cars_filter_sort(s):
    r = s.get(f"{API}/cars?fuel=Benzin&sort=price_asc", timeout=30)
    assert r.status_code == 200
    cars = r.json()["cars"]
    for c in cars:
        assert c["fuel"] == "Benzin"
    prices = [c["display_price"] for c in cars if c["display_price"]]
    assert prices == sorted(prices)


def test_get_single_car(s):
    all_cars = s.get(f"{API}/cars", timeout=30).json()["cars"]
    ad_id = all_cars[0]["ad_id"]
    r = s.get(f"{API}/cars/{ad_id}", timeout=15)
    assert r.status_code == 200
    body = r.json()
    assert body["ad_id"] == ad_id
    assert isinstance(body.get("gallery"), list) and len(body["gallery"]) >= 1
    assert isinstance(body.get("attributes"), dict)


def test_get_car_404(s):
    r = s.get(f"{API}/cars/nonexistent_xxx", timeout=15)
    assert r.status_code == 404


# ---------- Settings & markup ----------
def test_settings_markup_applies(s):
    # Set markup 20%, round 100
    r = s.put(f"{API}/admin/settings", json={"markup_percent": 20.0, "round_to": 100}, timeout=15)
    assert r.status_code == 200
    settings = r.json()
    assert settings["markup_percent"] == 20.0
    assert settings["round_to"] == 100

    # Read back
    r = s.get(f"{API}/admin/settings", timeout=15)
    assert r.status_code == 200
    assert r.json()["markup_percent"] == 20.0

    cars = s.get(f"{API}/cars", timeout=30).json()["cars"]
    # Find a car without price_override
    for c in cars:
        if c.get("price") and not c.get("price_override"):
            expected = round(c["price"] * 1.20 / 100) * 100
            assert c["display_price"] == expected, f"Expected {expected}, got {c['display_price']} for base {c['price']}"
            break


# ---------- Admin patch: price_override & hidden ----------
def test_admin_patch_price_override_and_hidden(s):
    admin = s.get(f"{API}/admin/cars", timeout=30).json()["cars"]
    assert len(admin) > 0
    target = admin[0]["ad_id"]

    # Set override
    r = s.patch(f"{API}/admin/cars/{target}", json={"price_override": 99999}, timeout=15)
    assert r.status_code == 200
    assert r.json()["display_price"] == 99999
    assert r.json()["display_price_raw"] == "99.999 €"

    # Set hidden
    r = s.patch(f"{API}/admin/cars/{target}", json={"hidden": True}, timeout=15)
    assert r.status_code == 200
    assert r.json()["hidden"] is True

    # Check sync/status
    st = s.get(f"{API}/sync/status", timeout=15).json()
    assert st["visible_cars"] < st["active_cars"]

    # Public /cars no longer returns hidden
    pub = s.get(f"{API}/cars", timeout=30).json()["cars"]
    assert target not in [c["ad_id"] for c in pub]

    # Admin still has it
    adm = s.get(f"{API}/admin/cars", timeout=30).json()["cars"]
    assert target in [c["ad_id"] for c in adm]

    # RESET
    r = s.patch(f"{API}/admin/cars/{target}", json={"price_override": 0, "hidden": False}, timeout=15)
    assert r.status_code == 200
    assert r.json()["hidden"] is False
    assert r.json().get("price_override") in (None, 0)


def test_admin_patch_404(s):
    r = s.patch(f"{API}/admin/cars/nope_xxx", json={"hidden": True}, timeout=15)
    assert r.status_code == 404


# ---------- Logs, progress, status ----------
def test_admin_logs(s):
    r = s.get(f"{API}/admin/logs", timeout=15)
    assert r.status_code == 200
    logs = r.json()["logs"]
    assert isinstance(logs, list)
    if logs:
        lg = logs[0]
        assert "run_id" in lg and "events" in lg and "started_at" in lg


def test_admin_progress(s):
    r = s.get(f"{API}/admin/progress", timeout=15)
    assert r.status_code == 200
    p = r.json()
    assert "running" in p


def test_sync_status_fields(s):
    r = s.get(f"{API}/sync/status", timeout=15)
    assert r.status_code == 200
    d = r.json()
    for f in ["active_cars", "visible_cars", "last_sync", "running"]:
        assert f in d
    assert d["active_cars"] >= 1
