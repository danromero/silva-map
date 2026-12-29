# USGS GNIS place names (The National Map)

Fetched by `scripts/fetchers.py` (`gnis`) for this pack's `[area] bbox`. Coordinates are WGS84 (EPSG:4326). The map reads the newest file here. Delete it to fetch again.

## 2026-12-20.geojson

- Source: [USGS GNIS place names (The National Map)](https://carto.nationalmap.gov/arcgis/rest/services/geonames/MapServer)
- Retrieved: December 20, 2026
- Bbox (west, south, east, north, EPSG:4326): -92.1485,36.7441,-92.1271,36.7613
- Features: 2
- Licence: Public domain: a work of the U.S. Government.
- Queries:
  - Populated Places (layer 3): 0
    - <https://carto.nationalmap.gov/arcgis/rest/services/geonames/MapServer/3/query?where=1%3D1&geometry=-92.1485%2C36.7441%2C-92.1271%2C36.7613&geometryType=esriGeometryEnvelope&inSR=4326&spatialRel=esriSpatialRelIntersects&outFields=%2A&outSR=4326&returnGeometry=true&orderByFields=OBJECTID&resultOffset=0&f=geojson>
  - Landforms (layer 5): 1
    - <https://carto.nationalmap.gov/arcgis/rest/services/geonames/MapServer/5/query?where=1%3D1&geometry=-92.1485%2C36.7441%2C-92.1271%2C36.7613&geometryType=esriGeometryEnvelope&inSR=4326&spatialRel=esriSpatialRelIntersects&outFields=%2A&outSR=4326&returnGeometry=true&orderByFields=OBJECTID&resultOffset=0&f=geojson>
  - Streams (Mouth) (layer 6): 0
    - <https://carto.nationalmap.gov/arcgis/rest/services/geonames/MapServer/6/query?where=1%3D1&geometry=-92.1485%2C36.7441%2C-92.1271%2C36.7613&geometryType=esriGeometryEnvelope&inSR=4326&spatialRel=esriSpatialRelIntersects&outFields=%2A&outSR=4326&returnGeometry=true&orderByFields=OBJECTID&resultOffset=0&f=geojson>
  - Other Hydrographic Features (layer 7): 1
    - <https://carto.nationalmap.gov/arcgis/rest/services/geonames/MapServer/7/query?where=1%3D1&geometry=-92.1485%2C36.7441%2C-92.1271%2C36.7613&geometryType=esriGeometryEnvelope&inSR=4326&spatialRel=esriSpatialRelIntersects&outFields=%2A&outSR=4326&returnGeometry=true&orderByFields=OBJECTID&resultOffset=0&f=geojson>
- `gaz_name` is the name and `gaz_featureclass` its kind; `map_place_names.py` names the summits (`Summit`) inside the property's bbox.
- Clipped to the bbox: 2 features read, 2 with something inside it.
