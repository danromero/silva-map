# Sample property

A fictional square on public land in the Mark Twain National Forest, Missouri: no one owns or lives on it, and its four trails, meadow, cabin and shed are made up.

## Build it

```
.venv/bin/python scripts/build_property.py fetch --property examples/sample-property
.venv/bin/python scripts/build_property.py build --property examples/sample-property
```

Kept here: `property.toml`, the boundary and the four GPX trails in `sources/`, the vector sources `fetch` wrote (wetlands, roads, place names, buildings, each with its README), the streams (`data/hydro-*.geojson`, `review-map/hydro.js`), the two map revisions in `data/map-versions/` (v0001 from the boundary and trails, v0002 adds the meadow and buildings), and the canopy raster (`data/canopy-height-1m.tif`, about 2 MB).

Downloaded by `fetch`, and not kept (they would be rebuilt anyway, or pass the 25 MB budget): the 1 m DEM (`data/terrain-1m.tif`, USGS MO FEMA R7 South B2 2017, read from the clipped tile by range) and its slope. The canopy raster was built from the lidar point cloud of the same project (USGS_LPC_MO_FEMA_R7_South_B2_2017_LAS_2019, from Planetary Computer, six COPC tiles); because it is kept, `fetch` doesn't download that again.

`build` writes `build/` (the map package, the PDF, the GeoPackage), `review-map/` and `reports/`, which Git ignores. All data is USGS, USFWS, Census or public domain.
