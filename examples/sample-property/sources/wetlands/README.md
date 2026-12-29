# USFWS National Wetlands Inventory

Fetched by `scripts/fetchers.py` (`nwi`) for this pack's `[area] bbox`. Coordinates are WGS84 (EPSG:4326). The map reads the newest file here. Delete it to fetch again.

## 2026-12-20.geojson

- Source: [USFWS National Wetlands Inventory](https://fwspublicservices.wim.usgs.gov/wetlandsmapservice/rest/services/Wetlands/MapServer/0)
- Retrieved: December 20, 2026
- Bbox (west, south, east, north, EPSG:4326): -92.1485,36.7441,-92.1271,36.7613
- Features: 6
- Licence: Public domain: a work of the U.S. Government.
- Queries:
  - Wetlands (layer 0): 6
    - <https://fwspublicservices.wim.usgs.gov/wetlandsmapservice/rest/services/Wetlands/MapServer/0/query?where=1%3D1&geometry=-92.1485%2C36.7441%2C-92.1271%2C36.7613&geometryType=esriGeometryEnvelope&inSR=4326&spatialRel=esriSpatialRelIntersects&outFields=%2A&outSR=4326&returnGeometry=true&orderByFields=OBJECTID&resultOffset=0&f=geojson>
- `ATTRIBUTE` is the Cowardin code, `WETLAND_TYPE` its plain name.
- Clipped to the bbox: 6 features read, 6 with something inside it.
