from datetime import timedelta
from io import StringIO
from unittest.mock import Mock, patch
from .throttles import AuthenticationThrottle
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission, AnonymousUser
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection, models, transaction
from django.db.models import Q
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework.exceptions import PermissionDenied
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken
from .models import UserProfile, UserSession, AuditLog
from .policies import accessible_records, authorize_record

User = get_user_model()
PASSWORD = "Reliable-Password-728!"
from django.urls import reverse
BASE = reverse("djoser-user-list").removesuffix("auth/users/")


class AccountsTests(TestCase):
    def setUp(self):
        cache.clear()
        call_command("init_roles", stdout=StringIO())
        self.user = User.objects.create_user("citizen", "citizen@example.com", PASSWORD)
        self.other = User.objects.create_user("other", "other@example.com", PASSWORD)
        self.admin = User.objects.create_superuser("root", "root@example.com", PASSWORD)
        self.client = APIClient()

    def login(self, user=None, device="Test device"):
        user = user or self.user
        response = self.client.post(BASE + "auth/jwt/create/", {"username": user.username, "password": PASSWORD, "device_name": device})
        self.assertEqual(response.status_code, 200, response.data)
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + response.data["access"])
        return response.data

    def grant(self, user, *names):
        user.profile.account_type = "ADMIN"
        user.profile.save(update_fields=["account_type"])
        for name in names:
            app, code = name.split(".")
            user.user_permissions.add(Permission.objects.get(content_type__app_label=app, codename=code))

    def test_registration_assigns_citizen_and_profile(self):
        response = self.client.post(BASE + "auth/users/", {"username": "new", "email": "new@example.com", "password": PASSWORD})
        self.assertEqual(response.status_code, 201, response.data)
        user = User.objects.get(username="new")
        self.assertTrue(user.groups.filter(name="Citizen").exists())
        self.assertTrue(UserProfile.objects.filter(user=user).exists())
        self.assertFalse(user.is_staff or user.is_superuser)

    def test_registration_rejects_privileges_and_weak_password(self):
        for field in ("groups", "roles", "user_permissions", "is_staff", "is_superuser", "is_active"):
            response = self.client.post(BASE + "auth/users/", {"username": "bad", "password": PASSWORD, field: True}, format="json")
            self.assertEqual(response.status_code, 400, (field, response.data))
        self.assertEqual(self.client.post(BASE + "auth/users/", {"username": "bad", "password": "123"}).status_code, 400)

    def test_login_session_and_lifetimes(self):
        data = self.login()
        token = RefreshToken(data["refresh"])
        self.assertEqual(token["exp"] - token["iat"], 7 * 86400)
        self.assertEqual(token.access_token["exp"] - token.access_token["iat"], 900)
        session = UserSession.objects.get(user=self.user)
        self.assertEqual(session.device_name, "Test device")
        self.assertEqual(session.refresh_jti, token["jti"])
        self.assertFalse(OutstandingToken.objects.exclude(token="").exists())
        self.assertEqual(self.client.get(BASE + "auth/users/me/").status_code, 200)
        self.assertEqual(self.client.post(BASE + "auth/jwt/verify/", {"token": data["access"]}).status_code, 200)

    def test_invalid_login_and_inactive_login(self):
        self.assertEqual(self.client.post(BASE + "auth/jwt/create/", {"username": "citizen", "password": "wrong"}).status_code, 401)
        self.user.is_active = False
        self.user.save()
        self.assertEqual(self.client.post(BASE + "auth/jwt/create/", {"username": "citizen", "password": PASSWORD}).status_code, 401)

    def test_rotation_rejects_reuse_and_preserves_one_device(self):
        data = self.login()
        response = self.client.post(BASE + "auth/jwt/refresh/", {"refresh": data["refresh"]})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertNotEqual(response.data["refresh"], data["refresh"])
        self.assertEqual(self.client.post(BASE + "auth/jwt/refresh/", {"refresh": data["refresh"]}).status_code, 401)
        self.assertEqual(UserSession.objects.filter(user=self.user).count(), 1)
        self.assertFalse(OutstandingToken.objects.exclude(token="").exists())

    def test_logout_revokes_access_and_refresh(self):
        data = self.login()
        self.assertEqual(self.client.post(BASE + "auth/logout/", {"refresh": data["refresh"]}).status_code, 204)
        self.assertEqual(self.client.get(BASE + "auth/users/me/").status_code, 401)
        self.assertEqual(self.client.post(BASE + "auth/jwt/refresh/", {"refresh": data["refresh"]}).status_code, 401)

    def test_logout_all_revokes_all_devices(self):
        first = self.login()
        second = self.login(device="second")
        self.assertEqual(self.client.post(BASE + "auth/logout-all/").status_code, 204)
        self.client.credentials()
        for token in (first, second):
            self.assertEqual(self.client.post(BASE + "auth/jwt/refresh/", {"refresh": token["refresh"]}).status_code, 401)

    def test_sessions_scoped_and_individual_revocation(self):
        self.login(self.other)
        other_session = UserSession.objects.get(user=self.other)
        self.login()
        first = UserSession.objects.get(user=self.user)
        self.login(device="second")
        response = self.client.get(BASE + "auth/sessions/")
        self.assertEqual(response.data["count"], 2)
        self.assertNotIn("refresh_jti", response.data["results"][0])
        self.assertEqual(self.client.delete(BASE + f"auth/sessions/{other_session.pk}/").status_code, 404)
        self.assertEqual(self.client.delete(BASE + f"auth/sessions/{first.pk}/").status_code, 204)
        self.assertEqual(self.client.get(BASE + "auth/users/me/").status_code, 200)

    def test_cannot_logout_another_users_refresh(self):
        other = self.login(self.other)
        self.login()
        self.assertEqual(self.client.post(BASE + "auth/logout/", {"refresh": other["refresh"]}).status_code, 404)
        self.assertFalse(UserSession.objects.get(user=self.other).revoked)

    def test_unauthenticated_and_non_admin_access(self):
        for path in ("roles/", "permissions/", "users/", "audit-logs/", "auth/sessions/", "auth/me/permissions/"):
            self.assertEqual(self.client.get(BASE + path).status_code, 401, path)
        self.login()
        for path in ("roles/", "permissions/", "users/", "audit-logs/"):
            self.assertEqual(self.client.get(BASE + path).status_code, 403, path)
        self.assertEqual(self.client.get(BASE + "auth/users/").status_code, 404)
        self.assertEqual(self.client.get(BASE + f"auth/users/{self.other.pk}/").status_code, 404)
        self.assertEqual(self.client.patch(BASE + f"auth/users/{self.other.pk}/", {"email": "hijack@example.com"}).status_code, 404)

    def test_me_rejects_privileged_fields_and_deletion(self):
        self.login()
        self.assertEqual(self.client.patch(BASE + "auth/users/me/", {"is_staff": True}).status_code, 400)
        self.assertEqual(self.client.delete(BASE + "auth/users/me/", {"current_password": PASSWORD}).status_code, 403)
        self.assertEqual(self.client.patch(BASE + "auth/users/me/", {"first_name": "Citizen"}).status_code, 200)

    def test_admin_can_assign_roles_and_permissions_with_audit(self):
        self.login(self.admin)
        role = self.client.post(BASE + "roles/", {"name": "Dispatch"})
        self.assertEqual(role.status_code, 201, role.data)
        role_id = role.data["id"]
        permission = Permission.objects.get(content_type__app_label="hazards", codename="view")
        response = self.client.put(BASE + f"roles/{role_id}/permissions/", {"permissions": [permission.pk]}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        response = self.client.put(BASE + f"users/{self.user.pk}/roles/", {"roles": [role_id]}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(User.objects.get(pk=self.user.pk).has_perm("hazards.view"))
        self.assertTrue(AuditLog.objects.filter(action="user.roles", actor=self.admin).exists())
        self.assertEqual(self.client.get(BASE + "audit-logs/").status_code, 200)
        self.assertEqual(self.client.patch(BASE + f"roles/{role_id}/", {"name": "Dispatch updated"}).status_code, 200)
        self.assertEqual(self.client.delete(BASE + f"roles/{role_id}/").status_code, 204)

    def test_self_escalation_is_forbidden(self):
        self.login(self.admin)
        administrator = Group.objects.get(name="Administrator")
        response = self.client.put(BASE + f"users/{self.admin.pk}/roles/", {"roles": [administrator.pk]}, format="json")
        self.assertEqual(response.status_code, 403)
        self.admin.groups.add(administrator)
        response = self.client.put(BASE + f"roles/{administrator.pk}/permissions/", {"permissions": []}, format="json")
        self.assertEqual(response.status_code, 403)

    def test_cannot_delegate_unowned_permissions(self):
        self.grant(self.user, "accounts.assign_roles", "roles.manage_permissions")
        self.login()
        role = Group.objects.get(name="Administrator")
        response = self.client.put(BASE + f"users/{self.other.pk}/roles/", {"roles": [role.pk]}, format="json")
        self.assertEqual(response.status_code, 403, response.data)

    def test_last_administrator_protected(self):
        self.admin.is_superuser = False
        self.admin.save()
        self.admin.groups.add(Group.objects.get(name="Administrator"))
        self.grant(self.other, "accounts.deactivate")
        self.login(self.other)
        response = self.client.post(BASE + f"users/{self.admin.pk}/deactivate/")
        self.assertEqual(response.status_code, 400, response.data)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)

    def test_deactivation_revokes_sessions(self):
        token = self.login()
        self.login(self.admin)
        self.assertEqual(self.client.post(BASE + f"users/{self.user.pk}/deactivate/").status_code, 204)
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + token["access"])
        self.assertEqual(self.client.get(BASE + "auth/users/me/").status_code, 401)
        self.client.credentials()
        self.assertEqual(self.client.post(BASE + "auth/jwt/refresh/", {"refresh": token["refresh"]}).status_code, 401)

    def test_password_change_revokes_sessions(self):
        self.login()
        response = self.client.post(BASE + "auth/users/set_password/", {"current_password": PASSWORD, "new_password": PASSWORD + "new"})
        self.assertEqual(response.status_code, 204, response.data)
        self.assertEqual(self.client.get(BASE + "auth/users/me/").status_code, 401)

    def test_password_reset_is_public_and_sends_email(self):
        response = self.client.post(BASE + "auth/users/reset_password/", {"email": self.user.email})
        self.assertEqual(response.status_code, 204, response.data)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(self.client.post(BASE + "auth/users/reset_password/", {"email": "missing@example.com"}).status_code, 204)

    def test_dynamic_permissions_and_effective_permissions(self):
        from django.contrib.contenttypes.models import ContentType
        from .module_permissions import register_module, sync_module_permissions, _registry
        register_module("future_module", "Future module")
        self.addCleanup(_registry.pop, "future_module", None)
        sync_module_permissions()
        permission = Permission.objects.get(content_type__app_label="future_module", codename="view")
        self.user.profile.account_type = "ADMIN"
        self.user.profile.save(update_fields=["account_type"])
        self.user.user_permissions.add(permission)
        self.login()
        self.assertIn("future_module.view", self.client.get(BASE + "auth/me/permissions/").data["permissions"])
        self.login(self.admin)
        response = self.client.get(BASE + "permissions/?page=1")
        entries = []
        while True:
            entries.extend(response.data["results"])
            if not response.data["next"]:
                break
            response = self.client.get(response.data["next"])
        self.assertIn(permission.pk, [entry["id"] for entry in entries])

    def test_password_reset_confirmation_revokes_old_tokens(self):
        from django.contrib.auth.tokens import default_token_generator
        from django.utils.http import urlsafe_base64_encode
        from django.utils.encoding import force_bytes
        data = self.login()
        self.client.credentials()
        response = self.client.post(BASE + "auth/users/reset_password_confirm/", {
            "uid": urlsafe_base64_encode(force_bytes(self.user.pk)),
            "token": default_token_generator.make_token(self.user), "new_password": PASSWORD + "changed"})
        self.assertEqual(response.status_code, 204, response.data)
        self.assertEqual(self.client.post(BASE + "auth/jwt/refresh/", {"refresh": data["refresh"]}).status_code, 401)

    def test_djoser_activation_and_resend(self):
        from django.test import override_settings
        from django.conf import settings
        from django.contrib.auth.tokens import default_token_generator
        from django.utils.http import urlsafe_base64_encode
        from django.utils.encoding import force_bytes
        with override_settings(DJOSER={**settings.DJOSER, "SEND_ACTIVATION_EMAIL": True}):
            self.user.is_active = False
            self.user.save()
            response = self.client.post(BASE + "auth/users/resend_activation/", {"email": self.user.email})
            self.assertEqual(response.status_code, 204, response.data)
            self.assertEqual(len(mail.outbox), 1)
            response = self.client.post(BASE + "auth/users/activation/", {
                "uid": urlsafe_base64_encode(force_bytes(self.user.pk)),
                "token": default_token_generator.make_token(self.user)})
            self.assertEqual(response.status_code, 204, response.data)
            self.user.refresh_from_db()
            self.assertTrue(self.user.is_active)

    def test_last_administrator_membership_cannot_be_removed(self):
        self.admin.is_superuser = False
        self.admin.save()
        administrator = Group.objects.get(name="Administrator")
        self.admin.groups.add(administrator)
        self.other.profile.account_type = "ADMIN"
        self.other.profile.save(update_fields=["account_type"])
        self.other.user_permissions.set(Permission.objects.all())
        self.login(self.other)
        response = self.client.put(BASE + f"users/{self.admin.pk}/roles/", {"roles": []}, format="json")
        self.assertEqual(response.status_code, 400, response.data)
        self.assertTrue(self.admin.groups.filter(pk=administrator.pk).exists())

    def test_role_permission_assignment_requires_explicit_permission(self):
        self.grant(self.user, "auth.change_group", "auth.view_permission")
        self.login()
        role = Group.objects.get(name="Rescuer")
        response = self.client.put(BASE + f"roles/{role.pk}/permissions/", {"permissions": []}, format="json")
        self.assertEqual(response.status_code, 403)

    def test_cannot_modify_more_privileged_recovery_email(self):
        self.grant(self.user, "accounts.update")
        self.grant(self.other, "accounts.assign_roles")
        self.login()
        response = self.client.patch(BASE + f"users/{self.other.pk}/", {"email": "takeover@example.com"})
        self.assertEqual(response.status_code, 403, response.data)
        self.other.refresh_from_db()
        self.assertEqual(self.other.email, "other@example.com")

    def test_expired_session_and_malformed_logout_rejected(self):
        self.login()
        self.assertEqual(self.client.post(BASE + "auth/logout/", {"refresh": "malformed"}).status_code, 401)
        UserSession.objects.filter(user=self.user).update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.client.get(BASE + "auth/users/me/").status_code, 401)

    def test_init_roles_is_idempotent_and_preserves_configuration(self):
        group = Group.objects.get(name="Administrator")
        group.permissions.clear()
        call_command("init_roles", stdout=StringIO())
        self.assertEqual(Group.objects.count(), 5)
        self.assertEqual(group.permissions.count(), 0)

    @override_settings(REST_FRAMEWORK={"DEFAULT_AUTHENTICATION_CLASSES": ["accounts.authentication.SessionJWTAuthentication"],
        "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
        "DEFAULT_THROTTLE_CLASSES": ["accounts.throttles.AuthenticationThrottle"],
        "DEFAULT_THROTTLE_RATES": {"authentication": "2/min", "password_reset": "1/hour"}})
    @patch("rest_framework.views.APIView.throttle_classes", [AuthenticationThrottle])
    def test_login_and_reset_throttling(self):
        for _ in range(2):
            self.client.post(BASE + "auth/jwt/create/", {"username": "x", "password": "bad"})
        self.assertEqual(self.client.post(BASE + "auth/jwt/create/", {"username": "x", "password": "bad"}).status_code, 429)
        self.assertEqual(self.client.post(BASE + "auth/users/reset_password/", {"email": "missing@example.com"}).status_code, 204)
        self.assertEqual(self.client.post(BASE + "auth/users/reset_password/", {"email": "missing@example.com"}).status_code, 429)


class PolicyTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("policy", password=PASSWORD)
        self.other = User.objects.create_user("outsider", password=PASSWORD)
        self.user.user_permissions.add(Permission.objects.get(content_type__app_label="hazards", codename="update"))
        self.user.profile.account_type = "ADMIN"
        self.user.profile.save(update_fields=["account_type"])
        self.profile = self.user.profile
        self.other_profile = self.other.profile
        self.policy = dict(permission="hazards.update", owner_field="user_id",
            area_field="preferred_language", area_ids=["en"], status_field="preferred_language", statuses=["en"])

    def test_ownership_area_status_and_authentication_filter_database_records(self):
        qs = UserProfile.objects.all()
        self.assertEqual(list(accessible_records(qs, self.user, **self.policy)), [self.profile])
        authorize_record(qs, self.profile, self.user, **self.policy)
        with self.assertRaises(PermissionDenied):
            authorize_record(qs, self.other_profile, self.user, **self.policy)
        for changes in ({"area_ids": ["ur"]}, {"statuses": ["verified"]}, {"permission": "hazards.delete"}):
            self.assertFalse(accessible_records(qs, self.user, **{**self.policy, **changes}).exists())
        self.assertFalse(accessible_records(qs, AnonymousUser(), **self.policy).exists())
        self.assertFalse(accessible_records(qs, self.user, permission=self.policy["permission"]).exists())

    def test_assignee_policy(self):
        policy = {**self.policy, "owner_field": None, "assignee_field": "user_id"}
        self.assertEqual(list(accessible_records(UserProfile.objects.all(), self.user, **policy)), [self.profile])

    def test_cross_module_service_authorization_atomicity_and_on_commit(self):
        # The test fixture uses profile rows as source and side-effect records.
        # Future modules own their actual hazard/road service and field mappings.
        callback = Mock()
        self.user.user_permissions.add(Permission.objects.get(content_type__app_label="hazards", codename="verify"))
        policy = {**self.policy, "permission": "hazards.verify", "owner_field": None,
                  "access_filter": Q(pk=self.profile.pk)}
        def verify(record, fail=False):
            with transaction.atomic():
                record = UserProfile.objects.select_for_update().get(pk=record.pk)
                authorize_record(UserProfile.objects.all(), record, self.user, **policy)
                record.preferred_language = "verified"
                record.save()
                UserProfile.objects.filter(pk=self.other_profile.pk).update(preferred_language="risk")
                transaction.on_commit(callback)
                if fail:
                    raise RuntimeError("downstream failure")
        from .module_permissions import require_module_permission
        self.assertFalse(self.user.has_perm("roads.close"))
        with self.assertRaises(PermissionDenied):
            require_module_permission(self.user, "roads.close")
        with self.captureOnCommitCallbacks(execute=True):
            with self.assertRaises(RuntimeError):
                verify(self.profile, fail=True)
        self.profile.refresh_from_db()
        self.other_profile.refresh_from_db()
        self.assertEqual(self.profile.preferred_language, "en")
        self.assertEqual(self.other_profile.preferred_language, "en")
        callback.assert_not_called()
        with self.captureOnCommitCallbacks(execute=True):
            verify(self.profile)
            callback.assert_not_called()
        callback.assert_called_once()
        with self.assertRaises(PermissionDenied):
            verify(self.profile)


