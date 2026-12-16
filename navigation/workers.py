"""Spawn-safe entry points; module import performs no Django/model imports."""
def initialize_worker(settings_module):
    import os
    os.environ['DJANGO_SETTINGS_MODULE'] = settings_module
    import django
    django.setup()

def route_worker(task):
    from .algorithms import NoRoute, SearchBudgetExceeded
    from .services import compute, RoutingUnavailable
    data,graph = task
    try:
        return {'status':200,'result':compute(data,graph)}
    except NoRoute as exc:
        return {'status':404,'error':str(exc)}
    except SearchBudgetExceeded:
        return {'status':503,'error':RoutingUnavailable.default_detail}
