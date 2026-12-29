# Contributing

Issues are welcome, especially from places where the build fails or the map looks wrong. Pull requests are reviewed when
Dan can get to them, so open an issue before a large one.

## How this repository is made

It's a mirror. The engine is developed in a private repository beside the owner's own map, and each change is exported here. An
accepted pull request is applied there with your authorship and comes back in the next export, so it's closed rather than
merged.

## Reporting a problem

**Don't post your boundary, coordinates or address,** in text, in files or in a screenshot. Include:

- the command and its full output, with private paths and place names removed
- your state and county, if you're happy to share them
- the output of `build_property.py doctor`, without its `area` line, which gives your land's coordinates

If you can, reproduce it on `examples/sample-property`.

## Making a change

1. Set up as the [README](README.md#build-the-sample) says. For the hosted map's code, also run `npm ci` in `cloud/`, with
   Node 22.18 or newer.
2. Keep it general. A value about one property belongs in `property.toml`, not in code.
3. Run the checks:

   ```sh
   .venv/bin/python scripts/run_checks.py public
   npm test --prefix cloud
   ```

4. Use only made-up or public-land data in tests. A test about your own land goes in a file whose name ends in `_land` (`test_x_land.py`,
   `x.land.test.ts`, `XLandTests.swift`): your repository runs it, and it stays out of a pull request here.

By contributing you agree that your work is under the [MIT license](LICENSE).
