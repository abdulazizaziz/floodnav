import logging
import math
import re
from datetime import timedelta
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import ValidationError, NotFound
from shapely.geometry import shape, mapping, Point
from shapely.ops import transform
from pyproj import Transformer, CRS
from accounts.module_permissions import require_module_permission
from accounts.services import audit
from geography.models import Region, active_regions
from geography.services import osm_client, ImportUnavailable
from geography.spatial import geometry, haversine, line_length, bounding_query
from .models import RoadNode, RoadEdge, RoadRestriction, HazardArea
from .signals import invalidate_graph, network_imported

logger = logging.getLogger(__name__)

def effective_restrictions(at=None):
    return RoadRestriction.objects.filter(is_active=True).filter(Q(expires_at__isnull=True) | Q(expires_at__gt=at or timezone.now()))


def active_hazards(at=None):
    return HazardArea.objects.filter(is_active=True).filter(Q(expires_at__isnull=True) | Q(expires_at__gt=at or timezone.now()))


def road_condition(edge, restrictions):
    """OSM supplies connectivity, never a verified flood/surface assessment."""
    scores = [r.risk_level for r in restrictions if r.risk_level > 0]
    if edge.risk_level is not None:
        scores.append(edge.risk_level)
    risk = max(scores) if scores else None
    blocked = not edge.is_accessible or any(r.blocks_access for r in restrictions) or (risk is not None and risk >= settings.ROUTING_HAZARD_THRESHOLD)
    return {'is_accessible': not blocked, 'risk_level': risk,
            'condition': 'blocked' if blocked else 'unknown' if risk is None else 'hazard' if risk > 0 else 'assessed',
            'assessment_complete': edge.risk_level is not None}

def values_list(value):
    return list(value) if isinstance(value, (list, tuple, set)) else [value]

def speed_limit(raw):
    parsed = []
    for value in values_list(raw):
        for token in str(value or '').split(';'):
            match = re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*(mph|km/h|kph)?\s*', token, re.I)
            if match:
                speed = float(match[1]) * (1.609344 if (match[2] or '').lower() == 'mph' else 1)
                if 1 <= speed <= 300:
                    parsed.append(speed)
    return (min(parsed), False) if parsed else (settings.ROAD_DEFAULT_SPEED_KPH, True)

