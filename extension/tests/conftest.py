import pytest
from fastapi.testclient import TestClient

from extension import api, auth, store
from app_complete import app


@pytest.fixture
def client(monkeypatch, tmp_path):
    """Cliente con bases temporales; no toca el historial ni los usuarios reales."""
    monkeypatch.setattr(store, 'DB', tmp_path / 'ecoroute.db')
    monkeypatch.setattr(api, 'DB', tmp_path / 'runs.db')
    monkeypatch.setattr(auth, 'ITERATIONS', 1000)
    with TestClient(app) as c:
        yield c


@pytest.fixture
def admin(client):
    r = client.post('/api/v1/auth/setup', json=dict(username='admin', full_name='Ana Admin', password='secreto123'))
    assert r.status_code == 200, r.text
    return {'Authorization': 'Bearer ' + r.json()['token']}
