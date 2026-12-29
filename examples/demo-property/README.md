# Spruce Lake, the demo property

Everything the engine does, on a made-up 300-acre property you can open and click through: trails, zones, a lake and meadows,
buildings, stone walls, forest stands, neighbors, 3D with trees, and a hosted map with tasks, pins, routes, hikes and notes in it.

**The ground is real and public; the property isn't.** It's the land around Spruce Knob Lake in the Monongahela National Forest,
West Virginia. The elevation, lidar, streams, wetlands and road names are public data for that place. The property line, trails,
names, buildings, walls, neighbors, stands, people and tasks are invented by [`make_demo.py`](make_demo.py). None of the trails
is a real one, so don't walk by this map.

## Run it

Set up as in [getting started](../../docs/engine/getting-started.md#1-install), with Node 22.18 or newer. Then, from the
repository's folder:

```sh
npm ci --prefix cloud
.venv/bin/python scripts/build_property.py fetch --property examples/demo-property
.venv/bin/python scripts/build_property.py build --property examples/demo-property
node scripts/run_local_map.cjs --property examples/demo-property
```

Open http://localhost:8788. It needs no account, and only your computer can open it.

## Try

- **3D**, then drag with the right button to turn it. Every tree stands where the lidar found one.
- **Layers:** slope, treetops, tractor slopes, the fall line and forest stands. Click a stand's letter for its plan.
- **Click a trail** for its length, a note, or to start a route. Split or remove one, and the map is built again in under a
  minute with an Undo.
- **Zones, Tasks, Pins, Routes, Hikes**, along the bottom, each with something in it.
- **Menu, then PDF,** to choose what prints.
- **Menu, then Sign Out,** to look as Sam, who sees only their own tasks, or as a visitor, who sees none.

What you save is kept in `data/.application/local-map`. Add `--fresh` to start again. Trail edits and moved
labels become new revisions of this folder: `git restore examples/demo-property && git clean -fd examples/demo-property` puts
it back.

## Put it online

```sh
node scripts/build_demo_site.cjs --property examples/demo-property --serve
```

This makes `build/demo-site`, the same map as a folder of files anyone can open without signing in, and serves it at
http://localhost:8789. There's no server behind it: the map's server code runs inside the page, so each visitor gets their own copy
to change, and it's gone when they close the tab. Any host for static files will do, if it can send the headers in `_headers`.

## What's here

| File | What |
| --- | --- |
| `property.toml` | The settings, with every module on but the painted print and Cloudflare hosting |
| `make_demo.py` | Draws the property, from numbers in the file |
| `sources/` | The made-up line, neighbors, walls, site plan and stands, and the public wetlands, roads, names and buildings |
| `data/map-versions/` | v0001, the property line; v0002, everything else |
| `data/canopy-height-1m.tif` | Tree heights from the lidar, kept because the point cloud is a 1 GB download |
| `data/canopy-trees.json` | The scenery's trees, from the same lidar |
| `data/records.json` | The tasks, pins, routes, hikes and notes the local map starts with |

To change the property, edit `make_demo.py` and run it after `fetch`. Then save and publish what it drew:

```sh
export SILVA_PROPERTY=examples/demo-property
.venv/bin/python examples/demo-property/make_demo.py
.venv/bin/python scripts/map_versions.py save --input $SILVA_PROPERTY/tmp/edit.geojson --raw $SILVA_PROPERTY/tmp/edit.geojson --message "What changed"
.venv/bin/python scripts/map_versions.py publish v0003 --message "Checked"
```
