"""Opt-in real OSM verification, isolated from the configured application database.

Run from the repository root with venv/Scripts/python.exe -B scripts/verify_peshawar.py.
Downloads real boundaries and a central Peshawar driving network. Results and raw
OSMnx GraphML stay in the gitignored .osm-cache directory; no hazards are invented.
"""
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ['DJANGO_SETTINGS_MODULE'] = 'core.test_settings'
import django
from django.conf import settings
assert settings.DATABASES['default']['NAME'] == ':memory:'
settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
settings.OSM_USER_AGENT = os.getenv('OSM_USER_AGENT') or 'FloodNav/1.0 (Peshawar navigation integration verification)'
settings.OSM_REQUEST_TIMEOUT = 45
django.setup()
from django.core.management import call_command
call_command('migrate', verbosity=0)
from geography.services import import_boundary, osm_client
from geography.models import Region
from roads.models import RoadEdge
from roads.services import import_roads
from navigation.graph import get_graph
from rest_framework.test import APIClient
from shapely.geometry import box, shape, mapping
import networkx as nx

print('Downloading real Pakistan, Khyber Pakhtunkhwa and Peshawar boundaries...', flush=True)
country = import_boundary(kind='country', location='Pakistan', code='PAK')
time.sleep(1.1)
province = import_boundary(kind='province', location='Khyber Pakhtunkhwa, Pakistan', parent_id=country.pk)
time.sleep(1.1)
district = import_boundary(kind='district', location='Peshawar District, Khyber Pakhtunkhwa, Pakistan', parent_id=province.pk)
window = shape(district.boundary).intersection(box(71.565, 34.005, 71.58, 34.02))
assert not window.is_empty
region = Region.objects.create(name='Central Peshawar verification window', district=district,
    boundary=dict(mapping(window)), osm_id=district.osm_id)
ox = osm_client()
ox.settings.overpass_rate_limit = False  # Avoid unbounded provider /status waits in this opt-in probe.
print('Downloading central Peshawar driving roads...', flush=True)
downloaded = ox.graph_from_polygon(window, network_type='drive', simplify=True, retain_all=True, truncate_by_edge=True)
folder = ROOT / '.osm-cache' / 'verification'
folder.mkdir(parents=True, exist_ok=True)
ox.save_graphml(downloaded, folder / 'peshawar.graphml')
first = import_roads(region.pk, graph=downloaded)
second = import_roads(region.pk, graph=downloaded)
assert first['edges'] == second['edges'] and second['created_edges'] == 0
graph = get_graph(region.pk)
oracle = nx.MultiDiGraph()
for edge in graph.edges.values():
    oracle.add_edge(edge.source, edge.target, key=edge.id, weight=edge.length_m)
component = max(nx.strongly_connected_components(oracle), key=len)
# Endpoints within the selected polygon, connected by real directed OSM arcs.
inside = [node for node in sorted(component) if window.covers(__import__('shapely').geometry.Point(graph.nodes[node]))]
assert len(inside) > 1
start = inside[0]
lengths = nx.single_source_dijkstra_path_length(oracle, start, weight='weight')
goal = max(inside[1:], key=lambda node: lengths[node])
body = {'region_id': region.pk,
    'source': dict(zip(('longitude', 'latitude'), graph.nodes[start])),
    'destination': dict(zip(('longitude', 'latitude'), graph.nodes[goal])), 'alternatives': 3}
client = APIClient()
checks = []
for algorithm in ('astar', 'dijkstra'):
    for mode in ('shortest', 'safest'):
        response = client.post('/api/navigation/routes/', {**body, 'algorithm': algorithm, 'mode': mode}, format='json')
        assert response.status_code == 200, response.data
        route = response.json()['routes'][0]
        assert abs(route['distance_m'] - lengths[goal]) < 0.01
        assert route['risk_level'] == 'unknown' and route['mean_risk'] is None
        assert route['travel_time_seconds'] > 0 and route['geometry']['type'] == 'LineString'
        checks.append({'algorithm': algorithm, 'mode': mode, 'distance_m': route['distance_m'],
                       'duration_seconds': route['travel_time_seconds'], 'risk_level': route['risk_level']})
response = client.post('/api/navigation/routes/alternatives/', body, format='json')
assert response.status_code == 200, response.data
alternatives = response.json()['routes']
assert len({tuple(r['edge_ids']) for r in alternatives}) == len(alternatives)
conditions = client.get('/api/roads/conditions/', {'region_id': region.pk, 'page_size': 100}).json()
assert conditions['count'] == RoadEdge.objects.filter(in_network=True).count()
assert all(f['properties']['condition'] == 'unknown' for f in conditions['features'])
assert client.get('/api/roads/conditions/hazards/', {'region_id': region.pk}).json()['features'] == []
assert client.get('/api/admin/roads/edges/').status_code == 401
time.sleep(1.1)
places = client.get('/api/geography/places/', {'q': 'Peshawar, Pakistan'})
assert places.status_code == 200, places.data
assert any(abs(row['latitude'] - 34) < 1 and abs(row['longitude'] - 71.5) < 1 for row in places.json()['results'])
report = {'region': region.name, 'bbox': list(window.bounds), 'import': first, 'idempotent_reimport': second,
    'oracle_distance_m': lengths[goal], 'checks': checks,
    'alternatives': [{'distance_m': r['distance_m'], 'risk_level': r['risk_level']} for r in alternatives],
    'source': body['source'], 'destination': body['destination'], 'place_search_results': len(places.json()['results']),
    'attribution': response.json()['attribution']}
(folder / 'peshawar-report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
print(json.dumps(report, indent=2), flush=True)
