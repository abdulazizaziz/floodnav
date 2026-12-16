import logging
import time
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from rest_framework.exceptions import APIException, ValidationError
from shapely.geometry import mapping
from .models import Country, Province, District, Region
from .spatial import validate_boundary

logger = logging.getLogger(__name__)

class ImportUnavailable(APIException):
    status_code = 503
    default_detail = 'OpenStreetMap import is unavailable. Retry later or use the management command.'

def osm_client():
    import osmnx as ox
    if not settings.OSM_USER_AGENT:
        raise ValidationError('Configure OSM_USER_AGENT with application and contact details before importing.')
    ox.settings.http_user_agent = settings.OSM_USER_AGENT
    ox.settings.nominatim_url = settings.OSM_NOMINATIM_URL
    ox.settings.overpass_url = settings.OSM_OVERPASS_URL
    ox.settings.requests_timeout = settings.OSM_REQUEST_TIMEOUT
    ox.settings.use_cache = True
    ox.settings.cache_folder = str(settings.BASE_DIR / '.osm-cache')
    return ox

def import_boundary(*, kind, location, parent_id=None, code=None, name=None):
    model, parent_field, parent_model = {
        'country': (Country, None, None), 'province': (Province, 'country', Country),
        'district': (District, 'province', Province), 'region': (Region, 'district', District)
    }[kind]
    if parent_field and not parent_model.objects.filter(pk=parent_id).exists():
        raise ValidationError({'parent_id': 'Parent boundary does not exist.'})
    if kind == 'country' and not code:
        raise ValidationError({'code': 'Country code is required.'})
    ox = osm_client()
    # A shared cache enforces the public Nominatim rate limit across workers.
    # Keep the lock one second after completion, including failed requests.
    lock = 'osm:nominatim:lock'
    if not cache.add(lock, True, timeout=settings.OSM_REQUEST_TIMEOUT + 60):
        raise ImportUnavailable('Another geocoding request is running. Retry later.')
    try:
        frame = ox.geocode_to_gdf(location)
        row = frame.iloc[0]
        boundary = dict(mapping(row.geometry))
        validate_boundary(boundary)
        osm_id = f"{row.get('osm_type', 'relation')}:{row['osm_id']}"
        label = name or str(row.get('name') or location.split(',')[0]).strip()
    except Exception as exc:
        logger.warning('Boundary import failed: %s', type(exc).__name__)
        raise ImportUnavailable() from exc
    finally:
        cache.set(lock, True, timeout=1)
    lookup = {'code': code.upper()} if kind == 'country' else {f'{parent_field}_id': parent_id, 'name': label}
    with transaction.atomic():
        obj, _ = model.objects.update_or_create(**lookup, defaults={'name': label, 'boundary': boundary, 'osm_id': osm_id})
    return obj
