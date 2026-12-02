"""Escenarios de congestión para la defensa ante sínodo, sobre la red real de Cuauhtémoc.

1. Se congestionan 3/4 del trayecto original.
2. Se congestiona la mitad del trayecto original.
3. El conductor recibe la alerta y decide seguir su ruta anterior, no la de EcoRoute.
4. Congestión inevitable alrededor de una parada: límites del sistema.

Con `python -m pytest extension/tests/test_escenarios_congestion.py -v -s` se imprimen los tiempos de cada escenario.
"""
from pathlib import Path
import pytest
from extension.api import PlanRequest, Traffic
from extension.engine import corridor, plan, recalculate_remaining

pytestmark = pytest.mark.skipif(not (Path(__file__).parents[1] / 'data' / 'cuauhtemoc.graphml').exists(), reason='Red local no preparada')

DEPOT = dict(lat=19.4326, lon=-99.1332)
STOPS = [('P1', 19.435, -99.14), ('P2', 19.425, -99.145), ('P3', 19.44, -99.13),
         ('P4', 19.42, -99.135), ('P5', 19.445, -99.15), ('P6', 19.43, -99.16)]
FACTOR = 3          # la calle congestionada tarda el triple
RADIUS_M = 120      # ancho del corredor congestionado alrededor de la ruta


def stops_json():
    return [dict(id=s, lat=lat, lon=lon, demand_kg=100, service_min=2) for s, lat, lon in STOPS]


def congest_fraction(truck, fraction):
    """Corredor de zonas ×3 sobre la fracción inicial del trayecto, igual que el botón del dashboard."""
    zones, length = corridor(truck['legs'], fraction, radius=RADIUS_M, factor=FACTOR)
    return [Traffic(**z) for z in zones], length


def report(title, rows):
    print(f'\n--- {title} ---')
    for label, minutes in rows:
        print(f'{label:<45}{minutes:8.1f} min')


@pytest.fixture(scope='module')
def network():
    from extension.network import get_network
    return get_network()


@pytest.fixture(scope='module')
def fraction_results(network):
    """Un camión con 6 paradas. La congestión se reporta al salir del depósito (elapsed=0)."""
    request = PlanRequest(depot=DEPOT, stops=stops_json(), trucks=1)
    original = plan(network, request)
    results = {}
    for fraction in (0.5, 0.75):
        zones, length = congest_fraction(original['trucks'][0], fraction)
        updated = recalculate_remaining(network, original, request, 0, zones)
        results[fraction] = dict(original=original['trucks'][0], updated=updated, truck=updated['trucks'][0], zones=zones, length=length)
    return results


@pytest.mark.parametrize('fraction,label', [(0.75, '3/4'), (0.5, '1/2')])
def test_congestion_covers_fraction_of_route(fraction_results, fraction, label):
    """Casos 1 y 2: el recálculo atiende todo y nunca es peor que seguir la ruta original."""
    r = fraction_results[fraction]
    original, truck = r['original'], r['truck']
    normal = original['travel_seconds']
    without_program = truck['event_before_seconds']  # mismas calles, con congestión
    with_program = truck['event_after_seconds']      # ruta recalculada, con congestión
    report(f'Caso: congestión en {label} del trayecto ({r["length"] / 1000:.1f} km, {len(r["zones"])} zonas ×{FACTOR}; solo manejo)', [
        ('Ruta original sin congestión', normal / 60),
        ('Ruta original con congestión (sin EcoRoute)', without_program / 60),
        ('Ruta recalculada por EcoRoute', with_program / 60),
        ('Ahorro del recálculo', (without_program - with_program) / 60)])

    assert r['updated']['served_stops'] == len(STOPS)
    assert sorted(truck['stop_ids']) == sorted(original['stop_ids'])
    assert truck['legs'][-1]['destination_id'] == 'DEPOT'
    assert without_program > normal * 1.2, 'La congestión debe retrasar de forma notable la ruta original'
    assert with_program <= without_program + 1e-6, 'El recálculo nunca debe ser peor que no recalcular'
    assert with_program < without_program, 'Con tanta ruta congestionada debe existir un desvío que ahorre tiempo'


def test_more_congestion_means_more_delay(fraction_results):
    """Comparación entre los casos 1 y 2: 3/4 congestionado retrasa más que la mitad, con y sin EcoRoute."""
    half, three_quarters = fraction_results[0.5]['truck'], fraction_results[0.75]['truck']
    assert three_quarters['event_before_seconds'] > half['event_before_seconds']
    assert three_quarters['event_after_seconds'] >= half['event_after_seconds'] - 1e-6


