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
    return zones[:-run['event'].get('zones_added',1)] if run.get('event') else []

def driver_assignment(user):
    """Camión del conductor, publicación más reciente que lo incluye, plan y unidad dentro del plan."""
    with store.db() as c:
        truck=c.execute('SELECT * FROM trucks WHERE driver_id=? AND active=1',(user['id'],)).fetchone()
        if truck is None:raise HTTPException(404,'No tienes un camión asignado. Consulta al personal administrativo.')
        publications=c.execute('SELECT * FROM publications ORDER BY id DESC LIMIT 200').fetchall()
    for pub in publications:
        try:run=load_run(pub['run_id'])
        except HTTPException:continue
        unit=next((f for f in run.get('fleet') or [] if f['id']==truck['id']),None)
        if unit is None or not run.get(pub['scenario']):continue
        return truck,pub,run,unit
    raise HTTPException(404,'Aún no hay una ruta publicada para tu camión.')

def route_alert(run,pub,unit):
    """Aviso al conductor cuando una congestión le cambió la ruta: ruta anterior con la congestión contra EcoRoute."""
    event=run.get('event')
    if pub['scenario']!='replanned' or not event or not run.get('kept'):return None
    impact=next((i for i in event['impact'] if i['unit']==unit['unit']),None)
    if not impact or not impact['changed']:return None
    previous=run['kept']['trucks'][unit['unit']-1];route=run['replanned']['trucks'][unit['unit']-1]
    stops={s['id']:s for s in run['request']['stops']};details=run.get('stop_details') or {}
    return dict(previous_minutes=previous['total_seconds']/60,ecoroute_minutes=route['total_seconds']/60,previous_route=previous,
                previous_stops=[dict(stops[s],**details.get(s,{})) for s in previous['stop_ids']])

@router.get('/my-route')
def my_route(user:dict=Depends(current_user)):
    """Ruta publicada más reciente del camión asignado al conductor."""
    if user['role']!='driver':raise HTTPException(403,'Esta vista es sólo para conductores.')
    truck,pub,run,unit=driver_assignment(user)
    route=run[pub['scenario']]['trucks'][unit['unit']-1]
    stops={s['id']:s for s in run['request']['stops']};details=run.get('stop_details') or {}
    with store.db() as c:decision=c.execute('SELECT decision,decided FROM decisions WHERE run_id=? AND truck_id=?',(run['id'],truck['id'])).fetchone()
    return dict(run_id=run['id'],plan_created=run['created'],published=pub['published'],scenario=pub['scenario'],
                truck=dict(code=truck['code'],description=truck['description']),depot=run['request']['depot'],
                route=route,stops=[dict(stops[s],**details.get(s,{})) for s in route['stop_ids']],
                traffic=traffic_zones(run,pub['scenario']),fresh_zones=(run.get('event') or {}).get('zones_added',1),
                alert=route_alert(run,pub,unit),decision=dict(decision) if decision else None,
                # Ruta antes del último recálculo, para mostrar en el mapa qué cambió.
                previous_route=run['baseline']['trucks'][unit['unit']-1] if pub['scenario']=='replanned' and run.get('event') else None,
                notice=run['notice'])

class DecisionRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    run_id:str=Field(min_length=1,max_length=64)
    decision:str=Field(pattern='^(ecoroute|own)$')

@router.post('/my-route/decision')
def decide(body:DecisionRequest,user:dict=Depends(current_user)):
    """El conductor responde al aviso: seguir la ruta de EcoRoute o su ruta anterior."""
    if user['role']!='driver':raise HTTPException(403,'Esta acción es sólo para conductores.')
    truck,pub,run,unit=driver_assignment(user)
    if run['id']!=body.run_id:raise HTTPException(409,'Tu ruta cambió. Actualiza la pantalla.')
    if route_alert(run,pub,unit) is None:raise HTTPException(422,'Tu ruta no tiene un aviso de congestión pendiente.')
    decided=datetime.now(timezone.utc).isoformat()
    with store.db() as c:c.execute('INSERT OR REPLACE INTO decisions (run_id,truck_id,driver_id,decision,decided) VALUES (?,?,?,?,?)',(run['id'],truck['id'],user['id'],body.decision,decided))
    return dict(run_id=run['id'],decision=body.decision,decided=decided)

@router.get('/plans/{run_id}/decisions')
def decisions(run_id:str,_:dict=Depends(require_admin)):
    """Respuesta de cada conductor al aviso de congestión de este plan."""
    run=load_run(run_id);units={f['id']:f for f in run.get('fleet') or []}
    with store.db() as c:rows=c.execute('SELECT * FROM decisions WHERE run_id=?',(run_id,)).fetchall()
    return [dict(unit=units[r['truck_id']]['unit'],truck=units[r['truck_id']]['code'],driver_name=units[r['truck_id']]['driver_name'],decision=r['decision'],decided=r['decided']) for r in rows if r['truck_id'] in units]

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
MAX_ZONES=200

