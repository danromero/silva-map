"""Build a candidate illustration; publish only after geographic/layout checks.

Usage: .venv/bin/python scripts/build_illustrated_map.py
       .venv/bin/python scripts/build_illustrated_map.py --publish
"""
from pathlib import Path
import argparse
import copy
from datetime import datetime, timezone
import hashlib
import html
import importlib.metadata
import json
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

import numpy as np
from PIL import Image
from shapely.geometry import shape

from map_versions import current, load_revision, revision_dir, read, digest, write
from illustrated_model import geographic_changes, network_review, feature_type, topology_changes, visibility_hidden
from illustrated_writer import VectorWriter
from map_style_assets import OVERRIDES, merged, style_overrides
from render_illustrated_map import compile_map, PROJECT, register_fonts
import property_config

ROOT = Path(__file__).resolve().parents[1]
CONFIG = property_config.load()
#: The artwork's file names start with this.
STEM = f'{CONFIG.property.slug}-illustrated'
POINTER = ROOT / 'data/illustration-current.json'
LAYERS = {'paper','base','topo','fields','texture','property','water','structures',
          'trails','crossings','distances','labels','page'}
NS = {'s': 'http://www.w3.org/2000/svg'}


def hash_value(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def local(path):
    path = Path(path).resolve()
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def own_profile():
    """The engine's style with this property's frame, title and labels, from its data/style-overrides.json."""
    return merged(read(ROOT/'styles/illustrated.json'), style_overrides(ROOT).get('illustrated', {}))


def validate_profile(profile):
    if profile.get('schema_version') != 1:
        raise ValueError('Unsupported illustration profile schema')
    layers = profile['layers']
    if len(layers) != len(set(layers)) or set(layers) != LAYERS:
        raise ValueError('Profile must contain each supported layer exactly once')
    if layers[0] != 'paper' or layers[-1] != 'page':
        raise ValueError('Paper must be first and page furniture last')
    if not set(profile.get('hidden_layers', [])) <= LAYERS - {'paper','page'}:
        raise ValueError('Unsupported hidden layer')
    if profile['crossing']['style'] != 'open-diamond':
        raise ValueError('Unsupported crossing style')
    if not profile['layout'].get('frame_wgs84'):
        raise ValueError(f'The illustrated map needs a frame: set illustrated.layout.frame_wgs84 in {OVERRIDES}')
    w,s,e,n = profile['layout']['frame_wgs84']
    if not (-180 < w < e < 180 and -85 < s < n < 85):
        raise ValueError('Invalid geographic frame')
    if not 300 <= profile['layout']['width_px'] <= 4800:
        raise ValueError('Canvas width must be 300..4800 pixels')
    if any(not isinstance(v,(int,float)) or v <= 0 for v in profile['sizes'].values()):
        raise ValueError('Drawing sizes must be positive numbers')
    if profile['texture']['spacing_projected_m'] <= 0:
        raise ValueError('Texture spacing must be positive')
    if not 0 < profile['layout']['scale_miles'] < 100:
        raise ValueError('Invalid scale-bar distance')
    for key, value in profile['reference_files'].items():
        p = (ROOT/value).resolve()
        if not p.is_relative_to(ROOT) or not p.is_file():
            raise ValueError('Missing project reference: ' + key)


def input_manifest(revision, profile, catalog, layout):
    folder = revision_dir(revision)
    scripts = ['render_illustrated_map.py','illustrated_scene.py','illustrated_model.py',
               'illustrated_writer.py','build_illustrated_map.py','segment_distances.py','smooth_trails.py']
    sources = {local(ROOT/'scripts'/name): digest(ROOT/'scripts'/name) for name in scripts}
    refs = {path: digest(ROOT/path) for path in profile['reference_files'].values()}
    fonts = {}
    for name in ('IllustratedSerif','IllustratedSerifBold'):
        from reportlab.pdfbase import pdfmetrics
        path = Path(os.fsdecode(pdfmetrics.getFont(name).face.filename))
        fonts[path.name] = digest(path)
    dependencies = {name: importlib.metadata.version(name) for name in
                    ('numpy','scipy','Pillow','rasterio','pyproj','shapely','networkx','reportlab')}
    poppler = subprocess.run(['pdftoppm','-v'], capture_output=True, text=True, check=True)
    dependencies['pdftoppm'] = (poppler.stderr or poppler.stdout).splitlines()[0]
    return {'schema_version':1,'revision':revision,'source_manifest_sha256':digest(folder/'manifest.json'),
            'source_files':{name:digest(folder/name) for name in ('core.geojson','display.geojson')},
            'profile':profile,'catalog':catalog,'layout':layout,'renderer_files':sources,
            'reference_files':refs,'font_files':fonts,'dependencies':dependencies,
            'python_version':sys.version.split()[0]}


def artifact_checks(folder, scene, report, display):
    svg = ET.parse(folder/f'{STEM}.svg').getroot()
    expected_layers = [n for n in scene.layers if n not in scene.hidden]
    actual_layers = [g.get('data-layer') for g in svg.findall('s:g',NS)]
    if expected_layers != actual_layers:
        raise ValueError('SVG layer ordering differs from composition')
    groups = {g.get('data-feature-id'):g for g in svg.findall('.//s:g',NS)
              if g.get('data-kind') == 'trail' and g.get('data-pass') == 'ink'}
    expected = {f['id']:f for f in display['features']
                if f['properties'].get('category') == 'existing'
                and f['properties'].get('disposition') != 'exclude'
                and f['properties'].get('render_on_map') is not False
                and not visibility_hidden(f,report['hidden_feature_ids'])}
    if 'trails' in scene.hidden:
        expected = {}
    if groups.keys() != expected.keys():
        raise ValueError('Export trail coverage differs from maintained display geometry')
    import re
    west,south,east,north = report['framing_wgs84']
    x0,_ = PROJECT(west,south);x1,y1 = PROJECT(east,north)
    scale = scene.width/(x1-x0)
    for uid,f in expected.items():
        numbers = [float(n) for n in re.findall(r'-?\d+(?:\.\d+)?',groups[uid].find('s:path',NS).get('d'))]
        actual = np.array(numbers).reshape((-1,2))
        desired = np.array([((PROJECT(*c[:2])[0]-x0)*scale,
                              scene.header+(y1-PROJECT(*c[:2])[1])*scale)
                             for c in f['geometry']['coordinates']])
        if actual.shape != desired.shape or np.max(np.abs(actual-desired)) > .00051:
            raise ValueError('Export moved trail vertices: ' + uid)
    if svg.findall('.//s:circle',NS):
        raise ValueError('Waypoint dots are forbidden in this edition')
    crossing_ids = {g.get('data-feature-id') for g in svg.findall('.//s:g',NS)
                    if g.get('data-kind') == 'crossing'}
    desired_crossings = {c['id'] for c in report['crossings']} if 'crossings' not in scene.hidden else set()
    if crossing_ids != desired_crossings:
        raise ValueError('Crossing symbols differ from compiled crossing records')
    for suffix, width in (('preview',scene.width),('4x',4*scene.width)):
        with Image.open(folder/f'{STEM}-{suffix}.png') as image:
            if image.size != (width, int(scene.height*width/scene.width)):
                raise ValueError('Unexpected raster export dimensions')
    sys.path.append(str(Path(sys.base_prefix)/'lib'/f'python{sys.version_info.major}.{sys.version_info.minor}'/'site-packages'))
    from pypdf import PdfReader
    pdf = PdfReader(folder/f'{STEM}.pdf')
    if len(pdf.pages) != 1:
        raise ValueError('Illustration must be a single page')
    if any('error' == i['severity'] for i in report['network']['issues']):
        raise ValueError('Core/display network endpoints differ')
    if report['terrain_coverage'] < 1:
        raise ValueError('Terrain does not cover the selected frame')
    return {'passed':True,'trail_vertex_paths_checked':len(groups),'layers_checked':len(actual_layers),
            'raster_dimensions_checked':True,'pdf_page_count':1}


def review_issues(report, core):
    by_id = {f['id']:f for f in core['features']}
    issues = report['layout_issues'] + report['network']['issues']
    for issue in issues:
        relevant = {uid:by_id.get(uid) for uid in issue.get('feature_ids',[])}
        issue['fingerprint'] = hash_value({'issue':issue,'features':relevant})
    return issues


def review_html(folder, report):
    svg = (folder/f'{STEM}.svg').read_text()
    changes = report['changes']
    options = ''.join(f'<label><input type="checkbox" checked data-layer="{html.escape(n)}"> {html.escape(n.title())}</label>'
                      for n in report['layers'] if n not in report['hidden_layers'])
    items = ''.join('<li>'+html.escape(i['kind'].replace('_',' '))+
                    (': '+html.escape(', '.join(i.get('feature_ids',[]))) if i.get('feature_ids') else '')+'</li>'
                    for i in report['review_issues']) or '<li>No layout or network issues.</li>'
    summary = ', '.join(f'{len(v)} {k.replace("_"," ")}' for k,v in changes.items())
    page = '''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>PROPERTY_NAME map review</title><style>
body{margin:0;background:#eeeee6;color:#292b22;font:15px Georgia,serif;display:grid;grid-template-columns:280px 1fr}
aside{padding:24px;position:sticky;top:0;height:calc(100vh - 48px);overflow:auto;background:#fffef9}
h1{font-size:24px}label{display:block;margin:10px 0}main{padding:24px;max-width:1100px}svg{width:100%;height:auto;background:white}
button{font:inherit;padding:8px 12px}li{margin:8px 0;overflow-wrap:anywhere}.changed path{stroke:#b84622!important}
@media(max-width:700px){body{display:block}aside{position:static;height:auto}main{padding:8px}}
</style><aside><h1>PROPERTY_NAME map review</h1><p>REVISION</p><p>SUMMARY</p><button id="changes">Highlight changes</button>
<h2>Layers</h2>OPTIONS<h2>Review</h2><ul>ISSUES</ul></aside><main>MAP</main><script>
const changed=CHANGED;let highlight=false;
document.querySelectorAll('input[data-layer]').forEach(input=>input.addEventListener('change',()=>{
document.getElementById('layer-'+input.dataset.layer).style.display=input.checked?'':'none';
if(input.dataset.layer==='crossings'){document.querySelectorAll('[mask="url(#trail-gaps)"]').forEach(g=>g.style.mask=input.checked?'':'none')}
}));
document.getElementById('changes').addEventListener('click',()=>{highlight=!highlight;
document.querySelectorAll('[data-feature-id]').forEach(g=>g.classList.toggle('changed',highlight&&changed.includes(g.dataset.featureId)));});
</script></html>'''
    page = page.replace('PROPERTY_NAME',html.escape(CONFIG.property.name))
    page = page.replace('REVISION',html.escape(report['revision'])).replace('SUMMARY',html.escape(summary))
    page = page.replace('CHANGED',json.dumps(changes['added']+changes['geometry_changed']).replace('<','\\u003c'))
    page = page.replace('OPTIONS',options).replace('ISSUES',items).replace('MAP',svg)
    (folder/'review.html').write_text(page)


def publish_candidate(folder, report, manifest, selected_before, review_note=None):
    if report.get('hidden_layers'):
        raise ValueError('A diagnostic build with hidden layers cannot replace the approved complete edition')
    # Publication can also be called independently: verify the retained candidate.
    for filename, expected in manifest['outputs'].items():
        if digest(folder/filename) != expected:
            raise ValueError('Candidate artifact checksum mismatch: ' + filename)
    issues = report['review_issues']
    previous = read(POINTER) if POINTER.exists() else {}
    accepted = set(previous.get('accepted_issue_fingerprints',[]))
    unreviewed = [i for i in issues if i['fingerprint'] not in accepted]
    if unreviewed and not review_note:
        raise ValueError(f'{len(unreviewed)} new review items. Inspect review.html; publish with --accept-review and a review note.')
    if current() != selected_before:
        raise ValueError('Selected geographic revision changed during build; rebuild before publishing')
    revision = report['revision']
    # Geography publication remains a separate map_versions.py operation.
    if revision != selected_before['revision']:
        raise ValueError('Only the reviewed, selected geographic revision can be published as the current illustration')
    target = ROOT/'artwork'/f'illustrated-{revision}'
    target.mkdir(parents=True,exist_ok=True)
    filenames = [f'{STEM}.svg',f'{STEM}-preview.png',f'{STEM}-4x.png','scene.json','build-manifest.json','review.html']
    for filename in filenames:
        temp = target/(filename+'.tmp')
        shutil.copyfile(folder/filename,temp);temp.replace(target/filename)
    pdf = ROOT/CONFIG.paths.pdf_dir/f'{STEM}-{revision}.pdf'
    temp = pdf.with_suffix('.pdf.tmp')
    shutil.copyfile(folder/f'{STEM}.pdf',temp);temp.replace(pdf)
    canonical = copy.deepcopy(report)
    canonical['files'] = {'svg':local(target/filenames[0]),'pdf':local(pdf),
                          'png':local(target/filenames[2]),'preview':local(target/filenames[1]),
                          'review':local(target/'review.html'),'scene':local(target/'scene.json')}
    write(target/'render-validation.json',canonical)
    if current() != selected_before:
        raise ValueError('Geographic revision changed while publishing; current illustration pointer was preserved')
    write(POINTER,{'schema_version':1,'revision':revision,'build_id':report['build_id'],
                   'candidate_directory':local(folder),'manifest_sha256':digest(folder/'build-manifest.json'),
                   'profile_id':manifest['profile']['id'],'profile_version':manifest['profile']['version'],
                   'published_at':datetime.now(timezone.utc).isoformat(),
                   'accepted_issue_fingerprints':sorted({i['fingerprint'] for i in issues}),
                   'review_note':review_note or 'Checks passed; existing accepted review items unchanged.'})
    return canonical


def build(revision=None, profile_path=None, catalog_path=None, layout='print', hidden=(),
          output_dir=None, publish=False, review_note=None):
    selected_before = current()
    revision = revision or selected_before['revision']
    load_revision(revision)
    profile = read(profile_path) if profile_path else own_profile()
    # The property's own profile id ([illustrated] profile_id) names the edition, whatever the style file calls it.
    profile['id'] = CONFIG.illustrated.profile_id
    catalog = read(catalog_path or ROOT/'data/map-catalog.json')
    profile['hidden_layers'] = sorted(set(profile.get('hidden_layers',[]))|set(hidden))
    validate_profile(profile)
    if catalog.get('schema_version') != 1:
        raise ValueError('Unsupported map catalog schema')
    snapshot = revision_dir(revision)
    core,display = (read(snapshot/name) for name in ('core.geojson','display.geojson'))
    register_fonts(profile['font_family'])
    inputs = input_manifest(revision,profile,catalog,layout)
    scene,report = compile_map(core,display,profile,catalog,layout)
    build_id = revision+'-'+hash_value(inputs)[:16]
    folder = Path(output_dir or ROOT/'artwork/illustrated-builds'/build_id).resolve()
    if folder.exists():
        manifest = read(folder/'build-manifest.json')
        if manifest['inputs'] != inputs:
            raise ValueError('Output directory belongs to different inputs; choose a new directory')
        for filename, expected in manifest['outputs'].items():
            if digest(folder/filename) != expected:
                raise ValueError('Retained candidate artifact checksum mismatch: ' + filename)
        report = read(folder/'render-validation.json')
        artifact_checks(folder,scene,report,display)
        if input_manifest(revision,profile,catalog,layout) != inputs or current() != selected_before:
            raise ValueError('Build inputs changed while validating the retained candidate')
        return publish_candidate(folder,report,manifest,selected_before,review_note) if publish else report
    baseline = read(POINTER) if POINTER.exists() else {}
    baseline_revision = baseline.get('revision',revision)
    previous_core = read(revision_dir(baseline_revision)/'core.geojson')
    baseline_core = copy.deepcopy(previous_core)
    for f in baseline_core['features']:
        f['properties']['feature_type'] = feature_type(f,catalog)
    before_network = network_review(baseline_core,baseline_core)
    report['network']['issues'].extend(topology_changes(before_network,report['network']))
    report.update(revision=revision,manifest_sha256=digest(snapshot/'manifest.json'),
                  renderer_sha256=digest(ROOT/'scripts/render_illustrated_map.py'),
                  source_files=inputs['source_files'],build_id=build_id,
                  profile_sha256=hash_value(profile),catalog_sha256=hash_value(catalog),
                  layout=layout,layers=list(scene.layers),hidden_layers=sorted(scene.hidden),
                  changes=geographic_changes(previous_core,core))
    report['review_issues'] = review_issues(report,core)
    report['files'] = {kind:local(folder/name) for kind,name in {
        'svg':f'{STEM}.svg','pdf':f'{STEM}.pdf','png':f'{STEM}-4x.png','preview':f'{STEM}-preview.png',
        'scene':'scene.json','review':'review.html'}.items()}
    folder.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.illustrated-',dir=folder.parent) as stage_dir:
        stage = Path(stage_dir)
        scene.save(stage/'scene.json')
        writer = VectorWriter(scene.width,scene.height,stage/f'{STEM}.pdf',profile['palette'],profile['font_family'])
        writer.pdf.setSubject(f'Illustrated edition of immutable {revision}; precise geographic layers; owner outline unverified')
        scene.render(writer,stage/f'{STEM}.svg')
        for suffix,width in (('preview',scene.width),('4x',scene.width*4)):
            subprocess.run(['pdftoppm','-png','-singlefile','-scale-to-x',str(width),'-scale-to-y','-1',
                            str(stage/f'{STEM}.pdf'),str(stage/f'{STEM}-{suffix}')],check=True)
        report['checks'] = artifact_checks(stage,scene,report,display)
        write(stage/'render-validation.json',report)
        review_html(stage,report)
        manifest = {'schema_version':1,'build_id':build_id,'inputs':inputs,
                    'profile':profile,'catalog':catalog,
                    'outputs':{p.name:digest(p) for p in sorted(stage.iterdir()) if p.is_file()}}
        write(stage/'build-manifest.json',manifest)
        # Detect concurrent reference, renderer, font, or geography changes.
        if input_manifest(revision,profile,catalog,layout) != inputs or current() != selected_before:
            raise ValueError('Build inputs changed while rendering; retry with stable inputs')
        if folder.exists():
            old = read(folder/'build-manifest.json')
            if old != manifest:
                raise ValueError('Existing candidate differs; choose a new output directory rather than overwriting it')
        else:
            stage.rename(folder)
    if publish:
        report = publish_candidate(folder,report,manifest,selected_before,review_note)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--revision')
    parser.add_argument('--profile',type=Path)
    parser.add_argument('--catalog',type=Path)
    parser.add_argument('--layout',default='print')
    parser.add_argument('--hide-layer',action='append',default=[])
    parser.add_argument('--output-dir',type=Path)
    parser.add_argument('--publish',action='store_true')
    parser.add_argument('--accept-review',metavar='NOTE')
    args = parser.parse_args()
    report = build(args.revision,args.profile,args.catalog,args.layout,args.hide_layer,
                   args.output_dir,args.publish,args.accept_review)
    print(json.dumps({k:report[k] for k in ('revision','build_id','trail_count','checks','files')},indent=2))
    print(f"{len(report['review_issues'])} review items; " + ('published.' if args.publish else 'candidate only.'))


if __name__ == '__main__':
    main()
