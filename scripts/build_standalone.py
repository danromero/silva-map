"""Bundle the map and terrain into one HTML file; basemap tiles remain online.

Built on demand since December 2, 2026: the local server (scripts/serve_map.py) runs this when /property-map.html is asked for
and the file is missing or older than what it's made from, and the checks that open it run it first. It writes to
review-map/standalone/, which Git ignores; until then each publish rebuilt and committed review-map/property-map.html, about
12 MB of history a publish."""
from pathlib import Path
import re, json, base64, html as markup
import property_config
CONFIG=property_config.load()
#: The desktop map's code (index.html, app.js, styles, icons) is the engine's review-map/; what the map build writes there
#: (GENERATED and the images) is the pack's, ROOT/review-map. For Dan's map both are this repository's review-map/.
ROOT=CONFIG.pack_root
SITE=ROOT/'review-map'
APP=Path(__file__).resolve().parents[1]/'review-map'
#: The pack's own files among the page's scripts. hydro.js is the water module's, so a pack without water gets none.
GENERATED={'data.js','smoothed.js','hydro.js','terrain.js','contours.js','map-style.js'}
#: What the page calls things on the pack's property (names, the stream to label). Kept by hand, and optional.
OPTIONAL={'property.js':''}
NO_WATER='window.HYDRO_DATA = {"type":"FeatureCollection","features":[]};'
if (ROOT/'data/map-current.json').exists():
    from map_versions import materialize
    materialize()
from build_web_style import build as build_web_style
build_web_style()
html=(APP/'index.html').read_text()
# The page's title and top bar carry the property's name ([property] name).
html=re.sub(r'<title>[^<]*</title>',lambda _:f'<title>{markup.escape(CONFIG.property.name)}</title>',html,count=1)
html=re.sub(r'(<span class="property-name">)[^<]*',lambda m:m[1]+markup.escape(CONFIG.property.name),html,count=1)
icon_types = {'favicon.ico': 'image/x-icon', 'favicon.svg': 'image/svg+xml',
              'apple-touch-icon.png': 'image/png'}


def embed_icon(match):
    filename = match.group(2)
    data = base64.b64encode((APP / filename).read_bytes()).decode('ascii')
    return f'{match.group(1)}data:{icon_types[filename]};base64,{data}"'


html = re.sub(r'(<link rel="(?:icon|apple-touch-icon)" href=")(favicon\.ico|favicon\.svg|apple-touch-icon\.png)"',
              embed_icon, html)
def css(m):return '<style>'+ (APP/m.group(1)).read_text()+'</style>'
html=re.sub(r'<link rel="stylesheet" href="([^"]+)">',css,html)
def script(m):
    path=m.group(1)
    if path in OPTIONAL:code=(SITE/path).read_text() if (SITE/path).exists() else OPTIONAL[path]
    elif path not in GENERATED:code=(APP/path).read_text()
    elif path=='hydro.js' and not (SITE/path).exists():code=NO_WATER
    else:code=(SITE/path).read_text()
    if path=='terrain.js':
        terrain=json.loads((ROOT/'reports/terrain-inventory.json').read_text())
        for layer in terrain['display_layers'].values():
            layer['url']='data:image/png;base64,'+base64.b64encode((SITE/layer['url']).read_bytes()).decode('ascii')
        code='window.TERRAIN = '+json.dumps(terrain)+';'
    if path=='map-style.js':
        style=json.loads(code.split('=',1)[1].strip().rstrip(';'))
        for name in ('url','dark_url'):
            style['terrain'][name]='data:image/png;base64,'+base64.b64encode((SITE/style['terrain'][name]).read_bytes()).decode('ascii')
        code='window.MAP_STYLE='+json.dumps(style)+';'
    return '<script>'+code.replace('</script','<\\/script')+'</script>'
html=re.sub(r'<script src="([^"]+)"></script>',script,html)
OUTPUT=SITE/'standalone'/'property-map.html'
OUTPUT.parent.mkdir(exist_ok=True)
temporary=OUTPUT.with_name('.property-map.html.install')
temporary.write_text(html)
temporary.replace(OUTPUT)  # Whole, so a browser or check never reads half a file.
print('Self-contained map:',OUTPUT,'bytes:',len(html.encode()))
