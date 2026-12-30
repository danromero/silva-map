# Getting started

This takes you from a file of your property's boundary to a trail map PDF, a map in one HTML file and a GeoPackage. It works for
land in the United States. You need no accounts.

## What you need

- macOS or Linux. On Windows, use WSL.
- Git, and Python 3.12 or newer. We test with 3.13.
- About 1 GB of free disk space, and an internet connection. Lidar for a large property needs more.
- Your boundary as a KML, GPX or GeoJSON file. Many counties let you download a parcel from their online map, and Google
  Earth can draw one and save it as KML (not KMZ).
- Trails, if you have them, as GPX tracks or KML lines.

## 1. Install

```sh
git clone https://github.com/danromero/silva-map.git
cd silva-map
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Run every command below from this folder.

## 2. Build the sample

This checks that everything works before you use your own land.

```sh
.venv/bin/python scripts/build_property.py fetch --property examples/sample-property
.venv/bin/python scripts/build_property.py build --property examples/sample-property
```

`fetch` downloads the terrain and `build` makes the maps. Each takes about a minute, or a few when USGS's servers are busy. The
output is long, and lists each module as `fetched`, `built`, `skipped` or `off`. Those are all normal: only a message that `fetch
stopped` or `build stopped` is a failure.
Then open these, in `examples/sample-property/`:

| File | What it is |
| --- | --- |
| `build/pdf/sample-property-trail-map.pdf` | The trail map, one letter-size page |
| `review-map/standalone/property-map.html` | The map in one file, for any browser |
| `build/property.gpkg` | The GeoPackage, for QGIS |

`build/pdf/hosted-sheets.pdf` is not for reading: it holds the layers the hosted map prints from, one to a page.

To click through every feature first, 3D, zones, tasks and trail edits included, run the [demo
property](../../examples/demo-property/README.md). It also needs Node.

## 3. Start your own

Your property lives in its own folder, called a pack. Keep it outside this repository so your boundary never ends up in a commit
here. If you want the hosted map or the phone app later, read [where your property goes](hosting.md#where-your-property-goes) first.

```sh
.venv/bin/python scripts/build_property.py init ~/maps/my-woods --name "My Woods" --boundary ~/Downloads/boundary.kml --trails ~/Downloads/loop.gpx
```

Leave out `--trails` if you have none, or list several files after it. `init` prints which USGS terrain and lidar cover your
land, and writes `property.toml`, the [settings file](property-config.md).

## 4. Fetch and build

```sh
.venv/bin/python scripts/build_property.py fetch --property ~/maps/my-woods
.venv/bin/python scripts/build_property.py build --property ~/maps/my-woods
```

The first `fetch` can take much longer than the sample's, because it downloads the lidar point cloud for tree heights. To skip
that, add this at the end of `property.toml` before you run `fetch`. It's every module that's on for a new property, without
`canopy` and `trees_3d`, which need the point cloud, and `hosted`, which needs [hosting](hosting.md):

```toml
[modules]
enabled = ["boundary", "trails", "terrain", "water", "wetlands", "roads_names", "buildings", "equipment_slope", "fall_line", "pdf", "gpkg", "standalone", "package"]
```

If `property.toml` already has a `[modules]` table, change its list instead of adding a second one.

Your map is `~/maps/my-woods/build/pdf/my-woods-trail-map.pdf`, and the other files are in the same places as the sample's.

## 5. See what's on

```sh
.venv/bin/python scripts/build_property.py doctor --property ~/maps/my-woods
```

`doctor` lists every feature as on or off, with the reason. It searches USGS again, so it needs the internet too. [Modules](modules.md) says what each one needs.

## Change the map later

To add a whole file as a layer, such as parcels, wetlands or fences, use [`add-layer`](data-sources.md#add-your-own-layers).

The map's shapes are saved in numbered revisions that never change. To add a trail, a meadow or a building, you edit a copy of
the newest one and save it as the next:

1. Copy `data/map-versions/v0001/core.geojson` from your pack to a new file, such as `tmp/edit.geojson` in the pack (make the
   `tmp` folder if it isn't there). Use the
   highest number there is.
2. Add your shapes to its `features`, in a text editor or with a script. Each needs an `id` of its own, the
   properties below, and coordinates as longitude, then latitude. QGIS or [geojson.io](https://geojson.io) can draw a shape and give you
   its coordinates. Nothing checks that a shape is on your land, so look at the map afterward. This example is a meadow on the sample
   property; use your own coordinates:

   ```json
   {"type": "Feature", "id": "long-meadow",
    "properties": {"name": "Long Meadow", "category": "points", "place_role": "destination area",
                   "disposition": "keep", "source_ids": ["long-meadow"]},
    "geometry": {"type": "Polygon", "coordinates": [[[-92.140, 36.755], [-92.139, 36.755], [-92.139, 36.756], [-92.140, 36.755]]]}}
   ```

   | To add | Shape | `category` | `place_role` |
   | --- | --- | --- | --- |
   | A trail | LineString | `existing` | leave out |
   | A trail you're considering | LineString | `potential` | leave out |
   | A meadow or other open area | Polygon | `points` | `destination area` |
   | A building | Polygon | `points` | `structure` |
   | A place | Point | `points` | leave out |

3. Save it, publish the revision it names, and build:

   ```sh
   export SILVA_PROPERTY=~/maps/my-woods
   .venv/bin/python scripts/map_versions.py save --input ~/maps/my-woods/tmp/edit.geojson --raw ~/maps/my-woods/tmp/edit.geojson --message "Add Long Meadow"
   .venv/bin/python scripts/map_versions.py publish v0002 --message "Checked"
   .venv/bin/python scripts/build_property.py build
   ```

   `SILVA_PROPERTY` stands in for `--property` until you close the terminal or run `unset SILVA_PROPERTY`.

To go back, publish the earlier revision and build again.

To add parcels, stone walls or another layer the same way, see [your own layers](data-sources.md#add-your-own-layers).

### Import trails later

If your property is [at the root of the repository](hosting.md#where-your-property-goes), a page on your computer imports GPX and KML files, and shows you
each new stretch to keep or skip:

```sh
.venv/bin/python scripts/serve_map.py
```

It opens the map in your browser. Choose **More**, then **Import trail**, and pick your file. Name each stretch, then mark it **Cleared** or **Potential**, or
skip it. **Add to map** saves a new revision, then updates the PDF and the
other files. A pack kept anywhere else can't use this page yet: add its trails as in the steps above.

## If something goes wrong

| What you see | What to do |
| --- | --- |
| `asking again`, HTTP 504 or a timeout during `init`, `fetch` or `doctor` | USGS is busy. The search is repeated for you. If it still stops, run the command again; what's already there is kept |
| `no 1 m lidar here` | USGS has no detailed lidar for your land yet. The map uses 10 m terrain, without tree heights or equipment slopes |
| `crosses itself or has no area` | The boundary file's outline isn't a clean closed shape. Fix it in Google Earth or QGIS and run `init` again |
| `already has a property.toml` | `init` only starts new packs. Use another folder |
| `pip` tries to compile `fiona` and fails | Use a Python version and computer that have ready-made packages: 3.13 on a Mac, or on x86 Linux. ARM Linux needs GDAL installed first |
