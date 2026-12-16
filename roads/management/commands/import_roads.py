from django.core.management.base import BaseCommand, CommandError
from roads.services import import_roads

class Command(BaseCommand):
    help = 'Download and idempotently import a directed OSMnx driving network for an active region.'

    def add_arguments(self, parser):
        parser.add_argument('--region-id', type=int, required=True)

    def handle(self, *args, **options):
        try:
            result = import_roads(options['region_id'])
        except Exception as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(str(result)))
