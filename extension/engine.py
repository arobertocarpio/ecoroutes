"""Heurística determinista de recolección sobre un grafo dirigido.
Dijkstra resuelve cada trayecto; la asignación y orden no garantizan óptimo global.
"""
import math
import networkx as nx


def meters(a, b):
    lat1, lat2 = math.radians(a[0]), math.radians(b[0])
    dlat, dlon = lat2-lat1, math.radians(b[1]-a[1])
    h = math.sin(dlat/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin(dlon/2)**2
    return 6371000*2*math.asin(min(1, math.sqrt(h)))


def location(g, n):
    return [float(g.nodes[n]['y']), float(g.nodes[n]['x'])]


def snap(g, point):
    n = min(g, key=lambda n: meters(location(g, n), (point.lat, point.lon)))
    if meters(location(g, n), (point.lat, point.lon)) > 500:
        raise ValueError('Punto a más de 500 m de la red vial disponible.')
    return n


def prepare(g, traffic=None):
    """traffic: una zona de congestión, una lista de zonas o None. Si se traslapan, aplica el factor mayor."""
    zones = traffic if isinstance(traffic, (list, tuple)) else ([traffic] if traffic else [])
    h = nx.MultiDiGraph()
    h.add_nodes_from(g.nodes(data=True))
    for u,v,k,d in g.edges(keys=True,data=True):
        length, seconds = float(d['length']), float(d['travel_time'])
        if not all(math.isfinite(x) and x >= 0 for x in (length, seconds)):
            raise ValueError('La red contiene pesos inválidos.')
        multiplier = 1
        if zones:
            a,b = location(g,u),location(g,v)
            mid = ((a[0]+b[0])/2,(a[1]+b[1])/2)
            multiplier = max([z.factor for z in zones if meters(mid,(z.lat,z.lon)) <= z.radius_m], default=1)
        h.add_edge(u,v,key=k,**dict(d, simulated_time=seconds*multiplier))
    return h


def leg(g, a, b):
    nodes = nx.shortest_path(g,a,b,weight='simulated_time',method='dijkstra')
    coordinates = [location(g,a)]; distance=normal=affected=0; edges=[]
    for u,v in zip(nodes,nodes[1:]):
        key,e = min(g[u][v].items(),key=lambda item:item[1]['simulated_time']); edges.append([u,v,key])
        distance += float(e['length']); normal += float(e['travel_time']); affected += e['simulated_time']
        geom=e.get('geometry')
        if geom is not None:
            xy=[[float(y),float(x)] for x,y in geom.coords]
            if meters(xy[0],location(g,u)) > meters(xy[-1],location(g,u)):xy.reverse()
            coordinates.extend(xy[1:])
        else: coordinates.append(location(g,v))
    return dict(edges=edges,coordinates=coordinates,distance_m=distance,normal_seconds=normal,travel_seconds=affected)


def plan(g, request, traffic=None, capacities=None):
    """capacities: capacidad por camión (None = sin límite); por omisión usa capacity_kg global."""
    h=prepare(g,traffic); depot=snap(h,request.depot)
    capacities=list(capacities) if capacities is not None else [request.capacity_kg]*request.trucks
    points=[(p,snap(h,p)) for p in request.stops]
    # Comprobar ida y vuelta antes de asignar para no omitir paradas silenciosamente.
    for p,n in points:
        if not nx.has_path(h,depot,n) or not nx.has_path(h,n,depot):
            raise ValueError(f'Parada {p.id}: no existe recorrido de ida y vuelta al depósito.')
    trucks=[dict(truck_id=i+1,legs=[],stop_ids=[],load_kg=0.,service_seconds=0.,travel_seconds=0.,distance_m=0.,current=depot,capacity=capacities[i]) for i in range(request.trucks)]
    pending=points[:]
    while pending:
        candidates=[]
        for t in trucks:
            for idx,(p,n) in enumerate(pending):
                if t['capacity'] is not None and t['load_kg']+p.demand_kg>t['capacity']:continue
                route=leg(h,t['current'],n)
                # Minimizar la hora de terminación candidata distribuye trabajo entre unidades.
                finish=t['travel_seconds']+t['service_seconds']+route['travel_seconds']+p.service_min*60
                candidates.append((finish,t['truck_id'],idx,route))
        if not candidates:raise ValueError('La heurística no encontró una asignación con esta capacidad. Aumenta capacidad o camiones; no demuestra inviabilidad global.')
        _,tid,idx,route=min(candidates,key=lambda x:x[:3]);p,n=pending.pop(idx);t=trucks[tid-1]
        route.update(destination_id=p.id,service_seconds=p.service_min*60)
        t['legs'].append(route);t['stop_ids'].append(p.id);t['load_kg']+=p.demand_kg
        t['service_seconds']+=p.service_min*60;t['travel_seconds']+=route['travel_seconds'];t['distance_m']+=route['distance_m'];t['current']=n
    for t in trucks:
        if t['stop_ids']:
            r=leg(h,t['current'],depot);r.update(destination_id='DEPOT',service_seconds=0)
            t['legs'].append(r);t['travel_seconds']+=r['travel_seconds'];t['distance_m']+=r['distance_m']
        del t['current'],t['capacity']
        t['total_seconds']=t['travel_seconds']+t['service_seconds']
    return dict(trucks=trucks,total_distance_km=sum(t['distance_m'] for t in trucks)/1000,
                total_travel_min=sum(t['travel_seconds'] for t in trucks)/60,
                completion_min=max(t['total_seconds'] for t in trucks)/60,
                served_stops=sum(len(t['stop_ids']) for t in trucks),
                method='Heurística de terminación más temprana + Dijkstra; sin garantía de óptimo global')


def evaluate_fixed(g, original, traffic):
    """Evalúa exactamente las aristas originales con los nuevos costos."""
    h=prepare(g,traffic)
    return sum(h[u][v][k]['simulated_time'] for t in original['trucks'] for r in t['legs'] for u,v,k in r['edges'])/60


def edges_seconds(h, legs):
    """Tiempo de exactamente estas aristas con los costos de h."""
    return sum(h[u][v][k]['simulated_time'] for r in legs for u,v,k in r['edges'])


def retime(g, scenario, zones, starts):
    """Mismos trayectos sin recalcular, con la congestión que les toca.
    zones[i] entra en vigor en starts[i] segundos; cada tramo usa las zonas activas al iniciarlo."""
    import copy
    out=copy.deepcopy(scenario);mids={}
    def factor(u,v,active):
        if (u,v) not in mids:
            a,b=location(g,u),location(g,v);mids[u,v]=((a[0]+b[0])/2,(a[1]+b[1])/2)
        return max([z.factor for z in active if meters(mids[u,v],(z.lat,z.lon))<=z.radius_m],default=1)
    for t in out['trucks']:
        clock=0
        for r in t['legs']:
            active=[z for z,s in zip(zones,starts) if s<=clock]
            r['travel_seconds']=sum(float(g[u][v][k]['travel_time'])*factor(u,v,active) for u,v,k in r['edges'])
            clock+=r['travel_seconds']+r['service_seconds']
        t['travel_seconds']=sum(r['travel_seconds'] for r in t['legs']);t['total_seconds']=t['travel_seconds']+t['service_seconds']
        for k in [k for k in t if k.startswith('event_')]:del t[k]
    out.update(total_travel_min=sum(t['travel_seconds'] for t in out['trucks'])/60,completion_min=max(t['total_seconds'] for t in out['trucks'])/60,
               method='Ruta original sin recalcular, evaluada con la congestión')
    return out


def route_through(h, start, stops, depot):
    """Trayectos en el orden dado y regreso al depósito."""
    legs=[];position=start
    for p in stops:
        n=snap(h,p);r=leg(h,position,n);r.update(destination_id=p.id,service_seconds=p.service_min*60);legs.append(r);position=n
    if position!=depot:
        r=leg(h,position,depot);r.update(destination_id='DEPOT',service_seconds=0);legs.append(r)
    return legs


def nearest_order(h, start, stops):
    order=[];position=start;pending=list(stops)
    while pending:
        _,p=min(((leg(h,position,snap(h,p))['travel_seconds'],p) for p in pending),key=lambda x:(x[0],x[1].id))
        order.append(p);position=snap(h,p);pending.remove(p)
    return order


def recalculate_remaining(g, original, request, elapsed, traffic):
    """Aplica un evento en la siguiente parada segura de cada unidad.
    Conserva el tramo en curso y paradas servidas. Para lo pendiente compara dos opciones con Dijkstra
    bajo la congestión: mismo orden de paradas (sólo desvío) y reordenamiento por vecino más cercano;
    elige la de menor tiempo. Como el desvío puede repetir las calles originales, nunca empeora frente a
    seguir los trayectos anteriores.
    """
    import copy
    h=prepare(g,traffic);depot=snap(g,request.depot);points={p.id:p for p in request.stops}
    trucks=[]
    for old in original['trucks']:
        prefix=[];clock=0
        for r in old['legs']:
            if clock >= elapsed:break
            prefix.append(copy.deepcopy(r));clock+=r['travel_seconds']+r['service_seconds']
        completed={r['destination_id'] for r in prefix}
        pending=[points[s] for s in old['stop_ids'] if s not in completed]
        position=snap(g,points[prefix[-1]['destination_id']]) if prefix and prefix[-1]['destination_id']!='DEPOT' else depot
        options=[route_through(h,position,pending,depot)] if pending or position!=depot else [[]]
        if len(pending)>1:options.append(route_through(h,position,nearest_order(h,position,pending),depot))
        legs=prefix+min(options,key=lambda o:sum(r['travel_seconds'] for r in o))
        t=dict(truck_id=old['truck_id'],legs=legs,stop_ids=[r['destination_id'] for r in legs if r['destination_id']!='DEPOT'],load_kg=old['load_kg'],
               travel_seconds=sum(r['travel_seconds'] for r in legs),service_seconds=sum(r['service_seconds'] for r in legs),distance_m=sum(r['distance_m'] for r in legs),event_checkpoint_seconds=clock,
               # Viaje de todo el día bajo la congestión: sin recalcular vs. recalculado.
               event_before_seconds=edges_seconds(h,old['legs']),event_after_seconds=edges_seconds(h,legs))
        t['total_seconds']=t['travel_seconds']+t['service_seconds'];trucks.append(t)
    return dict(trucks=trucks,total_distance_km=sum(t['distance_m'] for t in trucks)/1000,total_travel_min=sum(t['travel_seconds'] for t in trucks)/60,
                completion_min=max(t['total_seconds'] for t in trucks)/60,served_stops=sum(len(t['stop_ids']) for t in trucks),
                method='Recálculo de pendientes en la siguiente parada segura; Dijkstra con desvío o reordenamiento, el de menor tiempo')


def corridor(legs, fraction, radius=120, factor=3, max_zones=150):
    """Zonas encadenadas que cubren la fracción inicial de estos tramos, medida en distancia.
    Cada zona se separa un radio de la anterior, así el corredor queda continuo.
    En rutas muy largas crece el radio para no pasar de max_zones."""
    coords=[]
    for r in legs:coords.extend(r['coordinates'] if not coords else r['coordinates'][1:])
    total=sum(meters(a,b) for a,b in zip(coords,coords[1:]))
    radius=max(radius,fraction*total/max_zones)
    zones,walked,next_center=[],0.,0.
    for a,b in zip(coords,coords[1:]):
        if walked>fraction*total:break
        if walked>=next_center:
            zones.append(dict(lat=a[0],lon=a[1],radius_m=radius,factor=factor));next_center=walked+radius
        walked+=meters(a,b)
    return zones,total
