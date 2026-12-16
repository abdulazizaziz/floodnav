"""WGS84 GeoJSON utilities; no GeoDjango/PostGIS dependency."""
import math
from django.core.exceptions import ValidationError
from shapely.geometry import shape
from shapely.errors import GEOSException

ATTRIBUTION = {"text": "© OpenStreetMap contributors", "url": "https://www.openstreetmap.org/copyright",
               "license": "ODbL-1.0"}

def coordinate(value, limit):
    if isinstance(value, bool):
        raise ValidationError("Coordinates must be finite numbers.")
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        raise ValidationError("Coordinates must be finite numbers.")
    if not math.isfinite(number) or not -limit <= number <= limit:
        raise ValidationError(f"Coordinate must be between {-limit} and {limit}.")
    return number

def validate_latitude(value):
    coordinate(value, 90)

def validate_longitude(value):
    coordinate(value, 180)

def geometry(value, types):
    try:
        if not isinstance(value, dict) or value.get('type') not in types:
            raise ValueError("Incorrect geometry type")
        def walk(coords):
            if not isinstance(coords, (list, tuple)) or not coords:
                raise ValueError("Empty coordinates")
            if isinstance(coords[0], (list, tuple)):
                for child in coords:
                    walk(child)
            else:
                if len(coords) != 2:
                    raise ValueError("Use two-dimensional WGS84 coordinates")
                if any(not isinstance(v,(int,float)) or isinstance(v,bool) for v in coords):
                    raise ValueError('GeoJSON positions must contain numeric values')
                coordinate(coords[0], 180)
                coordinate(coords[1], 90)
        walk(value['coordinates'])
        if value['type'] in ('Polygon','MultiPolygon'):
            polygons = [value['coordinates']] if value['type'] == 'Polygon' else value['coordinates']
            for polygon in polygons:
                for ring in polygon:
                    if len(ring) < 4 or list(ring[0]) != list(ring[-1]):
                        raise ValueError('Polygon rings must be closed and have at least four positions')
        result = shape(value)
        if result.is_empty or not result.is_valid:
            raise ValueError("Invalid or empty geometry")
        return result
    except (ValueError, TypeError, KeyError, IndexError, GEOSException) as exc:
        raise ValidationError("Provide valid WGS84 GeoJSON geometry with [longitude, latitude] coordinates.") from exc

def validate_boundary(value):
    geometry(value, ('Polygon', 'MultiPolygon'))

def validate_line(value):
    geometry(value, ('LineString',))

def haversine(a, b):
    """Meters between (longitude, latitude) pairs on a sphere."""
    lon1, lat1, lon2, lat2 = map(math.radians, (*a, *b))
    h = math.sin((lat2-lat1)/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin((lon2-lon1)/2)**2
    return 6371009 * 2 * math.asin(math.sqrt(min(1, max(0, h))))

def line_length(coords):
    return sum(haversine(a, b) for a, b in zip(coords, coords[1:]))

def bounding_query(queryset, bounds):
    west, south, east, north = bounds
    return queryset.filter(min_lon__lte=east, max_lon__gte=west,
                           min_lat__lte=north, max_lat__gte=south)