class BlacklistConfigurationRegressionTests(TestCase):
    def test_blacklist_models_are_concrete_and_registered(self):
        from django.apps import apps
        self.assertTrue(apps.is_installed("rest_framework_simplejwt.token_blacklist"))
        self.assertFalse(OutstandingToken._meta.abstract)
        self.assertTrue(hasattr(OutstandingToken, "objects"))

    def test_login_rotation_and_logout_with_blacklist_enabled(self):
        user = User.objects.create_user("blacklist-regression", password=PASSWORD)
        client = APIClient()
        login = client.post(BASE + "auth/jwt/create/", {
            "username": user.username, "password": PASSWORD}, format="json")
        self.assertEqual(login.status_code, 200, login.data)
        token = RefreshToken(login.data["refresh"])
        self.assertTrue(OutstandingToken.objects.filter(jti=token["jti"]).exists())
        rotated = client.post(BASE + "auth/jwt/refresh/", {"refresh": login.data["refresh"]})
        self.assertEqual(rotated.status_code, 200, rotated.data)
        self.assertEqual(client.post(BASE + "auth/jwt/refresh/", {
            "refresh": login.data["refresh"]}).status_code, 401)
        client.credentials(HTTP_AUTHORIZATION="Bearer " + rotated.data["access"])
        self.assertEqual(client.post(BASE + "auth/logout/", {
            "refresh": rotated.data["refresh"]}).status_code, 204)
        self.assertEqual(client.get(BASE + "auth/users/me/").status_code, 401)
