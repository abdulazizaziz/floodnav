from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import osmium
from django.core.management import call_command, CommandError
from django.test import TestCase
from geography.tests import make_region
from .models import RoadEdge


class PbfImportTests(TestCase):
    def setUp(self):
        self.region = make_region()

    def write_extract(self, path):
        writer = osmium.SimpleWriter(str(path))
        try:
            for node_id, coordinate in [(1, (73.01, 33.01)), (2, (73.02, 33.01)),
                                        (3, (73.03, 33.01)), (4, (75, 35)), (5, (75.01, 35))]:
                writer.add_node(osmium.osm.mutable.Node(id=node_id, location=coordinate))
            writer.add_way(osmium.osm.mutable.Way(id=100, nodes=[1, 2], tags={'highway': 'residential', 'oneway': 'yes', 'maxspeed': '40'}))
            writer.add_way(osmium.osm.mutable.Way(id=101, nodes=[2, 3], tags={'highway': 'footway'}))
            writer.add_way(osmium.osm.mutable.Way(id=102, nodes=[4, 5], tags={'highway': 'primary'}))
        finally:
            writer.close()

    def test_real_pbf_reader_preserves_driving_filter_direction_and_idempotency(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'input.osm.pbf'
            self.write_extract(path)
            for _ in range(2):
                call_command('import_roads', region_id=self.region.pk, pbf_file=str(path), stdout=StringIO())
        self.assertEqual(RoadEdge.objects.count(), 1)
        edge = RoadEdge.objects.get()
        self.assertEqual((edge.source.osm_id, edge.target.osm_id), (1, 2))
        self.assertEqual(edge.speed_kph, 40)
        self.assertIsNone(edge.risk_level)
        self.assertTrue(edge.one_way)
        self.assertEqual(edge.osm_ids, ['100'])

    def test_failed_source_does_not_modify_the_network(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'missing.osm.pbf'
            with self.assertRaises(CommandError):
                call_command('import_roads', region_id=self.region.pk, pbf_file=str(path), stdout=StringIO())
        self.assertEqual(RoadEdge.objects.count(), 0)
