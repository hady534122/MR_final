"""Tests for retouch endpoint + seller remove_bg_text flag."""
import os
import pytest
import requests

with open("/app/frontend/.env") as f:
    for line in f:
        if line.startswith("REACT_APP_BACKEND_URL="):
            BASE = line.split("=", 1)[1].strip().rstrip("/")
API = f"{BASE}/api"


@pytest.fixture(scope="module")
def s():
    return requests.Session()


# ---------- Sellers: remove_bg_text ----------
def test_seyrek_has_remove_bg_text_true(s):
    r = s.get(f"{API}/admin/sellers", timeout=30)
    assert r.status_code == 200
    sellers = r.json()["sellers"]
    seyrek = [x for x in sellers if x["name"] == "Seyrek Autohaus"]
    assert seyrek, "Seyrek Autohaus not found"
    assert seyrek[0].get("remove_bg_text") is True


def test_put_seller_remove_bg_text_toggles(s):
    sellers = s.get(f"{API}/admin/sellers", timeout=30).json()["sellers"]
    karim = [x for x in sellers if x["name"] == "Karimpour Autohandel"][0]
    sid = karim["id"]
    original = karim.get("remove_bg_text", False)

    r = s.put(f"{API}/admin/sellers/{sid}", json={"remove_bg_text": True}, timeout=30)
    assert r.status_code == 200
    got = s.get(f"{API}/admin/sellers", timeout=30).json()["sellers"]
    upd = [x for x in got if x["id"] == sid][0]
    assert upd.get("remove_bg_text") is True

    r = s.put(f"{API}/admin/sellers/{sid}", json={"remove_bg_text": False}, timeout=30)
    assert r.status_code == 200
    got = s.get(f"{API}/admin/sellers", timeout=30).json()["sellers"]
    upd = [x for x in got if x["id"] == sid][0]
    assert upd.get("remove_bg_text") is False

    # restore
    s.put(f"{API}/admin/sellers/{sid}", json={"remove_bg_text": original}, timeout=30)


# ---------- Admin cars: media_public shape ----------
def test_admin_cars_media_public_shape(s):
    cars = s.get(f"{API}/admin/cars", timeout=30).json()["cars"]
    assert len(cars) >= 1
    seyrek = [c for c in cars if c.get("seller_name") == "Seyrek Autohaus"]
    assert seyrek, "No Seyrek cars found"
    for c in seyrek[:3]:
        mp = c.get("media_public") or []
        assert isinstance(mp, list) and len(mp) >= 1
        for it in mp:
            assert "idx" in it and "url" in it
        # At least one non-blocked image (has a url)
        assert any(m.get("url") for m in mp), f"No non-blocked media in car {c['ad_id']}"


# ---------- Retouch endpoint ----------
def _find_nonblocked(cars, seller_name=None):
    for c in cars:
        if seller_name and c.get("seller_name") != seller_name:
            continue
        mp = c.get("media_public") or []
        for m in mp:
            if m.get("url") and not m.get("blocked"):
                return c["ad_id"], m["idx"], m["url"]
    return None, None, None


def test_retouch_success_bumps_rev(s):
    cars = s.get(f"{API}/admin/cars", timeout=30).json()["cars"]
    ad_id, idx, url_before = _find_nonblocked(cars, "Seyrek Autohaus")
    if ad_id is None:
        ad_id, idx, url_before = _find_nonblocked(cars)
    assert ad_id is not None, "No non-blocked image found"

    # tiny box in top-left corner to keep inference minimal
    r = s.post(
        f"{API}/admin/cars/{ad_id}/images/{idx}/retouch",
        json={"boxes": [[0.05, 0.05, 0.15, 0.10]]},
        timeout=120,
    )
    assert r.status_code == 200, f"retouch failed: {r.status_code} {r.text[:400]}"
    body = r.json()
    # enriched fields present
    for f in ("title", "gallery", "media_public"):
        assert f in body, f"Missing enriched field {f}"
    mp = body["media_public"]
    entry = [m for m in mp if m["idx"] == idx]
    assert entry, "idx not in media_public"
    new_url = entry[0]["url"]
    assert new_url and "?v=" in new_url
    # rev should be > previous rev (if url_before had ?v=X)
    def rev(u):
        try:
            return int(u.split("?v=")[1])
        except Exception:
            return -1
    assert rev(new_url) > rev(url_before), f"rev did not bump: before={url_before} after={new_url}"


def test_retouch_empty_boxes_400(s):
    cars = s.get(f"{API}/admin/cars", timeout=30).json()["cars"]
    ad_id, idx, _ = _find_nonblocked(cars)
    r = s.post(
        f"{API}/admin/cars/{ad_id}/images/{idx}/retouch",
        json={"boxes": []}, timeout=30,
    )
    assert r.status_code == 400, f"expected 400, got {r.status_code} {r.text[:200]}"


def test_retouch_nonexistent_ad_404(s):
    r = s.post(
        f"{API}/admin/cars/does_not_exist_xxx/images/0/retouch",
        json={"boxes": [[0.1, 0.1, 0.2, 0.2]]}, timeout=30,
    )
    assert r.status_code == 404


def test_retouch_out_of_range_idx_404(s):
    cars = s.get(f"{API}/admin/cars", timeout=30).json()["cars"]
    ad_id = cars[0]["ad_id"]
    r = s.post(
        f"{API}/admin/cars/{ad_id}/images/9999/retouch",
        json={"boxes": [[0.1, 0.1, 0.2, 0.2]]}, timeout=30,
    )
    assert r.status_code == 404
