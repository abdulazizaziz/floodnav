"""Independent, direction-preserving searches. Never mutate the shared graph."""
from dataclasses import dataclass
import heapq
import itertools
import time
from geography.spatial import haversine

class NoRoute(Exception):
    pass

class SearchBudgetExceeded(Exception):
    pass

@dataclass(frozen=True)
class SearchResult:
    nodes: tuple
    edges: tuple
    cost: float
    visited: int

def weight(edge, mode, risk_factor):
    return edge.length_m * (1 + risk_factor * edge.risk if mode == 'safest' else 1)

def allowed(edge, avoid_risk):
    return edge.risk < avoid_risk

def reconstruct(previous, start, goal, cost, visited):
    nodes, edges = [goal], []
    cursor = goal
    while cursor != start:
        cursor, edge_id = previous[cursor]
        nodes.append(cursor)
        edges.append(edge_id)
    return SearchResult(tuple(reversed(nodes)), tuple(reversed(edges)), cost, visited)

def check_budget(deadline, visited, max_expansions):
    if visited > max_expansions or time.perf_counter() >= deadline:
        raise SearchBudgetExceeded('Routing computation exceeded its configured budget.')

def dijkstra(graph, start, goal, *, mode='shortest', risk_factor=10, avoid_risk=0.7,
             banned_edges=frozenset(), banned_nodes=frozenset(), deadline=float('inf'), max_expansions=500000):
    distances, previous = {start: 0.0}, {}
    queue, settled, serial = [(0.0,0,start)], set(), itertools.count(1)
    while queue:
        cost, _, node = heapq.heappop(queue)
        if node in settled:
            continue
        settled.add(node)
        check_budget(deadline, len(settled), max_expansions)
        if node == goal:
            return reconstruct(previous,start,goal,cost,len(settled))
        for edge_id in graph.outgoing.get(node, ()):
            edge = graph.edges[edge_id]
            if edge_id in banned_edges or edge.target in banned_nodes or not allowed(edge, avoid_risk):
                continue
            candidate = cost + weight(edge, mode, risk_factor)
            if candidate < distances.get(edge.target, float('inf')):
                distances[edge.target] = candidate
                previous[edge.target] = (node, edge_id)
                heapq.heappush(queue,(candidate,next(serial),edge.target))
    raise NoRoute('No accessible directed route exists between the snapped nodes.')

def astar(graph, start, goal, *, mode='shortest', risk_factor=10, avoid_risk=0.7,
          banned_edges=frozenset(), banned_nodes=frozenset(), deadline=float('inf'), max_expansions=500000):
    def heuristic(node):
        # Scaling by the minimum edge length/geographical-distance ratio
        # preserves admissibility even for rounded or imperfect OSM lengths.
        return graph.heuristic_scale * haversine(graph.nodes[node], graph.nodes[goal])
    best, previous, closed = {start:0.0}, {}, set()
    queue, serial = [(heuristic(start),0,0.0,start)], itertools.count(1)
    while queue:
        _, _, cost, node = heapq.heappop(queue)
        if node in closed or cost > best.get(node,float('inf')):
            continue
        closed.add(node)
        check_budget(deadline,len(closed),max_expansions)
        if node == goal:
            return reconstruct(previous,start,goal,cost,len(closed))
        for edge_id in graph.outgoing.get(node, ()):
            edge = graph.edges[edge_id]
            if edge_id in banned_edges or edge.target in banned_nodes or not allowed(edge,avoid_risk):
                continue
            candidate = cost + weight(edge,mode,risk_factor)
            if candidate < best.get(edge.target,float('inf')):
                best[edge.target] = candidate
                previous[edge.target] = (node,edge_id)
                closed.discard(edge.target)
                heapq.heappush(queue,(candidate+heuristic(edge.target),next(serial),candidate,edge.target))
    raise NoRoute('No accessible directed route exists between the snapped nodes.')

def alternatives(graph, start, goal, *, count=3, algorithm='astar', **options):
    """Yen's loopless k-shortest paths, including distinct parallel edge paths."""
    search = astar if algorithm == 'astar' else dijkstra
    accepted = [search(graph,start,goal,**options)]
    candidates, queued, serial = [], {accepted[0].edges}, itertools.count()
    while len(accepted) < count:
        previous = accepted[-1]
        for index in range(len(previous.edges)):
            check_budget(options.get('deadline',float('inf')),0,options.get('max_expansions',500000))
            root_edges, root_nodes = previous.edges[:index], previous.nodes[:index+1]
            banned = frozenset(path.edges[index] for path in accepted
                if len(path.edges)>index and path.edges[:index] == root_edges)
            try:
                spur = search(graph,root_nodes[-1],goal,banned_edges=banned,
                              banned_nodes=frozenset(root_nodes[:-1]),**options)
            except NoRoute:
                continue
            edges = root_edges + spur.edges
            if edges in queued:
                continue
            queued.add(edges)
            root_cost = sum(weight(graph.edges[e],options.get('mode','shortest'),options.get('risk_factor',10)) for e in root_edges)
            path = SearchResult(root_nodes[:-1]+spur.nodes,edges,root_cost+spur.cost,spur.visited)
            heapq.heappush(candidates,(path.cost,next(serial),path))
        if not candidates:
            break
        accepted.append(heapq.heappop(candidates)[2])
    return accepted
