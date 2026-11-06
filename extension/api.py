import json
import sqlite3
from pathlib import Path
from datetime import datetime, timezone
from uuid import uuid4
from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, ConfigDict, model_validator
import networkx as nx
from . import store
from .auth import current_user, require_admin
from .engine import plan, evaluate_fixed, retime

router=APIRouter(prefix='/api/v1',tags=['Recolección'])
DB=Path(__file__).resolve().parent/'runs.sqlite3'
MAX_TRUCKS=10

class Point(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    lat:float=Field(ge=19.2,le=19.6)
    lon:float=Field(ge=-99.35,le=-98.95)

class Stop(Point):
    id:str=Field(min_length=1,max_length=60,pattern=r'^[\w-]+$')
    demand_kg:float=Field(default=0,ge=0,le=100000)
    service_min:float=Field(default=2,ge=0,le=120)

class Traffic(Point):
    radius_m:float=Field(default=250,gt=0,le=2000)
    factor:float=Field(default=3,ge=1,le=20)

class PlanRequest(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    depot:Point
    stops:Annotated[list[Stop],Field(min_length=1,max_length=30)]
    trucks:int=Field(default=3,ge=1,le=MAX_TRUCKS)
    capacity_kg:float|None=Field(default=None,gt=0,le=100000)
    traffic:Traffic|None=None
    # Camiones registrados; si se indican, definen el número de unidades y su capacidad.
    truck_ids:list[int]|None=Field(default=None,min_length=1,max_length=MAX_TRUCKS)
    @model_validator(mode='after')
    def unique(self):
        if any(p.id=='DEPOT' for p in self.stops):raise ValueError('DEPOT es un identificador reservado.')
        if len({p.id for p in self.stops})!=len(self.stops):raise ValueError('IDs de paradas repetidos.')
        if self.truck_ids is not None:
            if len(set(self.truck_ids))!=len(self.truck_ids):raise ValueError('Camiones repetidos.')
            self.trucks=len(self.truck_ids)
        return self


def graph():
    from .network import get_network
    return get_network()


def database():
    c=sqlite3.connect(DB,timeout=10)
    c.execute('CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, created TEXT, payload TEXT)')
    return c


def resolve_fleet(body):
    """Une las unidades del plan con los camiones registrados y sus capacidades."""
    if not body.truck_ids:return None,None
    with store.db() as c:
        rows={r['id']:r for r in c.execute('SELECT t.*, u.full_name AS driver_name FROM trucks t LEFT JOIN users u ON u.id=t.driver_id WHERE t.id IN (%s)'%','.join('?'*len(body.truck_ids)),body.truck_ids)}
    fleet,capacities=[],[]
    for unit,tid in enumerate(body.truck_ids,start=1):
        r=rows.get(tid)
        if r is None or not r['active']:raise HTTPException(422,f'El camión {tid} no existe o está inactivo.')
        capacity=r['capacity_kg'] if r['capacity_kg'] is not None else body.capacity_kg
        fleet.append(dict(unit=unit,id=r['id'],code=r['code'],description=r['description'],capacity_kg=capacity,driver_id=r['driver_id'],driver_name=r['driver_name']))
        capacities.append(capacity)
    return fleet,capacities


def stop_details(codes):
    """Nombre y dirección de los puntos registrados usados como paradas."""
    if not codes:return {}
    with store.db() as c:
        rows=c.execute('SELECT code,name,address FROM points WHERE code IN (%s)'%','.join('?'*len(codes)),codes).fetchall()
    found={r['code'].lower():r for r in rows}
    return {code:dict(name=found[code.lower()]['name'],address=found[code.lower()]['address']) for code in codes if code.lower() in found}


@router.post('/plans')
def create(body:PlanRequest,user:dict=Depends(require_admin)):
    fleet,capacities=resolve_fleet(body)
    try:
        g=graph(); baseline=plan(g,body,capacities=capacities)
        result=dict(id=uuid4().hex,created=datetime.now(timezone.utc).isoformat(),request=body.model_dump(),baseline=baseline,
                    fleet=fleet,stop_details=stop_details([s.id for s in body.stops]),created_by=user['username'],
                    notice='Prototipo académico. Congestión simulada y velocidades estimadas; no son datos operativos validados.')
        if body.traffic:
            affected=plan(g,body,body.traffic,capacities=capacities)
            fixed=evaluate_fixed(g,baseline,body.traffic)
            result.update(without_program=retime(g,baseline,[body.traffic],[0]),traffic_starts=[0])
            result.update(replanned=affected,comparison=dict(original_under_traffic_min=fixed,replanned_travel_min=affected['total_travel_min'],difference_min=fixed-affected['total_travel_min']))
        with database() as c:c.execute('INSERT INTO runs VALUES (?,?,?)',(result['id'],result['created'],json.dumps(result)))
        return result
    except (ValueError,nx.NetworkXNoPath,nx.NodeNotFound) as exc:raise HTTPException(422,str(exc)) from exc
    except Exception as exc:raise HTTPException(503,'No fue posible cargar la red o guardar el plan. Revisa la consola del servidor.') from exc

class CatalogPlanRequest(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    traffic:Traffic|None=None
    # Camiones elegidos en la planificación; sin valor se usan todos los activos con conductor.
    truck_ids:list[int]|None=Field(default=None,min_length=1,max_length=MAX_TRUCKS)

@router.post('/plans/from-catalog')
def create_from_catalog(body:CatalogPlanRequest,user:dict=Depends(require_admin)):
    """Planifica con el depósito, los puntos activos y los camiones activos con conductor."""
    with store.db() as c:
        depot=c.execute('SELECT * FROM points WHERE is_depot=1 AND active=1').fetchone()
        points=c.execute('SELECT * FROM points WHERE is_depot=0 AND active=1 ORDER BY code').fetchall()
        trucks=c.execute('SELECT id FROM trucks WHERE active=1 AND driver_id IS NOT NULL ORDER BY code').fetchall()
    if body.truck_ids is not None:
        chosen=set(body.truck_ids)
        if len(chosen)!=len(body.truck_ids):raise HTTPException(422,'Camiones repetidos.')
        if not chosen<={t['id'] for t in trucks}:raise HTTPException(422,'Sólo pueden elegirse camiones activos con conductor.')
        trucks=[t for t in trucks if t['id'] in chosen]
    if depot is None:raise HTTPException(422,'Falta el depósito: marca un punto activo como depósito en Puntos de recolección.')
    if not points:raise HTTPException(422,'No hay puntos de recolección activos.')
    if len(points)>30:raise HTTPException(422,f'Hay {len(points)} puntos activos; el máximo por plan es 30. Desactiva los que no se atienden en esta jornada.')
    if not trucks:raise HTTPException(422,'No hay camiones activos con conductor asignado.')
    if len(trucks)>MAX_TRUCKS:raise HTTPException(422,f'Máximo {MAX_TRUCKS} camiones por plan.')
    try:
        request=PlanRequest(depot=dict(lat=depot['lat'],lon=depot['lon']),truck_ids=[t['id'] for t in trucks],traffic=body.traffic,
                            stops=[dict(id=p['code'],lat=p['lat'],lon=p['lon'],demand_kg=p['demand_kg'],service_min=p['service_min']) for p in points])
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc
    return create(request,user)

@router.get('/plans')
def history(_:dict=Depends(require_admin)):
    with store.db() as c:published={r['run_id'] for r in c.execute('SELECT run_id FROM publications')}
    with database() as c:return [dict(id=i,created=d,published=i in published) for i,d in c.execute('SELECT id,created FROM runs ORDER BY created DESC LIMIT 50')]

def load_run(run_id:str):
    with database() as c:row=c.execute('SELECT payload FROM runs WHERE id=?',(run_id,)).fetchone()
    if not row:raise HTTPException(404,'Plan no encontrado')
    return json.loads(row[0])

@router.get('/plans/{run_id}')
def detail(run_id:str,_:dict=Depends(require_admin)):
    return load_run(run_id)

class PublishRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    scenario:str=Field(default='baseline',pattern='^(baseline|replanned)$')

@router.post('/plans/{run_id}/publish')
def publish(run_id:str,body:PublishRequest,user:dict=Depends(require_admin)):
    """Envía el escenario elegido a los conductores de los camiones del plan."""
    run=load_run(run_id)
    if not run.get('fleet'):raise HTTPException(422,'Este plan no usa camiones registrados; no puede enviarse a conductores.')
    if not run.get(body.scenario):raise HTTPException(422,'Escenario no disponible en este plan.')
    published=datetime.now(timezone.utc).isoformat()
    with store.db() as c:
        c.execute('INSERT INTO publications (run_id,scenario,published,published_by) VALUES (?,?,?,?)',(run_id,body.scenario,published,user['id']))
        ids=[f['id'] for f in run['fleet']]
        drivers=[r['full_name'] for r in c.execute('SELECT u.full_name FROM trucks t JOIN users u ON u.id=t.driver_id WHERE t.id IN (%s) ORDER BY t.code'%','.join('?'*len(ids)),ids)]
    return dict(run_id=run_id,scenario=body.scenario,published=published,drivers=drivers)

def traffic_zones(run,scenario):
    zones=run.get('traffic_events') or ([run['request']['traffic']] if run['request'].get('traffic') else [])
    if scenario=='replanned':return zones
    return zones[:-1] if run.get('event') else []

@router.get('/my-route')
def my_route(user:dict=Depends(current_user)):
    """Ruta publicada más reciente del camión asignado al conductor."""
    if user['role']!='driver':raise HTTPException(403,'Esta vista es sólo para conductores.')
    with store.db() as c:
        truck=c.execute('SELECT * FROM trucks WHERE driver_id=? AND active=1',(user['id'],)).fetchone()
        if truck is None:raise HTTPException(404,'No tienes un camión asignado. Consulta al personal administrativo.')
        publications=c.execute('SELECT * FROM publications ORDER BY id DESC LIMIT 200').fetchall()
    for pub in publications:
        try:run=load_run(pub['run_id'])
        except HTTPException:continue
        unit=next((f for f in run.get('fleet') or [] if f['id']==truck['id']),None)
        scenario=run.get(pub['scenario'])
        if unit is None or not scenario:continue
        route=scenario['trucks'][unit['unit']-1]
        stops={s['id']:s for s in run['request']['stops']};details=run.get('stop_details') or {}
        return dict(run_id=run['id'],plan_created=run['created'],published=pub['published'],scenario=pub['scenario'],
                    truck=dict(code=truck['code'],description=truck['description']),depot=run['request']['depot'],
                    route=route,stops=[dict(stops[s],**details.get(s,{})) for s in route['stop_ids']],
                    traffic=traffic_zones(run,pub['scenario']),notice=run['notice'])
    raise HTTPException(404,'Aún no hay una ruta publicada para tu camión.')

@router.get('/network')
def network(_:dict=Depends(current_user)):
    try:
        g=graph()
        roads=[]
        for u,v,d in g.edges(data=True):
            if d.get('geometry') is not None:roads.append([[float(y),float(x)] for x,y in d['geometry'].coords])
            else:roads.append([[float(g.nodes[n]['y']),float(g.nodes[n]['x'])] for n in (u,v)])
        return dict(roads=roads,attribution='© OpenStreetMap contributors · ODbL')
    except Exception as exc:raise HTTPException(503,'Red no disponible; verifica data/ y conexión inicial.') from exc

MAX_EVENTS=10

class EventRequest(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    run_id:str=Field(min_length=1,max_length=64)
    elapsed_seconds:float=Field(ge=0,le=10000000)
    scenario:str=Field(default='baseline',pattern='^(baseline|replanned)$')
    traffic:Traffic
    # Unidad cuya ruta se eligió para la congestión (sólo informativo).
    target_unit:int|None=Field(default=None,ge=1,le=MAX_TRUCKS)

@router.post('/events')
def event(body:EventRequest,user:dict=Depends(require_admin)):
    """Agrega una zona de congestión durante el recorrido y recalcula lo pendiente.
    Los eventos se encadenan: cada uno conserva las zonas anteriores."""
    from .engine import recalculate_remaining
    previous=load_run(body.run_id)
    request=PlanRequest(**previous['request']);original=previous.get(body.scenario)
    if original is None:raise HTTPException(422,'Escenario no disponible.')
    if previous.get('event'):
        zones=list(previous.get('traffic_events') or [previous['request']['traffic']])
        starts=list(previous.get('traffic_starts') or [0]*len(zones))
        if body.scenario=='baseline':zones,starts=zones[:-1],starts[:-1]  # el escenario base de un evento es el plan previo a esa zona
    else:
        zones=[request.traffic.model_dump()] if body.scenario=='replanned' and request.traffic else []
        starts=[0]*len(zones)
    # Ruta inicial que nunca se recalcula: referencia "sin el programa".
    original_plan=previous.get('original_plan') or previous['baseline']
    if len(zones)>=MAX_EVENTS:raise HTTPException(422,f'Máximo {MAX_EVENTS} congestiones por recorrido. Genera rutas nuevas para otra demostración.')
    zones.append(body.traffic.model_dump());starts.append(body.elapsed_seconds)
    try:
        updated=recalculate_remaining(graph(),original,request,body.elapsed_seconds,[Traffic(**z) for z in zones])
        impact=[dict(unit=t['truck_id'],before_min=t['event_before_seconds']/60,after_min=t['event_after_seconds']/60,
                     changed=[r['edges'] for r in t['legs']]!=[r['edges'] for r in o['legs']]) for t,o in zip(updated['trucks'],original['trucks'])]
        result=dict(id=uuid4().hex,created=datetime.now(timezone.utc).isoformat(),request=dict(request.model_dump(),traffic=body.traffic.model_dump()),baseline=original,replanned=updated,
                    fleet=previous.get('fleet'),stop_details=previous.get('stop_details'),traffic_events=zones,traffic_starts=starts,original_plan=original_plan,
                    without_program=retime(graph(),original_plan,[Traffic(**z) for z in zones],starts),
                    event=dict(elapsed_seconds=body.elapsed_seconds,parent_id=body.run_id,target_unit=body.target_unit,impact=impact,
                               notice='El evento se aplica al salir de la siguiente parada de cada camión. Conserva el tramo en curso y el servicio.'),notice=previous['notice'])
        with database() as c:c.execute('INSERT INTO runs VALUES (?,?,?)',(result['id'],result['created'],json.dumps(result)))
        # Si el recorrido ya estaba enviado, los conductores reciben la ruta recalculada.
        with store.db() as c:
            result['published']=c.execute('SELECT 1 FROM publications WHERE run_id=?',(body.run_id,)).fetchone() is not None
            if result['published']:
                c.execute('INSERT INTO publications (run_id,scenario,published,published_by) VALUES (?,?,?,?)',(result['id'],'replanned',datetime.now(timezone.utc).isoformat(),user['id']))
        return result
    except (ValueError,nx.NetworkXNoPath,nx.NodeNotFound) as exc:raise HTTPException(422,str(exc)) from exc
    except Exception as exc:raise HTTPException(503,'No fue posible recalcular el recorrido.') from exc
