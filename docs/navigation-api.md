# Geography, Roads and Navigation API

Production remains on the existing MySQL engine. Boundaries and polylines use JSON fields with
WGS84 coordinates; indexed bounding boxes narrow spatial queries and Shapely/PROJ perform exact
geometry operations in Python. GeoDjango, PostgreSQL, PostGIS and native GDAL setup are not required.
OSMnx installs its geospatial wheels through pip. Python 3.13 is verified in this project.

## Installation and configuration

Run commands from the **floodnav backend directory**, not the sibling React floodadmin project:

```powershell
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
# Preserve existing .env credentials; use .env.example as the configuration reference.
python manage.py migrate
python manage.py sync_module_permissions
python manage.py init_roles
python manage.py createsuperuser
python manage.py runserver
```

`migrate` creates the new Geography/Roads tables and synchronizes module permissions through the
existing accounts post-migrate hook. `init_roles` preserves grants on existing groups, including
Administrator; it does not silently grant newly introduced capabilities. A superuser can assign
new module grants through `/api/roles/{id}/permissions/` or Django's grouped Group editor.
Citizen, Rescuer and other roles retain their configured grants. Default table permissions are
disabled on all new business models, and the new Django admin classes use module permissions.

Set `OSM_USER_AGENT` to your application name/version and real project contact before importing,
for example `FloodNav/1.0 (contact: YOUR_REAL_CONTACT_EMAIL)`. Configure a shared Redis cache using
CACHE_LOCATION/CACHE_BACKEND for every production worker and importer. Without it, local development
caching works, but rate limits and the geocoding lock are only per process. The public Nominatim
server permits at most one request per second **across the application**. This implementation locks
geocoding requests and retains the lock for one second after completion. Public endpoints never
geocode: imports are explicit administrative operations. Both upstream URLs are configurable.
Prefer commands for long downloads so web/proxy timeouts do not interrupt imports. Reduce region
size if ROAD_IMPORT_MAX_EDGES (default 200,000) is exceeded. Failed/invalid imports roll back writes.

OSM responses are cached in ignored `.osm-cache/`. Re-imports preserve region activation, road risk,
accessibility and restrictions. Nodes are unique per (region, OSM ID); edges per directed
(region, source, target, OSM key). Parallel arcs and OSMnx's reverse arcs remain distinct. A driving
network's missing reverse arcs are never synthesized. Missing arcs on a later import are marked
`in_network=false`, retaining their audit/restriction history while removing them from routes.

## Import in dependency order

Each command prints the new/existing ID. Substitute those IDs in subsequent commands. These are
examples; use a small, verified region appropriate to the project rather than importing a whole
country's roads. Geography labels do not establish administrative parentage automatically: the
parent ID explicitly determines that relationship.

```powershell
python manage.py import_geography --kind country --location "Pakistan" --code PAK
python manage.py import_geography --kind province --location "Punjab, Pakistan" --parent-id 1
python manage.py import_geography --kind district --location "Rawalpindi District, Punjab, Pakistan" --parent-id 1
python manage.py import_geography --kind region --location "Rawalpindi, Punjab, Pakistan" --parent-id 1 --name "Rawalpindi navigation"
python manage.py import_roads --region-id 1
```

## Authentication and permissions

Existing registration, Djoser lifecycle, JWT session validation, rotating refresh, session revocation,
password reset/activation and role safeguards are preserved. Use
`POST /api/auth/jwt/create/` with username/password, then `Authorization: Bearer <access>`.
Logout, logout-all and revoked sessions immediately reject administrative API access.
Public geography/navigation permit anonymous requests; an invalid supplied bearer token is rejected.
Navigation is limited to 30 requests/minute, batches to 5/minute and OSM imports to 5/hour.
Set trusted proxy handling correctly before exposing IP-based anonymous throttles.

| Capability | Required module grant |
|---|---|
| Read/manage any geography model | geography.view/create/update/delete by HTTP method |
| Activate/deactivate boundaries | geography.activate / geography.deactivate |
| Import boundaries by location | geography.import_data |
| Read road nodes, edges, restrictions, GeoJSON and nearby roads | roads.view |
| Edit base road risk | roads.update |
| Block / unblock manual closures | roads.close / roads.reopen |
| Import a road network | roads.import_network |
| Admin route test / algorithm comparison | navigation.test_routes / navigation.compare |

Every grant spans its functional module, following the existing registry. These new administrative
management endpoints have module-wide scope; they do not infer per-region assignments from a role
name. There is no configured per-region staff-assignment model yet. Region activation and road
accessibility cannot be changed through ordinary PATCH requests to bypass dedicated action grants.

## Geography endpoints

All paths below start with `/api/`. Public GET/HEAD/OPTIONS endpoints are under
`geography/{countries|provinces|districts|regions}/` and `.../{id}/`, with `.../{id}/geojson/`.
Inactive boundaries and any descendants of inactive parents are omitted.
Administrative CRUD endpoints use `admin/geography/` with the same resource names, plus:

