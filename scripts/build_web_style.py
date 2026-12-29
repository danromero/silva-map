"""Build the full browser app's illustrated presentation from shared styles."""
from pathlib import Path
import json
import hashlib
from map_style_assets import OVERRIDES,load_styles,write_terrain
import property_config

#: The styles are the engine's; the map data, the desktop map's generated files and the report are the pack's.
ENGINE=Path(__file__).resolve().parents[1]
CFG=property_config.load()
ROOT=CFG.pack_root
# The widest desktop windows can show a little past the DEM crop, so its edge fades before it ends.
WEB_TERRAIN={'edge_blend_px':200,'edge_blend_smooth':True}


def build():
    shared,mobile,style=load_styles(ENGINE,CFG)
    site=ROOT/'review-map'
    site.mkdir(parents=True,exist_ok=True)
    (ROOT/'reports').mkdir(parents=True,exist_ok=True)
    coverage=write_terrain(ROOT,site,shared,{**mobile,'terrain':{**mobile['terrain'],**WEB_TERRAIN}},style)
    style['terrain'].update(WEB_TERRAIN)
    style['catalog']=json.loads((ROOT/'data/map-catalog.json').read_text())
    (site/'map-style.js').write_text('window.MAP_STYLE='+json.dumps(style,separators=(',',':'))+';\n')
    sources=[mobile['inherits'],'styles/mobile-map.json','data/map-catalog.json',shared['reference_files']['terrain'],
             *([OVERRIDES] if (ROOT/OVERRIDES).exists() else [])]
    report={'schema_version':1,'default_background':'illustrated','fallback_background':'woodland',
            'source_files':{name:hashlib.sha256(((ENGINE if name.startswith('styles/') else ROOT)/name).read_bytes()).hexdigest() for name in sources},
            'terrain_coverage_fraction':coverage,
            'assets':{name:hashlib.sha256((site/name).read_bytes()).hexdigest() for name in ['map-style.js','woodland.png','woodland-dark.png']}}
    (ROOT/'reports/web-map-style.json').write_text(json.dumps(report,indent=2)+'\n')
    print('Shared illustrated browser style and day/night terrain rebuilt.')
    return report


if __name__=='__main__':build()
