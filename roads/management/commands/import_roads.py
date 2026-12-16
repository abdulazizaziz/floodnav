from django.core.management.base import BaseCommand, CommandError
from roads.services import import_roads

class Command(BaseCommand):
    help = 'Import a directed OSMnx driving network from Overpass or an OSM PBF extract.'

    def add_arguments(self, parser):
        parser.add_argument('--region-id', type=int, required=True)
        parser.add_argument('--pbf-file', help='Optional real OSM PBF extract; bypasses Overpass downloads.')

    def handle(self, *args, **options):
        try:
            graph = None
            if options.get('pbf_file'):
                from geography.models import active_regions
                from roads.pbf import regional_graph
                region = active_regions().get(pk=options['region_id'])
                def progress(message):
                    self.stdout.write(message)
                    self.stdout.flush()
                graph = regional_graph(region, options['pbf_file'], progress=progress)
            result = import_roads(options['region_id'], graph=graph)
        except Exception as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(str(result)))
