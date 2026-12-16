from django.core.exceptions import ValidationError
from django.db import models
from .spatial import geometry, validate_boundary

class Boundary(models.Model):
    name = models.CharField(max_length=200, db_index=True)
    boundary = models.JSONField(validators=[validate_boundary])
    osm_id = models.CharField(max_length=100, blank=True, db_index=True)
    is_active = models.BooleanField(default=True, db_index=True)
    min_lon = models.FloatField(editable=False, db_index=True)
    min_lat = models.FloatField(editable=False, db_index=True)
    max_lon = models.FloatField(editable=False, db_index=True)
    max_lat = models.FloatField(editable=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
        ordering = ['name', 'pk']
        default_permissions = ()

    def save(self, *args, **kwargs):
        self.min_lon, self.min_lat, self.max_lon, self.max_lat = geometry(
            self.boundary, ('Polygon', 'MultiPolygon')).bounds
        if kwargs.get('update_fields'):
            kwargs['update_fields'] = set(kwargs['update_fields']) | {'min_lon', 'min_lat', 'max_lon', 'max_lat', 'updated_at'}
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.name

class Country(Boundary):
    code = models.CharField(max_length=3, unique=True)

class Province(Boundary):
    country = models.ForeignKey(Country, on_delete=models.PROTECT, related_name='provinces')

    class Meta(Boundary.Meta):
        abstract = False
        constraints = [models.UniqueConstraint(fields=['country', 'name'], name='unique_province_name')]

class District(Boundary):
    province = models.ForeignKey(Province, on_delete=models.PROTECT, related_name='districts')

    class Meta(Boundary.Meta):
        abstract = False
        constraints = [models.UniqueConstraint(fields=['province', 'name'], name='unique_district_name')]

class Region(Boundary):
    district = models.ForeignKey(District, on_delete=models.PROTECT, related_name='regions')

    class Meta(Boundary.Meta):
        abstract = False
        constraints = [models.UniqueConstraint(fields=['district', 'name'], name='unique_region_name')]

def active_regions():
    return Region.objects.filter(is_active=True, district__is_active=True,
        district__province__is_active=True, district__province__country__is_active=True)
