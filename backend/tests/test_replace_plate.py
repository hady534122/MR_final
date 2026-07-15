"""Backend tests for the per-seller replace_plate flag and regressions."""
import os
import pytest
import requests

BASE = os.environ.get("REACT_APP_BACKEND_URL", "").rstrip("/")
if not BASE:
    with open("/app/frontend/.env") as f:
        for line in f:
            if line.startswith("REACT_APP_BACKEND_URL="):
                BASE = line.split("=", 1)[1].strip().rstrip("/")
API = f"{BASE}/api"


@pytest.fixture(scope="module")
def s():
    return requests.Session()


def _find(sellers, sid):
    return [x for x in sellers if x.get("sid") == sid]


def test_create_seller_replace_plate_true(s):
    payload = {
        "name": "TEST_Plate_True",
        "url": "https://suchen.mobile.de/fahrzeuge/search.html?customerId=35340088",
        "markup_percent": 0,
        "round_to": 100,
        "replace_plate": True,
    }
    r = s.post(f"{API}/admin/sellers", json=payload, timeout=20)
    assert r.status_code == 200, r.text
    created = r.json()
    assert created.get("replace_plate") is True
    assert created.get("sid") == "35340088"
    sid_id = created["id"]

    # GET list
    lst = s.get(f"{API}/admin/sellers", timeout=15).json()
    sellers = lst.get("sellers", lst) if isinstance(lst, dict) else lst
    match = [x for x in sellers if x["id"] == sid_id]
    assert match and match[0]["replace_plate"] is True

    # PUT to false
    r = s.put(f"{API}/admin/sellers/{sid_id}", json={"replace_plate": False}, timeout=15)
    assert r.status_code == 200
    assert r.json().get("replace_plate") is False

    # GET verify
    lst = s.get(f"{API}/admin/sellers", timeout=15).json()
    sellers = lst.get("sellers", lst) if isinstance(lst, dict) else lst
    match = [x for x in sellers if x["id"] == sid_id]
    assert match and match[0]["replace_plate"] is False

    # DELETE
    r = s.delete(f"{API}/admin/sellers/{sid_id}", timeout=15)
    assert r.status_code == 200


def test_create_seller_default_replace_plate(s):
    payload = {
        "name": "TEST_Plate_Default",
        "url": "https://suchen.mobile.de/fahrzeuge/search.html?customerId=35340088",
    }
    r = s.post(f"{API}/admin/sellers", json=payload, timeout=20)
    assert r.status_code == 200, r.text
    created = r.json()
    assert created.get("replace_plate") is True, f"Default should be True, got {created}"
    sid_id = created["id"]

    # cleanup
    r = s.delete(f"{API}/admin/sellers/{sid_id}", timeout=15)
    assert r.status_code == 200


def test_regression_karimpour_and_cars(s):
    lst = s.get(f"{API}/admin/sellers", timeout=15).json()
    sellers = lst.get("sellers", lst) if isinstance(lst, dict) else lst
    kari = [x for x in sellers if "Karimpour" in x.get("name", "") or x.get("sid") == "35340088"]
    assert kari, "Karimpour seller missing"
    # cars
    cars = s.get(f"{API}/cars", timeout=30).json()["cars"]
    assert len(cars) == 17, f"Expected 17 cars, got {len(cars)}"
    for c in cars:
        assert isinstance(c["gallery"], list) and len(c["gallery"]) >= 1
    # spot check first car's first image
    first_img = cars[0]["gallery"][0]
    r = s.get(f"{BASE}{first_img}", timeout=20)
    assert r.status_code == 200, f"Image {first_img} returned {r.status_code}"
