import math
from django.conf import settings
from django.core.checks import Error, register

@register()
def backend_configuration(app_configs,**kwargs):
    errors = []
    for key,minimum,maximum in (
        ('ROAD_DEFAULT_SPEED_KPH',1,300),('ROAD_IMPORT_MAX_EDGES',1,10000000),
        ('ROUTING_GRAPH_TTL',0,86400),('ROUTING_HAZARD_THRESHOLD',0.001,1),
        ('ROUTING_RISK_FACTOR',0,1000),('ROUTING_MAX_SNAP_METERS',1,100000),
        ('ROUTING_MAX_SECONDS',0.001,300),('ROUTING_MAX_EXPANSIONS',0,100000000),
        ('ROUTING_PARALLEL_WORKERS',1,32),('ROUTING_BATCH_MAX',1,100),('OSM_REQUEST_TIMEOUT',1,1800)):
        value = getattr(settings,key)
        if not math.isfinite(value) or not minimum <= value <= maximum:
            errors.append(Error(f'{key} must be between {minimum} and {maximum}.',id='floodnav.E001'))
    if getattr(settings,'ROUTING_EXECUTOR','process') not in ('process','thread'):
        errors.append(Error('ROUTING_EXECUTOR must be process or thread.',id='floodnav.E002'))
    if settings.EMAIL_USE_SSL and settings.EMAIL_USE_TLS:
        errors.append(Error('Enable only one of EMAIL_USE_SSL and EMAIL_USE_TLS.',id='floodnav.E003'))
    return errors
