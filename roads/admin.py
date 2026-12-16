from django.contrib import admin
from api.admin import ModuleAdmin
from .models import RoadNode,RoadEdge,RoadRestriction

class ReadOnlyRoadAdmin(ModuleAdmin):
    permission_module = 'roads'

    def has_add_permission(self,request):
        return False

    def has_change_permission(self,request,obj=None):
        return False

    def has_delete_permission(self,request,obj=None):
        return False

    def get_readonly_fields(self,request,obj=None):
        return [field.name for field in self.model._meta.fields]

@admin.register(RoadNode)
class RoadNodeAdmin(ReadOnlyRoadAdmin):
    list_display = ['id','osm_id','region','latitude','longitude']
    list_filter = ['region']
    search_fields = ['osm_id']

@admin.register(RoadEdge)
class RoadEdgeAdmin(ReadOnlyRoadAdmin):
    list_display = ['id','name','region','one_way','is_accessible','risk_level','in_network']
    list_filter = ['region','one_way','is_accessible','in_network']
    search_fields = ['name','road_type']

@admin.register(RoadRestriction)
class RoadRestrictionAdmin(ReadOnlyRoadAdmin):
    list_display = ['id','edge','source','reason','is_active','expires_at']
    list_filter = ['source','is_active']
    search_fields = ['reason','reference']
