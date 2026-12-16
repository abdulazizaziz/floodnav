from django.db.models.signals import post_save, post_delete
from django.db.models import F
from django.dispatch import receiver
from geography.models import Country, Province, District, Region
from .models import RoadNode, RoadEdge, RoadRestriction, GraphRevision

def invalidate_graph(*, using='default'):
    row, _ = GraphRevision.objects.using(using).get_or_create(pk=1, defaults={'version': 1})
    GraphRevision.objects.using(using).filter(pk=row.pk).update(version=F('version') + 1)

def network_changed(sender, using, raw=False, **kwargs):
    if not raw:
        invalidate_graph(using=using)

from django.dispatch import Signal
# Receivers run inside the import transaction so future verified-zone overlays
# are applied before newly imported roads become visible to routing.
network_imported = Signal()

for model in (Country, Province, District, Region, RoadNode, RoadEdge, RoadRestriction):
    post_save.connect(network_changed, sender=model, dispatch_uid=f'road_revision_save_{model._meta.label_lower}')
    post_delete.connect(network_changed, sender=model, dispatch_uid=f'road_revision_delete_{model._meta.label_lower}')
