"""Integración local con la red OSM incluida: sin descargas ni historial persistente."""
from pathlib import Path
import pytest

@pytest.mark.skipif(not (Path(__file__).parents[1]/'data'/'cuauhtemoc.graphml').exists(),reason='Red local no preparada')
def test_real_study_network(client,admin):
    stops=[('P1',19.435,-99.14),('P2',19.425,-99.145),('P3',19.44,-99.13),('P4',19.42,-99.135),('P5',19.445,-99.15),('P6',19.43,-99.16)]
    body=dict(depot=dict(lat=19.4326,lon=-99.1332),stops=[dict(id=s,lat=lat,lon=lon,demand_kg=100,service_min=2) for s,lat,lon in stops],trucks=3,traffic=dict(lat=19.4305,lon=-99.139,radius_m=250,factor=3))
    c,h=client,admin
    response=c.post('/api/v1/plans',json=body,headers=h);assert response.status_code==200,response.text
    result=response.json()
    for scenario in ['baseline','replanned']:
        p=result[scenario]
        assert p['served_stops']==6
        assert sorted(s for t in p['trucks'] for s in t['stop_ids'])==[s[0] for s in stops]
        assert all(t['legs'] and t['legs'][-1]['destination_id']=='DEPOT' for t in p['trucks'])
    event=c.post('/api/v1/events',headers=h,json=dict(run_id=result['id'],elapsed_seconds=120,traffic=body['traffic']))
    assert event.status_code==200,event.text
    assert event.json()['replanned']['served_stops']==6
    network=c.get('/api/v1/network',headers=h).json()
    assert 1000<len(network['roads'])<30000


@pytest.mark.skipif(not (Path(__file__).parents[1]/'data'/'cuauhtemoc.graphml').exists(),reason='Red local no preparada')
def test_live_traffic_on_next_leg(client,admin):
    """Como el dashboard: congestión a mitad del siguiente tramo de un camión, eventos encadenados."""
    stops=[('P1',19.435,-99.14),('P2',19.425,-99.145),('P3',19.44,-99.13),('P4',19.42,-99.135),('P5',19.445,-99.15),('P6',19.43,-99.16)]
    body=dict(depot=dict(lat=19.4326,lon=-99.1332),stops=[dict(id=s,lat=lat,lon=lon,demand_kg=100,service_min=2) for s,lat,lon in stops],trucks=3)
    c,h=client,admin
    run=c.post('/api/v1/plans',json=body,headers=h).json()
    for step in range(2):
        scenario='replanned' if step else 'baseline'
        plan=run[scenario]
        unit,truck=next((i+1,t) for i,t in enumerate(plan['trucks']) if len(t['legs'])>=2)
        target=truck['legs'][1]['coordinates'];mid=target[len(target)//2]
        traffic=dict(lat=mid[0],lon=mid[1],radius_m=200,factor=8)
        r=c.post('/api/v1/events',headers=h,json=dict(run_id=run['id'],elapsed_seconds=1,scenario=scenario,traffic=traffic,target_unit=unit))
        assert r.status_code==200,r.text
        run=r.json()
        assert len(run['traffic_events'])==step+1
        assert run['replanned']['served_stops']==6
        for i in run['event']['impact']:assert i['after_min']<=i['before_min']+1e-6
        impact=run['event']['impact'][unit-1]
        assert impact['changed'] and impact['after_min']<impact['before_min']
        # El tramo en curso se conserva.
        assert run['replanned']['trucks'][unit-1]['legs'][0]==plan['trucks'][unit-1]['legs'][0]
