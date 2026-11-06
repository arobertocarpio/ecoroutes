import copy
import networkx as nx
import pytest
from extension import api
from extension.api import PlanRequest, Traffic
from extension.engine import plan,leg,prepare,evaluate_fixed,recalculate_remaining

@pytest.fixture
def g():
    g=nx.MultiDiGraph()
    for n,x,y in [(1,-99.14,19.43),(2,-99.139,19.43),(3,-99.14,19.431),(4,-99.139,19.431)]:g.add_node(n,x=x,y=y)
    for a,b in [(1,2),(1,3),(3,4),(4,2),(2,3)]:
        for u,v in [(a,b),(b,a)]:g.add_edge(u,v,length=100,travel_time=10)
    g.add_edge(1,2,length=50,travel_time=20)
    return g

@pytest.fixture
def request_body():
    return dict(depot=dict(lat=19.43,lon=-99.14),stops=[dict(id='A',lat=19.43,lon=-99.139,demand_kg=10,service_min=1),dict(id='B',lat=19.431,lon=-99.139,demand_kg=10,service_min=1)],trucks=3)

def test_parallel_edges_and_traffic(g):
    before=copy.deepcopy(g)
    t=Traffic(lat=19.43,lon=-99.1395,radius_m=25,factor=10)
    assert leg(prepare(g),1,2)['travel_seconds']==10
    assert leg(prepare(g),1,2)['distance_m']==100
    assert leg(prepare(g,t),1,2)['travel_seconds']==20
    assert nx.utils.graphs_equal(before,g)

def test_all_stops_once_return_and_capacity(g,request_body):
    r=PlanRequest(**request_body,capacity_kg=10);p=plan(g,r)
    assert sorted(s for t in p['trucks'] for s in t['stop_ids'])==['A','B']
    assert all(t['load_kg']<=10 for t in p['trucks'])
    assert all(t['legs'][-1]['destination_id']=='DEPOT' for t in p['trucks'] if t['legs'])
    assert sum(t['service_seconds'] for t in p['trucks'])==120
    traffic=Traffic(lat=19.43,lon=-99.1395,radius_m=25,factor=10)
    assert evaluate_fixed(g,p,traffic)>p['total_travel_min']

def test_disconnected_and_capacity_errors(g,request_body):
    r=PlanRequest(**dict(request_body,trucks=1),capacity_kg=5)
    with pytest.raises(ValueError):plan(g,r)
    g.remove_edges_from(list(g.in_edges(2,keys=True)))
    with pytest.raises(ValueError):plan(g,PlanRequest(**request_body))

def test_dynamic_keeps_current_leg(g,request_body):
    r=PlanRequest(**request_body);p=plan(g,r)
    q=recalculate_remaining(g,p,r,5,Traffic(lat=19.43,lon=-99.1395,radius_m=25,factor=10))
    for a,b in zip(p['trucks'],q['trucks']):
        if a['legs']:assert a['legs'][0]==b['legs'][0]
    assert q['served_stops']==2

def test_api_persistence_validation_and_original(monkeypatch,client,admin,g,request_body):
    monkeypatch.setattr(api,'graph',lambda:g)
    c,h=client,admin
    assert c.get('/health').status_code==200
    assert c.get('/dashboard/').status_code==200
    assert c.post('/api/v1/plans',json=request_body).status_code==401
    r=c.post('/api/v1/plans',json=request_body,headers=h);assert r.status_code==200,r.text
    run=r.json();assert c.get('/api/v1/plans/'+run['id'],headers=h).json()==run
    assert len(c.get('/api/v1/plans',headers=h).json())==1
    event=c.post('/api/v1/events',headers=h,json=dict(run_id=run['id'],elapsed_seconds=5,traffic=dict(lat=19.43,lon=-99.1395,radius_m=25,factor=10)))
    assert event.status_code==200,event.text
    assert event.json()['replanned']['served_stops']==2
    assert c.get('/api/v1/plans/missing',headers=h).status_code==404
    invalid=copy.deepcopy(request_body);invalid['stops']*=2
    assert c.post('/api/v1/plans',json=invalid,headers=h).status_code==422
    invalid=copy.deepcopy(request_body);invalid['depot']['lat']=0
    assert c.post('/api/v1/plans',json=invalid,headers=h).status_code==422
    invalid=copy.deepcopy(request_body);invalid['stops'][0]['lat']=19.59
    assert c.post('/api/v1/plans',json=invalid,headers=h).status_code==422
