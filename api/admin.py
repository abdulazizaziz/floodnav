from django.contrib import admin
from accounts.module_permissions import has_module_permission

class ModuleAdmin(admin.ModelAdmin):
    """Django admin uses the same module grants as REST, never table grants."""
    permission_module = None

    def has_module_permission(self,request):
        return any(has_module_permission(request.user,f'{self.permission_module}.{action}')
                   for action in ('view','create','update','delete'))

    def has_view_permission(self,request,obj=None):
        return has_module_permission(request.user,f'{self.permission_module}.view')

    def has_add_permission(self,request):
        return has_module_permission(request.user,f'{self.permission_module}.create')

    def has_change_permission(self,request,obj=None):
        return has_module_permission(request.user,f'{self.permission_module}.update')

    def has_delete_permission(self,request,obj=None):
        return has_module_permission(request.user,f'{self.permission_module}.delete')
