# Set up Silva: for agents

You're helping someone make a map of their own land with [Silva](https://github.com/danromero/silva-map). This file is the whole job, in
order: what to ask, what to run, and how to tell that each step worked. The same steps, written for people, are in
[getting started](https://github.com/danromero/silva-map/blob/main/docs/engine/getting-started.md).

## Rules

- **Their boundary is private.** Keep it, and everything built from it, on their computer. Don't put it, their address or coordinates in an
  issue, a commit to a public repository, a search or a web request. Silva itself asks public map services, such as USGS, for data
  covering a rectangle around the land.
- **Don't make up land.** If you have no boundary file, stop and ask for one. Never guess coordinates.
- **Go in order.** Go on only when a step's check passes. If it doesn't, see [If a step fails](#if-a-step-fails).
- **Ask before** installing system software, creating an account, spending money or putting anything online.
- Don't edit files under `build/`, `reports/` or `data/map-versions/`. They're made by the commands.

## 1. Ask first

Ask all of this in one message, then show a numbered plan with only the steps that apply, and wait for their OK.

1. **Where is your boundary file?** KML, GPX or GeoJSON. If they have none: many counties let you download a parcel from their online
   map, or they can draw it in Google Earth and save it as KML. A KMZ is a zip with the KML inside. A shapefile needs converting to GeoJSON in
   EPSG:4326 first.
2. **What should the map be called?** Such as "My Woods".
3. **Do you have trails?** GPX or KML files. Optional, and they can be added later.
4. **What do you want?**
   - **Map files:** a PDF, a map in one HTML file and a GeoPackage. No accounts. This is steps 2 to 6.
   - **A private online map too:** needs their own Cloudflare account and a domain. Do step 7 as well.
   - **The iPhone and iPad app too:** needs the online map, a Mac with Xcode and an Apple Developer account. Do steps 7 and 8 as well.

The land must be in the United States. If it isn't, say that Silva doesn't work there yet, and stop.

**If they want the online map or the app,** their property has to live in a private copy of the repository. Follow
[where your property goes](https://github.com/danromero/silva-map/blob/main/docs/engine/hosting.md#where-your-property-goes) in place of
the clone in step 2 and all of step 4, and leave out `--property <pack>` from then on.

## 2. Install

Needs macOS or Linux (on Windows, WSL), Git, Python 3.12 or newer (3.13 is what's tested), about 2 GB of free disk and an internet connection.

**Check the Python version first,** with `python3 --version`. If it's older than 3.12, as on many Macs, look for a newer one, such as
`python3.13`, and use that name in the `venv` command below. If there is none, ask before you install it.

```sh
git clone https://github.com/danromero/silva-map.git
cd silva-map
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

**Check:** `.venv/bin/python scripts/build_property.py --help` lists `init`, `doctor`, `fetch` and `build`.

Run every later command from this folder, with `.venv/bin/python`.

## 3. Build the sample

This proves that the computer is ready before you use their land. Allow 10 minutes for each command.

```sh
.venv/bin/python scripts/build_property.py fetch --property examples/sample-property
.venv/bin/python scripts/build_property.py build --property examples/sample-property
```

**Check:** both exit with 0, and `examples/sample-property/build/pdf/sample-property-trail-map.pdf` exists. The output is long. Modules
listed as `skipped` or `off` are normal.

## 4. Start their property

`<pack>` is a new folder for their property, outside this repository, such as `~/maps/my-woods`. Leave out `--trails` if there are none.

```sh
.venv/bin/python scripts/build_property.py init <pack> --name "<name>" --boundary <boundary file> --trails <trail files>
```

**Check:** it exits with 0, and `<pack>/property.toml` exists. It prints which USGS terrain and lidar cover the land. Tell them if there's no 1 m
lidar: the map still builds from coarser terrain, without tree heights or equipment slopes.

Run `init` once only. It refuses a folder that already has a `property.toml`.

## 5. Fetch and build

```sh
.venv/bin/python scripts/build_property.py fetch --property <pack>
.venv/bin/python scripts/build_property.py build --property <pack>
```

The first `fetch` downloads the lidar point cloud, which can take far longer than the sample and use more disk. Run it in the background with no
short time limit, and tell them it's running. Both commands are safe to run again: what's already downloaded is kept.

**Check:** both exit with 0, and these exist. The PDF's name comes from `slug` in `property.toml`, or from the map's name.

| File in `<pack>` | What it is |
| --- | --- |
| `build/pdf/<slug>-trail-map.pdf` | The trail map, to print |
| `review-map/standalone/property-map.html` | The map in one file, for any browser |
| `build/property.gpkg` | The GeoPackage, for QGIS |

## 6. Look, then report

1. Open the PDF or the HTML file and look at it. The boundary should be the shape they gave you, on the right land, with any trails inside or near it.
2. Run `.venv/bin/python scripts/build_property.py doctor --property <pack>`. It lists every feature as on or off, with the reason.
3. Tell them where the three files are, which features are off and why, and what you couldn't check. Wetlands and buildings are downloaded
   but not drawn until you add them as layers, so offer that.

To add parcels, wetlands, buildings, fences or any other file as a layer later, use
[`add-layer`](https://github.com/danromero/silva-map/blob/main/docs/engine/data-sources.md#add-your-own-layers).

## 7. The online map, if they want it

Follow [hosting](https://github.com/danromero/silva-map/blob/main/docs/engine/hosting.md) from top to bottom.

- **Only they can do this:** create the Cloudflare account, add a payment card if Cloudflare asks, put a domain on it, and sign in when
  `cf auth login` opens a browser. Give them one step at a time, and wait.
- **Protect the address before you deploy.** The Cloudflare Access steps come first, so the map is never public.
- **Check:** in a private browser window, the map's address shows Cloudflare's sign-in page. If the map opens without signing in, take it down at
  once, as the guide says, and tell them.

## 8. The iPhone and iPad app, if they want it

Follow [the app guide](https://github.com/danromero/silva-map/blob/main/docs/engine/iphone.md), after step 7, on a Mac.

- **Only they can do this:** join the Apple Developer Program, sign in to Xcode, turn on Developer Mode, and unlock and trust the phone.
- **Check:** the app opens on the phone, they can sign in, and their map appears.

## If a step fails

Read the last lines of the output: the error is there, and the command exits with 1.

| What you see | What to do |
| --- | --- |
| `asking again`, HTTP 504 or a timeout | USGS is busy. Run the same command again, up to 3 times, a few minutes apart |
| `no 1 m lidar here` | Not an error. The map uses 10 m terrain |
| `crosses itself or has no area` | The boundary isn't a clean closed shape. Ask them to fix it in Google Earth or QGIS. Don't redraw it yourself |
| `already has a property.toml` | The property is already started. Go on to step 5, or use another folder |
| `pip` tries to compile `fiona` and fails | Use Python 3.13 on a Mac or x86 Linux. ARM Linux needs GDAL installed first |
| The lidar download is too big or slow | Turn it off, as [getting started](https://github.com/danromero/silva-map/blob/main/docs/engine/getting-started.md#4-fetch-and-build) shows. The map then has no tree heights or 3D trees |

If it still fails, stop. Tell them the command, the last lines of output and what you tried. They can
[open an issue](https://github.com/danromero/silva-map/issues), without their boundary, address or coordinates in it.
