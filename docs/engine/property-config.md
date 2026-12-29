# `property.toml`

A property pack is a folder holding `property.toml`, `data/`, `sources/` and the built outputs. `property.toml` is the
one place your property's name, area, sources, modules, and hosting and phone identifiers live. Every key has a default,
so your file sets only what differs. [`examples/property.example.toml`](../../examples/property.example.toml) lists every
key with its default.

Paths are relative to the pack folder. A pack can be anywhere: the scripts read the engine's own files (`scripts/`,
`styles/`, the desktop map's code in `review-map/`) from the repository, and read and write only the pack's. Identifiers in `[deploy]` and `[ios]` are not secrets. Tokens and passwords never go
in this file: they stay in your Keychain, your environment or Worker secrets.

## Reading it

`scripts/property_config.py` reads the file. It needs Python 3.11 or newer.

```python
import property_config

cfg = property_config.load()          # or load("/path/to/pack")
cfg.area.local_crs                    # "EPSG:26917"
cfg.path(cfg.paths.package)           # an absolute Path inside the pack
cfg.modules.settings["equipment_slope"]   # a [modules.<name>] table, as a dict
```

- **Which pack:** the folder passed to `load()`, else the `SILVA_PROPERTY` environment variable, else the repository root.
  A script with `argparse` calls `property_config.add_argument(parser)`, which adds `--property <dir>`, and then
  `property_config.from_args(args)`. `load()` never reads the command line itself.
- **What it returns:** frozen dataclasses, one per table, plus `pack_root` and `file`.
- **Errors:** an unknown table or key, a value of the wrong type, or a `file:` source that doesn't exist raises
  `property_config.ConfigError` (a `ValueError`) naming the key.

## `[property]`

| Key | Default | Meaning |
| --- | --- | --- |
| `name` | `"My Property"` | The title on the PDF, GPX and print |
| `slug` | made from `name` | File names, such as `<slug>-trail-map.pdf`. Lower-case letters, digits and hyphens |
| `units` | `"imperial"` | Or `"metric"` |

## `[area]`

| Key | Default | Meaning |
| --- | --- | --- |
| `bbox` | required | `[west, south, east, north]` in degrees, around the property with some margin. `build_property.py init` writes the owner boundary's bounds plus 500 m ([starting a pack](modules.md#starting-a-pack)) |
| `local_crs` | `"auto"` | The metric CRS for distances and smoothing. `"auto"` is the NAD83 UTM zone of the bbox centre, `EPSG:269NN`. It covers zones 1 to 23 north of the equator, which is the US; elsewhere, set an `"EPSG:<code>"` |
| `center_lat` | the bbox centre's latitude | The latitude the hosted map's area math uses |
| `survey_crs` | `""` | The CRS of a survey's own files, for a module that reads them |

`cfg.area.utm_zone` gives the zone number of `local_crs`, for a UTM CRS.

## `[paths]`

| Key | Default | Meaning |
| --- | --- | --- |
| `package` | `"build/package"` | The map package the hosted map and the phone read |
| `pdf_dir` | `"build/pdf"` | The print PDFs |
| `gpkg` | `"build/property.gpkg"` | The GeoPackage |
| `seed` | `"sources/boundary/seed.geojson"` | The geometry the first revision starts from |
| `hosted` | `"build/hosted"` | The hosted map's own copies of the 3D trees (`trees3d/`) and the 3D canopy (`terrain/`) |
| `database` | `"data/.application/silva.sqlite3"` | The desktop map's own database, outside Git: notes, drafts and imports. Never change it once it holds data |

### Style overrides

A pack can keep a `data/style-overrides.json`, laid over the engine's `styles/illustrated.json` (its `illustrated` key) and `styles/mobile-map.json`
(`mobile`). It's for what names your own places: the painted map's frame, title and hidden labels, line breaks in a name, and the labels a phone shows first. Leave it out
until you need one.

## `[terrain]`

