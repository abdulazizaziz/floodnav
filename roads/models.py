from django.conf import settings
from django.core.validators import MinValueValidator, MaxValueValidator
from django.core.exceptions import ValidationError
from django.db import models
from geography.spatial import validate_latitude, validate_longitude, validate_line, geometry, haversine

class GraphRevision(models.Model):
    """Database-backed version, shared by every worker (including bulk importers)."""
    version = models.PositiveBigIntegerField(default=1)

    class Meta:
        default_permissions = ()

class RoadNode(models.Model):
    region = models.ForeignKey('geography.Region', on_delete=models.PROTECT, related_name='road_nodes')
    osm_id = models.BigIntegerField()
    latitude = models.FloatField(validators=[validate_latitude], db_index=True)
    longitude = models.FloatField(validators=[validate_longitude], db_index=True)

    class Meta:
        default_permissions = ()
        ordering = ['pk']
        constraints = [models.UniqueConstraint(fields=['region', 'osm_id'], name='unique_region_osm_node'),
            models.CheckConstraint(condition=models.Q(latitude__gte=-90, latitude__lte=90), name='node_lat_range'),
            models.CheckConstraint(condition=models.Q(longitude__gte=-180, longitude__lte=180), name='node_lon_range')]
        indexes = [models.Index(fields=['region', 'latitude', 'longitude'])]

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

class RoadEdge(models.Model):
    region = models.ForeignKey('geography.Region', on_delete=models.PROTECT, related_name='road_edges')
    source = models.ForeignKey(RoadNode, on_delete=models.PROTECT, related_name='outgoing_edges')
    target = models.ForeignKey(RoadNode, on_delete=models.PROTECT, related_name='incoming_edges')
    osm_key = models.PositiveIntegerField(default=0)
    osm_ids = models.JSONField(default=list)
    name = models.CharField(max_length=255, blank=True, db_index=True)
    road_type = models.CharField(max_length=100, blank=True, db_index=True)
    length_m = models.FloatField(validators=[MinValueValidator(0.001)])
    speed_kph = models.FloatField(validators=[MinValueValidator(1), MaxValueValidator(300)])
    speed_is_estimated = models.BooleanField(default=True)
    geometry = models.JSONField(validators=[validate_line])
    one_way = models.BooleanField(default=False)
    is_accessible = models.BooleanField(default=True, db_index=True)
    in_network = models.BooleanField(default=True, db_index=True)
    risk_level = models.FloatField(null=True, blank=True, default=None, validators=[MinValueValidator(0), MaxValueValidator(1)])
    min_lon = models.FloatField(db_index=True)
    min_lat = models.FloatField(db_index=True)
    max_lon = models.FloatField(db_index=True)
    max_lat = models.FloatField(db_index=True)
    imported_at = models.DateTimeField(auto_now=True)

    class Meta:
        default_permissions = ()
        ordering = ['pk']
        constraints = [models.UniqueConstraint(fields=['region', 'source', 'target', 'osm_key'], name='unique_directed_road_edge'),
            models.CheckConstraint(condition=models.Q(length_m__gt=0), name='edge_positive_length'),
            models.CheckConstraint(condition=models.Q(speed_kph__gte=1, speed_kph__lte=300), name='edge_speed_range'),
            models.CheckConstraint(condition=models.Q(risk_level__gte=0, risk_level__lte=1), name='edge_risk_range')]
        indexes = [models.Index(fields=['region', 'in_network', 'is_accessible']),
                   models.Index(fields=['region', 'min_lon', 'max_lon'])]

    def clean(self):
        if self.source_id and self.target_id and (self.source.region_id != self.region_id or self.target.region_id != self.region_id):
            raise ValidationError('Road endpoints must belong to the edge region.')

    def save(self, *args, **kwargs):
        self.min_lon, self.min_lat, self.max_lon, self.max_lat = geometry(self.geometry, ('LineString',)).bounds
        self.full_clean()
        return super().save(*args, **kwargs)

class RoadRestriction(models.Model):
    edge = models.ForeignKey(RoadEdge, on_delete=models.CASCADE, related_name='restrictions')
    source = models.CharField(max_length=20, choices=[('manual', 'Manual'), ('hazard', 'Verified hazard')], default='manual')
    reference = models.CharField(max_length=100, blank=True)
    reason = models.CharField(max_length=500)
    blocks_access = models.BooleanField(default=True)
    risk_level = models.FloatField(default=0, validators=[MinValueValidator(0), MaxValueValidator(1)])
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        default_permissions = ()
        ordering = ['-created_at', '-pk']
        constraints = [models.UniqueConstraint(fields=['edge', 'source', 'reference'], name='unique_edge_restriction_source'),
            models.CheckConstraint(condition=models.Q(risk_level__gte=0, risk_level__lte=1), name='restriction_risk_range')]
        indexes = [models.Index(fields=['edge', 'is_active', 'expires_at']),
                   models.Index(fields=['source', 'reference', 'is_active'])]


class HazardArea(models.Model):
    """Public geometry persisted only by the trusted verified-hazard service."""
    reference = models.CharField(max_length=100, unique=True)
    boundary = models.JSONField()
    reason = models.CharField(max_length=500)
    blocks_access = models.BooleanField(default=True)
    risk_level = models.FloatField(validators=[MinValueValidator(0), MaxValueValidator(1)])
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    is_active = models.BooleanField(default=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        default_permissions = ()
        ordering = ['pk']
