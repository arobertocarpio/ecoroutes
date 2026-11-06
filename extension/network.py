"""Grafo acotado independiente: no altera el grafo ni el caché del backend original."""
from functools import lru_cache
from threading import Lock
from pathlib import Path
import json
import osmnx as ox
from shapely.geometry import shape, box

ROOT=Path(__file__).resolve().parents[1]
PATH=ROOT/'extension'/'data'/'cuauhtemoc.graphml'
_lock=Lock()

@lru_cache(maxsize=1)
def get_network():
    with _lock:
        if PATH.exists():return ox.load_graphml(PATH)
        source=ROOT/'data'/'cuauhtemoc_drive.graphml'
        if not source.exists():
            raise ValueError('Falta la red original. Ejecuta python -m extension.prepare_network.')
        polygon=None
        for f in (ROOT/'cache').glob('*.json'):
            # La respuesta geocodificada es pequeña; evitar releer la caché Overpass.
            if f.stat().st_size>2_000_000:continue
            rows=json.loads(f.read_text(encoding='utf-8'))
            if isinstance(rows,list):
                for row in rows:
                    bounds=row.get('boundingbox')
                    if bounds and row.get('geojson') and float(bounds[1])-float(bounds[0])<.1:
                        polygon=shape(row['geojson']);break
        if polygon is None:raise ValueError('No se encontró el polígono de Cuauhtémoc en la caché original.')
        g=ox.load_graphml(source)
        g=ox.truncate.truncate_graph_polygon(g,polygon,truncate_by_edge=True)
        if not all('travel_time' in d for _,_,d in g.edges(data=True)):
            g=ox.add_edge_travel_times(ox.add_edge_speeds(g))
        PATH.parent.mkdir(exist_ok=True)
        ox.save_graphml(g,PATH)
        return g

if __name__=='__main__':
    g=get_network();print(f'Red de estudio lista: {len(g)} nodos, {g.number_of_edges()} aristas.',flush=True)
