# USFWS National Wetlands Inventory

Fetched by `scripts/fetchers.py` (`nwi`) for this pack's `[area] bbox`. Coordinates are WGS84 (EPSG:4326). The map reads the newest file here. Delete it to fetch again.

## 2026-12-28.geojson

- Source: [USFWS National Wetlands Inventory](https://fwspublicservices.wim.usgs.gov/wetlandsmapservice/rest/services/Wetlands/MapServer/0)
- Retrieved: December 28, 2026
- Bbox (west, south, east, north, EPSG:4326): -79.602,38.6937,-79.5765,38.7133
- Features: 38
- Licence: Public domain: a work of the U.S. Government.
- Queries:
  - Wetlands (layer 0): 38
    - <https://fwspublicservices.wim.usgs.gov/wetlandsmapservice/rest/services/Wetlands/MapServer/0/query?where=1%3D1&geometry=-79.602%2C38.6937%2C-79.5765%2C38.7133&geometryType=esriGeometryEnvelope&inSR=4326&spatialRel=esriSpatialRelIntersects&outFields=%2A&outSR=4326&returnGeometry=true&orderByFields=OBJECTID&resultOffset=0&f=geojson>
- `ATTRIBUTE` is the Cowardin code, `WETLAND_TYPE` its plain name.
- Clipped to the bbox: 38 features read, 38 with something inside it.
