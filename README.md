# Silva

Make a detailed map of your own land in the United States. Give Silva a file with your property boundary and it builds, from
public USGS lidar and other public data:

- a trail map PDF to print
- a map in one HTML file, which opens in a browser with no server
- a GeoPackage for QGIS and other GIS software
- a map package for the hosted map and the iPhone and iPad app, if you want them

The PDF, the HTML file and the GeoPackage need no accounts. The hosted map runs on your own Cloudflare account, and you
build the phone app with your own Apple Developer account. There is no Silva service: you run your own copy, and your map stays yours.

You don't need your own lidar. Silva finds what USGS has published for your land and downloads it.

## Set it up with an agent

An agent that can run commands on your computer, such as Claude Code, can take you through it. Copy this prompt:

```text
Help me set up Silva to make a map of my land. Read this file and follow it:
https://raw.githubusercontent.com/danromero/silva-map/main/docs/engine/agent-setup.md
First ask me the questions it lists. Then show me a numbered plan for my setup, and wait for my OK before you run anything.
Keep my property's location private.
```

The file it reads is [set up Silva: for agents](docs/engine/agent-setup.md). To do it yourself, start with the sample.

## Build the sample

You need macOS or Linux, Git, Python 3.12 or newer (3.13 is what we test) and an internet connection.

```sh
git clone https://github.com/danromero/silva-map.git
cd silva-map
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/build_property.py fetch --property examples/sample-property
.venv/bin/python scripts/build_property.py build --property examples/sample-property
```

The PDF is `examples/sample-property/build/pdf/sample-property-trail-map.pdf`. The sample is a made-up property on public
land in the Mark Twain National Forest, Missouri.

**To see everything,** run the [demo property](examples/demo-property/README.md): a made-up 300 acres with a lake, trails, zones, 3D
trees, tasks and hikes, on a hosted map that runs on your own computer with no account.

**To map your own land,** follow [getting started](docs/engine/getting-started.md).

## Guides

| Guide | What it covers |
| --- | --- |
| [Getting started](docs/engine/getting-started.md) | From a boundary file to your own PDF and HTML map |
| [Settings](docs/engine/property-config.md) | Every key in `property.toml` |
| [Modules](docs/engine/modules.md) | What each feature needs, and how to turn it on or off or write your own |
| [Data sources](docs/engine/data-sources.md) | Where the data comes from, how 3D works, files from other apps, and adding layers |
| [Hosting](docs/engine/hosting.md) | The private online map on Cloudflare: how sign-in works, costs and setup |
| [iPhone and iPad](docs/engine/iphone.md) | Building the app |

## Limits

- **US only.** The terrain, water, wetland and road sources cover only the United States.
- **Some places have no 1 m lidar.** The map still builds there from coarser terrain, without tree heights and equipment slopes.
- **It isn't a survey.** Boundaries and trails are only as accurate as the files you supply.

## License

[MIT](LICENSE) for the code. Map data keeps its own terms: see [data sources](docs/engine/data-sources.md). Leaflet, in
`review-map/vendor/`, has [its own license](review-map/vendor/LEAFLET-LICENSE).
