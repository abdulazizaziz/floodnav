from django.contrib.admin import AdminSite
from django.contrib.admin.forms import AdminAuthenticationForm
from django.core.exceptions import ValidationError
from .account_types import is_admin_account


class AccountAdminAuthenticationForm(AdminAuthenticationForm):
    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not is_admin_account(user):
            raise ValidationError('An administrative account is required.', code='invalid_login')


class AccountAdminSite(AdminSite):
    login_form = AccountAdminAuthenticationForm

    def has_permission(self, request):
        return super().has_permission(request) and is_admin_account(request.user)
