"""Tests for new schedule endpoints and seller URL resolver bug fix."""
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


# ------- Schedule -------
def test_schedule_get_default(s):
    r = s.get(f"{API}/admin/schedule", timeout=15)
    assert r.status_code == 200
    d = r.json()
    assert "hours" in d and "minute" in d
    assert isinstance(d["hours"], list) and isinstance(d["minute"], int)


def test_schedule_put_dedupes_sorts(s):
    r = s.put(f"{API}/admin/schedule", json={"hours": [18, 8, 13, 8], "minute": 30}, timeout=15)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["hours"] == [8, 13, 18]
    assert d["minute"] == 30

    # GET verifies persistence
    g = s.get(f"{API}/admin/schedule", timeout=15).json()
    assert g["hours"] == [8, 13, 18]
    assert g["minute"] == 30


def test_schedule_put_empty_hours_400(s):
    r = s.put(f"{API}/admin/schedule", json={"hours": [], "minute": 0}, timeout=15)
    assert r.status_code == 400


def test_schedule_reset(s):
    r = s.put(f"{API}/admin/schedule", json={"hours": [10, 15, 21], "minute": 0}, timeout=15)
    assert r.status_code == 200
    d = r.json()
    assert d["hours"] == [10, 15, 21]
    assert d["minute"] == 0


# ------- Seller URL resolver -------
def test_seller_customer_id_url(s):
    payload = {
        "name": "TEST_CID",
        "url": "https://suchen.mobile.de/fahrzeuge/search.html?isSearchRequest=true&customerId=35340088",
        "markup_percent": 0,
        "round_to": 100,
    }
    r = s.post(f"{API}/admin/sellers", json=payload, timeout=30)
    assert r.status_code == 200, r.text
    seller = r.json()
    assert seller.get("sid") == "35340088"
    sid_local = seller.get("id") or seller.get("_id")
    # Clean up
    if sid_local:
        d = s.delete(f"{API}/admin/sellers/{sid_local}", timeout=15)
        assert d.status_code in (200, 204)


def test_seller_plain_number(s):
    payload = {
        "name": "TEST_NUM",
        "url": "35340088",
        "markup_percent": 0,
        "round_to": 100,
    }
    r = s.post(f"{API}/admin/sellers", json=payload, timeout=30)
    assert r.status_code == 200, r.text
    seller = r.json()
    assert seller.get("sid") == "35340088"
    sid_local = seller.get("id") or seller.get("_id")
    if sid_local:
        d = s.delete(f"{API}/admin/sellers/{sid_local}", timeout=15)
        assert d.status_code in (200, 204)
