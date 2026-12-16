from types import SimpleNamespace
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connection, IntegrityError, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from rest_framework.test import APIClient
from .models import AuditLog, UserProfile
from .module_permissions import has_module_permission, module_permissions, modules

User = get_user_model()
BASE = reverse('djoser-user-list').removesuffix('auth/users/')
PASSWORD = 'Account-types-pass-729!'
LATEST = ('accounts', '0003_userprofile_account_type_and_more')


class AccountTypeTests(TestCase):
    def setUp(self):
        self.citizen = User.objects.create_user('citizen', password=PASSWORD)
        self.operator = User.objects.create_user('operator', is_staff=True, password=PASSWORD)
        self.root = User.objects.create_superuser('root', password=PASSWORD)
        self.client = APIClient()

    def login(self, user):
        self.client.credentials()
        response = self.client.post(BASE + 'auth/jwt/create/', {'username': user.username, 'password': PASSWORD})
        self.assertEqual(response.status_code, 200, response.data)
        self.client.credentials(HTTP_AUTHORIZATION='Bearer ' + response.data['access'])
        return response.data

    def test_registration_and_profile_never_accept_privileges(self):
        created = self.client.post(BASE + 'auth/users/', {'username': 'public', 'password': PASSWORD})
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.data['account_type'], 'CITIZEN')
        for field, value in [('account_type', 'ADMIN'), ('profile', {'account_type': 'ADMIN'}),
                             ('permissions', ['accounts.view']), ('roles', [1]), ('is_staff', True)]:
            self.client.credentials()
            response = self.client.post(BASE + 'auth/users/', {'username': 'attack', 'password': PASSWORD, field: value}, format='json')
            self.assertEqual(response.status_code, 400, (field, response.data))
            self.login(self.citizen)
            for path in ['auth/users/me/', f'auth/users/{self.citizen.pk}/']:
                response = self.client.patch(BASE + path, {field: value}, format='json')
                self.assertEqual(response.status_code, 400 if path.endswith('me/') else 404, (path, field, response.data))

    def test_login_refresh_profile_and_access_report_both_types(self):
        self.operator.user_permissions.add(module_permissions().get(content_type__app_label='accounts', codename='view'))
        for user, expected in [(self.citizen, 'CITIZEN'), (self.operator, 'ADMIN'), (self.root, 'ADMIN')]:
            login = self.login(user)
            refresh = self.client.post(BASE + 'auth/jwt/refresh/', {'refresh': login['refresh']})
            self.assertEqual(refresh.status_code, 200, refresh.data)
            for data in [login, refresh.data, self.client.get(BASE + 'auth/users/me/').data,
                         self.client.get(BASE + 'auth/me/permissions/').data]:
                self.assertEqual(data['account_type'], expected)
                self.assertIsInstance(data['roles'], list)
                self.assertIsInstance(data['permissions'], list)
                if user == self.citizen:
                    self.assertEqual(data['permissions'], [])
                else:
                    self.assertIn('accounts.view', data['permissions'])

    def test_citizen_denied_every_module_even_with_all_grants_and_staff_flag(self):
        role = Group.objects.create(name='Arbitrary dynamic role')
        role.permissions.set(module_permissions())
        self.citizen.groups.add(role)
        self.citizen.user_permissions.set(module_permissions())
        self.citizen.is_staff = True
        self.citizen.save(update_fields=['is_staff'])
        self.assertEqual(self.citizen.profile.account_type, 'CITIZEN')
        self.assertFalse(admin.site.has_permission(SimpleNamespace(user=self.citizen)))
        login = self.login(self.citizen)
        self.assertEqual(login['permissions'], [])
        for module in modules():
            for operation, _ in module.actions:
                self.assertFalse(has_module_permission(User.objects.get(pk=self.citizen.pk), f'{module.key}.{operation}'))
        paths = ['users/', 'roles/', 'permissions/', 'audit-logs/', 'admin/geography/countries/',
                 'admin/roads/nodes/', 'admin/roads/edges/', 'admin/roads/restrictions/',
                 'admin/roads/imports/', 'admin/navigation/compare/']
        for path in paths:
            for method in ['get', 'post', 'head', 'options']:
                response = getattr(self.client, method)(BASE + path)
                self.assertIn(response.status_code, [403, 405], (method, path, response.data))
        self.assertEqual(self.client.get(BASE + 'auth/users/').status_code, 404)
        self.assertEqual(self.client.get(BASE + 'schema/').status_code, 403)

    def test_admin_type_does_not_grant_permissions_or_depend_on_role_name(self):
        self.login(self.operator)
        self.assertEqual(self.client.get(BASE + 'users/').status_code, 403)
        role = Group.objects.create(name='Any newly defined role')
        role.permissions.add(module_permissions().get(content_type__app_label='accounts', codename='view'))
        self.operator.groups.add(role)
        self.assertEqual(self.client.get(BASE + 'users/').status_code, 200)
        self.assertEqual(self.client.get(BASE + 'roles/').status_code, 403)
        self.operator.groups.clear()
        self.assertEqual(self.client.get(BASE + 'users/').status_code, 403)
        self.assertEqual(self.client.get(BASE + 'auth/users/me/').data['account_type'], 'ADMIN')

    def test_only_superuser_can_change_type_with_audit_and_session_revocation(self):
        original = self.login(self.citizen)
        path = BASE + f'users/{self.citizen.pk}/account-type/'
        self.assertEqual(self.client.put(path, {'account_type': 'ADMIN'}).status_code, 403)
        self.operator.user_permissions.set(module_permissions())
        self.login(self.operator)
        self.assertEqual(self.client.put(path, {'account_type': 'ADMIN'}).status_code, 403)
        self.assertEqual(self.client.patch(BASE + f'users/{self.citizen.pk}/', {'account_type': 'ADMIN'}).status_code, 400)
        self.login(self.root)
        response = self.client.put(path, {'account_type': 'ADMIN'})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['account_type'], 'ADMIN')
        self.assertEqual(response.data['permissions'], [])
        self.assertTrue(AuditLog.objects.filter(action='user.account_type', target_id=str(self.citizen.pk)).exists())
        self.client.credentials(HTTP_AUTHORIZATION='Bearer ' + original['access'])
        self.assertEqual(self.client.get(BASE + 'auth/users/me/').status_code, 401)
        self.assertEqual(self.client.post(BASE + 'auth/jwt/refresh/', {'refresh': original['refresh']}).status_code, 401)
        promoted = self.login(self.citizen)
        self.assertEqual(promoted['account_type'], 'ADMIN')
        self.assertEqual(self.client.get(BASE + 'users/').status_code, 403)
        self.login(self.root)
        self.assertEqual(self.client.put(path, {'account_type': 'CITIZEN'}).status_code, 200)
        self.client.credentials(HTTP_AUTHORIZATION='Bearer ' + promoted['access'])
        self.assertEqual(self.client.get(BASE + 'auth/users/me/').status_code, 401)

    def test_type_validation_superuser_and_self_protection(self):
        self.login(self.root)
        path = BASE + f'users/{self.citizen.pk}/account-type/'
        self.assertEqual(self.client.put(path, {'account_type': 'OWNER'}).status_code, 400)
        self.assertEqual(self.client.put(BASE + f'users/{self.root.pk}/account-type/', {'account_type': 'CITIZEN'}).status_code, 403)
        other_root = User.objects.create_superuser('other-root', password=PASSWORD)
        self.assertEqual(self.client.put(BASE + f'users/{other_root.pk}/account-type/', {'account_type': 'CITIZEN'}).status_code, 400)
        with self.assertRaises(IntegrityError), transaction.atomic():
            UserProfile.objects.filter(user=self.citizen).update(account_type='OWNER')


