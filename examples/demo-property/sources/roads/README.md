# Census TIGERweb roads

Fetched by `scripts/fetchers.py` (`tiger`) for this pack's `[area] bbox`. Coordinates are WGS84 (EPSG:4326). The map reads the newest file here. Delete it to fetch again.

## 2026-12-28.geojson

- Source: [Census TIGERweb roads](https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Transportation/MapServer)
- Retrieved: December 28, 2026
- Bbox (west, south, east, north, EPSG:4326): -79.602,38.6937,-79.5765,38.7133
- Features: 29
- Licence: Public domain: a work of the U.S. Government.
- Queries:
  - Primary Roads (layer 2): 0
    - <https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Transportation/MapServer/2/query?where=1%3D1&geometry=-79.602%2C38.6937%2C-79.5765%2C38.7133&geometryType=esriGeometryEnvelope&inSR=4326&spatialRel=esriSpatialRelIntersects&outFields=%2A&outSR=4326&returnGeometry=true&orderByFields=OBJECTID&resultOffset=0&f=geojson>
  - Secondary Roads (layer 6): 0
    - <https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Transportation/MapServer/6/query?where=1%3D1&geometry=-79.602%2C38.6937%2C-79.5765%2C38.7133&geometryType=esriGeometryEnvelope&inSR=4326&spatialRel=esriSpatialRelIntersects&outFields=%2A&outSR=4326&returnGeometry=true&orderByFields=OBJECTID&resultOffset=0&f=geojson>
  - Local Roads (layer 8): 29
    - <https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Transportation/MapServer/8/query?where=1%3D1&geometry=-79.602%2C38.6937%2C-79.5765%2C38.7133&geometryType=esriGeometryEnvelope&inSR=4326&spatialRel=esriSpatialRelIntersects&outFields=%2A&outSR=4326&returnGeometry=true&orderByFields=OBJECTID&resultOffset=0&f=geojson>
- `NAME` is the road's full name, as `map_place_names.py` reads it; unnamed roads have none. `MTFCC` is the road class.
- Clipped to the bbox: 29 features read, 29 with something inside it.