| Key | Default | Meaning |
| --- | --- | --- |
| `dem_file` | `"data/terrain-1m.tif"` | The 1 m bare-earth DEM |
| `slope_file` | `"data/slope-percent.tif"` | Slope, from the DEM |
| `dem_project` | `"auto"` | A USGS 1 m DEM project name; `"auto"` picks the newest covering 99% of the bbox by its tiles and holding elevations over 90% of it, else the 1/3 arc-second DEM ([the rule](modules.md#terrain-and-lidar-by-bbox)) |
| `dem_tiles` | `[]` | Tile names within that project; empty means every tile covering the bbox |
| `lidar_collection` | `"auto"` | The USGS lidar project for the point cloud; `"auto"` picks the one matching the DEM project, else the most recently flown |
| `lidar_label` | `"USGS lidar"` | How the credits and the tree height card name the lidar, such as `"2018 lidar"` |
| `lidar_flown` | `[]` | The first and last day the lidar was flown, `["YYYY-MM-DD", "YYYY-MM-DD"]`. Source notes name these dates, the tree height card names their season, such as "Lidar, fall 2018", and the lidar's working folders carry the year, such as `tmp/lidar-2018-copc/`. Empty means unknown |
| `canopy_file` | `"data/canopy-height-1m.tif"` | Canopy height, from the point cloud |
| `canopy_cap_m` | `100` | Canopy heights above this many metres are birds or stray returns. Lower it where trees are shorter |

## `[sources]`

Each source is `"file:<path>"` (a file in the pack), a national fetcher's name, or `"none"`. A fetcher's name reads the
newest file `build_property.py fetch` wrote into `sources/<key>/` ([fetched sources](modules.md#fetched-sources)).

| Key | Default | Fetchers |
| --- | --- | --- |
| `water` | `"nhd"` | `nhd`: USGS National Hydrography Dataset |
| `wetlands` | `"nwi"` | `nwi`: USFWS National Wetlands Inventory |
| `stone_walls` | `"none"` | File only |
| `roads` | `"tiger"` | `tiger`: Census TIGER roads |
| `names` | `"gnis"` | `gnis`: USGS place names |
| `buildings` | `"microsoft"` | `microsoft`: Microsoft building footprints (ODbL; the credit is added for you) |
| `parcels` | `"none"` | File only: your county's parcel export |
| `main_stream` | `""` | Not a source: the stream whose name the map labels first, such as `"Mill Creek"` |
| `folders` | `[]` | Not a source: more folders in `sources/` whose files a new revision's manifest lists, such as `["survey"]` |

## `[credits]`

| Key | Default | Meaning |
| --- | --- | --- |
| `lines` | `["USGS 3DEP"]` | Data credits shown in the apps, each without its full stop, such as `"Parcels: Mill County"`. The iPhone's Licenses page joins them into sentences |
| `pdf_footer` | `"Tax parcels"` | Names the parcel source in the PDF's footnote, such as `"County tax parcels"` |

## `[features]`

| Key | Default | Meaning |
| --- | --- | --- |
| `eaves` | `{}` | Buildings drawn in 3D with walls, built in this order: name to eave height in metres, such as `{ Cabin = 3.0, Shed = 2.4 }` |
| `rock_markers` | `[]` | Place names drawn with the boulder mark |
| `reference_trails` | `[]` | Reference layers the PDF draws as dashed lines, by their `reference_layer` value, such as `["old-logging-road"]`. The key uses the feature's own name |
| `cascade` | `""` | The stream crossing with a cascade below it, which the painted base map draws |
| `label_directions` | `{}` | Where the PDF tries a place's label first, by name: `"right"`, `"left"`, `"top"`, `"bottom"` or `"center"`, such as `{ Cabin = "left" }`. A feature's own `label_direction` wins; unlisted names try right first |
| `notes` | `"data/feature-notes.json"` | Your own words for map features, a JSON object keyed by feature id: `where`, a phrase after the place on its card, and `note`, its own paragraph. A pack without the file has none. The potential brook crossing's card reads them |

## `[modules]`

| Key | Default | Meaning |
| --- | --- | --- |
| `enabled` | every module that is on by default | The modules to build |

On by default: `boundary`, `trails`, `terrain`, `water`, `wetlands`, `roads_names`, `buildings`, `equipment_slope`,
`fall_line`, `canopy`, `trees_3d`, `pdf`, `gpkg`, `standalone`, `package` and `hosted`. Off by default: `parcels`,
`stone_walls`, `stands` and `illustrated`. A module whose inputs are missing, such as `canopy` without lidar or `hosted`
without `[deploy] map_host`, is skipped with its reason; `build_property.py doctor` lists each. A name that isn't a module
is an error. What each module does and reads, and how to write your own in the pack's `modules/` folder, is in
[modules](modules.md).

A module's own settings go in a `[modules.<name>]` table, which reaches the module as a plain dict and is checked there:

```toml
[modules.equipment_slope]
label = "Mower slopes"
machine = "a compact tractor"

[modules.trees_3d]
measured = "data/measured-trees.json"
grids = "tmp/survey-grids"
canopy = "data/canopy-height-survey-1m.tif"

[modules.stands]
plan = "sources/forest-plan/stands.geojson"
source = "From the county forester's 2025 stand map."
```

`equipment_slope` takes `label` (default `"Equipment slopes"`), `machine` (default none) and its tiers, one
`[[modules.equipment_slope.tiers]]` table each: `from` in degrees, rising, the first at 0 and clear; `text`, the headline a
check shows; and for every tier after the first, `color` as `"#rrggbb"` and `opacity` out of 255 (default 255). The
defaults, 0, 10, 15 and 20 degrees, are listed in the example file. A tier the module can't use raises an error naming
`[modules.equipment_slope]`.

`trees_3d` takes `measured`, a file of measured treetops; `grids`, the folder of a survey cloud's grids it reads
(`sample.laz`, `highest.tif` and `clips/`, usually outside Git); `canopy`, the survey's measured canopy height grid; and
`source`, the credit its `index.json` names (default a generic one). All default to none, and then the lidar alone places the trees. The
first three are for a drone survey, which needs them all. `stands` takes `plan`, the forest plan's stands as
GeoJSON, one feature per stand with its cover, size class and species; the module is off until it's set. Its `source`
is the plan's credit, a sentence each stand's card shows under it (default none, and no line). The painted base map draws a few
small true things in the stands you name by `stand_id`: `bucket_stand`, a sap bucket on a sugar maple, and `owl_stand`, an
owl, deer prints and a blazed hemlock (both default none). `evergreen_stand` and
`hardwood_stand` name the stands `canopy_trees.py` learns the two kinds of tree from, which it needs. `meters_per_pixel`, the map's scale at zoom 15 and 20, is
worked out from `center_lat` unless it's set. A table for a
module that doesn't exist is an error.

## `[illustrated]`

| Key | Default | Meaning |
| --- | --- | --- |
| `profile_id` | `"illustrated"` | The illustrated map's profile id |

## `[brand]`

| Key | Default | Meaning |
| --- | --- | --- |
| `app_name` | `"Silva"` | The name on the hosted map's pages |
| `color` | `"#004225"` | The accent colour, `"#rrggbb"` |
| `icon` | `""` | An SVG in the pack for the favicon and marks; empty means the engine's own |

## `[basemaps]`

| Key | Default | Meaning |
| --- | --- | --- |
| `imagery` | `"usgs"` | USGS Imagery Only (public domain), or `"esri"` if Esri's terms suit your use |

## `[deploy]`

The hosted map, on your own Cloudflare account. It is on only when `map_host` is set.

| Key | Default | Meaning |
| --- | --- | --- |
| `worker` | `"silva"` | The Worker's name |
| `d1_name`, `d1_id` | `"silva"`, `""` | The D1 database's name and id |
| `r2_bucket` | `"silva-files"` | The R2 bucket for photos and files |
| `account_id` | `""` | The Cloudflare account id |
| `home_host`, `map_host`, `check_host` | `""` | Such as `example.com`, `map.example.com` and `check.example.com` |
| `access_team` | `""` | Your Cloudflare Zero Trust team name |
| `access_aud` | `""` | The Access application's audience tag |
| `access_retired_issuer` | `""` | A former team name still accepted, if you renamed the team |
| `access_retired_until` | `""` | The day the former name stops being accepted, such as `"2030-06-01"`. Without it the name isn't accepted |
| `editors` | `[]` | The addresses that may edit the map, zones and trails on the hosted map. Adding one takes a redeploy |
| `github_repo` | `""` | `"owner/repo"`, for map edits from the hosted map; empty turns them off |
| `user_agent` | `"silva-map"` | The user agent for GitHub calls |
| `keychain_deploy`, `keychain_desktop` | `"silva-cloudflare-deploy"`, `"silva-cloud-desktop"` | The Mac Keychain items holding the deploy token and the desktop sign-in |
| `backup_dir` | `"~/Silva Backups"` | Where the Mac's backups go |
| `launchd_prefix` | `""` | Reverse DNS for the Mac's scheduled jobs, such as `"com.example.silva"` |

## `[ios]`

The iPhone and iPad app, built with your own Apple Developer account.

| Key | Default | Meaning |
| --- | --- | --- |
| `team_id` | `""` | Your Apple Developer team id |
| `bundle_id` | `""` | Such as `"com.example.silva"`. The development build adds `.dev`, the Live Activity `.LiveActivity` |
| `app_name` | `"Silva"` | The app's name on the Home Screen |
| `dev_name` | `app_name` plus `" Dev"` | The development build's name |
| `url_scheme` | `"silva"` | The scheme the hosted map's sign-in returns to |
| `data_folder` | `"Silva"` | Where the app keeps hikes and waypoints. Never change it once a phone has data |
| `private_name` | `""` | A name found only on your own map, such as a trail's. `testflight.sh` stops an upload whose archive contains it |