- `POST .../{id}/activate/` and `POST .../{id}/deactivate/`.
- `POST admin/geography/imports/` with
  `{"kind":"region","location":"Rawalpindi, Pakistan","parent_id":1,"name":"Rawalpindi"}`.
  Country imports require `code` instead of parent_id.

Create bodies include `name`, WGS84 GeoJSON `boundary` and the parent FK (`country`, `province` or
`district`), or `code` for a country. `osm_id` is optional for manually created boundaries.
Filtering supports `search`, `ordering=name|-name|id`, `page`, `page_size` (maximum 100), `bbox`
(west,south,east,north), latitude+longitude (exact polygon coverage), direct parent IDs and admin
`is_active`. Invalid, unclosed or self-intersecting polygons and nonfinite/out-of-range coordinates
are rejected. GeoJSON coordinates are always `[longitude, latitude]`. Bounding boxes must not cross
the antimeridian. Administrative parents are protected from deletion while descendants exist.

## Road endpoints

| Method and path | Behavior |
|---|---|
| GET admin/roads/nodes/ and nodes/{id}/ | Imported intersection coordinates |
| GET admin/roads/edges/ and edges/{id}/ | Directed edges and effective access/risk |
| PATCH admin/roads/edges/{id}/ | `{"risk_level":0.3}`, range 0–1 |
| POST admin/roads/imports/ | `{"region_id":1}` |
| POST admin/roads/edges/{id}/block/ | `{"reason":"Bridge flooded","expires_at":"2027-01-01T12:00:00Z","both_directions":true}` |
| POST admin/roads/edges/{id}/unblock/ | `{"both_directions":true}` |
| GET admin/roads/edges/geojson/ | Paginated GeoJSON FeatureCollection with count, next, previous, features and attribution |
| GET admin/roads/edges/nearby/ | latitude, longitude, optional radius_m (1–10,000), region_id, limit (1–100) |
| GET admin/roads/restrictions/ and restrictions/{id}/ | Restriction source, reason, expiry and active state |

Road list/map filters: region_id, road_type, is_accessible (stored base flag), in_network, one_way,
bbox, search (name/type), ordering (id/name/length_m/risk_level), page and page_size.
`effective_accessible`/`effective_risk_level` combine current restrictions and active parent boundaries;
the stored base access flag alone does not describe routing eligibility. GeoJSON properties use
the effective values. Nearby distance measures the entire line in a local equidistant projection,
rather than just its endpoints. Nearby results may include blocked roads, with their effective state.

Blocking defaults to both matching directed arcs of the same OSM road. Set both_directions=false
for only the selected direction. A future expires_at is optional; omitted means indefinite.
Unblocking clears only manual restrictions, preserving verified hazard overlays. Reopening never
overrides high risk, inactive geography or stale network state. Road/node topology comes from imports;
no public/manual CRUD can create disconnected arcs or change endpoints. Unknown speed limits use
ROAD_DEFAULT_SPEED_KPH (30); numeric km/h and mph tags are normalized, conservatively taking the lowest
value where multiple limits occur. Missing speed limits are explicitly marked estimated.

## Routing endpoints

POST `/api/navigation/routes/` with:

```json
{
  "region_id": 1,
  "source": {"latitude": 33.6000, "longitude": 73.0500},
  "destination": {"latitude": 33.6100, "longitude": 73.0600},
  "algorithm": "astar",
  "mode": "safest",
  "max_risk": 0.7
}
```

Source and destination are required. Region ID is optional: inference chooses the smallest active
imported region containing both points. A route stays within one selected imported network; import
an encompassing region for journeys spanning smaller regions. Defaults are astar and shortest.
`max_risk` may tighten the configured hazard threshold but cannot loosen it. Roads with risk at or
above the threshold are excluded, as are blocked, inaccessible, stale and inactive-region roads.

- `POST navigation/routes/alternatives/`: same body plus `alternatives` (1–5, default 3). Includes
  the best route and as many distinct loopless alternatives as exist, ordered by cost.
- `POST navigation/routes/batch/`: `{"requests":[<route request>,<route request>]}`, maximum 8.
  Independent calculations use up to 4 spawned CPU worker processes by default. The parent loads
  immutable graph snapshots; workers do no database work. Results preserve request order with
  per-item status 200/404/503. Invalid input/regions reject the batch before dispatch.
- `POST admin/navigation/test/`: calculate a route using navigation.test_routes.
- `POST admin/navigation/compare/`: run both algorithms against identical nodes, weights and graph,
  returning separate execution_ms, visited-node counts, paths and equal_cost.

