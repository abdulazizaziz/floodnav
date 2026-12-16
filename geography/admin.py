from django.contrib import admin
from api.admin import ModuleAdmin
from .models import Country,Province,District,Region

class BoundaryAdmin(ModuleAdmin):
    permission_module = 'geography'
    list_display = ['id','name','is_active','osm_id']
    list_filter = ['is_active']
    search_fields = ['name','osm_id']
    # Activation has its own module grant and is performed via the API.
    readonly_fields = ['min_lon','min_lat','max_lon','max_lat','created_at','updated_at','is_active']

for model in (Country,Province,District,Region):
    admin.site.register(model,BoundaryAdmin)
