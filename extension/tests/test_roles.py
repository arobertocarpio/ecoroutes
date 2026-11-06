"""Usuarios con roles, catálogos de puntos y camiones, envío de rutas y vista del conductor."""
from extension import api
from extension.tests.test_collection import g  # noqa: F401  (fixture del grafo pequeño)


def login(c, username, password):
    r = c.post('/api/v1/auth/login', json=dict(username=username, password=password))
    assert r.status_code == 200, r.text
    return {'Authorization': 'Bearer ' + r.json()['token']}


def test_setup_only_once_and_login(client, admin):
    assert client.get('/api/v1/auth/status').json() == {'needs_setup': False}
    assert client.post('/api/v1/auth/setup', json=dict(username='otro', full_name='Otro', password='secreto123')).status_code == 409
    assert client.post('/api/v1/auth/login', json=dict(username='admin', password='incorrecta')).status_code == 401
    assert client.get('/api/v1/auth/me', headers=admin).json()['role'] == 'admin'
    assert client.get('/api/v1/auth/me', headers={'Authorization': 'Bearer falso'}).status_code == 401
    client.post('/api/v1/auth/logout', headers=admin)
    assert client.get('/api/v1/auth/me', headers=admin).status_code == 401


def test_admin_cannot_lock_self_out(client, admin):
    me = client.get('/api/v1/auth/me', headers=admin).json()
    body = dict(username='admin', full_name='Ana', role='driver', active=True)
    assert client.put(f"/api/v1/users/{me['id']}", json=body, headers=admin).status_code == 422
    assert client.delete(f"/api/v1/users/{me['id']}", headers=admin).status_code == 422


def test_catalogs_validation_and_conflicts(client, admin):
    c, h = client, admin
    point = dict(code='A', name='Mercado', address='Centro', lat=19.43, lon=-99.139, demand_kg=10, service_min=1)
    assert c.post('/api/v1/points', json=point, headers=h).status_code == 200
    assert c.post('/api/v1/points', json=point, headers=h).status_code == 409
    assert c.post('/api/v1/points', json=dict(point, code='DEPOT'), headers=h).status_code == 422
    assert c.post('/api/v1/points', json=dict(point, code='Z', lat=0), headers=h).status_code == 422
    pid = c.get('/api/v1/points', headers=h).json()[0]['id']
    assert c.put(f'/api/v1/points/{pid}', json=dict(point, name='Mercado 2'), headers=h).json()['name'] == 'Mercado 2'

    driver = c.post('/api/v1/users', json=dict(username='juan', full_name='Juan', role='driver', password='secreto123'), headers=h).json()
    other = c.post('/api/v1/users', json=dict(username='luis', full_name='Luis', role='admin', password='secreto123'), headers=h).json()
    assert c.post('/api/v1/users', json=dict(username='sinpass', full_name='X', role='driver'), headers=h).status_code == 422
    truck = dict(code='T-01', description='Compactador', capacity_kg=500, driver_id=driver['id'])
    assert c.post('/api/v1/trucks', json=truck, headers=h).json()['driver_name'] == 'Juan'
    assert c.post('/api/v1/trucks', json=dict(truck, code='T-02'), headers=h).status_code == 409  # conductor ya asignado
    assert c.post('/api/v1/trucks', json=dict(truck, code='T-03', driver_id=other['id']), headers=h).status_code == 422  # no es conductor

    d = login(c, 'juan', 'secreto123')
    for path in ['/api/v1/points', '/api/v1/trucks', '/api/v1/users', '/api/v1/plans']:
        assert c.get(path, headers=d).status_code == 403


