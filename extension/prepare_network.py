"""Reconstrucción local desde la caché Overpass, sin reemplazar un grafo existente."""
import json
from pathlib import Path
import tempfile
import xml.etree.ElementTree as ET
import osmnx as ox
from shapely.geometry import shape

def main():
 root=Path(__file__).resolve().parents[1];target=root/'data'/'cuauhtemoc_drive.graphml'
 if target.exists():print('Grafo existente conservado.');return
 responses=[];boundary=None
 for f in (root/'cache').glob('*.json'):
  data=json.loads(f.read_text(encoding='utf-8'))
  if isinstance(data,dict) and 'elements' in data:responses.append(data)
  elif isinstance(data,list):
   for row in data:
    bbox=row.get('boundingbox')
    if bbox and float(bbox[1])-float(bbox[0])<.1 and row.get('geojson'):boundary=shape(row['geojson'])
 if not responses:raise RuntimeError('Caché Overpass no disponible.')
 osm=ET.Element('osm',version='0.6',generator='EcoRoute cached Overpass converter');seen=set()
 for response in responses:
  for el in response['elements']:
   kind=el['type']
   if kind not in ('node','way') or (kind,el['id']) in seen:continue
   seen.add((kind,el['id']));attrs={'id':str(el['id'])}
   if kind=='node':attrs.update(lat=str(el['lat']),lon=str(el['lon']))
   child=ET.SubElement(osm,kind,attrs)
   for n in el.get('nodes',[]):ET.SubElement(child,'nd',ref=str(n))
   for k,v in el.get('tags',{}).items():ET.SubElement(child,'tag',k=k,v=str(v))
 with tempfile.TemporaryDirectory() as tmp:
  xml=Path(tmp)/'cached.osm';ET.ElementTree(osm).write(xml,encoding='utf-8',xml_declaration=True)
  g=ox.graph_from_xml(xml,simplify=False,retain_all=False)
  if boundary is not None:g=ox.truncate.truncate_graph_polygon(g,boundary,truncate_by_edge=True)
  g=ox.simplify_graph(g);g=ox.add_edge_speeds(g);g=ox.add_edge_travel_times(g)
  target.parent.mkdir(exist_ok=True);ox.save_graphml(g,target)
 print(f'Red local: {len(g)} nodos, {g.number_of_edges()} aristas.')
if __name__=='__main__':main()
