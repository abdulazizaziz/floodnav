# Normal local app setup — Peshawar

Setup performed on 2026-12-16 against the configured MySQL database (`core.settings`).
The normal frontend runs at http://127.0.0.1:5173 and Django at http://127.0.0.1:8000.
Sign in using an existing account; no permanent demo account is required.

## Configuration and migrations

- Applied `roads.0002_hazardarea_alter_roadedge_risk_level` using `manage.py migrate`.
- Configured the ignored backend `.env` with an identifying `OSM_USER_AGENT` for local FloodNav
  development. Existing credentials and account settings were preserved.
- Configured the ignored frontend `.env.local` with `VITE_API_BASE_URL=/api` and
  `API_PROXY_TARGET=http://127.0.0.1:8000`. The production deployment environment was preserved.
- Place searches use the existing configurable Nominatim proxy, explicit submission, caching and
  its shared request lock. See the [Nominatim policy](https://operations.osmfoundation.org/policies/nominatim/).

## Real geography and road source

Imported Pakistan, Khyber Pakhtunkhwa, Peshawar District and Peshawar navigation boundaries through
the existing OSM boundary service. The navigation region is ID 1, OSM relation 16487008, approximately
266.47 km², with bounds 71.3688356–71.6262872 E and 33.9154461–34.0774470 N.

Overpass downloads encountered connection timeouts and upstream server errors. The repeatable
fallback is the [Geofabrik Pakistan OSM extract](https://download.geofabrik.de/asia/pakistan/index.html),
stored in ignored `.osm-cache/pakistan-latest.osm.pbf`. It is real source data, not the small test
snapshot. Its published MD5 for this download is `8751070a412f248970f396c9a25b13e9`.

```powershell
.\venv\Scripts\python.exe -B manage.py import_roads --region-id 1 --pbf-file .osm-cache/pakistan-latest.osm.pbf
```

The PBF reader selects complete OSM highway ways around the region, uses OSMnx to construct the
driving graph, and invokes the existing transactional road service. OSM IDs, directed arcs, speed
tags, region boundaries and hazard-overlay behavior are retained. No condition assessments or
hazard polygons are fabricated; imported road risk remains unknown.

## Verification

```powershell
.\venv\Scripts\python.exe -B scripts\verify_normal_app.py
```

This checks the normal frontend proxy, configured MySQL database, applied migrations, live place
search, A*/Dijkstra, shortest/safest/alternative routes, geometry/distance/duration/risk, public map
feeds and administrative access denial. It never changes road conditions. Detailed results are
written to ignored `.osm-cache/normal-app-verification.json`.

A disposable citizen account is used for browser/login checks and removed afterward. Existing
users, passwords, roles and permissions are not changed. The backend and Vite development servers
can be restarted with the project's usual commands.

Verified results:

- **19,873 road nodes and 51,365 directed arcs** imported into the normal MySQL database.
- All 51,365 base road assessments are unknown; no flood observations or hazard areas were invented.
- University of Peshawar to Peshawar Museum: **8,338.370 m**, **755.410 seconds estimated**.
  A* and Dijkstra agree in shortest and safest modes. Alternative distances are 8,338.370,
  8,338.697 and 8,338.880 m. Both endpoints came from the configured live place-search API.
- Public boundaries, roads, hazards and condition revisions returned successful HTTP responses
  through the normal frontend proxy. No migrations remain pending.
- The normal browser showed route geometry and all route cards, permitted route selection,
  loaded road/hazard pages, restored a session after reload and completed sign-out.
- Citywide maps now load reported conditions without attempting to draw all 51,365 arcs at once.
  Omitted unassessed segments are counted and explicitly remain unknown; zooming loads their overlay.
  Active closures and reported hazards are retained. A development map-refresh race was fixed too.
- Anonymous administrative requests returned 401; a citizen session returned 403. The temporary
  verification account and its credential file were removed after checks.
