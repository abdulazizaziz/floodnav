from io import StringIO
from types import SimpleNamespace
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission, AnonymousUser
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from rest_framework import serializers, viewsets
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.test import APIClient, APIRequestFactory, force_authenticate
from rest_framework.views import APIView
from .admin import ModuleGroupForm
from .models import UserProfile
from .module_permissions import (CONTENT_TYPE_MODEL, RECOVERY_PERMISSIONS, _registry,
    has_module_permission, identifiers, module_permissions, modules, register_module, sync_module_permissions)
from .permissions import ModulePermission
from .policies import PolicyPermission, PolicyQuerysetMixin
from .services import replace_module_permissions

User = get_user_model()
BASE = reverse("djoser-user-list").removesuffix("auth/users/")


def grant(user, identifier):
    user.profile.account_type = "ADMIN"
    user.profile.save(update_fields=["account_type"])
    module, action = identifier.split(".")
    permission = module_permissions().get(content_type__app_label=module, codename=action)
    user.user_permissions.add(permission)
    return permission


class ModulePermissionTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("module-user", password="Password-729!")
        self.user.profile.account_type = "ADMIN"
        self.user.profile.save(update_fields=["account_type"])
        self.factory = APIRequestFactory()

    def test_unregistered_actions_and_modules_fail_closed_even_for_superuser(self):
        root = User.objects.create_superuser("root", password="Password-729!")
        self.assertFalse(has_module_permission(root, "unknown.view"))
        self.assertFalse(has_module_permission(root, "hazards.unknown"))
        for view_config in ({}, {"permission_module": "unknown"},
                            {"permission_module": "hazards", "action": "unregistered_action"}):
            request = SimpleNamespace(user=root, method="POST")
            self.assertFalse(ModulePermission().has_permission(request, SimpleNamespace(**view_config)))

    def test_authentication_active_account_and_model_grant_are_not_module_grants(self):
        permission = ModulePermission()
        view = SimpleNamespace(permission_module="hazards")
        self.assertFalse(permission.has_permission(SimpleNamespace(user=AnonymousUser(), method="GET"), view))
        grant(self.user, "hazards.view")
        inactive = User.objects.get(pk=self.user.pk)
        inactive.is_active = False
        self.assertFalse(permission.has_permission(SimpleNamespace(user=inactive, method="GET"), view))
        self.user.user_permissions.clear()
        self.user.user_permissions.add(Permission.objects.get(content_type__app_label="accounts", codename="view_userprofile"))
        self.assertFalse(has_module_permission(User.objects.get(pk=self.user.pk), "accounts.view"))

    def test_permission_is_shared_across_multiple_apis_without_queryset_or_model(self):
        grant(self.user, "hazards.view")
        for name in ("HazardReports", "HazardAttachments"):
            def get(self, request):
                return Response({"api": type(self).__name__})
            view = type(name, (APIView,), {"permission_classes": [ModulePermission], "permission_module": "hazards", "get": get})
            request = self.factory.get("/")
            force_authenticate(request, User.objects.get(pk=self.user.pk))
            self.assertEqual(view.as_view()(request).status_code, 200)

    def test_register_sync_is_idempotent_and_rejects_collisions(self):
        register_module("shelters", "Shelters", actions={"allocate": "Allocate"})
        self.addCleanup(_registry.pop, "shelters", None)
        call_command("sync_module_permissions", stdout=StringIO())
        call_command("sync_module_permissions", stdout=StringIO())
        self.assertEqual(module_permissions().filter(content_type__app_label="shelters").count(), 5)
        self.assertIn("shelters.allocate", identifiers())
        with self.assertRaises(ImproperlyConfigured):
            register_module("shelters", "Conflicting name")
        with self.assertRaises(ImproperlyConfigured):
            register_module("bad.module", "Invalid")
        with self.assertRaises(ImproperlyConfigured):
            register_module("invalid", "Invalid", actions={"view": "Override"})
        from django.contrib.contenttypes.models import ContentType
        ct = ContentType.objects.create(app_label="shelters", model="real_model")
        Permission.objects.create(content_type=ct, codename="allocate", name="Collision")
        with self.assertRaises(ImproperlyConfigured):
            sync_module_permissions()

    def test_head_options_require_view_for_each_module(self):
        checker = ModulePermission()
        for module in modules():
            view = SimpleNamespace(permission_module=module.key)
            grant(self.user, f"{module.key}.view")
            fresh = User.objects.get(pk=self.user.pk)
            for method in ("HEAD", "OPTIONS"):
                self.assertTrue(checker.has_permission(SimpleNamespace(user=fresh, method=method), view))
                self.assertFalse(checker.has_permission(SimpleNamespace(user=AnonymousUser(), method=method), view))

    def test_custom_action_mapping_cannot_fall_back_to_create(self):
        grant(self.user, "hazards.create")
        request = SimpleNamespace(user=User.objects.get(pk=self.user.pk), method="POST")
        view = SimpleNamespace(permission_module="hazards", action="confirm", permission_action_map={"confirm": "verify"})
        self.assertFalse(ModulePermission().has_permission(request, view))
        grant(self.user, "hazards.verify")
        request.user = User.objects.get(pk=self.user.pk)
        self.assertTrue(ModulePermission().has_permission(request, view))
        view.permission_action_map = {"confirm": {"GET": "view"}}
        self.assertFalse(ModulePermission().has_permission(request, view))