Responses include algorithm/mode, graph_version, snapped_source/destination, routes, execution_ms,
and OSM attribution. Each route includes ordered node/edge IDs, distance_m, travel_time_seconds,
mean_risk, weighted_cost, visited_nodes and a GeoJSON LineString. Distance/time cover road edges only;
off-network snapping distances are separately returned and are **not verified safe connectors**.
Speed-based times are estimates without live traffic, flood depth or vehicle-specific constraints.
Snapping uses geographical distance and is capped at ROUTING_MAX_SNAP_METERS (2,000). Directed sinks
remain valid snapping targets/sources: a route against a one-way road correctly returns no route.

Shortest weighting is length in meters. Safest weighting is
`length_m * (1 + ROUTING_RISK_FACTOR * effective_risk)` (default factor 10); this trades length and risk,
rather than promising zero risk. Dijkstra and A* are separate implementations. A* uses haversine
distance scaled by min(1, minimum edge-length/endpoint-distance ratio), which remains admissible even
if OSM's rounded lengths underestimate geographical distance. Alternatives use Yen's algorithm and
preserve parallel-edge paths. Comparison reports measurements, without claiming A* is always faster.

ROUTING_MAX_SECONDS (10) and ROUTING_MAX_EXPANSIONS (500,000) bound a computation. Multiple alternatives
share a deadline. Batch multiprocessing has startup/serialization overhead and is useful for independent
CPU work; reduce ROUTING_PARALLEL_WORKERS for limited-memory deployments. ROUTING_EXECUTOR=thread is
available where child processes cannot be launched (Python CPU parallelism is then limited by the GIL).

Errors preserve the existing `{"error":{"status":...,"details":...}}` envelope:

| Status | Meaning |
|---|---|
| 400 | Invalid input, inactive/missing region or unavailable automatic region selection |
| 401/403 | Authentication or missing module grant |
| 404 | No nearby accessible node or no accessible directed route |
| 409 | Network/restrictions changed during computation; recalculate |
| 429 | Throttle limit |
| 503 | Upstream import unavailable or routing computation budget exceeded |

## Cache consistency and future hazards

A database GraphRevision shared by all workers changes when boundaries, nodes, roads or restrictions
are saved/deleted. Imports/bulk hazard operations explicitly increment it inside their transaction.
Cache entries are replaced per region and include the revision plus earliest restriction expiration.
Every route rechecks revision/expiration after computation; concurrent committed changes cause 409.
A closure expiring rebuilds the graph without requiring a scheduler. Configure shared Redis for workers.
External integrations using QuerySet.update/bulk_create/bulk_update must call
`roads.signals.invalidate_graph()` inside the same transaction, because Django bulk operations bypass
save signals. Route responses are point-in-time calculations; a consumer must recalculate as conditions change.

The future hazard verifier should call this trusted service inside its verification transaction:

```python
from roads.services import apply_verified_hazard, remove_hazard
apply_verified_hazard(reference="hazard:123", boundary=verified_geojson,
    verified=True, reason="Verified flood", blocks_access=True,
    risk_level=1.0, expires_at=expiry)
# A rejected/cleared zone removes only its own restrictions:
remove_hazard("hazard:123")
```

Only a verified module service should call this interface; unverified users have no API for applying it.
Intersection checks use indexed bbox filtering followed by exact Shapely intersection and bulk writes.
Overlapping zones remain independent. Listen to `roads.signals.network_imported` to reapply the future
module's active verified zones after network changes. Receivers run **inside the import transaction**,
before new roads become visible. Hazard verification/storage/permissions remain the future module's job.

## OpenAPI and tests

Staff can access `/api/schema/`, `/api/docs/` (Swagger) and `/api/redoc/` using a Django admin session
or session-aware bearer JWT. Schemas include the existing auth endpoints and bearer security scheme.

```powershell
python manage.py test accounts geography roads navigation --settings=core.test_settings --noinput
python manage.py test accounts geography roads navigation --settings=core.mysql_test_settings --noinput
python manage.py spectacular --settings=core.test_settings --validate --fail-on-warn --file schema.yaml
python manage.py makemigrations --check --dry-run --settings=core.test_settings
python manage.py check
```

SQLite tests are isolated in memory; MySQL tests create/drop only `test_floodnav_accounts`, requiring
CREATE/DROP privileges. OSM downloads are mocked in automated tests for reproducibility; offline
OSMnx MultiDiGraphs exercise the actual bulk importer. Live downloads require configured contact,
network access and a chosen location. Tests also exercise actual spawned processes, session revocation,
one-way sinks, alternative parallel arcs, expiry, risk, hazards and legacy account behavior.

## OpenStreetMap licensing

Data is © OpenStreetMap contributors under the Open Database License (ODbL-1.0).
GeoJSON/routing/map responses include attribution metadata; future map clients must visibly show it
and link to [OSM copyright and licensing](https://www.openstreetmap.org/copyright).
Follow [Nominatim usage policy](https://operations.osmfoundation.org/policies/nominatim/) and
[OSMF attribution guidance](https://osmfoundation.org/wiki/Attribution_Guidelines), including applicable
database share-alike obligations when publishing derived databases. OSM imports do not fetch map tiles.
