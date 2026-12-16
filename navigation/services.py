import time
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from django.conf import settings
from rest_framework.exceptions import APIException
from geography.spatial import ATTRIBUTION
from .algorithms import dijkstra, astar, alternatives, NoRoute, SearchBudgetExceeded
from .graph import get_graph, assert_current, nearest_node

class RouteNotFound(APIException):
    status_code = 404
    default_detail = 'No accessible route exists.'

class RoutingUnavailable(APIException):
    status_code = 503
    default_detail = 'Routing exceeded the computation budget. Try a smaller region or fewer alternatives.'

def as_coordinate(data):
    return (data['longitude'],data['latitude'])

def render_path(graph, path):
    coords, distance, duration, risk_distance = [], 0.0, 0.0, 0.0
    estimated, unknown_distance, max_risk = False, 0.0, None
    for edge_id in path.edges:
        edge = graph.edges[edge_id]
        distance += edge.length_m
        duration += edge.length_m / (edge.speed_kph / 3.6)
        risk_distance += edge.length_m * edge.risk
        if not edge.risk_known:
            unknown_distance += edge.length_m
        if edge.reported_risk is not None:
            max_risk = max(max_risk or 0, edge.reported_risk)
        estimated |= edge.speed_is_estimated
        points = list(edge.coordinates)
        coords.extend(points[1:] if coords and coords[-1] == points[0] else points)
    if not coords:
        coords = [graph.nodes[path.nodes[0]],graph.nodes[path.nodes[0]]]
    return {'node_ids':path.nodes,'edge_ids':path.edges,'distance_m':round(distance,3),
        'travel_time_seconds':round(duration,3),'travel_time_is_estimated':True,
        'uses_estimated_speed':estimated,'weighted_cost':round(path.cost,3),
        'mean_risk':round(risk_distance/distance,6) if distance and not unknown_distance else None,
        'risk_level': 'unknown' if unknown_distance or not distance else 'high' if (max_risk or 0) >= 0.5 else 'moderate' if (max_risk or 0) > 0 else 'low',
        'max_reported_risk': max_risk,
        'unknown_distance_m': round(unknown_distance,3),
        'risk_coverage': round(1-unknown_distance/distance,6) if distance else 0,
        'visited_nodes':path.visited,'geometry':{'type':'LineString','coordinates':coords}}

def compute(data, graph, *, operation='route'):
    """Pure graph computation: workers need no database connections."""
    started = time.perf_counter()
    deadline = started + settings.ROUTING_MAX_SECONDS
    threshold = data.get('max_risk',settings.ROUTING_HAZARD_THRESHOLD)
    start, source_distance = nearest_node(graph,as_coordinate(data['source']),avoid_risk=threshold,
                                         max_distance=settings.ROUTING_MAX_SNAP_METERS)
    goal, destination_distance = nearest_node(graph,as_coordinate(data['destination']),destination=True,
                                             avoid_risk=threshold,max_distance=settings.ROUTING_MAX_SNAP_METERS)
    options = {'mode':data.get('mode','shortest'),'risk_factor':settings.ROUTING_RISK_FACTOR,
               'avoid_risk':threshold,'deadline':deadline,'max_expansions':settings.ROUTING_MAX_EXPANSIONS}
    result = {'algorithm':data.get('algorithm','astar'),'mode':options['mode'],'graph_version':graph.version,
        'snapped_source':{'node_id':start,'coordinates':graph.nodes[start],'distance_m':round(source_distance,3)},
        'snapped_destination':{'node_id':goal,'coordinates':graph.nodes[goal],'distance_m':round(destination_distance,3)},
        'attribution':ATTRIBUTION}
    if operation == 'compare':
        timings = {}
        for name,search in [('dijkstra',dijkstra),('astar',astar)]:
            begin = time.perf_counter()
            path = search(graph,start,goal,**options)
            timings[name] = {'execution_ms':(time.perf_counter()-begin)*1000,'route':render_path(graph,path)}
        result.update(algorithm='comparison',comparison=timings,routes=[],
            equal_cost=abs(timings['dijkstra']['route']['weighted_cost']-timings['astar']['route']['weighted_cost']) < 0.01)
    else:
        if operation == 'alternatives':
            paths = alternatives(graph,start,goal,count=data.get('alternatives',3),algorithm=result['algorithm'],**options)
        else:
            search = dijkstra if result['algorithm'] == 'dijkstra' else astar
            paths = [search(graph,start,goal,**options)]
        result['routes'] = [render_path(graph,path) for path in paths]
    result['execution_ms'] = (time.perf_counter()-started)*1000
    return result

def calculate_route(data, *, operation='route'):
    data = resolve_region(data)
    graph = get_graph(data['region_id'])
    try:
        result = compute(data,graph,operation=operation)
    except NoRoute as exc:
        assert_current(graph)
        raise RouteNotFound(str(exc)) from exc
    except SearchBudgetExceeded as exc:
        raise RoutingUnavailable() from exc
    assert_current(graph)
    return result

def calculate_batch(requests):
    # Resolve snapshots in the request thread. This also works with SQLite tests
    # and avoids opening one MySQL connection per computation worker.
    requests = [resolve_region(item) for item in requests]
    graphs = {region_id:get_graph(region_id) for region_id in {item['region_id'] for item in requests}}
    from .workers import initialize_worker, route_worker
    workers = min(settings.ROUTING_PARALLEL_WORKERS,len(requests))
    if getattr(settings,'ROUTING_EXECUTOR','process') == 'process':
        import os
        executor = ProcessPoolExecutor(max_workers=workers,initializer=initialize_worker,
                                       initargs=(os.environ.get('DJANGO_SETTINGS_MODULE','core.settings'),))
    else:
        executor = ThreadPoolExecutor(max_workers=workers)
    try:
        with executor as pool:
            results = list(pool.map(route_worker,[(item,graphs[item['region_id']]) for item in requests]))
    except (BrokenProcessPool,OSError) as exc:
        raise RoutingUnavailable('Parallel routing workers are unavailable. Retry later.') from exc
    for graph in graphs.values():
        assert_current(graph)
    return {'results':results,'attribution':ATTRIBUTION}


def resolve_region(data):
    if data.get('region_id'):
        return data
    from shapely.geometry import Point,shape
    from geography.models import active_regions
    from rest_framework.exceptions import ValidationError
    source,destination = as_coordinate(data['source']),as_coordinate(data['destination'])
    candidates = active_regions().filter(min_lon__lte=min(source[0],destination[0]),
        max_lon__gte=max(source[0],destination[0]),min_lat__lte=min(source[1],destination[1]),
        max_lat__gte=max(source[1],destination[1]),road_edges__in_network=True).distinct()
    matches = []
    for region in candidates:
        polygon = shape(region.boundary)
        if polygon.covers(Point(source)) and polygon.covers(Point(destination)):
            matches.append((polygon.area,region.pk))
    if not matches:
        raise ValidationError({'region_id':'No active imported region contains both coordinates. Import or select a suitable region.'})
    return {**data,'region_id':min(matches)[1]}
