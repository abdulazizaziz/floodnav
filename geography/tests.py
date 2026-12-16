from unittest.mock import patch
from django.core.exceptions import ValidationError
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient
from accounts.module_permissions import module_permissions
from .models import Country, Province, District, Region
from .spatial import validate_latitude, validate_longitude, validate_boundary

BOUNDARY = {'type': 'Polygon', 'coordinates': [[[73,33],[74,33],[74,34],[73,34],[73,33]]]}

def make_region():
    country = Country.objects.create(name='Pakistan', code='PAK', boundary=BOUNDARY)
    province = Province.objects.create(name='Punjab', country=country, boundary=BOUNDARY)
    district = District.objects.create(name='Rawalpindi', province=province, boundary=BOUNDARY)
    return Region.objects.create(name='Test region', district=district, boundary=BOUNDARY)

class GeographyTests(TestCase):
    def setUp(self):
        self.region = make_region()
        self.client = APIClient()

    def test_coordinate_validation(self):
        for value in (91, float('nan'), float('inf'), True, None):
            with self.assertRaises(ValidationError):
                validate_latitude(value)
        for value in (181, -181, float('nan')):
            with self.assertRaises(ValidationError):
                validate_longitude(value)
        validate_latitude(-90)
        validate_longitude(180)

    def test_geojson_validation_and_index_bounds(self):
        self.assertEqual((self.region.min_lon, self.region.max_lat), (73, 34))
        for bad in ({'type': 'Point', 'coordinates': [73,33]},
                    {'type':'Polygon','coordinates':[[[0,0],[1,1],[1,0],[0,1],[0,0]]]},
                    {'type':'Polygon','coordinates':[[[200,0],[201,0],[201,1],[200,0]]]}):
            with self.assertRaises(ValidationError):
                validate_boundary(bad)

    def test_public_search_pagination_geojson_and_parent_deactivation(self):
        url = reverse('public-regions-list')
        data = self.client.get(url, {'search':'test','page_size':1}).json()
        self.assertEqual(data['count'], 1)
        self.assertEqual(self.client.get(reverse('public-regions-geojson', args=[self.region.pk])).json()['type'], 'Feature')
        country = self.region.district.province.country
        country.is_active = False
        country.save()
        self.assertEqual(self.client.get(url).json()['count'], 0)
        self.assertEqual(self.client.get(reverse('public-regions-detail', args=[self.region.pk])).status_code, 404)

    def test_spatial_filters_and_invalid_query(self):
        url = reverse('public-regions-list')
        self.assertEqual(self.client.get(url, {'latitude':33.5, 'longitude':73.5}).json()['count'], 1)
        self.assertEqual(self.client.get(url, {'bbox':'0,0,1,1'}).json()['count'], 0)
        self.assertEqual(self.client.get(url, {'bbox':'nan,0,1,1'}).status_code, 400)
        self.assertEqual(self.client.get(url, {'latitude':33}).status_code, 400)

    def test_public_writes_and_administration_require_module_grants(self):
        public = reverse('public-regions-list')
        self.assertIn(self.client.post(public, {}).status_code, (403,405))
        admin = reverse('admin-regions-list')
        self.assertEqual(self.client.get(admin).status_code, 401)
        user = get_user_model().objects.create_user('viewer', is_staff=True)
        self.client.force_authenticate(user)
        self.assertEqual(self.client.get(admin).status_code, 403)
        user.user_permissions.add(module_permissions().get(content_type__app_label='geography', codename='view'))
        self.client.force_authenticate(get_user_model().objects.get(pk=user.pk))
        self.assertEqual(self.client.get(admin).status_code, 200)
        self.assertEqual(self.client.post(reverse('admin-regions-deactivate', args=[self.region.pk])).status_code, 403)

    def test_protected_delete_is_validation_error(self):
        root = get_user_model().objects.create_superuser('root', password='test-password')
        self.client.force_authenticate(root)
        response = self.client.delete(reverse('admin-countries-detail', args=[self.region.district.province.country_id]))
        self.assertEqual(response.status_code, 400, response.data)

    @patch('geography.services.osm_client')
    def test_import_is_idempotent_and_preserves_activation(self, client):
        from types import SimpleNamespace
        from shapely.geometry import shape
        from .services import import_boundary
        from django.core.cache import cache
        class Row(dict):
            geometry = shape(BOUNDARY)
        client.return_value.geocode_to_gdf.return_value = SimpleNamespace(iloc=[Row(osm_id=123, osm_type='relation', name='Imported')])
        cache.clear()
        first = import_boundary(kind='region', location='Imported', parent_id=self.region.district_id)
        first.is_active = False
        first.save()
        cache.clear()
        second = import_boundary(kind='region', location='Imported', parent_id=self.region.district_id)
        self.assertEqual(first.pk, second.pk)
        self.assertFalse(second.is_active)

    def test_update_permission_cannot_bypass_activation_action(self):
        user = get_user_model().objects.create_user('editor', is_staff=True)
        user.user_permissions.add(module_permissions().get(content_type__app_label='geography',codename='update'))
        self.client.force_authenticate(user)
        response = self.client.patch(reverse('admin-regions-detail',args=[self.region.pk]),{'is_active':False},format='json')
        self.assertEqual(response.status_code,400)
        self.region.refresh_from_db()
        self.assertTrue(self.region.is_active)

    def test_polygon_rings_must_be_closed(self):
        with self.assertRaises(ValidationError):
            validate_boundary({'type':'Polygon','coordinates':[[[73,33],[74,33],[74,34]]]})
