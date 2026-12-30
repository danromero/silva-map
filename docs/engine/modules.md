# Modules

Each feature of a property map is a module: terrain, trails, the PDF, the hosted map and the rest. A pack turns modules on
in `property.toml`'s `[modules] enabled` ([settings](property-config.md#modules)). The registry is
`scripts/modules/__init__.py`, and each engine module is one file beside it. A pack can add its own in its `modules/`
folder.

## Commands

```
.venv/bin/python scripts/build_property.py init DIR --name NAME --boundary FILE [--trails GPX ...]
.venv/bin/python scripts/build_property.py doctor [--property DIR]
.venv/bin/python scripts/build_property.py fetch  [--property DIR] [--only MODULE ...]
.venv/bin/python scripts/build_property.py build  [--property DIR] [--only MODULE ...]
.venv/bin/python scripts/build_property.py add-layer [FILE] --name NAME | --kind KIND [--property DIR]
.venv/bin/python scripts/build_property.py remove-layer NAME [--property DIR]
```

- **`init`** starts a new pack in `DIR` ([below](#starting-a-pack)).
- **`doctor`** lists every module, on or off, with its reason. It changes nothing. It also says which DEM and lidar the
  pack uses and how much of the bbox the DEM covers: pinned values from `property.toml`, with the coverage
  `reports/terrain-inventory.json` records; for `"auto"`, it searches The National Map and Planetary Computer now
  (`scripts/usgs_3dep.py`, [the rule](#terrain-and-lidar-by-bbox)).
- **`fetch`** runs each enabled module's fetcher, in build order. A fetcher whose files are already in the pack fetches
  nothing; delete a file to fetch it again. A `file:` source is never fetched. The national vector fetchers (NWI, TIGER,
  GNIS, Microsoft buildings; `scripts/fetchers.py`) write only into the pack, so they run for a pack anywhere.
- **`build`** runs each module that is on, in build order. Modules marked "on request" below (studies, and slow builds that
  need files outside Git) build only when `--only` names them.

`scripts/rebuild_map.py` runs the `trails` and `gpkg` builds, under the map's publication lock.

A pack can be anywhere. Each wrapped script reads the engine's own files (`scripts/`, `styles/`, the desktop map's code in
`review-map/`) from the repository, and reads and writes only the pack's: its `ROOT` is the pack root it is run for
(`SILVA_PROPERTY`, which `build_property.py` and `ctx.script` set). So `fetch` and `build --property DIR` write nothing into
the repository unless the pack is the repository's own, Dan's. Two parts still read this repository's own folders: the
`illustrated` build, which skips any other pack because its candidates and review folders are the repository's; and the
desktop map's publishing (`import_publication.py`, `serve_map.py`), which `build` doesn't run.

## Starting a pack

```
.venv/bin/python scripts/build_property.py init ~/maps/my-woods --name "My Woods" --boundary my-woods.kml --trails loop.gpx
.venv/bin/python scripts/build_property.py fetch --property ~/maps/my-woods
.venv/bin/python scripts/build_property.py build --property ~/maps/my-woods
```

`init` reads the owner's boundary, in longitude and latitude:

- **GeoJSON** (`.geojson`, `.json`): every Polygon and MultiPolygon, each polygon an owned parcel, and closed LineStrings.
- **KML:** each Placemark's Polygons, with their holes, else its LineStrings, closed into rings.
- **GPX:** each track or route, closed into a ring.

`--trails` takes GPX tracks and routes, or KML lines. Then it writes, in `DIR`, which can be anywhere but must not hold a
`property.toml` yet:

1. `property.toml`, with `[property] name`; `[area] bbox`, the boundary's bounds plus 500 m on every side, rounded outward
   to 0.0001°; `local_crs`, the NAD83 UTM zone of the bbox centre; and `center_lat`, the bbox centre's latitude. Then
   `[brand]` (the engine's own name and colour) and `[deploy]` (`worker`, hosts such as `map.example.com`, `access_team`,
   `editors = []` and the rest to fill in), every key commented out: the pack builds without them, and the hosted map stays
   off until `map_host` is set.
2. `[modules] enabled`, only when the place's 3DEP coverage turns modules off: where only the 1/3 arc-second DEM covers it,
   `canopy`, `trees_3d` and `equipment_slope`; where no point cloud does, `canopy` and `trees_3d`. It searches as `doctor`
   does and prints the same lines. Offline, the search fails, `init` says so and keeps the defaults; run `doctor` later.
3. The boundary, copied to `sources/boundary/`, and the trail files to `sources/trails/`.
4. The seed, `sources/boundary/seed.geojson` (`[paths] seed`): each boundary polygon as a `category: boundary`,
   `parcel_role: owner` feature, named by the file (else the property's name), and each trail line as a `category:
   existing` trail, named by its track (else "Trail N").
5. An empty `data/map-catalog.json` and a `.gitignore` for the desktop map's database, the lock and scratch files.
6. The first revision, `v0001`, saved from the seed and published: `map_versions.py init --seed <seed> --message <text>`.

The first revision is saved before `fetch` brings the streams, so its trail smoothing doesn't yet keep clear of water; the
next save does. A pack has no maintenance zones until its owner draws them on the hosted map or puts a draft in
`data/zones-seed.json`; until then `pdf` makes the trail map and no zone sheets.

What `build` writes, with the default `[paths]`: the package in `build/package/`, the PDF in `build/pdf/<slug>-trail-map.pdf`
(with the hosted map's sheets), the GeoPackage at `build/property.gpkg`, the desktop map's files in `review-map/`
and its single page in `review-map/standalone/property-map.html`, reports in `reports/`, and the working files in `data/`.

`scripts/test_build_property.py` runs `init`, `fetch` and `build` for a made-up square in Pisgah National Forest in a
temporary folder, offline: the coverage search is a stand-in and the DEM a made-up hill named by a pinned project's catalog.

## The sample property

`examples/sample-property/` is a pack for a made-up square about 900 m across in the Mark Twain National Forest, Missouri:
public land (the square sits fully inside a National Forest unit in the PAD-US boundaries) with a 1 m DEM, a lidar point
cloud and about 100 m of relief in Ozark hollows. It was made with `init` from a boundary file, four GPX trails traced along
the DEM's contours, and a revision (`v0002`) that adds a meadow and two buildings. It is far from any owner's land on purpose.
Pisgah National Forest, North Carolina, the first choice, has a 1 m DEM (`NC_Phase5_2018_A18`) and a point cloud only from The
National Map; its nine LAZ tiles (1.8 GB) came from `rockyweb.usgs.gov` at about 100 KB/s, hours of download, so the sample
took a forest where Planetary Computer has the point cloud. (Pisgah's recorded LPC listing stays as a test fixture of the
National Map fallback.)

It keeps what a clone needs: `property.toml`, the sources, the fetched vector files, the revisions and the 2 MB canopy raster
(3 MB in Git in all). `fetch` downloads the DEM (read by range from the clipped tile, seconds) and `build` writes everything
else; neither is kept in Git. Its README says so.
```
.venv/bin/python scripts/build_property.py fetch --property examples/sample-property
.venv/bin/python scripts/build_property.py build --property examples/sample-property
```
The DEM (`MO FEMA R7 South B2 2017`) and the point cloud (`USGS_LPC_MO_FEMA_R7_South_B2_2017_LAS_2019`) are the same
project, so the canopy build's ground check is tight: its ground returns sit a median 0.01 m from the DEM.

The DEM search checks valid cells, not just tile boxes ([above](#terrain-and-lidar-by-bbox)), so `auto` passes over
`MO_7County_D23` where it is all no-data. The offline tests replay `scripts/fixtures/3dep/mark-twain-mo.json` and read made-up
tiles with overviews.

## The demo property

`examples/demo-property/`, Spruce Lake, has every module on but `illustrated` and `hosted`, so it shows what the sample doesn't: 3D trees,
zones, stands and scenery, parcels, stone walls, a site plan with a lake, places and a crossing. It stands on the land around Spruce Knob Lake
in the Monongahela National Forest, West Virginia, inside a National Forest unit in the PAD-US boundaries, with a 1 m DEM and a point cloud on
Planetary Computer. Everything on that land is invented by its `make_demo.py`, trails included, which are the easiest walks over the DEM between
chosen points. [Its README](../../examples/demo-property/README.md) says how to run it. No check builds it; the checks use the sample.

### Looking at a pack

`node scripts/run_local_map.cjs --property <dir> [port] [--fresh]` runs the real Worker for a built pack in Miniflare, with D1 and R2 kept
in the pack's `data/.application/local-map`. A new one starts with the pack's `data/records.json` (people, tasks, pins, routes, hikes and
notes) if it has one. It signs its own Access proof for whoever is chosen at Sign Out, so the Worker's checks run as deployed. A map edit goes through
`scripts/local_map_edit.py`, the publisher's own functions, then `build`. It refuses the repository's own pack.


`node scripts/serve_hosted_map.cjs [port] --property <dir>` (or `SILVA_PROPERTY=<dir>`) serves a built pack's hosted page on the
checks' stand-in Worker: its package (`[paths] package`), PDFs (`pdf_dir`), `[paths] hosted` trees and `data/zones-seed.json`
(none until its owner draws zones). It signs in as the first of the pack's `[deploy] editors`, else the Worker test fixture's
owner (`cloud/test/deploy.fixture.json`, used whenever the pack has no `[deploy] map_host`). `scripts/hosted_pack.py` reads the
pack for it. Build the pack first. Without the flag it serves this repository's own map, as before.

### Names on a small property

The hosted map and the phone hold names back on the opening view (`labelStyle.overview_margin`, 0.35 of a zoom level) and show
them after the first zoom in. A property whose fitted trails and boundary are 1 km or less across opens close enough that its
names are already in range and crowd nothing, so `build_ios_map.py` writes `overview_margin` 0 into `layout.json` for it
(`label_style`, `SMALL_PROPERTY_M`), and its meadows, buildings and other places are named at once. Larger lands keep the margin.
The map draws no trail names: a trail shows its distance from a closer zoom and its name on hover and in search, on every pack.

## On or off

A module is on when all of these hold:

1. It's in `[modules] enabled`.
2. Its `available(ctx)`, if it has one, returns nothing: the place has what it needs, such as 1 m lidar. A module that
   `REQUIRES` one that isn't available is off with the same reason.
3. Every module it `REQUIRES` is on.
4. Every one of its `INPUTS` is in the pack.
5. Its `ready(ctx)`, if it has one, returns nothing.

Otherwise it's off, with a one-line reason. Being off is never an error. These are errors, each naming the bad name:

- A name in `enabled` that isn't a module.
- A `[modules.<name>]` table for a module that doesn't exist.
- A pack module that takes an engine module's name.
- `--only` naming something that isn't a module.

The modules that are on are listed, in the registry's order, in the map package's `native/layout.json` as `site.modules`.

## What a module that is off leaves out of the map package

- **Switches.** Its switches are left out of `layout.json`, both `switches` and `overlays`.
- **Its own files.** Files listed in its `PACKAGE_FILES` aren't written. The style sources named in its `STYLE_SOURCES` are
  left out of the package's styles, with their layers.
- **Files from the map revision or reference data** (`water.geojson`, `stone_walls.geojson`, `parcels.geojson`,
  `forest.geojson`) are written empty. Each style's source then still loads.
- **Seasons.** Without `stands` there is no scenery: one style per theme, and no `seasons` in `layout.json`.

`package` needs `boundary`, `trails` and `terrain`, so those three never leave files out: without any of them there is no
package.

## The contract

A module is a Python file. Only `NAME` is required.

| Name | Meaning |
| --- | --- |
| `NAME` | The module's name, as `[modules] enabled` lists it |
| `SUMMARY` | One line for people |
| `REQUIRES` | Modules that must be on for this one to be on. Each also builds before it |
| `AFTER` | Modules that build before this one when they're on, with no effect on whether it's on |
| `INPUTS` | What must be in the pack for it to be on. Each entry is one of: `"[table] key"`, a `property.toml` key naming a pack file; `"[sources] key"`, a source: a `file:`, or the newest file its fetcher wrote in `sources/<key>/`; `"[modules.<name>] key"`, a module setting naming a pack file; or a pack-relative path |
| `WRAPS` | The scripts it runs, for people and `doctor` |
| `PACKAGE_FILES` | The files it adds to the package's `native/` folder, left out when it's off |
| `STYLE_SOURCES` | The package style's sources for those files, left out with their layers when it's off |
| `SWITCHES` | Its rows of `layout.json`'s `switches`: a list, or a function of the context returning one. Each is `{key, title, group, layers?, on, order}`. `order` places it in Layers and isn't written. A switch without `layers` is drawn by each app's own code |
| `PHONE_SWITCHES` | Switches only phones show, each with `after`, the key of the switch it follows. A list, or a function of the context |
| `ON_REQUEST` | `True` when `build` runs it only if `--only` names it |
| `NOTE` | What `build` reports for a module with no `build` of its own, such as "drawn by package" |
| `FETCH_NOTE` | What `fetch` reports for a module with no `fetch` |
| `check_settings(table)` | Checks its `[modules.<name>]` table, raising `property_config.ConfigError` |
| `available(ctx)` | A reason the place can't have it at all, checked before `REQUIRES` and `INPUTS`, or `None`. It never searches: `canopy` and `equipment_slope` read the DEM choice `terrain.py` recorded, or the one `doctor` just searched for (`scripts/usgs_3dep.py`) |
| `ready(ctx)` | A reason it's off for something other than a file, such as an unset key, or `None` |
| `describe(ctx)` | What `doctor` says when it's on, in place of the inputs it reads |
| `fetch(ctx)` | Downloads its sources into the pack |
| `build(ctx)` | Builds its outputs in the pack |

`fetch` and `build` return a short note, or raise `modules.Skip("reason")` when they don't run. `modules.have(ctx, path,
fetcher)` skips a fetch whose file is already there.

The context `ctx` carries:

- `ctx.cfg`, the pack's settings.
- `ctx.settings`, the module's own table.
- `ctx.path(relative)`.
- `ctx.on(name)`.
- `ctx.in_repo`: whether the pack is the repository's own.
- `ctx.script(name, *args)`, which runs `scripts/<name>` with this Python, for this pack (`SILVA_PROPERTY`), from the
  pack's root.

**Switch order** values today:

| Group | Switch and `order` |
| --- | --- |
| Terrain | hillshade 10, slope 20, treetops 30, tractor 40 |
| Plans | fallLine 50, potential 70 (60 is taken by a pack's own module) |
| Details | names 80, distances 90, water 100, contours 110, walls 120, scenery 130, forest 140 |

A new switch takes a free number in its group's range.

## A pack's own modules

Put `<pack>/modules/<name>.py` in the pack, following the same contract. Import `modules` for `Skip` and `have`. A pack
without a `modules/` folder has none. These modules come after the engine's in the registry's order, by file name. They
are never exported with the engine.

The scripts a pack's module wraps can sit beside it in `modules/`. A file there that declares no `NAME` is such a script:
the registry doesn't load it, and `ctx.script(name)` runs it from there before looking in `scripts/`. Each must be listed
in its module's `WRAPS`; a file that is neither a module nor listed is an error naming it.

## The engine's modules

| Module | What | Requires | Inputs | Switches | Fetch | Build | Default |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `boundary` | The owner's parcels, drawn as one outline (`owner_outline.py`) | | `data/map-current.json` | | | drawn by package, pdf, illustrated | on |
| `trails` | Trails in reviewed revisions: `map_versions.py`, `smooth_trails.py`, `segment_distances.py`, `label_layout.py`, `trail_import.py`, `import_publication.py` | boundary | `data/map-current.json` | potential, distances | | the revision's files and the desktop map's style (`build_web_style.py`) | on |
| `terrain` | The 1 m bare-earth DEM: painted ground, Hillshade, Slope, contours (`terrain.py`, `terrain_views.py`) | | `[terrain] dem_file`, `reports/terrain-inventory.json`, `review-map/hillshade.png`, `review-map/slope.png` | hillshade, slope, contours | `terrain.py` by range reads, for a pinned `dem_project` | contours (`package_gis.py --contours`) | on |
| `water` | Streams from USGS NHD (`fetch_reference.py`) | | `data/hydro-reference.geojson`, `review-map/hydro.js`; off when `[sources] water` is `"none"` | water | `fetch_reference.py` | drawn by package, gpkg, pdf | on |
| `wetlands` | National Wetlands Inventory | | `[sources] wetlands` | | `nwi`: NWI polygons by envelope query | drawn once added: `add-layer --kind wetlands` | on |
| `roads_names` | Roads and nearby place names (`map_place_names.py`) | | `[sources] roads`, `[sources] names` | names | `tiger`: TIGERweb roads; `gnis`: GNIS names | placed by package | on |
| `buildings` | Building footprints; adds the ODbL credit to `site.credits` when it reads Microsoft's | | `[sources] buildings` | | `microsoft`: the quadkey tiles covering the bbox | drawn once added: `add-layer --kind buildings` | on |
| `parcels` | The county's tax parcels | | `[sources] parcels` | | `file:` only | in revisions; drawn by package | off |
| `stone_walls` | A state's stone walls | | `[sources] stone_walls` | walls | `file:` only | in revisions; drawn by package | off |
| `equipment_slope` | Slope tiers for a machine (`tractor_slope.py`) | terrain, boundary | `[terrain] dem_file` | tractor, titled by `[modules.equipment_slope] label` | | drawn by package | on |
| `fall_line` | Highest ground to lowest (`fall_line.py`) | terrain, boundary | `[terrain] dem_file` | fallLine | | drawn by package | on |
| `canopy` | Canopy height from the lidar point cloud: `canopy_height.py`, `canopy_trees.py`, `canopy_package.py` | terrain | `[terrain] canopy_file` | treetops; phones: treeHeight, openings | `canopy_height.py download` and `build`, then `canopy_trees.py` when `stands` is on | the 3D canopy (`relief_canopy.py`), after package | on |
| `trees_3d` | 3D trees and buildings (`trees_3d.py`) | canopy | `[terrain] dem_file`, `canopy_file`; with a drone survey, `<[paths] hosted>/trees3d/index.json` | | | `trees_3d.py`, then the package's copies; with a drone survey, on request | on |
| `stands` | A forest plan's stands, and the scenery painted from them (`scenery.py`) | trails, canopy | `[modules.stands] plan` | scenery, forest | | drawn by package | off |
| `illustrated` | The painted map (`build_illustrated_map.py`) | trails, terrain | `styles/illustrated.json` | | | on request: a candidate, published by hand after review; skips any pack but the repository's own for now | off |
| `pdf` | The trail map PDF and zone sheets (`export_pdf.py`, `build_zone_sheets.py`) | boundary, trails, terrain | `data/map-current.json` | | | both, after package | on |
| `gpkg` | The GeoPackage and contours (`package_gis.py`) | trails, terrain | `data/map-current.json`, `[terrain] dem_file` | | | `package_gis.py` | on |
| `standalone` | The desktop map as one HTML file (`build_standalone.py`) | trails, terrain | `data/map-current.json` | | | `build_standalone.py` | on |
| `package` | The map package the hosted map and the phone read (`build_ios_map.py`) | boundary, trails, terrain | `data/map-current.json` | one for each layer added from a file (`map_layers.py`) | | `build_ios_map.py` | on |
| `hosted` | The hosted map on Cloudflare: zones, tasks, notes, routes, hikes and pins sync, map edits (`cloud/`) | package | `[deploy] map_host` set | | | declaration only: built by `cloud_deploy.py` | on when `[deploy]` is set |

## Fetched sources

A `[sources]` key naming a national fetcher (`nwi`, `tiger`, `gnis`, `microsoft`) is fetched by `[area] bbox` into
`sources/<key>/<YYYY-MM-DD>.geojson`, in EPSG:4326, with a `README.md` beside it giving the URLs, the queries, the
retrieval date and the licence. The module reads the newest file there; until one is fetched, it's off with the reason
"nothing is fetched yet". `scripts/fetchers.py` holds the fetchers: ArcGIS REST envelope queries, paged while the server
says its transfer limit was exceeded, for NWI, TIGERweb (primary, secondary and local roads) and The National Map's GNIS
layers; and Microsoft's footprints from `dataset-links.csv`, downloading only the `UnitedStates` quadkey tiles covering the
bbox and keeping the footprints touching it. Everything but the footprints is clipped to the bbox on the way out
(`fetchers.clip_features`: polygons stay polygons, lines lines, coordinates snapped to 0.1 m), so one river polygon that runs
for miles is cut at the bbox instead of making a 3 MB file; footprints stay whole. Microsoft's footprints are ODbL: the `buildings` module adds "Building
footprints © Microsoft, ODbL" to the package's credits. Every fetcher takes an explicit folder:

```
.venv/bin/python scripts/fetchers.py nwi <folder> --bbox=-82.80,35.30,-82.78,35.32
```


## Terrain and lidar by bbox

`[terrain] dem_project = "auto"` and `lidar_collection = "auto"` choose from the USGS 3D Elevation Program by the pack's bbox
(`scripts/usgs_3dep.py`). Pinned values never search.

- **DEM:** the newest "Digital Elevation Model (DEM) 1 meter" project whose tiles' bounding boxes cover at least 99% of the
  bbox and whose cells hold real elevations over at least 90% of it. A tile's box says nothing about its cells: several Mark
  Twain projects, such as `MO_7County_D23`, are all no-data inside theirs. So the live search reads each candidate's
  cloud-optimized GeoTIFFs by range, at 200 cells a side (an overview, not the 1 m cells; the coarsest overviews can be empty
  even over land), looks up 40 by 40 points across the bbox, newest first, and stops at the first project that passes
  (`usgs_3dep.valid_share`). `doctor` and the terrain inventory show the share, and name a project skipped for too little. A
  tile that can't be read doesn't decide: the project passes unchecked and the share is blank. Newest is by the acquisition year in the project's name (its last four-digit year, else a suffix such as `A23`), then
  its publication date; ties go to fewer tiles, then the shorter name, so a project's parts (`P2`) follow it. A project's
  tiles in the UTM zone of `[area] local_crs` are used alone when they cover the bbox; otherwise tiles from two zones are
  reprojected into `local_crs` as `terrain.py` merges them.
- **No 1 m project covers it:** the newest "National Elevation Dataset (NED) 1/3 arc-second" cell over each part, about 10 m,
  reprojected into `local_crs`. `canopy`, `trees_3d` and `equipment_slope` are then off with the reason "no 1 m lidar here".
- **Point cloud:** Planetary Computer's `3dep-lidar-copc` project over the bbox whose `3dep:usgs_id` matches the DEM project
  (the same year and two shared words), else the most recently flown.
- **No Planetary Computer point cloud** (it stops at 2022 and has gaps, such as all of Pisgah National Forest): The National
  Map's "Lidar Point Cloud (LPC)" dataset over the bbox. The project is the one named like the DEM's (the folder under
  `.../LPC/Projects/` equal to `dem_project`, else the same year and two shared words), else the newest; its tiles are the
  items touching the bbox. These are USGS's own LAZ, 150 to 250 MB each, on `rockyweb.usgs.gov` (no mirror on
  `prd-tnm.s3.amazonaws.com`), in the project's state plane CRS and feet, with the CRS at the end of the file. `canopy_height.py`
  downloads them one at a time into `tmp/lidar-<year>-copc/`, pausing between tiles, waiting out a 429 or 5xx (Retry-After, else
  30 s doubling) and resuming a partial file; the host measured about 100 KB/s on December 20, so a 1 to 2 GB bbox takes hours.
  `build` reads the CRS from the file, moves the points into the DEM's grid and metres, and takes the dates flown from the
  points' GPS time (`lidar_flown` still names them in the config). `doctor` says how many tiles and megabytes.
- **Neither has one:** `canopy` and `trees_3d` are off in `doctor`.
- `terrain.py` records the choice, its coverage and every project it considered under `auto` in
  `reports/terrain-inventory.json`, only when it chose.

