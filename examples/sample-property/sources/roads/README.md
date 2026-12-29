# Census TIGERweb roads

Fetched by `scripts/fetchers.py` (`tiger`) for this pack's `[area] bbox`. Coordinates are WGS84 (EPSG:4326). The map reads the newest file here. Delete it to fetch again.

## 2026-12-20.geojson

- Source: [Census TIGERweb roads](https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Transportation/MapServer)
- Retrieved: December 20, 2026
- Bbox (west, south, east, north, EPSG:4326): -92.1485,36.7441,-92.1271,36.7613
- Features: 1
- Licence: Public domain: a work of the U.S. Government.
- Queries:
  - Primary Roads (layer 2): 0
    - <https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Transportation/MapServer/2/query?where=1%3D1&geometry=-92.1485%2C36.7441%2C-92.1271%2C36.7613&geometryType=esriGeometryEnvelope&inSR=4326&spatialRel=esriSpatialRelIntersects&outFields=%2A&outSR=4326&returnGeometry=true&orderByFields=OBJECTID&resultOffset=0&f=geojson>
  - Secondary Roads (layer 6): 0
    - <https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Transportation/MapServer/6/query?where=1%3D1&geometry=-92.1485%2C36.7441%2C-92.1271%2C36.7613&geometryType=esriGeometryEnvelope&inSR=4326&spatialRel=esriSpatialRelIntersects&outFields=%2A&outSR=4326&returnGeometry=true&orderByFields=OBJECTID&resultOffset=0&f=geojson>
  - Local Roads (layer 8): 1
    - <https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Transportation/MapServer/8/query?where=1%3D1&geometry=-92.1485%2C36.7441%2C-92.1271%2C36.7613&geometryType=esriGeometryEnvelope&inSR=4326&spatialRel=esriSpatialRelIntersects&outFields=%2A&outSR=4326&returnGeometry=true&orderByFields=OBJECTID&resultOffset=0&f=geojson>
- `NAME` is the road's full name, as `map_place_names.py` reads it; unnamed roads have none. `MTFCC` is the road class.
- Clipped to the bbox: 1 features read, 1 with something inside it.
