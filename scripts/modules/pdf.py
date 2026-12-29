"""The print PDF of the trail map, the hosted map's sheets, and the maintenance zone sheets."""
NAME = 'pdf'
SUMMARY = 'Print PDFs: the trail map and zone sheets'
REQUIRES = ('boundary', 'trails', 'terrain')
#: In the order the parity check runs them: after the package.
AFTER = ('package',)
INPUTS = ('data/map-current.json',)
WRAPS = ('export_pdf.py', 'build_zone_sheets.py')


def build(ctx):
    ctx.script('export_pdf.py')
    ctx.script('build_zone_sheets.py')
    return f'the trail map, and zone sheets if there are zones, in {ctx.cfg.paths.pdf_dir}'
