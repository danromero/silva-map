"""Building footprints: Microsoft's national footprints (ODbL), fetched by the bbox ("microsoft"), or the pack's own file."""
from modules import _sources

NAME = 'buildings'
SUMMARY = "Building footprints from Microsoft's national set"
REQUIRES = ()
#: A `file:`, or the newest Microsoft fetch in sources/buildings/.
INPUTS = ('[sources] buildings',)
NOTE = 'nothing reads a buildings source yet: the maps draw the buildings in the map revisions'


def CREDITS(ctx):
    """ODbL asks for the credit wherever the footprints are used, so a pack reading Microsoft's gets it in `site.credits`
    without listing it in [credits] lines."""
    import fetchers
    return [fetchers.MICROSOFT_CREDIT] if ctx.cfg.sources.buildings == 'microsoft' else []


def fetch(ctx):
    """Microsoft's footprints touching the bbox, from only the quadkey tiles covering it (scripts/fetchers.py)."""
    return _sources.fetch(ctx, 'buildings')
