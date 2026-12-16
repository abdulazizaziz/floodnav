from django.core.management.base import BaseCommand, CommandError
from geography.serializers import BoundaryImportSerializer
from geography.services import import_boundary

class Command(BaseCommand):
    help = 'Import one OSM country, province, district or region by location name.'

    def add_arguments(self, parser):
        parser.add_argument('--kind', required=True, choices=['country', 'province', 'district', 'region'])
        parser.add_argument('--location', required=True)
        parser.add_argument('--parent-id', type=int)
        parser.add_argument('--code')
        parser.add_argument('--name')

    def handle(self, *args, **options):
        data = {key: options[key] for key in ('kind', 'location', 'parent_id', 'code', 'name') if options[key] is not None}
        serializer = BoundaryImportSerializer(data=data)
        try:
            serializer.is_valid(raise_exception=True)
            obj = import_boundary(**serializer.validated_data)
        except Exception as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(f'Imported {obj.name} (id={obj.pk}).'))