class EventRequest(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    run_id:str=Field(min_length=1,max_length=64)
    elapsed_seconds:float=Field(ge=0,le=10000000)
    scenario:str=Field(default='baseline',pattern='^(baseline|replanned)$')
    traffic:Traffic
    # Unidad cuya ruta se eligió para la congestión (sólo informativo).
    target_unit:int|None=Field(default=None,ge=1,le=MAX_TRUCKS)

def apply_traffic(previous,scenario,elapsed,new_zones,target_unit,user,extra=None):
    """Agrega zonas de congestión durante el recorrido y recalcula lo pendiente.
    Los eventos se encadenan: cada uno conserva las zonas anteriores."""
    from .engine import recalculate_remaining
    request=PlanRequest(**previous['request']);original=previous.get(scenario)
    if original is None:raise HTTPException(422,'Escenario no disponible.')
    prior=previous.get('event') or {}
    if prior:
        zones=list(previous.get('traffic_events') or [previous['request']['traffic']])
        starts=list(previous.get('traffic_starts') or [0]*len(zones))
        if scenario=='baseline':  # el escenario base de un evento es el plan previo a esas zonas
            n=prior.get('zones_added',1);zones,starts=zones[:-n],starts[:-n]
    else:
        zones=[request.traffic.model_dump()] if scenario=='replanned' and request.traffic else []
        starts=[0]*len(zones)
    depth=prior.get('depth')
    depth=len(zones) if depth is None else depth-(1 if scenario=='baseline' and prior else 0)
    # Ruta inicial que nunca se recalcula: referencia "sin el programa".
    original_plan=previous.get('original_plan') or previous['baseline']
    if depth>=MAX_EVENTS:raise HTTPException(422,f'Máximo {MAX_EVENTS} congestiones por recorrido. Genera rutas nuevas para otra demostración.')
    if len(zones)+len(new_zones)>MAX_ZONES:raise HTTPException(422,'Demasiadas zonas de congestión en este recorrido. Genera rutas nuevas para otra demostración.')
    zones+=[z.model_dump() for z in new_zones];starts+=[elapsed]*len(new_zones)
    try:
        g=graph();traffic=[Traffic(**z) for z in zones]
        updated=recalculate_remaining(g,original,request,elapsed,traffic)
        impact=[dict(unit=t['truck_id'],before_min=t['event_before_seconds']/60,after_min=t['event_after_seconds']/60,
                     changed=[r['edges'] for r in t['legs']]!=[r['edges'] for r in o['legs']]) for t,o in zip(updated['trucks'],original['trucks'])]
        result=dict(id=uuid4().hex,created=datetime.now(timezone.utc).isoformat(),request=dict(request.model_dump(),traffic=new_zones[-1].model_dump()),baseline=original,replanned=updated,
                    fleet=previous.get('fleet'),stop_details=previous.get('stop_details'),traffic_events=zones,traffic_starts=starts,original_plan=original_plan,
                    without_program=retime(g,original_plan,traffic,starts),
                    # Ruta anterior sin recalcular este evento: lo que recorre quien ignora el aviso.
                    kept=retime(g,original,traffic,starts),
                    event=dict(elapsed_seconds=elapsed,parent_id=previous['id'],target_unit=target_unit,impact=impact,zones_added=len(new_zones),depth=depth+1,
                               notice='El evento se aplica al salir de la siguiente parada de cada camión. Conserva el tramo en curso y el servicio.'),notice=previous['notice'],**(extra or {}))
        with database() as c:c.execute('INSERT INTO runs VALUES (?,?,?)',(result['id'],result['created'],json.dumps(result)))
        # Si el recorrido ya estaba enviado, los conductores reciben la ruta recalculada.
        with store.db() as c:
            result['published']=c.execute('SELECT 1 FROM publications WHERE run_id=?',(previous['id'],)).fetchone() is not None
            if result['published']:
                c.execute('INSERT INTO publications (run_id,scenario,published,published_by) VALUES (?,?,?,?)',(result['id'],'replanned',datetime.now(timezone.utc).isoformat(),user['id']))
        return result
    except (ValueError,nx.NetworkXNoPath,nx.NodeNotFound) as exc:raise HTTPException(422,str(exc)) from exc
    except Exception as exc:raise HTTPException(503,'No fue posible recalcular el recorrido.') from exc

@router.post('/events')
def event(body:EventRequest,user:dict=Depends(require_admin)):
    """Agrega una zona de congestión durante el recorrido y recalcula lo pendiente."""
    return apply_traffic(load_run(body.run_id),body.scenario,body.elapsed_seconds,[body.traffic],body.target_unit,user)

SCENARIOS={
    'congest_75':dict(title='Caso 1 · Se congestionan 3/4 del trayecto',fraction=.75),
    'congest_50':dict(title='Caso 2 · Se congestiona la mitad del trayecto',fraction=.5),
    'driver_ignores':dict(title='Caso 3 · El conductor recibe la alerta y decide'),
    'unavoidable':dict(title='Caso 4 · Congestión inevitable alrededor de una parada'),
}

class ScenarioRequest(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    run_id:str=Field(min_length=1,max_length=64)
    kind:str=Field(pattern='^(congest_75|congest_50|driver_ignores|unavoidable)$')
    elapsed_seconds:float=Field(default=0,ge=0,le=10000000)
    scenario:str=Field(default='baseline',pattern='^(baseline|replanned)$')
    unit:int|None=Field(default=None,ge=1,le=MAX_TRUCKS)

def pending_legs(truck,elapsed):
    """Tramos que el recálculo todavía puede cambiar: los que no han empezado."""
    clock=0
    for i,r in enumerate(truck['legs']):
        if clock>=elapsed:return truck['legs'][i:]
        clock+=r['travel_seconds']+r['service_seconds']
    return []

@router.post('/scenarios')
def scenario(body:ScenarioRequest,user:dict=Depends(require_admin)):
    """Escenarios de prueba para la demostración: genera la congestión sobre la ruta de una unidad."""
    from .engine import corridor
    previous=load_run(body.run_id);plan_=previous.get(body.scenario)
    if plan_ is None:raise HTTPException(422,'Escenario no disponible.')
    trucks=plan_['trucks']
    if body.unit is not None and body.unit>len(trucks):raise HTTPException(422,f'El plan sólo tiene {len(trucks)} unidades.')
    candidates=[body.unit] if body.unit else range(1,len(trucks)+1)
    pending={u:pending_legs(trucks[u-1],body.elapsed_seconds) for u in candidates}
    spec=SCENARIOS[body.kind];info=dict(kind=body.kind,title=spec['title'],elapsed_seconds=body.elapsed_seconds)
    late=' pendiente' if body.elapsed_seconds>0 else ''
    if body.kind in ('congest_75','congest_50'):
        usable=[u for u in candidates if pending[u]]
        if not usable:raise HTTPException(422,'La unidad ya no tiene tramos pendientes. Reinicia la simulación.')
        unit=max(usable,key=lambda u:sum(r['distance_m'] for r in pending[u]))
        zones,length=corridor(pending[unit],spec['fraction'])
        info.update(fraction=spec['fraction'],route_km=length/1000,
                    description=f"Se congestiona (×3) el {spec['fraction']:.0%} inicial del trayecto{late} de la unidad {unit}: {length/1000:.1f} km de ruta, {len(zones)} zonas encadenadas.")
    elif body.kind=='driver_ignores':
        options=[(u,r) for u in candidates for r in pending[u][:2] if len(r['coordinates'])>=3]
        if not options:raise HTTPException(422,'No quedan tramos pendientes para colocar la congestión. Reinicia la simulación.')
        unit,target=max(options,key=lambda o:o[1]['distance_m'])
        mid=target['coordinates'][len(target['coordinates'])//2]
        zones=[dict(lat=mid[0],lon=mid[1],radius_m=200,factor=8)]
        info.update(description=f"Congestión ×8 a mitad del tramo hacia {target['destination_id']} de la unidad {unit}. El conductor recibe el aviso en su pantalla y elige entre la ruta de EcoRoute y su ruta anterior.")
    else:
        options=[(u,r['destination_id']) for u in candidates for r in pending[u] if r['destination_id']!='DEPOT']
        if not options:raise HTTPException(422,'No quedan paradas pendientes. Reinicia la simulación.')
        unit,stop_id=options[0]
        stop=next(s for s in previous['request']['stops'] if s['id']==stop_id)
        zones=[dict(lat=stop['lat'],lon=stop['lon'],radius_m=300,factor=6)]
        info.update(stop_id=stop_id,description=f"Congestión ×6 de 300 m alrededor de la parada {stop_id} de la unidad {unit}. Toda ruta hacia la parada cruza la congestión, así que no se puede esquivar.")
    info.update(unit=unit,zones=len(zones))
    return apply_traffic(previous,body.scenario,body.elapsed_seconds,[Traffic(**z) for z in zones],unit,user,extra=dict(scenario_test=info))