def test_plan_publish_and_driver_route(monkeypatch, client, admin, g):  # noqa: F811
    monkeypatch.setattr(api, 'graph', lambda: g)
    c, h = client, admin
    for code, lat, lon in [('A', 19.43, -99.139), ('B', 19.431, -99.139)]:
        c.post('/api/v1/points', json=dict(code=code, name='Punto ' + code, address='Calle ' + code, lat=lat, lon=lon, demand_kg=10, service_min=1), headers=h)
    drivers = [c.post('/api/v1/users', json=dict(username=u, full_name=u.title(), role='driver', password='secreto123'), headers=h).json() for u in ['juan', 'eva', 'sin']]
    trucks = [c.post('/api/v1/trucks', json=dict(code=f'T{i}', capacity_kg=10, driver_id=drivers[i]['id']), headers=h).json() for i in range(2)]

    sin = login(c, 'sin', 'secreto123')
    assert c.get('/api/v1/my-route', headers=sin).status_code == 404  # sin camión
    juan = login(c, 'juan', 'secreto123')
    assert c.get('/api/v1/my-route', headers=juan).status_code == 404  # sin ruta enviada
    assert c.get('/api/v1/my-route', headers=h).status_code == 403  # sólo conductores

    body = dict(depot=dict(lat=19.43, lon=-99.14), truck_ids=[t['id'] for t in trucks],
                stops=[dict(id='A', lat=19.43, lon=-99.139, demand_kg=10, service_min=1), dict(id='B', lat=19.431, lon=-99.139, demand_kg=10, service_min=1)])
    assert c.post('/api/v1/plans', json=body, headers=juan).status_code == 403
    run = c.post('/api/v1/plans', json=body, headers=h).json()
    # Capacidad registrada de 10 kg por camión obliga a repartir una parada a cada uno.
    assert [len(t['stop_ids']) for t in run['baseline']['trucks']] == [1, 1]
    assert [f['code'] for f in run['fleet']] == ['T0', 'T1']

    published = c.post(f"/api/v1/plans/{run['id']}/publish", json=dict(scenario='baseline'), headers=h)
    assert published.status_code == 200 and sorted(published.json()['drivers']) == ['Eva', 'Juan']
    assert c.post(f"/api/v1/plans/{run['id']}/publish", json=dict(scenario='replanned'), headers=h).status_code == 422

    mine = c.get('/api/v1/my-route', headers=juan).json()
    assert mine['truck']['code'] == 'T0'
    assert mine['route'] == run['baseline']['trucks'][0]
    assert mine['stops'][0]['name'].startswith('Punto ') and mine['stops'][0]['address']

    # Reasignar el camión: el nuevo conductor ve la ruta y el anterior ya no.
    c.put(f"/api/v1/trucks/{trucks[0]['id']}", json=dict(code='T0', capacity_kg=10, driver_id=drivers[2]['id']), headers=h)
    assert c.get('/api/v1/my-route', headers=sin).json()['truck']['code'] == 'T0'
    assert c.get('/api/v1/my-route', headers=juan).status_code == 404


def test_plan_from_catalog(monkeypatch, client, admin, g):  # noqa: F811
    monkeypatch.setattr(api, 'graph', lambda: g)
    c, h = client, admin
    url = '/api/v1/plans/from-catalog'
    point = lambda code, lat, lon, **kw: dict(code=code, name='Punto ' + code, lat=lat, lon=lon, demand_kg=10, service_min=1, **kw)

    assert 'depósito' in c.post(url, json={}, headers=h).json()['detail']
    c.post('/api/v1/points', json=point('BASE', 19.43, -99.14, is_depot=True), headers=h)
    assert 'puntos' in c.post(url, json={}, headers=h).json()['detail']
    for code, lat, lon in [('A', 19.43, -99.139), ('B', 19.431, -99.139)]:
        c.post('/api/v1/points', json=point(code, lat, lon), headers=h)
    c.post('/api/v1/points', json=point('OFF', 19.431, -99.14, active=False), headers=h)
    assert 'camiones' in c.post(url, json={}, headers=h).json()['detail']

    # Un camión sin conductor no entra al plan.
    c.post('/api/v1/trucks', json=dict(code='LIBRE'), headers=h)
    driver = c.post('/api/v1/users', json=dict(username='juan', full_name='Juan', role='driver', password='secreto123'), headers=h).json()
    c.post('/api/v1/trucks', json=dict(code='T1', driver_id=driver['id']), headers=h)

    run = c.post(url, json={}, headers=h)
    assert run.status_code == 200, run.text
    run = run.json()
    assert run['request']['depot'] == dict(lat=19.43, lon=-99.14)
    assert sorted(s['id'] for s in run['request']['stops']) == ['A', 'B']
    assert [f['code'] for f in run['fleet']] == ['T1'] and 'replanned' not in run

    traffic = dict(lat=19.43, lon=-99.1395, radius_m=25, factor=10)
    assert 'replanned' in c.post(url, json=dict(traffic=traffic), headers=h).json()

    # Marcar otro depósito reemplaza al anterior.
    a = next(p for p in c.get('/api/v1/points', headers=h).json() if p['code'] == 'A')
    c.put(f"/api/v1/points/{a['id']}", json=dict(point('A', 19.43, -99.139), is_depot=True), headers=h)
    assert [p['code'] for p in c.get('/api/v1/points', headers=h).json() if p['is_depot']] == ['A']

    assert c.post(url, json={}, headers=login(c, 'juan', 'secreto123')).status_code == 403


