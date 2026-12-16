"""Load a real regional OSM extract through OSMnx when Overpass is unavailable."""
from pathlib import Path
from tempfile import TemporaryDirectory
from rest_framework.exceptions import ValidationError
from shapely.geometry import shape


def regional_graph(region, filepath, *, progress=lambda message: None):
    import osmium
    import osmnx as ox
    source = Path(filepath).resolve()
    if not source.is_file():
        raise ValidationError('The OSM PBF source file does not exist.')
    polygon = shape(region.boundary)
    projected, crs = ox.projection.project_geometry(polygon)
    buffered, _ = ox.projection.project_geometry(projected.buffer(500), crs=crs, to_latlong=True)
    west, south, east, north = buffered.bounds
    progress('Selecting OSM nodes around the published region...')
    inside = {node.id for node in osmium.FileProcessor(str(source), entities=osmium.osm.NODE)
              if node.location.valid() and west <= node.location.lon <= east and south <= node.location.lat <= north}
    progress(f'Selected {len(inside):,} candidate nodes; retaining complete highway ways...')
    ways, needed = set(), set()
    for way in osmium.FileProcessor(str(source), entities=osmium.osm.WAY).with_filter(osmium.filter.KeyFilter('highway')):
        refs = [node.ref for node in way.nodes]
        if any(ref in inside for ref in refs):
            ways.add(way.id)
            needed.update(refs)
    if not ways:
        raise ValidationError('No OSM highway ways intersect the selected region in this extract.')
    # Retain every referenced node, including nodes outside the bbox, so source
    # ways remain complete and directed topology is constructed by OSMnx itself.
    with TemporaryDirectory(prefix='floodnav-osm-') as folder:
        cropped = Path(folder) / 'region.osm.pbf'
        writer = osmium.SimpleWriter(str(cropped))
        try:
            for node in osmium.FileProcessor(str(source), entities=osmium.osm.NODE).with_filter(osmium.filter.IdFilter(needed)):
                writer.add_node(node)
            for way in osmium.FileProcessor(str(source), entities=osmium.osm.WAY).with_filter(osmium.filter.IdFilter(ways)):
                writer.add_way(way)
        finally:
            writer.close()
        progress(f'Building the driving graph from {len(ways):,} complete OSM ways...')
        graph = ox.graph.graph_from_pbf(cropped, network_type='drive', simplify=False, retain_all=True)
    graph = ox.truncate.truncate_graph_polygon(graph, buffered, truncate_by_edge=True)
    graph = ox.simplification.simplify_graph(graph)
    graph = ox.truncate.truncate_graph_polygon(graph, polygon, truncate_by_edge=True)
    progress(f'Prepared {len(graph):,} road nodes and {len(graph.edges):,} directed arcs.')
    return graph
