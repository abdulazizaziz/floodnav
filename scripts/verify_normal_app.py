"""Read-only geography/routing checks through the normal React-to-Django proxy.

Uses the configured application database, never imports fixtures or changes road
conditions. An optional disposable citizen credential file exercises normal JWT
login/logout without changing any existing account.
"""
import json
import os
from pathlib import Path
import sys
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')
import django
django.setup()
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone
from geography.models import Region
from roads.models import RoadEdge, RoadNode

base = os.getenv('FLOODNAV_VERIFY_API', 'http://127.0.0.1:5173/api').rstrip('/')
session = requests.Session()
session.headers['Accept'] = 'application/json'


def get(path, **kwargs):
    response = session.get(base + '/' + path, timeout=40, **kwargs)
    assert response.status_code == 200, (path, response.status_code)
    return response.json()


def route(body, alternatives=False):
    response = session.post(base + '/navigation/routes/' + ('alternatives/' if alternatives else ''), json=body, timeout=45)
    assert response.status_code == 200, ('route', response.status_code, response.json().get('error'))
    return response.json()


executor = MigrationExecutor(connection)
assert not executor.migration_plan(executor.loader.graph.leaf_nodes()), 'Apply pending migrations first.'
region = Region.objects.get(name='Peshawar navigation', is_active=True)
assert RoadEdge.objects.filter(region=region, in_network=True).exists(), 'Import Peshawar roads first.'
source = get('geography/places/', params={'q': 'University of Peshawar, Pakistan'})['results'][0]
destination = get('geography/places/', params={'q': 'Peshawar Museum, Pakistan'})['results'][0]
body = {'region_id': region.pk, 'source': {k: source[k] for k in ('latitude', 'longitude')},
        'destination': {k: destination[k] for k in ('latitude', 'longitude')}}
checks = []
for algorithm in ('astar', 'dijkstra'):
    for mode in ('shortest', 'safest'):
        result = route({**body, 'algorithm': algorithm, 'mode': mode})
        item = result['routes'][0]
        assert item['geometry']['type'] == 'LineString' and len(item['geometry']['coordinates']) >= 2
        assert item['distance_m'] > 0 and item['travel_time_seconds'] > 0
        assert item['risk_level'] == 'unknown' and item['mean_risk'] is None
        checks.append({'algorithm': algorithm, 'mode': mode, 'distance_m': item['distance_m'],
                       'duration_seconds': item['travel_time_seconds'], 'risk_level': item['risk_level']})
assert abs(checks[0]['distance_m'] - checks[2]['distance_m']) < 0.01
alternative_routes = route({**body, 'alternatives': 3}, alternatives=True)['routes']
assert len(alternative_routes) >= 2
assert len({tuple(item['edge_ids']) for item in alternative_routes}) == len(alternative_routes)
conditions = get('roads/conditions/', params={'region_id': region.pk, 'page_size': 100})
assert conditions['count'] == RoadEdge.objects.filter(region=region, in_network=True).count()
assert all(feature['properties']['condition'] == 'unknown' for feature in conditions['features'])
reported = get('roads/conditions/', params={'region_id': region.pk, 'reported_only': 'true'})
assert reported['imported_count'] == conditions['count']
assert reported['count'] + reported['omitted_unassessed_count'] == conditions['count']
hazards = get('roads/conditions/hazards/', params={'region_id': region.pk})
revision = get('roads/conditions/revision/')
assert session.get(base + '/admin/roads/edges/', timeout=20).status_code == 401
authenticated = False
credentials = ROOT / '.osm-cache/setup-verification-user.json'
if credentials.is_file():
    user = json.loads(credentials.read_text(encoding='utf-8'))
    response = session.post(base + '/auth/jwt/create/', json={k: user[k] for k in ('username', 'password')}, timeout=20)
    assert response.status_code == 200
    tokens = response.json()
    headers = {'Authorization': 'Bearer ' + tokens['access']}
    assert get('auth/users/me/', headers=headers)['account_type'] == 'CITIZEN'
    assert session.get(base + '/admin/roads/edges/', headers=headers, timeout=20).status_code == 403
    assert session.post(base + '/auth/logout/', headers=headers, json={'refresh': tokens['refresh']}, timeout=20).status_code == 204
    authenticated = True
report = {'verified_at': timezone.now().isoformat(), 'database_engine': connection.vendor, 'api_base': base,
    'region_id': region.pk, 'region': region.name, 'osm_boundary': region.osm_id,
    'nodes': RoadNode.objects.filter(region=region).count(), 'directed_edges': conditions['count'],
    'unknown_edges': RoadEdge.objects.filter(region=region, risk_level__isnull=True, in_network=True).count(),
    'source': body['source'], 'destination': body['destination'], 'routing_checks': checks,
    'alternative_distances_m': [item['distance_m'] for item in alternative_routes],
    'reported_condition_segments': reported['count'], 'unassessed_segments': reported['omitted_unassessed_count'],
    'published_hazard_count': hazards['count'], 'condition_revision': revision['condition_revision'],
    'citizen_authentication_and_admin_denial': authenticated, 'pending_migrations': 0}
target = ROOT / '.osm-cache/normal-app-verification.json'
target.write_text(json.dumps(report, indent=2), encoding='utf-8')
print(json.dumps(report, indent=2), flush=True)
