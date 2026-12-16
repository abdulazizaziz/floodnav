from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework.test import APIClient


class ApiDirectoryTests(SimpleTestCase):
    def setUp(self):
        self.client = APIClient()

    def test_root_lists_all_modules_auth_and_post_only_actions(self):
        response = self.client.get('/api/')
        self.assertEqual(response.status_code, 200)
        endpoints = response.json()['endpoints']
        for name in ('group-list', 'djoser-user-list', 'jwt-create', 'auth-logout',
                     'auth-effective-permissions', 'public-regions-list', 'admin-regions-list',
                     'road-edge-list', 'road-edge-block', 'road-import-list',
                     'navigation-route-list', 'navigation-route-alternatives',
                     'navigation-route-batch', 'admin-navigation-test', 'admin-navigation-compare',
                     'schema', 'swagger-ui', 'redoc'):
            self.assertIn(name, endpoints)
        self.assertIn('POST', endpoints['admin-navigation-compare']['methods'])
        self.assertNotIn('GET', endpoints['admin-navigation-compare']['methods'])
        self.assertEqual(endpoints['road-edge-block']['url'],
                         'http://testserver/api/admin/roads/edges/{pk}/block/')
        self.assertEqual(endpoints['public-regions-list']['methods'], ['GET', 'HEAD', 'OPTIONS'])

    def test_existing_paths_names_and_filtered_indexes_are_preserved(self):
        self.assertEqual(reverse('djoser-user-list'), '/api/auth/users/')
        self.assertEqual(reverse('jwt-create'), '/api/auth/jwt/create')
        self.assertEqual(reverse('road-edge-list'), '/api/admin/roads/edges/')
        for prefix in ('auth/', 'geography/', 'admin/geography/', 'admin/roads/', 'navigation/', 'admin/'):
            response = self.client.get('/api/' + prefix)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()['endpoints'])
            self.assertTrue(all(item['url'].startswith('http://testserver/api/' + prefix)
                                for item in response.json()['endpoints'].values()))

    def test_api_directory_renders_in_the_browser(self):
        response = self.client.get('/api/', HTTP_ACCEPT='text/html')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response['Content-Type'].startswith('text/html'))
        self.assertContains(response, 'admin-navigation-compare')
        self.assertContains(response, '/api/admin/roads/edges/')
