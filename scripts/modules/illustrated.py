"""The illustrated map: a painted candidate, published only after its geographic and layout checks."""
NAME = 'illustrated'
SUMMARY = 'A painted, illustrated map'
REQUIRES = ('trails', 'terrain')
INPUTS = ('styles/illustrated.json',)
WRAPS = ('build_illustrated_map.py', 'illustrated_*.py', 'render_illustrated_map.py')
#: Minutes long, and it needs fonts and artwork outside Git: built when asked, and published by hand after review.
ON_REQUEST = True


#: Why a pack other than this repository's own skips it: the pipeline reads this repository's own folders
#: (artwork/, data/), not a pack's. Its frame, title and labels are the property's, in data/style-overrides.json.
ELSEWHERE = "it draws only a map kept in this repository's own folders for now"


def build(ctx):
    if not ctx.in_repo:
        import modules
        raise modules.Skip(ELSEWHERE)
    ctx.script('build_illustrated_map.py')
    return 'a candidate; publish it with build_illustrated_map.py --publish once it is reviewed'