def test_driver_sees_traffic_events(monkeypatch, client, admin, g):  # noqa: F811
    monkeypatch.setattr(api, 'graph', lambda: g)
    c, h = client, admin
    driver = c.post('/api/v1/users', json=dict(username='juan', full_name='Juan', role='driver', password='secreto123'), headers=h).json()
    truck = c.post('/api/v1/trucks', json=dict(code='T1', driver_id=driver['id']), headers=h).json()
    body = dict(depot=dict(lat=19.43, lon=-99.14), truck_ids=[truck['id']],
                stops=[dict(id='A', lat=19.43, lon=-99.139, demand_kg=10, service_min=1), dict(id='B', lat=19.431, lon=-99.139, demand_kg=10, service_min=1)])
    juan = login(c, 'juan', 'secreto123')
    zone = dict(lat=19.43, lon=-99.1395, radius_m=25, factor=10)

    draft = c.post('/api/v1/plans', json=body, headers=h).json()
    assert c.post('/api/v1/events', json=dict(run_id=draft['id'], elapsed_seconds=1, traffic=zone), headers=h).json()['published'] is False

    run = c.post('/api/v1/plans', json=body, headers=h).json()
    c.post(f"/api/v1/plans/{run['id']}/publish", json=dict(scenario='baseline'), headers=h)
    assert c.get('/api/v1/my-route', headers=juan).json()['traffic'] == []
    first = c.post('/api/v1/events', json=dict(run_id=run['id'], elapsed_seconds=1, traffic=zone), headers=h).json()
    assert first['published'] is True
    mine = c.get('/api/v1/my-route', headers=juan).json()
    assert mine['run_id'] == first['id'] and mine['scenario'] == 'replanned' and len(mine['traffic']) == 1
    second = c.post('/api/v1/events', json=dict(run_id=first['id'], elapsed_seconds=1, scenario='replanned', traffic=dict(zone, lat=19.4305)), headers=h).json()
    mine = c.get('/api/v1/my-route', headers=juan).json()
    assert mine['run_id'] == second['id'] and len(mine['traffic']) == 2
    assert mine['route'] == second['replanned']['trucks'][0]


def test_plan_from_catalog_with_chosen_trucks(monkeypatch, client, admin, g):  # noqa: F811
    monkeypatch.setattr(api, 'graph', lambda: g)
    c, h = client, admin
    url = '/api/v1/plans/from-catalog'
    point = lambda code, lat, lon, **kw: dict(code=code, name='Punto ' + code, lat=lat, lon=lon, demand_kg=10, service_min=1, **kw)
    c.post('/api/v1/points', json=point('BASE', 19.43, -99.14, is_depot=True), headers=h)
    for code, lat, lon in [('A', 19.43, -99.139), ('B', 19.431, -99.139), ('C', 19.431, -99.14)]:
        c.post('/api/v1/points', json=point(code, lat, lon), headers=h)
    trucks = []
    for i in range(4):
        d = c.post('/api/v1/users', json=dict(username=f'cond{i}', full_name=f'Cond {i}', role='driver', password='secreto123'), headers=h).json()
        trucks.append(c.post('/api/v1/trucks', json=dict(code=f'T{i}', driver_id=d['id']), headers=h).json())
    libre = c.post('/api/v1/trucks', json=dict(code='LIBRE'), headers=h).json()

    # Más de tres camiones activos ya no bloquea el plan.
    assert len(c.post(url, json={}, headers=h).json()['fleet']) == 4

    run = c.post(url, json=dict(truck_ids=[trucks[1]['id'], trucks[3]['id']]), headers=h)
    assert run.status_code == 200, run.text
    run = run.json()
    assert [f['code'] for f in run['fleet']] == ['T1', 'T3'] and len(run['baseline']['trucks']) == 2
    assert sorted(s for t in run['baseline']['trucks'] for s in t['stop_ids']) == ['A', 'B', 'C']

    assert c.post(url, json=dict(truck_ids=[libre['id']]), headers=h).status_code == 422
    assert c.post(url, json=dict(truck_ids=[trucks[0]['id'], trucks[0]['id']]), headers=h).status_code == 422


def test_without_program_comparison(monkeypatch, client, admin, g):  # noqa: F811
    monkeypatch.setattr(api, 'graph', lambda: g)
    c, h = client, admin
    body = dict(depot=dict(lat=19.43, lon=-99.14), trucks=1,
                stops=[dict(id='A', lat=19.43, lon=-99.139, demand_kg=10, service_min=1), dict(id='B', lat=19.431, lon=-99.139, demand_kg=10, service_min=1)])
    zone = dict(lat=19.43, lon=-99.1395, radius_m=25, factor=10)
    run = c.post('/api/v1/plans', json=dict(body, traffic=zone), headers=h).json()
    # Sin recalcular = ruta base con la congestión, igual que la comparación existente.
    assert abs(run['without_program']['total_travel_min'] - run['comparison']['original_under_traffic_min']) < 1e-9
    assert run['without_program']['trucks'][0]['stop_ids'] == run['baseline']['trucks'][0]['stop_ids']

    first = c.post('/api/v1/events', json=dict(run_id=run['id'], elapsed_seconds=0, scenario='replanned', traffic=dict(zone, lat=19.4305)), headers=h).json()
    assert first['original_plan'] == run['baseline'] and first['traffic_starts'] == [0, 0]
    second = c.post('/api/v1/events', json=dict(run_id=first['id'], elapsed_seconds=30, scenario='replanned', traffic=dict(zone, lon=-99.1392)), headers=h).json()
    assert second['original_plan'] == run['baseline'] and second['traffic_starts'] == [0, 0, 30]
    assert second['without_program']['completion_min'] >= second['replanned']['completion_min'] - 1e-9
