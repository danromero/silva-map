#!/usr/bin/env python3
"""What the hosted-map stand-in (scripts/hosted-map/pack.cjs) needs to know about a property pack, as JSON on stdout:

    .venv/bin/python scripts/hosted_pack.py --property <dir>

`package`, `pdf_dir`, `hosted` and `zones_seed` are absolute paths in the pack (`zones_seed` is null when the pack has no
data/zones-seed.json); `deploy` is the Worker's settings from the pack's [deploy] (scripts/deploy_config.py's build()), or null
when the pack has no [deploy] or not enough of it to host, and `deploy_note` says which. The stand-in then uses the test fixture
cloud/test/deploy.fixture.json, as the Worker's own tests do, with the pack's own `center_lat` and `brand`.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deploy_config  # noqa: E402
import property_config  # noqa: E402


def describe(cfg):
    zones = cfg.path('data/zones-seed.json')
    deploy, note = None, '[deploy] map_host is not set'
    if cfg.deploy.is_set:
        try:
            deploy, note = deploy_config.build(cfg), 'the pack\'s [deploy]'
        except property_config.ConfigError as error:
            note = str(error)
    return {'pack': str(cfg.pack_root), 'name': cfg.property.name, 'package': str(cfg.path(cfg.paths.package)),
            'pdf_dir': str(cfg.path(cfg.paths.pdf_dir)), 'hosted': str(cfg.path(cfg.paths.hosted)),
            'zones_seed': str(zones) if zones.is_file() else None, 'deploy': deploy, 'deploy_note': note,
            # What the fixture can't stand in for: the zones' metres are worked out at this latitude.
            'center_lat': cfg.area.center_lat,
            'brand': {'app_name': cfg.brand.app_name, 'color': cfg.brand.color, **deploy_config.shades(cfg.brand.color),
                      'icon_svg': deploy_config.icon_svg(cfg)}}


if __name__ == '__main__':
    parser = property_config.add_argument(argparse.ArgumentParser(description=__doc__.split('\n')[0]))
    print(json.dumps(describe(property_config.from_args(parser.parse_args()))))
