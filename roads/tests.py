from datetime import timedelta
from unittest.mock import patch
import networkx as nx
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.test import APIClient
from accounts.module_permissions import module_permissions
from geography.tests import make_region, BOUNDARY
from .models import RoadNode, RoadEdge, RoadRestriction, GraphRevision
from .services import (import_roads, block_road, unblock_road, speed_limit,
                       apply_verified_hazard, remove_hazard, nearby_roads)

def sample_graph():
    graph = nx.MultiDiGraph(crs='epsg:4326')
    graph.add_node(1, x=73.01, y=33.01)
    graph.add_node(2, x=73.02, y=33.01)
    graph.add_node(3, x=73.03, y=33.01)
    graph.add_edge(1,2,key=0,osmid=10,length=1000,name='Two-way',highway='primary',oneway=False,maxspeed='30 mph')
    graph.add_edge(2,1,key=0,osmid=10,length=1000,name='Two-way',highway='primary',oneway=False,maxspeed='30 mph')
    graph.add_edge(2,3,key=0,osmid=20,length=1000,name='One-way',highway='residential',oneway=True)
    return graph

class RoadTests(TestCase):
    def setUp(self):
        self.region = make_region()
        self.root = get_user_model().objects.create_superuser('root', password='pass')
        cache.clear()

    def load(self, graph=None):
        return import_roads(self.region.pk, graph=graph if graph is not None else sample_graph())

    def test_directed_connectivity_units_and_idempotency(self):
        self.load()
        self.assertEqual(RoadNode.objects.count(), 3)
        self.assertEqual(RoadEdge.objects.count(), 3)
        one_way = RoadEdge.objects.get(source__osm_id=2, target__osm_id=3)
        self.assertTrue(one_way.one_way)
        self.assertFalse(RoadEdge.objects.filter(source__osm_id=3, target__osm_id=2).exists())
        two_way = RoadEdge.objects.get(source__osm_id=1)
        self.assertAlmostEqual(two_way.speed_kph, 48.28032)
        self.assertFalse(two_way.speed_is_estimated)
        self.assertEqual(two_way.geometry['coordinates'][0], [73.01,33.01])
        self.load()
        self.assertEqual(RoadEdge.objects.count(), 3)

    def test_reimport_preserves_manual_state_and_retires_missing_arcs(self):
        self.load()
        edge = RoadEdge.objects.get(source__osm_id=1)
        edge.risk_level, edge.is_accessible = 0.5, False
        edge.save()
        block_road(self.root, edge, reason='Bridge closed')
        graph = sample_graph()
        graph.remove_edge(2,3,0)
        self.load(graph)
        edge.refresh_from_db()
        self.assertEqual(edge.risk_level, 0.5)
        self.assertFalse(edge.is_accessible)
        self.assertEqual(RoadRestriction.objects.filter(is_active=True).count(), 2)
        self.assertFalse(RoadEdge.objects.get(source__osm_id=2,target__osm_id=3).in_network)

    def test_speed_limits_and_download_failure(self):
        self.assertEqual(speed_limit(['50','30']), (30,False))
        self.assertEqual(speed_limit('signals'), (30,True))
        with patch('roads.services.osm_client') as client:
            client.return_value.graph_from_polygon.side_effect = TimeoutError()
            from geography.services import ImportUnavailable
            with self.assertRaises(ImportUnavailable):
                import_roads(self.region.pk)

    def test_import_rejects_inactive_empty_and_undirected_networks(self):
        for graph in (nx.Graph(), nx.MultiDiGraph()):
            with self.assertRaises(ValidationError):
                self.load(graph)
        self.region.is_active = False
        self.region.save()
        with self.assertRaises(ValidationError):
            self.load()

    def test_manual_closure_expiration_and_permission(self):
        self.load()
        edge = RoadEdge.objects.first()
        user = get_user_model().objects.create_user('citizen')
        with self.assertRaises(PermissionDenied):
            block_road(user, edge, reason='closed')
        with self.assertRaises(ValidationError):
            block_road(self.root, edge, reason='closed', expires_at=timezone.now()-timedelta(seconds=1))
        ids = block_road(self.root, edge, reason='closed', both_directions=False)
        self.assertEqual(ids, [edge.pk])
        unblock_road(self.root, edge)
        self.assertFalse(RoadRestriction.objects.filter(source='manual',is_active=True).exists())

    def test_hazard_intersection_preserves_manual_restrictions(self):
        self.load()
        edge = RoadEdge.objects.get(source__osm_id=1)
        block_road(self.root, edge, reason='Manual closure')
        with self.assertRaises(ValidationError):
            apply_verified_hazard(reference='zone-1', boundary=BOUNDARY, verified=False, reason='Flood')
        matched = apply_verified_hazard(reference='zone-1', boundary=BOUNDARY, verified=True, reason='Flood')
        self.assertEqual(len(matched),3)
        apply_verified_hazard(reference='zone-1', boundary=BOUNDARY, verified=True, reason='Flood')
        self.assertEqual(RoadRestriction.objects.filter(source='hazard').count(),3)
        unblock_road(self.root, edge)
        self.assertEqual(RoadRestriction.objects.filter(source='hazard',is_active=True).count(),3)
        block_road(self.root, edge, reason='Manual closure')
        remove_hazard('zone-1')
        self.assertEqual(RoadRestriction.objects.filter(source='manual',is_active=True).count(),2)

    def test_nearby_uses_entire_line_and_radius(self):
        self.load()
        found = nearby_roads(latitude=33.01,longitude=73.015,radius_m=50)
        self.assertEqual(len(found),2)
        self.assertLess(found[0][0],1)
        self.assertEqual(nearby_roads(latitude=34,longitude=74,radius_m=50),[])

    def test_revisions_change_for_models_and_bulk_import(self):
        before = GraphRevision.objects.get(pk=1).version
        self.load()
        self.assertGreater(GraphRevision.objects.get(pk=1).version,before)
        before = GraphRevision.objects.get(pk=1).version
        edge = RoadEdge.objects.first()
        edge.risk_level = 0.3
        edge.save()
        self.assertGreater(GraphRevision.objects.get(pk=1).version,before)

    def test_management_endpoints_enforce_module_actions(self):
        self.load()
        client = APIClient()
        edge = RoadEdge.objects.first()
        self.assertEqual(client.get(reverse('road-edge-list')).status_code,401)
        user = get_user_model().objects.create_user('roadviewer', is_staff=True)
        user.user_permissions.add(module_permissions().get(content_type__app_label='roads',codename='view'))
        client.force_authenticate(user)
        self.assertEqual(client.get(reverse('road-edge-list')).json()['count'],3)
        self.assertEqual(client.get(reverse('road-edge-geojson')).json()['type'],'FeatureCollection')
        self.assertEqual(client.post(reverse('road-edge-block',args=[edge.pk]),{'reason':'Closed'}).status_code,403)
        self.assertEqual(client.patch(reverse('road-edge-detail',args=[edge.pk]),{'risk_level':0.4}).status_code,403)
        self.assertEqual(client.post(reverse('road-import-list'),{'region_id':self.region.pk}).status_code,403)
        client.force_authenticate(self.root)
        self.assertEqual(client.post(reverse('road-edge-block',args=[edge.pk]),{'reason':'Closed'}).status_code,200)
        self.assertEqual(client.patch(reverse('road-edge-detail',args=[edge.pk]),{'risk_level':2}).status_code,400)
        self.assertEqual(client.get(reverse('road-edge-nearby'),{'latitude':33.01,'longitude':73.015,'radius_m':50}).status_code,200)

    def test_update_permission_cannot_bypass_road_close(self):
        self.load()
        user = get_user_model().objects.create_user('roadeditor', is_staff=True)
        user.user_permissions.add(module_permissions().get(content_type__app_label='roads',codename='update'))
        client = APIClient()
        client.force_authenticate(user)
        edge = RoadEdge.objects.first()
        self.assertEqual(client.patch(reverse('road-edge-detail',args=[edge.pk]),{'is_accessible':False},format='json').status_code,400)
        edge.refresh_from_db()
        self.assertTrue(edge.is_accessible)

    def test_effective_access_in_map_list_and_nearby(self):
        self.load()
        edge = RoadEdge.objects.get(source__osm_id=1)
        block_road(self.root,edge,reason='Manual flood closure')
        client = APIClient()
        client.force_authenticate(self.root)
        response = client.get(reverse('road-edge-detail',args=[edge.pk]))
        self.assertTrue(response.json()['is_accessible'])
        self.assertFalse(response.json()['effective_accessible'])
        geo = client.get(reverse('road-edge-geojson')).json()
        feature = next(f for f in geo['features'] if f['id']==edge.pk)
        self.assertFalse(feature['properties']['is_accessible'])
        nearby = client.get(reverse('road-edge-nearby'),{'latitude':33.01,'longitude':73.015,'radius_m':50}).json()
        self.assertTrue(all(not r['effective_accessible'] for r in nearby['results']))
