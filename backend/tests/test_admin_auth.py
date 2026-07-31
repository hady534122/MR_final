"""Backend tests for admin password protection."""
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://auto-catalog-sync-4.preview.emergentagent.com").rstrip("/")
ADMIN_PW = "mrautohaus2026"


@pytest.fixture(scope="module")
def token():
    r = requests.post(f"{BASE_URL}/api/admin/login", json={"password": ADMIN_PW}, timeout=15)
    assert r.status_code == 200, r.text
    data = r.json()
    assert "token" in data and isinstance(data["token"], str) and len(data["token"]) > 10
    return data["token"]


def test_login_wrong_password():
    r = requests.post(f"{BASE_URL}/api/admin/login", json={"password": "wrong-pw"}, timeout=15)
    assert r.status_code == 401


def test_login_correct(token):
    assert token


def test_admin_sellers_without_token():
    r = requests.get(f"{BASE_URL}/api/admin/sellers", timeout=15)
    assert r.status_code == 401


def test_admin_sellers_with_token(token):
    r = requests.get(f"{BASE_URL}/api/admin/sellers", headers={"Authorization": f"Bearer {token}"}, timeout=15)
    assert r.status_code == 200
    assert isinstance(r.json(), (list, dict))


def test_admin_me_without_token():
    r = requests.get(f"{BASE_URL}/api/admin/me", timeout=15)
    assert r.status_code == 200
    assert r.json().get("authenticated") is False


def test_admin_me_with_token(token):
    r = requests.get(f"{BASE_URL}/api/admin/me", headers={"Authorization": f"Bearer {token}"}, timeout=15)
    assert r.status_code == 200
    assert r.json().get("authenticated") is True


def test_public_cars():
    r = requests.get(f"{BASE_URL}/api/cars", timeout=20)
    assert r.status_code == 200


def test_public_dealer():
    r = requests.get(f"{BASE_URL}/api/dealer", timeout=15)
    assert r.status_code == 200


def test_public_car_detail():
    r = requests.get(f"{BASE_URL}/api/cars", timeout=20)
    cars = r.json()
    if isinstance(cars, dict):
        cars = cars.get("items") or cars.get("cars") or []
    if not cars:
        pytest.skip("No cars available to test detail endpoint")
    ad_id = cars[0].get("ad_id") or cars[0].get("id")
    if not ad_id:
        pytest.skip("No ad_id field in car list")
    r2 = requests.get(f"{BASE_URL}/api/cars/{ad_id}", timeout=15)
    assert r2.status_code == 200
