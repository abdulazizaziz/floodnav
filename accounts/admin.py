from django import forms
from django.contrib import admin
from django.contrib.auth.admin import GroupAdmin
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.db import transaction
from rest_framework.exceptions import APIException
from .module_permissions import has_module_permission, module_permissions, modules
from .services import (audit, ensure_delegable, lock_users, reject_self_role_change,
                       replace_module_permissions, validate_module_permission_change)


class ModuleGroupForm(forms.ModelForm):
    permissions = forms.ModelMultipleChoiceField(
        queryset=Group.objects.none(), required=False, widget=forms.CheckboxSelectMultiple,
        help_text="Module grants only. Existing internal Django permissions are preserved.")

    class Meta:
        model = Group
        fields = ("name", "permissions")

    def __init__(self, *args, actor=None, **kwargs):
        self.actor = actor
        super().__init__(*args, **kwargs)
        available = list(module_permissions().order_by("content_type__app_label", "codename"))
        self.fields["permissions"].queryset = module_permissions()
        self.fields["permissions"].choices = [
            (module.label, [(permission.pk, dict(module.actions)[permission.codename])
                            for permission in available if permission.content_type.app_label == module.key])
            for module in modules()]
        self._old_name = self.instance.name
        self._old_ids = set(self.instance.permissions.filter(pk__in=[p.pk for p in available]).values_list("pk", flat=True)) if self.instance.pk else set()
        self.initial["permissions"] = list(self._old_ids)
        if not actor or not has_module_permission(actor, "roles.manage_permissions"):
            self.fields["permissions"].disabled = True

    def clean(self):
        data = super().clean()
        if not self.actor:
            raise forms.ValidationError("An authenticated administrator is required.")
        selected = list(data.get("permissions", []))
        changed_permissions = {p.pk for p in selected} != self._old_ids
        try:
            if self.instance.pk:
                if self._old_name == "Administrator" and data.get("name") != self._old_name:
                    raise forms.ValidationError("The Administrator group cannot be renamed.")
                if data.get("name") == "Administrator" and self._old_name != "Administrator":
                    raise forms.ValidationError("Administrator is a reserved group name.")
                if changed_permissions or data.get("name") != self._old_name:
                    reject_self_role_change(self.actor, self.instance.user_set.all())
                if changed_permissions:
                    validate_module_permission_change(self.actor, self.instance, selected)
            elif data.get("name") == "Administrator":
                raise forms.ValidationError("Administrator is a reserved group name.")
            elif selected:
                if not has_module_permission(self.actor, "roles.manage_permissions"):
                    raise forms.ValidationError("Permission management is required to assign grants.")
                ensure_delegable(self.actor, selected)
        except APIException as exc:
            raise forms.ValidationError(str(exc.detail)) from exc
        self._permissions_changed = changed_permissions
        return data

    def _save_m2m(self):
        # ModelForm's default .set() would silently delete hidden Django grants.
        if self._permissions_changed:
            replace_module_permissions(self.actor, self.instance, self.cleaned_data["permissions"])


class ModuleGroupAdmin(GroupAdmin):
    form = ModuleGroupForm
    filter_horizontal = ()

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        class RequestGroupForm(form):
            def __init__(self, *args, **form_kwargs):
                super().__init__(*args, actor=request.user, **form_kwargs)
        return RequestGroupForm

    def has_module_permission(self, request):
        return any(has_module_permission(request.user, f"roles.{action}") for action in ("view", "create", "update", "delete"))

    def has_view_permission(self, request, obj=None):
        return has_module_permission(request.user, "roles.view")

    def has_add_permission(self, request):
        return has_module_permission(request.user, "roles.create")

    def has_change_permission(self, request, obj=None):
        return has_module_permission(request.user, "roles.update")

    def has_delete_permission(self, request, obj=None):
        return has_module_permission(request.user, "roles.delete") and (
            obj is None or (obj.name != "Administrator" and not obj.user_set.filter(pk=request.user.pk).exists()))

    def save_model(self, request, obj, form, change):
        lock_users()
        if change:
            previous = Group.objects.select_for_update().get(pk=obj.pk)
            if previous.name == "Administrator" and obj.name != previous.name:
                raise PermissionDenied("The Administrator group cannot be renamed.")
            if obj.name != previous.name:
                try:
                    reject_self_role_change(request.user, previous.user_set.all())
                except APIException as exc:
                    raise PermissionDenied(str(exc.detail)) from exc
        super().save_model(request, obj, form, change)
        audit(request.user, "role.update" if change else "role.create", obj)

    def delete_model(self, request, obj):
        self.delete_queryset(request, Group.objects.filter(pk=obj.pk))

    def delete_queryset(self, request, queryset):
        with transaction.atomic():
            lock_users()
            for role in queryset.select_for_update().order_by("pk"):
                if not self.has_delete_permission(request, role):
                    raise PermissionDenied("Cannot delete this role.")
                try:
                    ensure_delegable(request.user, role.permissions.select_related("content_type"))
                except APIException as exc:
                    raise PermissionDenied(str(exc.detail)) from exc
                audit(request.user, "role.delete", role)
                role.delete()


admin.site.unregister(Group)
admin.site.register(Group, ModuleGroupAdmin)
