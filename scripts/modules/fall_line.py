"""The fall line: one straight line from the highest ground on the owner's land to the lowest."""
NAME = 'fall_line'
SUMMARY = "A line from the owner's highest ground to the lowest"
REQUIRES = ('terrain', 'boundary')
INPUTS = ('[terrain] dem_file',)
WRAPS = ('fall_line.py',)
NOTE = 'drawn by package (fall_line.fall_line); nothing of its own to build'
PACKAGE_FILES = ('fall_line.geojson',)
#: The style's source for the file, left out with its layers when the module is off.
STYLE_SOURCES = ('fall_line',)
SWITCHES = [
    {'key': 'fallLine', 'title': 'Fall line', 'group': 'Plans', 'layers': ['fall-line-halo', 'fall-line', 'fall-line-ends'], 'on': False, 'order': 50},
]
