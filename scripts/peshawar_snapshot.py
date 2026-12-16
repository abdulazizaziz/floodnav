"""Read the real OSM snapshot used for offline HTTP/browser verification."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def seed():
    from django.conf import settings
    assert settings.DATABASES['default']['NAME'] == ':memory:', 'Verification data may only be seeded in an in-memory test database.'
    import networkx as nx
    from shapely.geometry import shape
    from geography.models import Country, Province, District, Region
    from roads.services import import_roads
    snapshot = json.loads((ROOT / 'roads/fixtures/peshawar.json').read_text(encoding='utf-8'))
    parents = snapshot['boundaries']
    country = Country.objects.create(code='PAK', **parents['country'])
    province = Province.objects.create(country=country, **parents['province'])
    district = District.objects.create(province=province, **parents['district'])
    region = Region.objects.create(district=district, name=snapshot['region'], boundary=snapshot['boundary'])
    graph = nx.MultiDiGraph(crs='epsg:4326')
    for node in snapshot['nodes']:
        graph.add_node(node['id'], x=node['x'], y=node['y'])
    for item in snapshot['edges']:
        attrs = dict(item['attributes'])
        if attrs.get('geometry'):
            attrs['geometry'] = shape(attrs['geometry'])
        graph.add_edge(item['source'], item['target'], key=item['key'], **attrs)
    import_roads(region.pk, graph=graph)
    return region, snapshot['source'], snapshot['destination']


if __name__ == '__main__':
    # Export cached upstream data after running verify_peshawar.py successfully.
    import osmnx as ox
    from shapely.geometry import box, mapping, shape
    downloaded = ox.load_graphml(ROOT / '.osm-cache/verification/peshawar.graphml')
    report = json.loads((ROOT / '.osm-cache/verification/peshawar-report.json').read_text(encoding='utf-8'))
    boundaries = {}
    kinds = {'Pakistan': 'country', 'Khyber Pakhtunkhwa': 'province', 'Peshawar District': 'district'}
    for path in (ROOT / '.osm-cache').glob('*.json'):
        data = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(data, list) and data and data[0].get('name') in kinds:
            row = data[0]
            boundaries[kinds[row['name']]] = {'name': row['name'], 'osm_id': f"{row['osm_type']}:{row['osm_id']}",
                'boundary': mapping(shape(row['geojson']).simplify(0.001, preserve_topology=True))}
    assert len(boundaries) == 3
    nodes = [{'id': key, 'x': value['x'], 'y': value['y']} for key, value in downloaded.nodes(data=True)]
    edges = []
    for u, v, key, attrs in downloaded.edges(keys=True, data=True):
        data = {k: attrs[k] for k in ('osmid', 'name', 'highway', 'length', 'oneway', 'maxspeed') if k in attrs}
        if attrs.get('geometry') is not None:
            data['geometry'] = mapping(attrs['geometry'])
        edges.append({'source': u, 'target': v, 'key': key, 'attributes': data})
    snapshot = {'region': report['region'], 'boundary': mapping(box(*report['bbox'])), 'boundaries': boundaries,
        'source': report['source'], 'destination': report['destination'], 'nodes': nodes, 'edges': edges,
        'provenance': {'downloaded': '2026-12-16', 'provider': 'https://lz4.overpass-api.de/api',
            'attribution': report['attribution'], 'note': 'Real OSM snapshot; parent boundaries simplified to 0.001 degrees for test size. No condition assessments.'}}
    destination = ROOT / 'roads/fixtures/peshawar.json'
    destination.parent.mkdir(exist_ok=True)
    destination.write_text(json.dumps(snapshot, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print(f'Wrote {destination.stat().st_size} bytes of real OSM data to {destination}')
