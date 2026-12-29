#!/usr/bin/env python3
"""Write cloud/deploy.generated.json, the hosted map's settings, from the pack's property.toml: its [deploy] hosts, Access
team, database and bucket names and editors, its [brand], and the [ios] URL scheme the Connect page sends a phone back to.

    .venv/bin/python scripts/deploy_config.py                      # this repository's pack, into cloud/deploy.generated.json
    .venv/bin/python scripts/deploy_config.py --property <dir> --out <file>

cloud/cloudflare.config.ts and the Worker's build (cloud/vite.config.ts) read the file, and stop, naming this script, when it's
missing, so a Worker is never built with someone else's hosts or nobody's editors. Every path that builds or deploys the Worker
runs this first: scripts/cloud_deploy.py, scripts/map_edit_worker.py before it queries D1 (so the map publisher's publish and
nightly runs on GitHub too, since every cf command loads that config), scripts/parity_snapshot.py and, for
`npm run dev` or `cf build` by hand, whoever runs them. The tests read cloud/test/deploy.fixture.json instead.

The file is generated and gitignored; never edit it. Its values are identifiers, not secrets. Plan: plans/open-source-plan.md,
step 12.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import property_config  # noqa: E402

OUT = property_config.REPO_ROOT / 'cloud/deploy.generated.json'
FORMAT = 1
#: The engine's own brand colour and the two shades its pages pair with it: the Connect page's button in dark mode and the
#: shaded half of the landing page's middle fir. Another colour gets shades worked out from it.
DEFAULT_COLOR = '#004225'
DEFAULT_SHADES = {'dark': '#1f6b47', 'shade': '#00301B'}
#: Needed before a Worker can be built at all: without them it can't be reached or can't check who is signing in.
REQUIRED = ('worker', 'd1_name', 'r2_bucket', 'map_host', 'access_team', 'access_aud')


def _mix(color, toward, amount):
    """`color` moved `amount` (0 to 1) of the way to `toward`, both "#rrggbb"."""
    a = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(toward[i:i + 2], 16) for i in (1, 3, 5)]
    return '#' + ''.join(f'{round(x + (y - x) * amount):02x}' for x, y in zip(a, b))


def shades(color):
    color = color.lower()
    if color == DEFAULT_COLOR:
        return dict(DEFAULT_SHADES)
    return {'dark': _mix(color, '#ffffff', 0.15), 'shade': _mix(color, '#000000', 0.25)}


def switch_dark(color):
    """A phone switch that's on in dark mode: the brand's colour, lifted to read as on against a dark list."""
    return '#2e7d4f' if color.lower() == DEFAULT_COLOR else _mix(color, '#ffffff', 0.25)


def icon_svg(cfg):
    """The pack's own mark as SVG text, or None for the engine's firs."""
    if not cfg.brand.icon:
        return None
    path = cfg.path(cfg.brand.icon)
    if not path.is_file():
        raise property_config.ConfigError(f'{cfg.file}: [brand] icon names {cfg.brand.icon!r}, and {path} does not exist.')
    text = path.read_text().strip()
    if not re.match(r'(<\?xml[^>]*>\s*)?<svg[\s>]', text):
        raise property_config.ConfigError(f'{cfg.file}: [brand] icon must be an SVG file; {path} does not start with <svg>.')
    return re.sub(r'^<\?xml[^>]*>\s*', '', text)


def build(cfg):
    """The settings the Worker and its build read, as a dict."""
    deploy = cfg.deploy
    missing = [key for key in REQUIRED if not getattr(deploy, key)]
    if missing:
        raise property_config.ConfigError(
            f'{cfg.file}: the hosted map needs [deploy] {", ".join(missing)}. See docs/engine/property-config.md.')
    team = deploy.access_team
    retired = deploy.access_retired_issuer
    return {
        'format': FORMAT,
        'worker': deploy.worker,
        'd1_name': deploy.d1_name,
        'r2_bucket': deploy.r2_bucket,
        'home_host': deploy.home_host,
        'map_host': deploy.map_host,
        'check_host': deploy.check_host,
        'access_team_domain': f'https://{team}.cloudflareaccess.com',
        'access_aud': deploy.access_aud,
        'access_retired_issuers': [f'https://{retired}.cloudflareaccess.com'] if retired else [],
        'access_retired_until': deploy.access_retired_until if retired else '',
        'editors': [email.strip().lower() for email in deploy.editors],
        'github_repo': deploy.github_repo,
        'user_agent': deploy.user_agent,
        'connect_scheme': cfg.ios.url_scheme,
        'center_lat': cfg.area.center_lat,
        'brand': {'app_name': cfg.brand.app_name, 'color': cfg.brand.color, **shades(cfg.brand.color),
                  'icon_svg': icon_svg(cfg)},
    }


def write(cfg, out=OUT):
    """Writes the file, and returns its path."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(build(cfg), indent='\t') + '\n')
    return out


def main(argv=None):
    parser = property_config.add_argument(argparse.ArgumentParser(description=__doc__.split('\n\n')[0]))
    parser.add_argument('--out', type=Path, default=OUT, help=f'Where to write it. Default: {OUT.relative_to(property_config.REPO_ROOT)}')
    args = parser.parse_args(argv)
    try:
        cfg = property_config.from_args(args)
        path = write(cfg, args.out)
    except property_config.ConfigError as error:
        raise SystemExit(f'deploy_config: {error}') from None
    print(f'Wrote {path} for {cfg.deploy.map_host}.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