def login(c, username, password):
    r = c.post('/api/v1/auth/login', json=dict(username=username, password=password))
    assert r.status_code == 200, r.text
    return {'Authorization': 'Bearer ' + r.json()['token']}


def test_driver_ignores_alert(client, admin):
    """Caso 3: la ruta se envía al conductor, aparece una congestión en su siguiente tramo,
    el conductor recibe la alerta con la ruta recalculada y decide seguir su ruta anterior."""
    c, h = client, admin
    driver = c.post('/api/v1/users', json=dict(username='juan', full_name='Juan', role='driver', password='secreto123'), headers=h).json()
    truck = c.post('/api/v1/trucks', json=dict(code='T-01', driver_id=driver['id']), headers=h).json()
    juan = login(c, 'juan', 'secreto123')

    run = c.post('/api/v1/plans', json=dict(depot=DEPOT, stops=stops_json(), truck_ids=[truck['id']]), headers=h)
    assert run.status_code == 200, run.text
    run = run.json()
    assert c.post(f"/api/v1/plans/{run['id']}/publish", json=dict(scenario='baseline'), headers=h).status_code == 200
    before_alert = c.get('/api/v1/my-route', headers=juan).json()
    assert before_alert['traffic'] == [] and before_alert['scenario'] == 'baseline'
    original = before_alert['route']

    # Congestión a mitad del segundo tramo; el camión ya va en el primero.
    target = original['legs'][1]['coordinates']
    mid = target[len(target) // 2]
    event = c.post('/api/v1/events', headers=h, json=dict(run_id=run['id'], elapsed_seconds=1, traffic=dict(lat=mid[0], lon=mid[1], radius_m=200, factor=8), target_unit=1))
    assert event.status_code == 200, event.text
    event = event.json()
    assert event['published'] is True

    # El conductor recibe la alerta: ve la congestión y la ruta nueva.
    alert = c.get('/api/v1/my-route', headers=juan).json()
    assert alert['run_id'] == event['id'] and alert['scenario'] == 'replanned'
    assert len(alert['traffic']) == 1
    ecoroute = alert['route']
    assert ecoroute == event['replanned']['trucks'][0]
    assert [r['edges'] for r in ecoroute['legs']] != [r['edges'] for r in original['legs']], 'La alerta debe traer una ruta distinta'
    assert ecoroute['legs'][0] == original['legs'][0], 'El tramo en curso no cambia'

    # Decide seguir por su ruta anterior: mismas calles, pero ahora con la congestión.
    ignored = event['without_program']['trucks'][0]
    assert [r['edges'] for r in ignored['legs']] == [r['edges'] for r in original['legs']]
    assert sorted(ignored['stop_ids']) == sorted(ecoroute['stop_ids']), 'Ambas opciones atienden las mismas paradas'
    penalty = ignored['total_seconds'] - ecoroute['total_seconds']
    report('Caso: el conductor ignora la alerta', [
        ('Ruta original sin congestión', original['total_seconds'] / 60),
        ('Sigue la ruta de EcoRoute', ecoroute['total_seconds'] / 60),
        ('Ignora la alerta y sigue su ruta', ignored['total_seconds'] / 60),
        ('Tiempo perdido por ignorar la alerta', penalty / 60)])
    assert penalty > 0, 'Ignorar la alerta debe costar tiempo'
    assert ignored['total_seconds'] > original['total_seconds'], 'La congestión sí afecta a quien no se desvía'


def test_unavoidable_congestion_at_stop(client, admin):
    """Caso 4: la congestión rodea una parada, así que ninguna ruta puede esquivarla.
    El sistema no abandona la parada, no empeora la ruta y reporta el retraso real."""
    c, h = client, admin
    run = c.post('/api/v1/plans', json=dict(depot=DEPOT, stops=stops_json(), trucks=3), headers=h).json()
    stop = next(s for s in STOPS if s[0] == 'P2')
    unit = next(i + 1 for i, t in enumerate(run['baseline']['trucks']) if 'P2' in t['stop_ids'])
    original = run['baseline']['trucks'][unit - 1]
    event = c.post('/api/v1/events', headers=h, json=dict(run_id=run['id'], elapsed_seconds=0, traffic=dict(lat=stop[1], lon=stop[2], radius_m=300, factor=6), target_unit=unit))
    assert event.status_code == 200, event.text
    event = event.json()

    replanned = event['replanned']
    assert replanned['served_stops'] == len(STOPS)
    assert 'P2' in replanned['trucks'][unit - 1]['stop_ids'], 'La parada congestionada se sigue atendiendo'
    for i in event['event']['impact']:
        assert i['after_min'] <= i['before_min'] + 1e-6, 'Ningún camión empeora'
    impact = event['event']['impact'][unit - 1]
    truck = replanned['trucks'][unit - 1]
    report('Caso: congestión inevitable alrededor de P2', [
        ('Ruta original sin congestión', original['total_seconds'] / 60),
        ('Ruta original con congestión (sin EcoRoute)', event['without_program']['trucks'][unit - 1]['total_seconds'] / 60),
        ('Ruta recalculada por EcoRoute', truck['total_seconds'] / 60),
        ('Retraso que el sistema no puede evitar', (truck['total_seconds'] - original['total_seconds']) / 60)])
    assert truck['total_seconds'] > original['total_seconds'], 'El retraso inevitable se reporta, no se oculta'
    assert impact['after_min'] * 60 > original['travel_seconds'], 'Ni recalculando se recupera el tiempo sin congestión'


def test_dashboard_scenario_buttons(client, admin):
    """Los cuatro botones del dashboard y la respuesta del conductor a la alerta."""
    c, h = client, admin
    driver = c.post('/api/v1/users', json=dict(username='juan', full_name='Juan', role='driver', password='secreto123'), headers=h).json()
    truck = c.post('/api/v1/trucks', json=dict(code='T-01', driver_id=driver['id']), headers=h).json()
    juan = login(c, 'juan', 'secreto123')
    run = c.post('/api/v1/plans', json=dict(depot=DEPOT, stops=stops_json(), truck_ids=[truck['id']]), headers=h).json()

    for kind in ['congest_75', 'congest_50', 'unavoidable']:
        r = c.post('/api/v1/scenarios', headers=h, json=dict(run_id=run['id'], kind=kind))
        assert r.status_code == 200, r.text
        result = r.json()
        info = result['scenario_test']
        assert info['kind'] == kind and info['unit'] == 1 and info['zones'] == result['event']['zones_added']
        assert len(result['traffic_events']) == info['zones']
        assert result['replanned']['served_stops'] == len(STOPS)
        eco, kept = result['replanned']['trucks'][0], result['kept']['trucks'][0]
        assert eco['total_seconds'] <= kept['total_seconds'] + 1e-6
    # Se puede seguir con una congestión aleatoria después de un corredor de muchas zonas.
    follow = c.post('/api/v1/events', headers=h, json=dict(run_id=result['id'], elapsed_seconds=1, scenario='replanned', traffic=dict(lat=19.435, lon=-99.14, radius_m=150, factor=4)))
    assert follow.status_code == 200, follow.text
    assert c.post('/api/v1/scenarios', headers=h, json=dict(run_id=run['id'], kind='congest_75', unit=2)).status_code == 422

    # Caso 3 con la ruta ya enviada: el conductor recibe la alerta y elige su ruta anterior.
    assert c.post(f"/api/v1/plans/{run['id']}/publish", json=dict(scenario='baseline'), headers=h).status_code == 200
    assert c.get('/api/v1/my-route', headers=juan).json()['alert'] is None
    assert c.post('/api/v1/my-route/decision', headers=juan, json=dict(run_id=run['id'], decision='own')).status_code == 422
    result = c.post('/api/v1/scenarios', headers=h, json=dict(run_id=run['id'], kind='driver_ignores', elapsed_seconds=1)).json()
    assert result['published'] is True
    mine = c.get('/api/v1/my-route', headers=juan).json()
    assert mine['run_id'] == result['id'] and mine['decision'] is None
    alert = mine['alert']
    assert alert['previous_route'] == result['kept']['trucks'][0]
    assert alert['previous_minutes'] > alert['ecoroute_minutes']
    assert c.get(f"/api/v1/plans/{result['id']}/decisions", headers=h).json() == []
    assert c.post('/api/v1/my-route/decision', headers=juan, json=dict(run_id=run['id'], decision='own')).status_code == 409
    assert c.post('/api/v1/my-route/decision', headers=h, json=dict(run_id=result['id'], decision='own')).status_code == 403
    r = c.post('/api/v1/my-route/decision', headers=juan, json=dict(run_id=result['id'], decision='own'))
    assert r.status_code == 200, r.text
    assert c.get('/api/v1/my-route', headers=juan).json()['decision']['decision'] == 'own'
    seen = c.get(f"/api/v1/plans/{result['id']}/decisions", headers=h).json()
    assert [(d['unit'], d['truck'], d['driver_name'], d['decision']) for d in seen] == [(1, 'T-01', 'Juan', 'own')]
