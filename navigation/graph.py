from dataclasses import dataclass
import math
import time
import numpy as np
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone
from geography.models import active_regions
from geography.spatial import haversine
from roads.models import GraphRevision, RoadEdge
from roads.services import effective_restrictions, road_condition
from rest_framework.exceptions import APIException, ValidationError

class NetworkChanged(APIException):
    status_code = 409
    default_detail = 'Road conditions changed during routing. Recalculate the route.'

@dataclass(frozen=True)
class Edge:
    id: int
    source: int
    target: int
    length_m: float
    speed_kph: float
    speed_is_estimated: bool
    risk: float
    coordinates: tuple
    risk_known: bool = True
    reported_risk: float | None = None

@dataclass(frozen=True)
class Graph:
    version: int
    region_id: int
    nodes: dict
    edges: dict
    outgoing: dict
    incoming: dict
    heuristic_scale: float
    valid_until: object

def current_version():
    # No process-local version: a worker always sees committed DB restrictions.
    return GraphRevision.objects.filter(pk=1).values_list('version',flat=True).first() or 0

def build_graph(region_id, version):
    now = timezone.now()
    restrictions, expires = {}, []
    for row in effective_restrictions(now).filter(edge__region_id=region_id).values('edge_id','blocks_access','risk_level','expires_at'):
        restrictions.setdefault(row['edge_id'],[]).append(row)
        if row['expires_at']:
            expires.append(row['expires_at'])
    edges, nodes, outgoing, incoming = {}, {}, {}, {}
    scale = 1.0
    rows = RoadEdge.objects.filter(region_id=region_id,in_network=True,is_accessible=True).values(
        'id','source_id','target_id','source__longitude','source__latitude','target__longitude','target__latitude',
        'length_m','speed_kph','speed_is_estimated','risk_level','geometry')
    for row in rows.iterator(chunk_size=2000):
        active = restrictions.get(row['id'],[])
        from types import SimpleNamespace
        condition = road_condition(SimpleNamespace(risk_level=row['risk_level'], is_accessible=True),
                                   [SimpleNamespace(**r) for r in active])
        reported = condition['risk_level']
        risk = max(reported or 0, settings.ROUTING_UNKNOWN_RISK if row['risk_level'] is None else 0)
        if not condition['is_accessible']:
            continue
        start, end = row['source_id'], row['target_id']
        a, b = (row['source__longitude'],row['source__latitude']), (row['target__longitude'],row['target__latitude'])
        edge = Edge(row['id'],start,end,row['length_m'],row['speed_kph'],row['speed_is_estimated'],risk,
                    tuple(tuple(c) for c in row['geometry']['coordinates']), row['risk_level'] is not None, reported)
        edges[edge.id] = edge
        nodes[start], nodes[end] = a,b
        outgoing.setdefault(start,[]).append(edge.id)
        incoming.setdefault(end,[]).append(edge.id)
        direct = haversine(a,b)
        if direct > 0:
            scale = min(scale,edge.length_m/direct)
    return Graph(version,region_id,nodes,edges,{k:tuple(v) for k,v in outgoing.items()},
                 {k:tuple(v) for k,v in incoming.items()},scale,min(expires) if expires else None)

def get_graph(region_id):
    # Rechecking active parents also prevents use of a deactivated region's cache.
    if not active_regions().filter(pk=region_id).exists():
        raise ValidationError({'region_id':'Region is missing or inactive.'})
    for _ in range(3):
        version = current_version()
        key = f'routing:graph:v3:{region_id}'
        graph = cache.get(key) if settings.ROUTING_GRAPH_TTL > 0 else None
        if graph is not None and graph.version == version and (graph.valid_until is None or graph.valid_until > timezone.now()):
            return graph
        graph = build_graph(region_id,version)
        if version != current_version():
            continue
        ttl = settings.ROUTING_GRAPH_TTL
        if ttl > 0:
            if graph.valid_until:
                ttl = max(0.001,min(ttl,(graph.valid_until-timezone.now()).total_seconds()))
            cache.set(key,graph,timeout=ttl)
        return graph
    raise NetworkChanged()

def assert_current(graph):
    if graph.version != current_version() or (graph.valid_until is not None and graph.valid_until <= timezone.now()):
        raise NetworkChanged()

def nearest_node(graph, coordinate, *, destination=False, avoid_risk=0.7, max_distance=2000):
    from .algorithms import NoRoute
    # Include directed sinks/sources. Moving a sink to an earlier outgoing
    # intersection would incorrectly manufacture a route against a one-way road.
    ids = [node for node in graph.nodes if any(graph.edges[e].risk < avoid_risk
        for e in graph.outgoing.get(node,()) + graph.incoming.get(node,()))]
    if not ids:
        raise NoRoute('No accessible road nodes are available in this region.')
    # Vectorized haversine gives the actual nearest node, including near poles
    # and the antimeridian; latitude/longitude planar distance would be wrong.
    xy = np.radians(np.asarray([graph.nodes[node] for node in ids],dtype=float))
    lon,lat = map(math.radians,coordinate)
    h = np.sin((xy[:,1]-lat)/2)**2 + math.cos(lat)*np.cos(xy[:,1])*np.sin((xy[:,0]-lon)/2)**2
    index = int(np.argmin(h))
    distance = haversine(coordinate,graph.nodes[ids[index]])
    if distance > max_distance:
        raise NoRoute('No accessible road node is within the configured snapping distance.')
    return ids[index],distance
