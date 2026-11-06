"""Geocodificación con Nominatim simulado: no hace peticiones reales."""
import pytest
import requests
from fastapi.testclient import TestClient

from app import app
from src.services import geocoding_service as geo


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else []

    def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    geo._cache.clear()
    monkeypatch.setattr(geo, "MIN_INTERVAL_S", 0)
    yield
    geo._cache.clear()


def test_geocode_parses_and_caches(monkeypatch):
    calls = []

    def fake_get(url, params, headers, timeout):
        calls.append((url, params, headers))
        return FakeResponse(payload=[{"display_name": "Zócalo, Centro, Cuauhtémoc", "lat": "19.4326", "lon": "-99.1332",
                                      "category": "place", "type": "square"}, {"display_name": "sin coordenadas"}])

    monkeypatch.setattr(geo.requests, "get", fake_get)
    results = geo.geocode("  Zócalo   CDMX ")
    assert results == [{"display_name": "Zócalo, Centro, Cuauhtémoc", "lat": 19.4326, "lon": -99.1332,
                        "category": "place", "type": "square"}]
    assert geo.geocode("zócalo cdmx") == results
    assert len(calls) == 1
    url, params, headers = calls[0]
    assert url.endswith("/search")
    assert params["q"] == "Zócalo CDMX" and params["bounded"] == 1 and params["countrycodes"] == "mx"
    assert "EcoRoute" in headers["User-Agent"]


def test_endpoint_ok_and_errors(monkeypatch):
    with TestClient(app) as c:
        monkeypatch.setattr(geo.requests, "get", lambda *a, **k: FakeResponse(payload=[
            {"display_name": "Bellas Artes", "lat": "19.4352", "lon": "-99.1412"}]))
        r = c.get("/geocode", params={"q": "Bellas Artes"})
        assert r.status_code == 200 and r.json()["results"][0]["lat"] == 19.4352
        assert "OpenStreetMap" in r.json()["attribution"]

        assert c.get("/geocode", params={"q": "ab"}).status_code == 422

        monkeypatch.setattr(geo.requests, "get", lambda *a, **k: FakeResponse(status_code=429))
        assert c.get("/geocode", params={"q": "otro lugar"}).status_code == 503

        def boom(*a, **k):
            raise requests.ConnectionError("sin red")

        monkeypatch.setattr(geo.requests, "get", boom)
        assert c.get("/geocode", params={"q": "lugar sin red"}).status_code == 503
