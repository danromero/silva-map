#!/usr/bin/env python3
"""Makes one edit from the local map (scripts/run_local_map.cjs) in the property pack SILVA_PROPERTY names, as a new map revision,
and prints that revision last. The publisher's own functions (scripts/map_edit_worker.py), without its clone, commit or deploy.

    SILVA_PROPERTY=<dir> .venv/bin/python scripts/local_map_edit.py remove '{"feature_ids": ["north-shore"]}'
"""
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))


def main(argv):
    if len(argv) != 2:
        raise SystemExit(__doc__)
    if not os.environ.get('SILVA_PROPERTY') or Path(os.environ['SILVA_PROPERTY']).resolve() == ROOT:
        raise SystemExit("SILVA_PROPERTY has to name a property in a folder of its own, not this repository's.")
    import map_edit_worker
    print(map_edit_worker.apply_edit(argv[0], json.loads(argv[1])))


if __name__ == '__main__':
    main(sys.argv[1:])