class AccountTypeMigrationTests(TransactionTestCase):
    def test_existing_accounts_and_roles_survive_classification(self):
        self.addCleanup(lambda: MigrationExecutor(connection).migrate([LATEST]))
        executor = MigrationExecutor(connection)
        executor.migrate([('accounts', '0002_module_permissions')])
        apps = executor.loader.project_state([('accounts', '0002_module_permissions')]).apps
        LegacyUser = apps.get_model('auth', 'User')
        LegacyGroup = apps.get_model('auth', 'Group')
        LegacyPermission = apps.get_model('auth', 'Permission')
        citizen_role = LegacyGroup.objects.create(name='Citizen')
        custom_role = LegacyGroup.objects.create(name='Custom field role')
        people = {name: LegacyUser.objects.create(username=name, **flags) for name, flags in [
            ('plain', {}), ('citizen-only', {}), ('custom-role', {}), ('direct-grant', {}),
            ('staff', {'is_staff': True}), ('root', {'is_superuser': True})]}
        people['citizen-only'].groups.add(citizen_role)
        people['custom-role'].groups.add(custom_role)
        permission = LegacyPermission.objects.first()
        people['direct-grant'].user_permissions.add(permission)
        MigrationExecutor(connection).migrate([LATEST])
        for name, user in people.items():
            self.assertEqual(UserProfile.objects.get(user_id=user.pk).account_type,
                             'CITIZEN' if name in ['plain', 'citizen-only'] else 'ADMIN', name)
        self.assertTrue(User.objects.get(pk=people['custom-role'].pk).groups.filter(pk=custom_role.pk).exists())
        self.assertTrue(User.objects.get(pk=people['direct-grant'].pk).user_permissions.filter(pk=permission.pk).exists())
