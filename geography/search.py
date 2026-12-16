"""Explicit place searches through the configured OSM provider; no autocomplete."""
import hashlib
import requests
from django.conf import settings
from django.core.cache import cache
from rest_framework import serializers, viewsets
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from drf_spectacular.utils import extend_schema, OpenApiTypes
from .services import ImportUnavailable
from .spatial import ATTRIBUTION


class PlaceQuerySerializer(serializers.Serializer):
    q = serializers.CharField(min_length=3, max_length=200)


class PublicPlaceViewSet(viewsets.GenericViewSet):
    permission_classes = [AllowAny]
    serializer_class = PlaceQuerySerializer
    http_method_names = ['get', 'head', 'options']
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'place_search'

    @extend_schema(parameters=[PlaceQuerySerializer], responses=OpenApiTypes.OBJECT)
    def list(self, request):
        query = PlaceQuerySerializer(data=request.query_params.dict())
        query.is_valid(raise_exception=True)
        term = query.validated_data['q']
        key = 'osm:places:' + hashlib.sha256((settings.OSM_NOMINATIM_URL + term.casefold()).encode()).hexdigest()
        found = cache.get(key)
        if found is not None:
            return Response({'results': found, 'attribution': ATTRIBUTION})
        if not settings.OSM_USER_AGENT:
            raise ImportUnavailable('Place search requires OSM_USER_AGENT. Select a point on the map instead.')
        lock = 'osm:nominatim:lock'  # Shared with boundary imports across all workers.
        if not cache.add(lock, True, timeout=settings.OSM_REQUEST_TIMEOUT + 60):
            raise ImportUnavailable('Place search is busy. Retry in a moment or select a map point.')
        try:
            response = requests.get(settings.OSM_NOMINATIM_URL.rstrip('/') + '/search',
                params={'q': term, 'format': 'jsonv2', 'limit': 5},
                headers={'User-Agent': settings.OSM_USER_AGENT}, timeout=min(15, settings.OSM_REQUEST_TIMEOUT))
            response.raise_for_status()
            found = [{'label': row['display_name'], 'latitude': float(row['lat']), 'longitude': float(row['lon'])}
                     for row in response.json()]
            cache.set(key, found, timeout=86400)
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            raise ImportUnavailable('Place search is unavailable. Select a point on the map or retry later.') from exc
        finally:
            cache.set(lock, True, timeout=1)
        return Response({'results': found, 'attribution': ATTRIBUTION})
