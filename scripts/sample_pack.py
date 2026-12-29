"""The sample property, for tests of the engine: import this before any engine module.

    import sample_pack
    import map_versions as versions      # reads the sample property, on anyone's machine

Importing it points SILVA_PROPERTY at a temporary copy of examples/sample-property, so a test runs the same in a repository with
its own map and in one without, and leaves both as they were. A test of one property's own map goes in a file named
`test_<name>_land.py` instead, which doesn't import this, reads that repository's pack, and isn't in the public repository.
"""
from __future__ import annotations

import atexit
import contextlib
import dataclasses
import json
import os
from pathlib import Path
import shutil
import tempfile
from unittest import mock

import property_config

REPO = Path(__file__).resolve().parents[1]
SOURCE = REPO / 'examples/sample-property'
_folder = tempfile.mkdtemp(prefix='sample-pack-')
atexit.register(shutil.rmtree, _folder, True)
ROOT = Path(_folder).resolve() / 'sample-property'
shutil.copytree(SOURCE, ROOT)
os.environ[property_config.ENV] = str(ROOT)

CONFIG = property_config.load()
#: Where a scratch project keeps the file its first revision is made from, as map_versions.py looks for it.
SEED = CONFIG.paths.seed


def hosted_config():
    """The sample property with a made-up [deploy], the values the Worker's own tests use (cloud/test/deploy.fixture.json)."""
    fixture = json.loads((REPO / 'cloud/test/deploy.fixture.json').read_text())
    team = fixture['access_team_domain'].removeprefix('https://').removesuffix('.cloudflareaccess.com')
    names = {field.name for field in dataclasses.fields(property_config.Deploy)}
    values = {key: tuple(value) if isinstance(value, list) else value for key, value in fixture.items() if key in names}
    return dataclasses.replace(CONFIG, deploy=property_config.Deploy(**values, access_team=team, d1_id='made-up-database'))


@contextlib.contextmanager
def hosted():
    """While modules that read this repository's own [deploy] as they load are imported, give them hosted_config()."""
    config = hosted_config()
    with mock.patch.object(property_config, 'load', lambda *_: config):
        yield config