def import_roads(region_id, *, graph=None):
    try:
        region = active_regions().get(pk=region_id)
    except Region.DoesNotExist:
        raise ValidationError({'region_id': 'An active region and active parent boundaries are required.'})
    if graph is None:
        try:
            ox = osm_client()
            graph = ox.graph_from_polygon(shape(region.boundary), network_type='drive', simplify=True,
                                           retain_all=True, truncate_by_edge=True)
        except ValidationError:
            raise
        except Exception as exc:
            logger.warning('Road download failed: %s', type(exc).__name__)
            raise ImportUnavailable() from exc
    if not graph.is_directed() or not graph.is_multigraph():
        raise ValidationError('Expected an OSMnx directed multigraph.')
    if len(graph.edges) > settings.ROAD_IMPORT_MAX_EDGES or not len(graph.edges):
        raise ValidationError('Network is empty or exceeds ROAD_IMPORT_MAX_EDGES; choose a smaller region.')
    # Download outside the transaction; serialize same-region imports on the region row.
    with transaction.atomic():
        region = Region.objects.select_for_update().get(pk=region_id)
        if not active_regions().filter(pk=region.pk).exists():
            raise ValidationError('Region was deactivated during import.')
        node_ids = {int(node) for node in graph.nodes}
        current = {n.osm_id: n for n in RoadNode.objects.filter(region=region)}
        create, update = [], []
        from geography.spatial import coordinate
        for osm_id, data in graph.nodes(data=True):
            lat, lon = coordinate(data['y'], 90), coordinate(data['x'], 180)
            if int(osm_id) in current:
                node = current[int(osm_id)]
                node.latitude, node.longitude = lat, lon
                update.append(node)
            else:
                create.append(RoadNode(region=region, osm_id=int(osm_id), latitude=lat, longitude=lon))
        RoadNode.objects.bulk_create(create, batch_size=1000)
        RoadNode.objects.bulk_update(update, ['latitude', 'longitude'], batch_size=1000)
        current = {n.osm_id: n for n in RoadNode.objects.filter(region=region)}
        existing = {(e.source_id, e.target_id, e.osm_key): e for e in RoadEdge.objects.filter(region=region)}
        create, update = [], []
        now = timezone.now()
        for u, v, key, data in graph.edges(keys=True, data=True):
            start, end = current[int(u)], current[int(v)]
            a, b = (start.longitude, start.latitude), (end.longitude, end.latitude)
            coords = [list(p[:2]) for p in data['geometry'].coords] if data.get('geometry') is not None else [list(a), list(b)]
            if haversine(coords[-1], a) < haversine(coords[0], a):
                coords.reverse()
            # OSMnx geometry must follow the source-to-target arc.
            coords[0], coords[-1] = list(a), list(b)
            geo = {'type': 'LineString', 'coordinates': coords}
            bounds = geometry(geo, ('LineString',)).bounds
            length = float(data.get('length', line_length(coords)))
            if not math.isfinite(length) or length <= 0:
                raise ValidationError('Imported edge length must be finite and positive.')
            speed, estimated = speed_limit(data.get('maxspeed'))
            attrs = dict(osm_ids=sorted(str(x) for x in values_list(data.get('osmid', ''))),
                name='; '.join(str(x) for x in values_list(data.get('name', '')))[:255],
                road_type='; '.join(str(x) for x in values_list(data.get('highway', '')))[:100],
                length_m=length, speed_kph=speed, speed_is_estimated=estimated, geometry=geo,
                one_way=str(data.get('oneway', False)).lower() in ('true', '1', 'yes', '-1'), in_network=True,
                min_lon=bounds[0], min_lat=bounds[1], max_lon=bounds[2], max_lat=bounds[3], imported_at=now)
            identity = (start.pk, end.pk, int(key))
            if identity in existing:
                edge = existing[identity]
                for field, value in attrs.items():
                    setattr(edge, field, value)
                update.append(edge)
            else:
                create.append(RoadEdge(region=region, source=start, target=end, osm_key=int(key), **attrs))
        # Stale arcs remain available for auditing, but cannot participate in routing.
        RoadEdge.objects.filter(region=region).update(in_network=False)
        RoadEdge.objects.bulk_create(create, batch_size=500)
        fields = ['osm_ids', 'name', 'road_type', 'length_m', 'speed_kph', 'speed_is_estimated',
                  'geometry', 'one_way', 'in_network', 'min_lon', 'min_lat', 'max_lon', 'max_lat', 'imported_at']
        RoadEdge.objects.bulk_update(update, fields, batch_size=500)
        # Re-evaluate stored polygons before publishing newly imported arcs.
        for hazard in active_hazards():
            apply_verified_hazard(reference=hazard.reference, boundary=hazard.boundary, verified=True,
                reason=hazard.reason, blocks_access=hazard.blocks_access,
                risk_level=hazard.risk_level, expires_at=hazard.expires_at)
        network_imported.send(sender=RoadEdge, region=region)
        invalidate_graph()
    return {'region_id': region.pk, 'nodes': len(node_ids), 'edges': len(create)+len(update),
            'created_edges': len(create), 'updated_edges': len(update)}

def reverse_edges(edge, both):
    ids = [edge.pk]
    if both:
        ids += [other.pk for other in RoadEdge.objects.filter(region=edge.region, source=edge.target, target=edge.source)
                if other.osm_ids == edge.osm_ids]
    return ids

@transaction.atomic
def block_road(actor, edge, *, reason, expires_at=None, both_directions=True):
    require_module_permission(actor, 'roads.close')
    if not reason.strip() or (expires_at is not None and expires_at <= timezone.now()):
        raise ValidationError('A reason and a future expiration (if specified) are required.')
    ids = reverse_edges(edge, both_directions)
    for item in RoadEdge.objects.select_for_update().filter(pk__in=ids).order_by('pk'):
        RoadRestriction.objects.update_or_create(edge=item, source='manual', reference='', defaults={
            'reason': reason, 'expires_at': expires_at, 'blocks_access': True, 'is_active': True, 'created_by': actor})
    audit(actor, 'roads.close', edge, {'edge_ids': ids, 'reason': reason})
    return ids

@transaction.atomic
def unblock_road(actor, edge, *, both_directions=True):
    require_module_permission(actor, 'roads.reopen')
    ids = reverse_edges(edge, both_directions)
    list(RoadEdge.objects.select_for_update().filter(pk__in=ids).order_by('pk'))
    # Reopening a manual closure never overrides a verified flood restriction.
    RoadRestriction.objects.filter(edge_id__in=ids, source='manual', is_active=True).update(is_active=False)
    invalidate_graph()
    audit(actor, 'roads.reopen', edge, {'edge_ids': ids})
    return ids

