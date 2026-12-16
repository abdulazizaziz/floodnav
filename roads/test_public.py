from datetime import timedelta
from unittest.mock import patch
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from geography.tests import make_region, BOUNDARY
from navigation.services import calculate_route
from .models import RoadEdge, HazardArea
from .services import import_roads, apply_verified_hazard, remove_hazard
from .tests import sample_graph


class PublicMapTests(TestCase):
    def setUp(self):
        cache.clear()
        self.region = make_region()
        import_roads(self.region.pk, graph=sample_graph())
        self.client = APIClient()
        self.query = {'region_id': self.region.pk}

    def test_unknown_conditions_and_allowlisted_paginated_data(self):
        response = self.client.get('/api/roads/conditions/', {**self.query, 'page_size': 1})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['count'], 3)
        self.assertIsNotNone(data['next'])
        props = data['features'][0]['properties']
        self.assertIsNone(props['risk_level'])
        self.assertEqual(props['condition'], 'unknown')
        self.assertFalse(props['assessment_complete'])
        self.assertEqual(set(props), {'name', 'road_type', 'one_way', 'is_accessible', 'risk_level', 'condition', 'assessment_complete'})
        self.assertNotIn('created_at', self.client.get('/api/geography/regions/').json()['results'][0])
        self.assertEqual(self.client.get('/api/admin/roads/restrictions/').status_code, 401)
        self.assertEqual(self.client.post('/api/roads/conditions/', {}, format='json').status_code, 405)
        self.assertEqual(self.client.get('/api/roads/conditions/').status_code, 400)
        self.assertEqual(self.client.get('/api/roads/conditions/', {'bbox': 'nan,0,1,1'}).status_code, 400)
        self.assertEqual(self.client.get('/api/roads/conditions/', {'bbox': '0,0,1,1'}).json()['count'], 0)

    def test_public_hazards_and_revision_change_on_expiration_and_removal(self):
        before = self.client.get('/api/roads/conditions/revision/').json()
        expiry = timezone.now() + timedelta(seconds=20)
        apply_verified_hazard(reference='private-reference', boundary=BOUNDARY, verified=True,
            reason='Private verifier notes', expires_at=expiry)
        active = self.client.get('/api/roads/conditions/revision/').json()
        self.assertNotEqual(before['condition_revision'], active['condition_revision'])
        self.assertIsNotNone(active['next_change_at'])
        props = self.client.get('/api/roads/conditions/', self.query).json()['features'][0]['properties']
        self.assertEqual(props['condition'], 'blocked')
        hazards = self.client.get('/api/roads/conditions/hazards/', self.query).json()
        self.assertEqual(hazards['count'], 1)
        self.assertEqual(set(hazards['features'][0]['properties']), {'risk_level', 'blocks_access', 'expires_at'})
        with patch('django.utils.timezone.now', return_value=expiry + timedelta(seconds=1)):
            expired = self.client.get('/api/roads/conditions/revision/').json()
            self.assertEqual(expired['graph_version'], active['graph_version'])
            self.assertNotEqual(expired['condition_revision'], active['condition_revision'])
            self.assertEqual(self.client.get('/api/roads/conditions/hazards/', self.query).json()['count'], 0)
        remove_hazard('private-reference')
        self.assertFalse(HazardArea.objects.get().is_active)

    def test_reported_only_retains_closures_and_assessments_without_claiming_unknown_roads_safe(self):
        query = {**self.query, 'reported_only': True}
        empty = self.client.get('/api/roads/conditions/', query).json()
        self.assertEqual((empty['imported_count'], empty['count'], empty['omitted_unassessed_count']), (3, 0, 3))
        edge = RoadEdge.objects.first()
        edge.is_accessible = False
        edge.save()
        assessed = RoadEdge.objects.exclude(pk=edge.pk).first()
        assessed.risk_level = 0.2
        assessed.save()
        data = self.client.get('/api/roads/conditions/', query).json()
        self.assertEqual(data['count'], 2)
        self.assertEqual(data['omitted_unassessed_count'], 1)
        self.assertEqual({f['properties']['condition'] for f in data['features']}, {'blocked', 'hazard'})

    def test_deactivated_parents_hide_roads_and_hazards(self):
        apply_verified_hazard(reference='flood', boundary=BOUNDARY, verified=True, reason='Verified')
        country = self.region.district.province.country
        country.is_active = False
        country.save()
        self.assertEqual(self.client.get('/api/roads/conditions/', self.query).json()['count'], 0)
        self.assertEqual(self.client.get('/api/roads/conditions/hazards/', self.query).json()['count'], 0)

    def test_reimport_applies_persisted_hazard_to_new_arcs(self):
        apply_verified_hazard(reference='flood', boundary=BOUNDARY, verified=True, reason='Verified')
        graph = sample_graph()
        graph.add_node(4, x=73.04, y=33.01)
        graph.add_edge(3, 4, key=0, osmid=30, length=1000, oneway=True)
        import_roads(self.region.pk, graph=graph)
        edge = RoadEdge.objects.get(source__osm_id=3, target__osm_id=4)
        self.assertTrue(edge.restrictions.filter(source='hazard', is_active=True, blocks_access=True).exists())

    def test_unknown_routes_are_not_reported_as_safe(self):
        route = calculate_route({'region_id': self.region.pk,
            'source': {'latitude': 33.01, 'longitude': 73.01},
            'destination': {'latitude': 33.01, 'longitude': 73.03}})['routes'][0]
        self.assertEqual(route['risk_level'], 'unknown')
        self.assertIsNone(route['mean_risk'])
        self.assertEqual(route['unknown_distance_m'], route['distance_m'])
        self.assertEqual(route['risk_coverage'], 0)
        self.assertIsNone(route['max_reported_risk'])

    @override_settings(OSM_USER_AGENT='FloodNav test suite', OSM_NOMINATIM_URL='https://nominatim.openstreetmap.org/')
    @patch('geography.search.requests.get')
    def test_place_search_cache_and_read_only_contract(self, get):
        get.return_value.json.return_value = [{'display_name': 'Peshawar', 'lat': '34.01', 'lon': '71.58'}]
        result = self.client.get('/api/geography/places/', {'q': 'Peshawar'})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()['results'][0]['latitude'], 34.01)
        self.assertEqual(self.client.get('/api/geography/places/', {'q': 'Peshawar'}).status_code, 200)
        self.assertEqual(get.call_count, 1)
        self.assertEqual(self.client.get('/api/geography/places/', {'q': 'ab'}).status_code, 400)
        self.assertEqual(self.client.post('/api/geography/places/', {}).status_code, 405)

    @override_settings(OSM_USER_AGENT='')
    def test_missing_search_configuration_is_explicit(self):
        self.assertEqual(self.client.get('/api/geography/places/', {'q': 'Peshawar'}).status_code, 503)