def module_action_test(module, operation):
    def test(self):
        identifier = f"{module}.{operation}"
        mapping = {"view": "get", "create": "post", "update": "patch", "delete": "delete"}
        method = mapping.get(operation, "post")
        def handler(self, request):
            return Response({"ok": True})
        if operation in mapping:
            view = type("ModuleAPI", (APIView,), {"permission_classes": [ModulePermission],
                "permission_module": module, method: handler}).as_view()
        else:
            view_class = type("WorkflowAPI", (viewsets.ViewSet,), {"permission_classes": [ModulePermission],
                "permission_module": module, operation: handler})
            view = view_class.as_view({method: operation})
        def response(user, http_method=method):
            request = getattr(self.factory, http_method)("/")
            force_authenticate(request, user)
            return view(request)
        self.assertEqual(response(self.user).status_code, 403)
        group = Group.objects.create(name="Test module role")
        self.user.groups.add(group)
        permission = module_permissions().get(content_type__app_label=module, codename=operation)
        group.permissions.add(permission)
        authorized = User.objects.get(pk=self.user.pk)
        self.assertTrue(authorized.has_perm(identifier))
        self.assertEqual(response(authorized).status_code, 200)
        # Check both PUT and PATCH for the standard update operation.
        if operation == "update":
            put_view = type("PutAPI", (APIView,), {"permission_classes": [ModulePermission],
                "permission_module": module, "put": handler}).as_view()
            request = self.factory.put("/")
            force_authenticate(request, authorized)
            self.assertEqual(put_view(request).status_code, 200)
        group.permissions.remove(permission)
        self.assertEqual(response(User.objects.get(pk=self.user.pk)).status_code, 403)
    return test


for module in modules():
    for operation, _ in module.actions:
        setattr(ModulePermissionTests, f"test_{module.key}_{operation}_grant_and_revoke", module_action_test(module.key, operation))


