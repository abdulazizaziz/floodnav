from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch
import random
import networkx as nx
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient
from accounts.module_permissions import module_permissions
from geography.tests import make_region, BOUNDARY
from roads.models import RoadEdge, RoadRestriction
from roads.services import import_roads, block_road, unblock_road, apply_verified_hazard
from roads.tests import sample_graph
from .algorithms import dijkstra, astar, alternatives, NoRoute, SearchBudgetExceeded
from .graph import get_graph, nearest_node, assert_current, NetworkChanged
from .services import calculate_route, calculate_batch

def routing_network():
    graph = sample_graph()
    graph.add_node(4,x=73.02,y=33.02)
    graph.add_node(5,x=73.02,y=33.00)
    graph.add_edge(1,4,key=0,osmid=40,length=1500,name='Safe detour',oneway=True)
    graph.add_edge(4,3,key=0,osmid=41,length=1500,oneway=True)
    graph.add_edge(1,5,key=0,osmid=50,length=1800,oneway=True)
    graph.add_edge(5,3,key=0,osmid=51,length=1800,oneway=True)
    return graph

class NavigationTests(TestCase):
    def setUp(self):
        self.region = make_region()
        self.root = get_user_model().objects.create_superuser('root',password='pass')
        import_roads(self.region.pk,graph=routing_network())
        # Algorithm fixtures explicitly assess baseline roads; OSM imports do not.
        RoadEdge.objects.update(risk_level=0)
        cache.clear()
        self.data = {'region_id':self.region.pk,'source':{'latitude':33.01,'longitude':73.01},
            'destination':{'latitude':33.01,'longitude':73.03},'algorithm':'astar','mode':'shortest','alternatives':3}
        self.client = APIClient()

    def test_both_algorithms_find_same_shortest_directed_route(self):
        graph = get_graph(self.region.pk)
        start,_ = nearest_node(graph,(73.01,33.01))
        end,_ = nearest_node(graph,(73.03,33.01))
        for search in (dijkstra,astar):
            route = search(graph,start,end)
            self.assertEqual(route.cost,2000)
            self.assertEqual(len(route.edges),2)
            with self.assertRaises(NoRoute):
                search(graph,end,start)

    def test_reverse_request_cannot_snap_sink_to_another_intersection(self):
        data = {**self.data,'source':self.data['destination'],'destination':self.data['source']}
        response = self.client.post(reverse('navigation-route-list'),data,format='json')
        self.assertEqual(response.status_code,404)

    def test_admissible_heuristic_for_underreported_edge_lengths(self):
        graph = get_graph(self.region.pk)
        edges = dict(graph.edges)
        from geography.spatial import haversine
        for key,edge in edges.items():
            edges[key] = replace(edge,length_m=random.Random(key).uniform(0.01,100))
        scale = min(edge.length_m/haversine(graph.nodes[edge.source],graph.nodes[edge.target]) for edge in edges.values())
        graph = replace(graph,edges=edges,heuristic_scale=scale)
        for start in graph.nodes:
            for end in graph.nodes:
                try:
                    expected = dijkstra(graph,start,end)
                except NoRoute:
                    with self.assertRaises(NoRoute):
                        astar(graph,start,end)
                else:
                    self.assertAlmostEqual(astar(graph,start,end).cost,expected.cost)

    def test_safest_risk_threshold_and_blocked_road_avoidance(self):
        edge = RoadEdge.objects.get(source__osm_id=1,target__osm_id=2)
        edge.risk_level = 0.5
        edge.save()
        short = calculate_route(self.data)['routes'][0]
        safe = calculate_route({**self.data,'mode':'safest'})['routes'][0]
        self.assertEqual(short['distance_m'],2000)
        self.assertEqual(safe['distance_m'],3000)
        self.assertEqual(calculate_route({**self.data,'max_risk':0.1})['routes'][0]['distance_m'],3000)
        block_road(self.root,edge,reason='Flooded')
        self.assertEqual(calculate_route(self.data)['routes'][0]['distance_m'],3000)

    def test_alternatives_are_sorted_distinct_loopless_and_handle_exhaustion(self):
        result = calculate_route({**self.data,'alternatives':5},operation='alternatives')
        self.assertEqual([r['distance_m'] for r in result['routes']],[2000,3000,3600])
        self.assertEqual(len({tuple(r['edge_ids']) for r in result['routes']}),3)
        for route in result['routes']:
            self.assertEqual(len(set(route['node_ids'])),len(route['node_ids']))

    def test_safest_penalizes_unknown_roads_and_reports_assessment_coverage(self):
        edge = RoadEdge.objects.get(source__osm_id=1, target__osm_id=2)
        edge.risk_level = None
        edge.save()
        short = calculate_route(self.data)['routes'][0]
        safe = calculate_route({**self.data, 'mode': 'safest'})['routes'][0]
        self.assertEqual(short['distance_m'], 2000)
        self.assertEqual(short['risk_level'], 'unknown')
        self.assertEqual(short['risk_coverage'], 0.5)
        self.assertIsNone(short['mean_risk'])
        self.assertEqual(safe['distance_m'], 3000)
        self.assertEqual(safe['risk_coverage'], 1)
        self.assertEqual(safe['risk_level'], 'low')

    def test_parallel_edges_are_distinct_alternatives(self):
        graph = routing_network()
        graph.add_edge(1,2,key=1,osmid=11,length=1200,oneway=True)
        import_roads(self.region.pk,graph=graph)
        routes = calculate_route({**self.data,'alternatives':4},operation='alternatives')['routes']
        self.assertEqual([r['distance_m'] for r in routes],[2000,2200,3000,3600])

    def test_route_geometry_travel_time_and_snap_metadata(self):
        result = calculate_route(self.data)
        route = result['routes'][0]
        self.assertEqual(route['geometry']['coordinates'][0],(73.01,33.01))
        self.assertEqual(route['geometry']['coordinates'][-1],(73.03,33.01))
        self.assertAlmostEqual(route['travel_time_seconds'],1000/(48.28032/3.6)+120,places=2)
        self.assertEqual(result['snapped_source']['distance_m'],0)
        self.assertGreaterEqual(result['execution_ms'],0)
        self.assertEqual(result['attribution']['license'],'ODbL-1.0')

    def test_identical_endpoints(self):
        route = calculate_route({**self.data,'destination':self.data['source']})['routes'][0]
        self.assertEqual(route['distance_m'],0)
        self.assertEqual(len(route['geometry']['coordinates']),2)

    @override_settings(ROUTING_GRAPH_TTL=0)
    def test_disabled_graph_cache_skips_existing_snapshots_and_writes(self):
        cache.set(f'routing:graph:v2:{self.region.pk}', 'stale-snapshot')
        with patch('navigation.graph.cache.set') as cache_set:
            graph = get_graph(self.region.pk)
        self.assertEqual(graph.region_id, self.region.pk)
        self.assertTrue(graph.edges)
        cache_set.assert_not_called()

    def test_closure_invalidates_cached_graph_and_expiration_restores_it(self):
        graph = get_graph(self.region.pk)
        edge = RoadEdge.objects.get(source__osm_id=1,target__osm_id=2)
        expiration = timezone.now()+timedelta(seconds=30)
        block_road(self.root,edge,reason='Temporary',expires_at=expiration)
        with self.assertRaises(NetworkChanged):
            assert_current(graph)
        self.assertEqual(calculate_route(self.data)['routes'][0]['distance_m'],3000)
        with patch('django.utils.timezone.now',return_value=expiration+timedelta(seconds=1)):
            self.assertEqual(calculate_route(self.data)['routes'][0]['distance_m'],2000)

    def test_ancestor_deactivation_invalidates_routing(self):
        get_graph(self.region.pk)
        country = self.region.district.province.country
        country.is_active = False
        country.save()
        response = self.client.post(reverse('navigation-route-list'),self.data,format='json')
        self.assertEqual(response.status_code,400)

    def test_no_route_for_flooded_network_and_far_away_coordinates(self):
        far = {**self.data,'source':{'latitude':0,'longitude':0}}
        self.assertEqual(self.client.post(reverse('navigation-route-list'),far,format='json').status_code,404)
        apply_verified_hazard(reference='flood',boundary=BOUNDARY,verified=True,reason='Verified flood')
        self.assertEqual(self.client.post(reverse('navigation-route-list'),self.data,format='json').status_code,404)

    def test_comparison_and_admin_permissions(self):
        compare = reverse('admin-navigation-compare')
        self.assertEqual(self.client.post(compare,self.data,format='json').status_code,401)
        user = get_user_model().objects.create_user('viewer', is_staff=True)
        user.user_permissions.add(module_permissions().get(content_type__app_label='navigation',codename='view'))
        self.client.force_authenticate(user)
        self.assertEqual(self.client.post(compare,self.data,format='json').status_code,403)
        self.client.force_authenticate(self.root)
        response = self.client.post(compare,self.data,format='json')
        self.assertEqual(response.status_code,200)
        self.assertTrue(response.json()['equal_cost'])
        self.assertEqual(self.client.post(reverse('admin-navigation-test'),self.data,format='json').status_code,200)

    def test_batch_order_independence_and_partial_failure(self):
        bad = {**self.data,'source':{'latitude':0,'longitude':0}}
        result = calculate_batch([self.data,bad,{**self.data,'mode':'safest'}])
        self.assertEqual([row['status'] for row in result['results']],[200,404,200])
        response = self.client.post(reverse('navigation-route-batch'),{'requests':[self.data,bad]},format='json')
        self.assertEqual(response.status_code,200)

    def test_input_validation(self):
        url = reverse('navigation-route-list')
        for override in ({'source':{'latitude':91,'longitude':73}}, {'algorithm':'invalid'},
                         {'max_risk':1}, {'alternatives':6}, {'region_id':-1}):
            self.assertEqual(self.client.post(url,{**self.data,**override},format='json').status_code,400)
        from .serializers import RouteRequestSerializer
        self.assertFalse(RouteRequestSerializer(data={**self.data,'source':{'latitude':float('nan'),'longitude':73}}).is_valid())
        self.assertEqual(self.client.post(reverse('navigation-route-batch'),{'requests':[]},format='json').status_code,400)

    @override_settings(ROUTING_MAX_EXPANSIONS=0)
    def test_search_budget_returns_service_unavailable(self):
        response = self.client.post(reverse('navigation-route-list'),self.data,format='json')
        self.assertEqual(response.status_code,503)

    @patch.dict('rest_framework.throttling.ScopedRateThrottle.THROTTLE_RATES',{'navigation':'1/min'})
    def test_public_route_throttling(self):
        url = reverse('navigation-route-list')
        self.assertEqual(self.client.post(url,self.data,format='json').status_code,200)
        self.assertEqual(self.client.post(url,self.data,format='json').status_code,429)

    @override_settings(ROUTING_EXECUTOR='process')
    def test_real_parallel_process_executor(self):
        result = calculate_batch([self.data,self.data])
        self.assertEqual([row['status'] for row in result['results']],[200,200])

    def test_region_inference_from_gps_only(self):
        data = {key:value for key,value in self.data.items() if key != 'region_id'}
        response = self.client.post(reverse('navigation-route-list'),data,format='json')
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()['routes'][0]['distance_m'],2000)

    def test_coordinate_boolean_is_rejected(self):
        response = self.client.post(reverse('navigation-route-list'),
            {**self.data,'source':{'latitude':True,'longitude':73}},format='json')
        self.assertEqual(response.status_code,400)

    def test_new_apis_honor_real_jwt_and_immediate_session_revocation(self):
        login = self.client.post('/api/auth/jwt/create/',{'username':'root','password':'pass'},format='json')
        self.assertEqual(login.status_code,200)
        self.client.credentials(HTTP_AUTHORIZATION='Bearer '+login.json()['access'])
        self.assertEqual(self.client.get(reverse('road-edge-list')).status_code,200)
        self.assertEqual(self.client.post('/api/auth/logout/',{'refresh':login.json()['refresh']},format='json').status_code,204)
        self.assertEqual(self.client.get(reverse('road-edge-list')).status_code,401)
