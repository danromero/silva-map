# Silva

An engine that builds maps of a US property from its boundary and public data. People start at [README.md](README.md).

**Setting Silva up for someone, to map their land?** Follow
[docs/engine/agent-setup.md](docs/engine/agent-setup.md). It says what to ask, what to run and how to check each step. The rest of
this file is for changing the engine.

## Layout

| Path | What |
| --- | --- |
| `scripts/build_property.py` | The one command: `init`, `doctor`, `fetch`, `build`, `add-layer`, `remove-layer` |
| `scripts/modules/` | One file per feature ([the contract](docs/engine/modules.md#the-contract)) |
| `scripts/property_config.py` | Reads `property.toml` ([every key](docs/engine/property-config.md)) |
| `examples/sample-property/` | A made-up property on public land. Try changes here |
| `examples/demo-property/` | A bigger one with every feature on, and `scripts/run_local_map.cjs` to click through it |
| `styles/` | Colors, type and map styles, shared by every output |
| `review-map/` | The desktop map's code, which becomes the single HTML file |
| `cloud/` | The hosted map: a Cloudflare Worker and its page ([hosting](docs/engine/hosting.md)) |
| `ios/` | The iPhone and iPad app ([building it](docs/engine/iphone.md)) |

A property is a folder, called a pack, with a `property.toml`, `sources/`, `data/` and built output. Pass it as `--property
<folder>` or `SILVA_PROPERTY`; without either, scripts use the repository root.

## Commands

- **Set up:** `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`; for `cloud/`, `npm ci --prefix cloud`
- **Build the sample:** `.venv/bin/python scripts/build_property.py fetch --property examples/sample-property`, then `build`
- **One test file:** `.venv/bin/python scripts/test_modules.py`
- **Checks:** `.venv/bin/python scripts/run_checks.py public` and `npm test --prefix cloud`

## Rules

- Keep the engine general. Names, places, IDs and coordinates of a real property go in its `property.toml`, never in code or tests.
- Never edit built files (`build/`, `reports/`, `data/map-versions/`). Change the source or the script and build again.
- A revision in `data/map-versions/` never changes once saved. `scripts/map_versions.py save` makes a new one.
- Read engine files from the repository, and read and write everything else in the pack.
- A test about one property's own land is named `test_*_land.py`, `*.land.test.ts` or `*LandTests.swift`, and never comes here.
- Never commit tokens or signing files. A property's location is private: don't put someone's in an issue or a test.
- Comments and guides elsewhere may mention files such as `plans/` and `reports/` that belong to the private repository this one
  is exported from. They aren't missing.