class ModuleManagementTests(TestCase):
    def setUp(self):
        self.root = User.objects.create_superuser("module-root", password="Password-729!")
        self.actor = User.objects.create_user("manager", is_staff=True, password="Password-729!")
        self.role = Group.objects.create(name="Responder")
        self.client = APIClient()
        self.client.force_authenticate(self.root)

    def test_api_catalog_and_assignments_exclude_model_permissions_but_preserve_them(self):
        hidden = Permission.objects.get(content_type__app_label="auth", codename="view_user")
        self.role.permissions.add(hidden)
        selected = module_permissions().get(content_type__app_label="hazards", codename="view")
        response = self.client.put(BASE + f"roles/{self.role.pk}/permissions/", {"permissions": [selected.pk]}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data[0]["identifier"], "hazards.view")
        self.assertTrue(self.role.permissions.filter(pk=hidden.pk).exists())
        response = self.client.put(BASE + f"roles/{self.role.pk}/permissions/", {"permissions": [hidden.pk]}, format="json")
        self.assertEqual(response.status_code, 400, response.data)
        response = self.client.get(BASE + "permissions/?page_size=100")
        self.assertEqual(response.status_code, 200)
        self.assertEqual({entry["identifier"] for entry in response.data["results"]}, set(identifiers()))
        self.assertNotIn(hidden.pk, [entry["id"] for entry in response.data["results"]])

    def test_admin_form_grouping_hidden_grant_preservation_and_tampering(self):
        hidden = Permission.objects.get(content_type__app_label="auth", codename="change_user")
        self.role.permissions.add(hidden)
        selected = module_permissions().get(content_type__app_label="hazards", codename="view")
        form = ModuleGroupForm(actor=self.root, instance=self.role, data={"name": self.role.name, "permissions": [selected.pk]})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIn("Hazards", str(form["permissions"]))
        self.assertNotIn("Can change user", str(form["permissions"]))
        with transaction.atomic():
            form.save()
        self.assertTrue(self.role.permissions.filter(pk=hidden.pk).exists())
        self.assertTrue(self.role.permissions.filter(pk=selected.pk).exists())
        form = ModuleGroupForm(actor=self.root, instance=self.role, data={"name": self.role.name, "permissions": [hidden.pk]})
        self.assertFalse(form.is_valid())

    def test_actual_admin_change_page_and_post_use_grouped_module_form(self):
        self.client.force_authenticate(None)
        self.client.force_login(self.root)
        url = reverse("admin:auth_group_change", args=[self.role.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Hazards")
        self.assertNotContains(response, "Can change user")
        selected = module_permissions().get(content_type__app_label="sos", codename="resolve")
        response = self.client.post(url, {"name": self.role.name, "permissions": [selected.pk], "_save": "Save"})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(self.role.permissions.filter(pk=selected.pk).exists())

    def test_admin_module_manager_does_not_need_model_group_permissions(self):
        grant(self.actor, "roles.view")
        grant(self.actor, "roles.update")
        self.client.force_authenticate(None)
        self.client.force_login(self.actor)
        url = reverse("admin:auth_group_change", args=[self.role.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["adminform"].form.fields["permissions"].disabled)

    def test_self_escalation_and_unowned_grants_are_denied_in_api_and_admin(self):
        grant(self.actor, "roles.manage_permissions")
        self.actor.groups.add(self.role)
        chosen = module_permissions().get(content_type__app_label="roads", codename="close")
        self.client.force_authenticate(self.actor)
        response = self.client.put(BASE + f"roles/{self.role.pk}/permissions/", {"permissions": [chosen.pk]}, format="json")
        self.assertEqual(response.status_code, 403)
        form = ModuleGroupForm(actor=self.actor, instance=self.role, data={"name": self.role.name, "permissions": [chosen.pk]})
        self.assertFalse(form.is_valid())
        self.actor.groups.remove(self.role)
        with self.assertRaises(PermissionDenied):
            replace_module_permissions(User.objects.get(pk=self.actor.pk), self.role, [chosen])
        form = ModuleGroupForm(actor=User.objects.get(pk=self.actor.pk), instance=self.role,
                               data={"name": self.role.name, "permissions": [chosen.pk]})
        self.assertFalse(form.is_valid())

    def test_administrator_recovery_permissions_cannot_be_removed(self):
        role = Group.objects.create(name="Administrator")
        recovery = module_permissions().filter(pk__in=[p.pk for p in module_permissions()
            if f"{p.content_type.app_label}.{p.codename}" in RECOVERY_PERMISSIONS])
        role.permissions.add(*recovery)
        with self.assertRaises(ValidationError) as exc:
            replace_module_permissions(self.root, role, [])
        self.assertIn("recovery", str(exc.exception).lower())
        self.assertEqual(role.permissions.count(), len(RECOVERY_PERMISSIONS))


class ObjectScopeIntegrationTests(TestCase):
    def test_module_update_still_filters_ownership_and_object_access(self):
        user = User.objects.create_user("owner", password="Password-729!")
        outsider = User.objects.create_user("outsider", password="Password-729!")
        grant(user, "hazards.update")
        class ProfileSerializer(serializers.ModelSerializer):
            class Meta:
                model = UserProfile
                fields = ("id", "preferred_language")
        class ScopedView(PolicyQuerysetMixin, viewsets.ModelViewSet):
            queryset = UserProfile.objects.all()
            serializer_class = ProfileSerializer
            permission_classes = [ModulePermission, PolicyPermission]
            permission_module = "hazards"
            policy_owner_field = "user_id"
            policy_area_field = "preferred_language"
            policy_status_field = "preferred_language"
            policy_statuses = ("en",)
            def policy_area_ids(self, request):
                return ["en"]
        view = ScopedView.as_view({"patch": "partial_update"})
        factory = APIRequestFactory()
        for profile, expected in ((outsider.profile, 404), (user.profile, 200)):
            request = factory.patch("/", {"preferred_language": "ur"}, format="json")
            force_authenticate(request, User.objects.get(pk=user.pk))
            self.assertEqual(view(request, pk=profile.pk).status_code, expected)
        request = factory.patch("/", {"preferred_language": "en"})
        force_authenticate(request, User.objects.get(pk=user.pk))
        self.assertEqual(view(request, pk=user.profile.pk).status_code, 404)


class LegacyModuleMigrationTests(TransactionTestCase):
    def test_legacy_group_and_direct_grants_migrate_without_deleting_records(self):
        executor = MigrationExecutor(connection)
        executor.migrate([("accounts", "0001_initial")])
        self.addCleanup(self.restore_latest)
        module_permissions().delete()  # Exercise creation, not just reuse, in the isolated test DB.
        group = Group.objects.create(name="Verifier")
        citizen = Group.objects.create(name="Citizen")
        for name in ("Rescuer", "Emergency Coordinator", "Administrator"):
            Group.objects.create(name=name)
        old = Permission.objects.get(content_type__app_label="auth", codename="view_group")
        group.permissions.add(old)
        partial = Permission.objects.get(content_type__app_label="auth", codename="change_group")
        citizen.permissions.add(partial)
        LegacyUser = executor.loader.project_state([("accounts", "0001_initial")]).apps.get_model("auth", "User")
        user = LegacyUser.objects.create(username="legacy", password="unused")
        old_user = Permission.objects.get(content_type__app_label="auth", codename="view_user")
        user.user_permissions.add(old_user.pk)
        before = Permission.objects.count()
        executor = MigrationExecutor(connection)
        executor.migrate([("accounts", "0002_module_permissions")])
        self.assertEqual(Group.objects.count(), 5)
        self.assertTrue(group.permissions.filter(pk=old.pk).exists())
        self.assertTrue(group.permissions.filter(content_type__app_label="roles", codename="view").exists())
        self.assertFalse(citizen.permissions.filter(content_type__app_label="roles", codename="update").exists())
        self.assertTrue(User.objects.get(pk=user.pk).has_perm("accounts.view"))
        self.assertGreaterEqual(Permission.objects.count(), before)

    def restore_latest(self):
        MigrationExecutor(connection).migrate([("accounts", "0003_userprofile_account_type_and_more")])
        sync_module_permissions()