@transaction.atomic
def apply_verified_hazard(*, reference, boundary, verified, reason, blocks_access=True, risk_level=1, expires_at=None):
    """Trusted service contract for a future hazard verifier; never an unverified public API.

    Call inside the verifier's transaction after persisting its verified status.
    Reapplying a zone replaces only that zone's restrictions and preserves manual closures.
    """
    if not verified or not reference or len(str(reference)) > 100 or not reason.strip():
        raise ValidationError('A verified hazard, stable reference and reason are required.')
    if not math.isfinite(risk_level) or not 0 <= risk_level <= 1:
        raise ValidationError('Risk must be between zero and one.')
    if expires_at and expires_at <= timezone.now():
        raise ValidationError('Hazard expiration must be in the future.')
    from django.core.exceptions import ValidationError as DjangoValidationError
    try:
        polygon = geometry(boundary, ('Polygon', 'MultiPolygon'))
    except DjangoValidationError as exc:
        raise ValidationError(exc.messages)
    # Serialize hazard replacements, even if no matching restriction exists yet.
    from .models import GraphRevision
    GraphRevision.objects.get_or_create(pk=1)
    GraphRevision.objects.select_for_update().get(pk=1)
    HazardArea.objects.update_or_create(reference=str(reference), defaults={
        'boundary': dict(mapping(polygon)), 'reason': reason, 'blocks_access': blocks_access,
        'risk_level': risk_level, 'expires_at': expires_at, 'is_active': True})
    RoadRestriction.objects.filter(source='hazard', reference=str(reference)).update(is_active=False)
    candidates = bounding_query(RoadEdge.objects.filter(in_network=True), polygon.bounds)
    matched, create, update = [], [], []
    existing = {r.edge_id:r for r in RoadRestriction.objects.filter(source='hazard',reference=str(reference))}
    for edge in candidates.iterator(chunk_size=1000):
        if polygon.intersects(shape(edge.geometry)):
            matched.append(edge.pk)
            values = dict(reason=reason,risk_level=risk_level,blocks_access=blocks_access,
                          expires_at=expires_at,is_active=True,updated_at=timezone.now())
            if edge.pk in existing:
                row = existing[edge.pk]
                for key,value in values.items():
                    setattr(row,key,value)
                update.append(row)
            else:
                create.append(RoadRestriction(edge=edge,source='hazard',reference=str(reference),**values))
    RoadRestriction.objects.bulk_create(create,batch_size=500)
    RoadRestriction.objects.bulk_update(update,['reason','risk_level','blocks_access','expires_at','is_active','updated_at'],batch_size=500)
    invalidate_graph()
    return matched

@transaction.atomic
def remove_hazard(reference):
    HazardArea.objects.filter(reference=str(reference)).update(is_active=False)
    RoadRestriction.objects.filter(source='hazard', reference=str(reference)).update(is_active=False)
    invalidate_graph()

def nearby_roads(*, latitude, longitude, radius_m, region_id=None, limit=50):
    """Indexed bbox prefilter, then accurate point-to-polyline distance in local meters."""
    lat_delta = radius_m / 110500
    lon_delta = min(180, radius_m / (110500 * max(0.00001, math.cos(math.radians(latitude)))))
    qs = RoadEdge.objects.filter(region__in=active_regions(), in_network=True)
    if region_id:
        qs = qs.filter(region_id=region_id)
    if longitude - lon_delta < -180 or longitude + lon_delta > 180:
        qs = qs.filter(min_lat__lte=latitude+lat_delta, max_lat__gte=latitude-lat_delta)
    else:
        qs = bounding_query(qs, (longitude-lon_delta, latitude-lat_delta, longitude+lon_delta, latitude+lat_delta))
    crs = CRS.from_proj4(f'+proj=aeqd +lat_0={latitude} +lon_0={longitude} +datum=WGS84 +units=m')
    projector = Transformer.from_crs('EPSG:4326', crs, always_xy=True).transform
    center = Point(0, 0)
    found = []
    for edge in qs.iterator(chunk_size=1000):
        distance = transform(projector, shape(edge.geometry)).distance(center)
        if distance <= radius_m:
            found.append((distance, edge))
    return sorted(found, key=lambda row: (row[0], row[1].pk))[:limit]
