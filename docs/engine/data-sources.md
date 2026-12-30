# Data sources

`fetch` downloads public data for the area around your property: your boundary plus 500 m on each side. Vector sources other
than water keep a `README.md` beside the data, in `sources/<kind>/`, with the exact request, the date and the licence.

## Fetched

| Data | Source | Licence |
| --- | --- | --- |
| Terrain | USGS 3D Elevation Program, 1 m elevation, or 1/3 arc-second (about 10 m) where there is no 1 m | Public domain |
| Tree heights | USGS 3DEP lidar point clouds, from Microsoft's Planetary Computer, else from USGS | Public domain |
| Streams | USGS National Hydrography Dataset | Public domain |
| Wetlands | US Fish and Wildlife Service, National Wetlands Inventory | Public domain |
| Roads | US Census Bureau, TIGERweb | Public domain |
| Place names | USGS Geographic Names Information System | Public domain |
| Building footprints | [Microsoft Global ML Building Footprints](https://github.com/microsoft/GlobalMLBuildingFootprints) | [ODbL](https://opendatacommons.org/licenses/odbl/) |

**Wetlands and building footprints are downloaded but not drawn until you say so,** with one command each
([below](#add-your-own-layers)).

**Building footprints need credit.** When the `buildings` module is on and has footprints, "Building footprints © Microsoft,
ODbL" is added to the map package's credits. If you share a map or data that includes them, keep that credit; the ODbL also asks
that a database you make from them and share publicly stays under the ODbL.

## Lidar and 3D

You don't need lidar of your own. USGS flies it and publishes it free, and `init` and `doctor` say what covers your land. The 3D view
is in the hosted map and the iPhone app; the PDF and the single HTML file are flat.

- **The ground** is USGS's bare-earth elevation, with trees and buildings already removed. The apps read it as a grid of heights about
  5 m apart, draw it 1.5 times steeper so gentle land reads, and lay the map or an aerial photo over it.
- **The treetops** come from the lidar point cloud. With the aerial background, the hosted map lifts the photo to the height of the trees.
- **The 3D trees and buildings** are drawn. A tree stands at each lidar treetop, to the height the lidar measured, with a made-up crown. A
  building stands on each footprint in your map's own data. If you have a forest plan's stands, evergreens and hardwoods are told apart.

What you get depends on what USGS has for your land:

| USGS has | You get |
| --- | --- |
| 1 m elevation and a point cloud | Everything, 3D trees included |
| 1 m elevation only | 3D ground, contours, hillshade, slope and equipment slopes. No tree heights or 3D trees |
| 10 m elevation only, as in parts of Alaska | 3D ground, contours, hillshade and slope, with less detail. No tree heights, 3D trees or equipment slopes |
| Nothing, as outside the US | No map. There is no setting yet for terrain of your own |

## Online backgrounds

These load while someone looks at a map, and aren't saved in it.

| Background | Source | Terms |
| --- | --- | --- |
| Topographic and aerial | USGS, The National Map | Public domain |
| Aerial, on the hosted map, if you set `[basemaps] imagery = "esri"` | Esri World Imagery | [Esri's terms](https://www.esri.com/en-us/legal/terms/full-master-agreement). Check that your use is allowed |
| Aerial, in the single HTML file | Esri World Imagery, when you choose it | The same |

The iPhone app gets its weather from [Open-Meteo](https://open-meteo.com/en/terms), whose free service is for
non-commercial use. It sends your map's middle, rounded to about a kilometer, never the phone's position.

## Yours to supply

| Data | Where to get it |
| --- | --- |
| Boundary | Your county's or town's parcel map, a survey, or a line you draw |
| Trails | GPX or KML from a GPS app or watch |
| Neighboring parcels, stone walls | Your county or state GIS office. [Add them with one command](#add-your-own-layers) |
| Forest stands | A forester's plan, as GeoJSON ([stands](modules.md#the-engines-modules)) |

Ask before you publish county parcel data. Some counties limit reuse, and it can name your neighbors.

## Files from other apps

Export a file from the other app, then give it to Silva. Nothing connects to another app or syncs with one.

| You have | What to do |
| --- | --- |
| A boundary as KML, GPX or GeoJSON | `init --boundary` |
| Trails as GPX or KML, such as from onX, Gaia GPS or Garmin Connect | `init --trails`, or [import them later](getting-started.md#import-trails-later) |
| Anything else to draw, as GeoJSON, KML, KMZ, GPX, a shapefile or a GeoPackage | [`add-layer`](#add-your-own-layers) |
| A boundary or trails as KMZ | Unzip it, and use the `.kml` inside |
| A boundary as a shapefile or GeoPackage | Export it from [QGIS](https://qgis.org) as GeoJSON in EPSG:4326 |
| FIT or TCX | Export GPX instead |
| A scanned or paper map, or your own elevation file | Not supported |
| Waypoints in a GPX | `add-layer` draws them as dots. For places with names on the map, add them by hand, or as pins on the hosted map |

To take data out, use the GeoPackage, or export a route from the hosted map as GPX.

## Add your own layers

One command puts a file on the map as a layer, with its own switch under Layers on the hosted map, the iPhone app and the single HTML
file. It also prints on the PDF, and goes in the GeoPackage. Then build:

```sh
.venv/bin/python scripts/build_property.py add-layer ~/Downloads/wells.kmz --name "Old wells" --property ~/maps/my-woods
.venv/bin/python scripts/build_property.py build --property ~/maps/my-woods
```

It reads GeoJSON, KML, KMZ, GPX, a shapefile (or the `.zip` it came in) and a GeoPackage, in any coordinate system. Shapes outside
your property's area are left out, and it says how many. Add `--dry-run` first to see what it would do.

| To add | Command | How it's drawn |
| --- | --- | --- |
| Anything: fences, wells, soils | `add-layer FILE --name NAME` | In its own color. `--color "#b3541e"` picks one |
| Neighbors' parcels | `add-layer FILE --kind parcels` | As thin property lines, with no switch. Names and details are on the hosted map |
| Stone walls | `add-layer FILE --kind stone-walls` | As thin lines, with the Stone walls switch |
| Wetlands | `add-layer --kind wetlands` | In blue. With no file, it adds the ones `fetch` downloaded |
| Buildings | `add-layer --kind buildings` | As footprints, and in 3D. With no file, it adds the ones `fetch` downloaded |

- **To replace a layer,** run the command again with the same name. **To take it off,** run `remove-layer NAME`.
- **To start with its switch off,** add `--off`. The PDF then leaves it out.
- **Names** come from the file. If the command picks the wrong column, add `--field name=COLUMN`. Parcels also take `owner`, `parcel`,
  `address` and `acres`. Added shapes aren't labeled on the map, except parcels.
- **Parcels can name your neighbors,** and everyone you let into the hosted map sees them. To leave the owners out, delete that column first.
- **A copy of what it read,** cut down to the shapes that touch your area, stays in your property's `sources/` folder.

Each change is a new [numbered revision](getting-started.md#change-the-map-later), so you can go back. To save one without publishing it, add `--draft`.
For a layer that does more than draw shapes, write [a module of your own](modules.md#a-packs-own-modules).

## Accuracy

None of this is a survey. A tax parcel can be many feet from the legal line, public layers have dates, and a slope measured from
lidar says nothing about whether ground is safe to drive. Walk it first.
