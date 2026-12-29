"""The desktop map as one HTML file, with its terrain inside: no server needed (basemap tiles load online)."""
NAME = 'standalone'
SUMMARY = 'The desktop map as one offline HTML file'
REQUIRES = ('trails', 'terrain')
AFTER = ('gpkg',)
INPUTS = ('data/map-current.json',)
WRAPS = ('build_standalone.py',)


def build(ctx):
    ctx.script('build_standalone.py')
    return 'review-map/standalone/'
