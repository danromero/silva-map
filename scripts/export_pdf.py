"""Export the selected map revision as a print-ready, vector portrait PDF."""
from pathlib import Path
import sys
import math
import json
from datetime import datetime
try:
    import reportlab
except ImportError:
    # Use the configured bundled runtime libraries alongside project GIS packages.
    sys.path.append(str(Path(sys.base_prefix)/'lib'/f'python{sys.version_info.major}.{sys.version_info.minor}'/'site-packages'))
from reportlab.pdfgen import canvas
from reportlab.lib.colors import HexColor, Color, white
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth
from PIL import Image
from shapely import force_2d
from shapely.geometry import shape, box, Point
from shapely.ops import transform, unary_union
from shapely.prepared import prep
from pyproj import Transformer
from map_versions import current, load_revision, revision_dir, read
from zone_layer import SNAPSHOT as ZONES, locked_divisions, name_spot, snapshot
from owner_outline import property_outlines
from drawn_kinds import refuse_unhandled
from smooth_trails import water_features
import map_layers
import property_config

CONFIG=property_config.load()
#: The pack: every file this reads and writes is in it.
ROOT=CONFIG.pack_root
NAME=CONFIG.property.name
PDF_DIR=ROOT/CONFIG.paths.pdf_dir
OUTPUT=PDF_DIR/f'{CONFIG.property.slug}-trail-map.pdf'
REPORT=ROOT/'reports/pdf-map-export.json'
SHEETS=PDF_DIR/'hosted-sheets.pdf'
SHEETS_INDEX=PDF_DIR/'hosted-sheets.json'
TMP=ROOT/'tmp/pdfs'
PROJECT=Transformer.from_crs(4326,3857,always_xy=True).transform
INK=HexColor('#242824');SECONDARY=HexColor('#616661')
TRAIL=HexColor('#96513b');MEADOW=HexColor('#3f7149');WATER=HexColor('#326e98')
PARCEL=HexColor('#818881')
STONE=HexColor('#c2c7c0');REFERENCE_TRAIL=HexColor('#923f36')
ZONE_LINE=Color(.14,.16,.14,alpha=.75)
# What --hide can leave out. Trails always print. review-map/pdf.html offers these same names.
LAYERS=('distances','names','zones','crossings','meadows','fields','buildings','water','walls','parcels','neighbors','terrain','contours','key','scale','notes')
PLACE_LAYERS={'destination area':'meadows','neighbor field':'fields','structure':'buildings'}
# The boulder mark in 26-unit icon space, y down, the same points cloud/src/client/main.ts and the phone draw.
ROCK_OUTLINE=[(2.4,18.6),(2.8,14.6),(5,10.8),(8.2,7.6),(12.4,5.8),(15.6,6.8),(17.4,9.4),(20.6,10.6),(22.9,14.2),(23.4,18.6)]
#: Places drawn with the boulder mark by name, besides those whose `marker_style` is `rock`.
ROCK_MARKERS=frozenset(CONFIG.features.rock_markers)
#: Where a place's label is tried first, by name ([features] label_directions); a feature's own label_direction wins.
LABEL_DIRECTIONS=dict(CONFIG.features.label_directions)
ROCK_CRACKS=[[(12.4,5.8),(13.2,10.6),(12,14.2),(12.8,18.6)],[(13.2,10.6),(17.4,9.4)]]
# The hosted map can't run this script, so each piece becomes a page of one PDF, and the browser stacks the pages a choice needs.
# In drawing order, each with the layers that have to be on for it to show.
SHEET_PARTS=[('title',[]),('terrain',['terrain']),('contours',['contours']),('meadows-area',['meadows']),('fields-area',['fields']),
             ('buildings-area',['buildings']),('water',['water']),('walls-lines',['walls']),('zones-lines',['zones']),('trails',[]),
             ('parcels',['parcels']),('neighbors',['neighbors']),('crossings-marks',['crossings']),('place-marks',['meadows']),('labels-distances',['distances']),
             ('labels-meadows',['names','meadows']),('labels-fields',['names','fields']),('labels-buildings',['names','buildings']),
             ('labels-crossings',['names','crossings']),('zone-names',['zones']),*[(f'zone-names-extra-{group}',['zones']) for group in ('meadows','fields','buildings','crossings')],
             ('scale',['scale'])]
ADDED_PART='added-layers'
# The key and notes reword themselves, so they're drawn once per combination of the layers they mention.
KEY_LAYERS=('meadows','water','parcels','neighbors','walls','zones')
NOTE_LAYERS=('distances','parcels')
# The kinds of feature draw() prints. Crossings and landmarks print as marks at their points.
DRAWS=('trail','meadow','neighbor_field','structure','boundary','crossing','landmark',
       'reference:site','reference:stone-walls',*(f'reference:{layer}' for layer in CONFIG.features.reference_trails))
# Kinds the map marks to draw that the print leaves out, and why. Any other kind stops the export. See drawn_kinds.py.
LEAVES_OUT={
    'potential':'The print shows maintained trails. Potential trails are a switch on the hosted map and the phone.',
    'reference:forest':'Forest stands on the PDF is a lower item in the maps handoff.',
    'reference:wetlands':'Wetlands put in a revision by hand are not printed. build_property.py add-layer --kind wetlands adds them so they are.',
}


def printed_layers(features):
    """The layers added from files (map_layers.py) that print: those whose switch starts on."""
    return [layer for layer in map_layers.added(features) if layer.on]


def sheet_parts(layers):
    """SHEET_PARTS, with a page for the added layers under the trails when there are any."""
    at=[part for part,_ in SHEET_PARTS].index('walls-lines')
    return [*SHEET_PARTS[:at],*([(ADDED_PART,[])] if layers else []),*SHEET_PARTS[at:]]


def rings(g):
    if g.geom_type=='Polygon':return [g.exterior,*g.interiors]
    if g.geom_type in ('LineString','LinearRing'):return [g]
    return [line for part in getattr(g,'geoms',[]) for line in rings(part)]


def new_canvas(path,revision):
    path.parent.mkdir(parents=True,exist_ok=True);TMP.mkdir(parents=True,exist_ok=True)
    c=canvas.Canvas(str(path),pagesize=(612.,792.),pageCompression=1)
    c.setTitle(f'{NAME} - Trail Map')
    c.setAuthor(NAME)
    c.setSubject(f'Maintained trail map, meadow areas and property boundaries; {revision}')
    return c


def write_sheets(revision,path=SHEETS,index=SHEETS_INDEX):
    c=new_canvas(path,revision);pages=[]
    parts=sheet_parts(printed_layers(read(revision_dir(revision)/'display.geojson')['features']))
    for number,(part,needs) in enumerate(parts):
        draw(c,revision,set(),{part});c.showPage();pages.append({'part':part,'page':number,'needs':needs})
    def combinations(part,layers):
        for mask in range(2**len(layers)):
            draw(c,revision,{layer for bit,layer in enumerate(layers) if mask>>bit&1},{part});c.showPage()
    combinations('key',KEY_LAYERS);combinations('notes',NOTE_LAYERS)
    c.save()
    first_key=len(parts)
    # A zone named like a printed place only needs its own name once that place's name is gone.
    for page in pages:
        if page['part'].startswith('zone-names-extra-'):page['unless']=['names',page['part'].rsplit('-',1)[1]]
    index.write_text(json.dumps({'revision':revision,'size':[612,792],'pages':pages,
                                 'key':{'first':first_key,'layers':KEY_LAYERS},
                                 'notes':{'first':first_key+2**len(KEY_LAYERS),'layers':NOTE_LAYERS}},indent=1))


def main():
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--revision')
    parser.add_argument('--output',type=Path,default=OUTPUT)
    parser.add_argument('--report',type=Path,default=REPORT)
    parser.add_argument('--hide',default='',help='comma-separated layers to leave out: '+','.join(LAYERS))
    args=parser.parse_args()
    hide=set(filter(None,args.hide.split(',')))
    if hide-set(LAYERS):parser.error('unknown layers: '+','.join(sorted(hide-set(LAYERS))))
    # A partial map must never stand in for the maintained PDF that the app serves and Git tracks.
    if hide and (args.output==OUTPUT or args.report==REPORT):parser.error('--hide needs its own --output and --report')
    selected=current();revision=args.revision or selected['revision'];load_revision(revision)
    features=read(revision_dir(revision)/'display.geojson')['features']
    refuse_unhandled(features,read(ROOT/'data/map-catalog.json'),(*DRAWS,*(layer.reference_kind for layer in map_layers.added(features))),LEAVES_OUT,'The PDF')
    output=args.output
    c=new_canvas(output,revision)
    report=draw(c,revision,hide)
    c.showPage();c.save()
    args.report.parent.mkdir(parents=True,exist_ok=True)
    args.report.write_text(json.dumps({'revision':revision,'output':str(output),'page_size':'US Letter portrait','pages':1,**report,'source_manifest':str(revision_dir(revision)/'manifest.json')},indent=2))
    # The app's own export also refreshes what the hosted map stacks. A one-off to another path leaves it alone.
    if output==OUTPUT and not hide:write_sheets(revision)
    print(output)


def draw(c,revision,hide,parts=None):
    # parts is None for a whole page, or names the one piece this page of the hosted sheets draws.
    def on(part,layer=None):return (layer or part) not in hide and (parts is None or part in parts)
    needs_labels=parts is None or any(part.startswith(('labels-','zone-names')) for part in parts)
    data=read(revision_dir(revision)/'display.geojson')
    features=[(f,transform(PROJECT,force_2d(shape(f['geometry'])))) for f in data['features'] if f['properties'].get('disposition')!='exclude' and f['properties'].get('render_on_map') is not False]
    fitted=[(f,g) for f,g in features if not f['properties'].get('exclude_from_fit')]
    pinned_labels=[(f,PROJECT(*f['properties']['label_position_coordinates'])) for f,_ in fitted if f['properties'].get('label_position_coordinates') and (f['properties'].get('category')!='existing' or f['properties'].get('distance_label_visible'))]
    bounds=unary_union([g for _,g in fitted]+[Point(p) for _,p in pinned_labels]).bounds
    # Portrait US Letter fits the property's north-south extent without rotating it.
    width,height=612.,792.;frame=(26.,74.,586.,728.)
    x1,y1,x2,y2=bounds;pad=35/math.cos(math.radians(CONFIG.area.center_lat))
    x1-=pad;y1-=pad;x2+=pad;y2+=pad
    # Include full pinned names, even when a label is placed outside the property.
    for _ in range(12):
        s=min((frame[2]-frame[0])/(x2-x1),(frame[3]-frame[1])/(y2-y1))
        l=(frame[0]+frame[2]-(x2-x1)*s)/2;b=(frame[1]+frame[3]-(y2-y1)*s)/2
        expansions=[0.,0.,0.,0.]
        for f,(wx,wy) in pinned_labels:
            text=f['properties'].get('distance_label_text') if f['properties'].get('category')=='existing' else f['properties']['name']
            px=l+(wx-x1)*s;py=b+(wy-y1)*s;half=stringWidth(text,'Helvetica',7.5 if f['properties'].get('category')=='existing' else 9.5)/2+4.75
            needed=[frame[0]+3-(px-half),frame[1]+3-(py-7),(px+half)-(frame[2]-3),(py+7)-(frame[3]-3)]
            expansions=[max(old,new/s) for old,new in zip(expansions,needed)]
        if max(expansions)<.01:break
        x1-=expansions[0];y1-=expansions[1];x2+=expansions[2];y2+=expansions[3]
    scale=min((frame[2]-frame[0])/(x2-x1),(frame[3]-frame[1])/(y2-y1))
    left=(frame[0]+frame[2]-(x2-x1)*scale)/2
    bottom=(frame[1]+frame[3]-(y2-y1)*scale)/2
    def xy(p):return left+(p[0]-x1)*scale,bottom+(p[1]-y1)*scale
    visible_world=box(x1+(frame[0]-left)/scale,y1+(frame[1]-bottom)/scale,
                      x1+(frame[2]-left)/scale,y1+(frame[3]-bottom)/scale)
    features=[(f,g) for f,g in features if not f['properties'].get('exclude_from_fit') or g.intersects(visible_world)]
    def path_of(g):
        path=c.beginPath()
        for ring in rings(g):
            coords=list(ring.coords)
            path.moveTo(*xy(coords[0]))
            for point in coords[1:]:path.lineTo(*xy(point))
            if ring.is_ring:path.close()
        return path
    if on('title'):c.setFillColor(INK);c.setFont('Helvetica-Bold',18);c.drawString(26,753,NAME)
    c.saveState()
    clip=c.beginPath();clip.rect(frame[0],frame[1],frame[2]-frame[0],frame[3]-frame[1]);c.clipPath(clip,stroke=0)
    # Terrain is the sole raster layer. Trails, outlines and text remain vectors.
    if on('terrain'):
        terrain=read(ROOT/'reports/terrain-inventory.json')['display_layers']['hillshade']
        shade=Image.open(ROOT/'review-map'/terrain['url']).convert('RGBA')
        paper=Image.new('RGBA',shade.size,'white');paper.alpha_composite(shade)
        faded=Image.blend(Image.new('RGB',shade.size,'white'),paper.convert('RGB'),.15)
        faded.save(TMP/'hillshade-print.png')
        (south,west),(north,east)=terrain['bounds']
        bx,by=xy(PROJECT(west,south));tx,ty=xy(PROJECT(east,north))
        c.drawImage(ImageReader(faded),bx,by,width=tx-bx,height=ty-by,mask='auto')
    if on('contours'):
        c.setStrokeColor(Color(.45,.48,.44,alpha=.19));c.setLineWidth(.28)
        for f in read(ROOT/'data/contours-10ft.geojson')['features']:
            if not f['properties'].get('index'):continue
            c.drawPath(path_of(transform(PROJECT,shape(f['geometry']))),stroke=1,fill=0)
    for f,g in features:
        if f['properties'].get('place_role') not in ('destination area','neighbor field') or not on(PLACE_LAYERS[f['properties']['place_role']]+'-area',PLACE_LAYERS[f['properties']['place_role']]):continue
        neighbor=f['properties'].get('place_role')=='neighbor field'
        c.setStrokeColor(HexColor('#77907a') if neighbor else MEADOW);c.setLineWidth(.5 if neighbor else .8);c.setFillColor(HexColor('#eaf0e7') if neighbor else HexColor('#dce8d9'))
        c.drawPath(path_of(g),stroke=1,fill=1)
    # The survey's site features print with the buildings, and the pond with the water. Walks, steps and monuments are too
    # small at this scale; tree lines aren't drawn anywhere.
    site=[(f['properties']['site_kind'],g) for f,g in features if f['properties'].get('reference_layer')=='site']
    if on('buildings-area','buildings'):
        c.setStrokeColor(Color(.32,.3,.26,alpha=.6));c.setLineWidth(.3);c.setFillColor(HexColor('#ece6d6'))
        for kind,g in site:
            if kind=='driveway':c.drawPath(path_of(g),stroke=1,fill=1)
    for f,g in features:
        if f['properties'].get('place_role')!='structure' or not on('buildings-area','buildings'):continue
        c.setStrokeColor(INK);c.setLineWidth(.7);c.setFillColor(HexColor('#e5e5e2'))
        c.drawPath(path_of(g),stroke=1,fill=1)
    if on('buildings-area','buildings'):
        c.setStrokeColor(Color(.14,.16,.14,alpha=.6));c.setLineWidth(.3)
        for kind,g in site:
            if kind=='wall':c.drawPath(path_of(g),stroke=1,fill=0)
    if on('water'):
        c.setStrokeColor(WATER);c.setLineWidth(.5);c.setFillColor(HexColor('#cfe1ee'))
        for kind,g in site:
            if kind=='pond':c.drawPath(path_of(g),stroke=1,fill=1)
        c.setStrokeColor(WATER);c.setLineWidth(.7);c.setDash(2.5,2)
        for f in water_features(ROOT):
            c.drawPath(path_of(transform(PROJECT,shape(f['geometry']))),stroke=1,fill=0)
        c.setDash()
    c.setLineCap(1);c.setLineJoin(1)
    # Layers added from files, under the walls and the trails: areas washed and outlined, lines, and points as dots.
    added={layer.id:layer for layer in printed_layers(data['features'])}
    for f,g in features:
        layer=added.get(f['properties'].get('reference_layer')) if map_layers.is_added(f) else None
        if not layer or not on(ADDED_PART):continue
        c.setStrokeColor(HexColor(layer.color));c.setFillColor(HexColor(layer.color));c.setLineWidth(.6)
        if g.geom_type=='Point':c.circle(*xy(g.coords[0]),1.8,stroke=0,fill=1);continue
        c.setFillAlpha(.2);c.drawPath(path_of(g),stroke=1,fill=int(g.geom_type=='Polygon'));c.setFillAlpha(1)
    # Each reference layer's key text, stroke and dash. A key text of None names the line by its feature's own name.
    reference_styles={'stone-walls':('Stone wall',STONE,()),
                      **{layer:(None,REFERENCE_TRAIL,(3,2)) for layer in CONFIG.features.reference_trails}}
    drawn_references={}
    for f,g in features:
        layer=f['properties'].get('reference_layer')
        if layer not in reference_styles or (layer=='stone-walls' and 'walls' in hide):continue
        drawn_references.setdefault(layer,reference_styles[layer][0] or f['properties'].get('name') or 'Trail')
        if not on('walls-lines'):continue
        _,stroke,dash=reference_styles[layer]
        c.setStrokeColor(stroke);c.setLineWidth(.4 if layer=='stone-walls' else .8);c.setDash(dash)
        c.drawPath(path_of(g),stroke=1,fill=0);c.setDash()
    # Thin dots under the trails, so the trails lead. A project without the copy in Git just has no zones.
    boundaries=[(f,g) for f,g in features if f['properties'].get('category')=='boundary']
    # The owner's land draws as one outline, so the lines between their own parcels don't. See owner_outline.py.
    owned=property_outlines([f for f,_ in boundaries if f['properties'].get('parcel_role')!='neighbor'])
    zones=None if 'zones' in hide else snapshot(ZONES)
    if zones:
        document,(zone_lines,zone_areas)=zones
        # Zones that meet along a line between the owner's own parcels still need that line drawn.
        zone_lines=zone_lines+locked_divisions(document,[outline for _,_,outline in owned])
    if zones and on('zones-lines'):
        c.setStrokeColor(ZONE_LINE);c.setLineWidth(.7);c.setDash(0,1.8)
        for line in zone_lines:c.drawPath(path_of(transform(PROJECT,line)),stroke=1,fill=0)
        c.setDash()
    for f,g in features:
        if f['properties'].get('category')!='existing' or not on('trails'):continue
        c.setStrokeColor(TRAIL);c.setStrokeAlpha(.45 if f['properties'].get('meadow_connector') else 1);c.setLineWidth(1.4);c.drawPath(path_of(g),stroke=1,fill=0)
    c.setStrokeAlpha(1)
    has_neighbors=any(f['properties'].get('parcel_role')=='neighbor' for f,_ in boundaries)
    has_owned_parcels=any(f['properties'].get('parcel_role')=='owner' for f,_ in boundaries)
    # A boundary from the owner's own file isn't a town's tax record, so the footnote doesn't call it one.
    from_town=any(f['properties'].get('parcel_role')=='owner' and f['properties'].get('municipality') for f,_ in boundaries)
    # Neighbors first, then the outline of the owner's land.
    neighbors=[(True,g) for f,g in boundaries if f['properties'].get('parcel_role')=='neighbor']
    for neighbor,g in neighbors+[(False,transform(PROJECT,force_2d(outline))) for _,_,outline in owned]:
        if not on('neighbors' if neighbor else 'parcels'):continue
        c.setStrokeColor(PARCEL if neighbor else SECONDARY);c.setLineWidth(.5 if neighbor else .85)
        if not neighbor:c.setDash(4,3)
        c.drawPath(path_of(g),stroke=1,fill=0);c.setDash()
    for f,g in features:
        if g.geom_type!='Point' or not on('crossings-marks','crossings') or f['properties'].get('reference_layer')=='site' or map_layers.is_added(f):continue
        color=WATER if 'crossing' in f['properties']['name'].lower() else INK
        if f['properties'].get('marker_style')=='crossing-bars' or 'crossing' in f['properties']['name'].lower():
            c.saveState();c.translate(*xy(g.coords[0]));c.rotate(f['properties'].get('marker_angle_deg',0))
            for stroke,line_width in [(white,2.4),(WATER,.8)]:
                c.setStrokeColor(stroke);c.setLineWidth(line_width)
                for offset in (-1.2,1.2):c.line(-3,offset,3,offset)
            c.restoreState();continue
        c.setStrokeColor(color);c.setFillColor(white);c.setLineWidth(1)
        c.circle(*xy(g.coords[0]),2.3,stroke=1,fill=1)
    # A place's own mark, over the trails: the boulder, for a place marked `rock` or named in [features] rock_markers, as the
    # hosted map and the phone draw it, in ink edged in white.
    for f,g in features:
        p=f['properties']
        if (p.get('marker_style')!='rock' and p.get('name') not in ROCK_MARKERS) or not p.get('marker_coordinates') or not on('place-marks','meadows'):continue
        c.saveState();c.translate(*xy(PROJECT(*p['marker_coordinates'][:2])));c.scale(.3,-.3);c.translate(-13,-12.4)
        rock=c.beginPath();rock.moveTo(*ROCK_OUTLINE[0])
        for point in ROCK_OUTLINE[1:]:rock.lineTo(*point)
        rock.close()
        c.setLineJoin(1);c.setStrokeColor(white);c.setLineWidth(3);c.drawPath(rock,stroke=1,fill=0)
        c.setFillColor(INK);c.drawPath(rock,stroke=0,fill=1)
        c.setStrokeColor(white);c.setLineWidth(1.6);c.setLineCap(1)
        for crack in ROCK_CRACKS:
            line=c.beginPath();line.moveTo(*crack[0])
            for point in crack[1:]:line.lineTo(*point)
            c.drawPath(line,stroke=1,fill=0)
        c.restoreState()
    c.restoreState()
    # Direct labels use the same priorities and semantic anchors as the app.
    font='Helvetica';size=9.5
    occupied=[(548,690,32,38),(35,80,110,32)]
    label_report=[];skipped_labels=[]
    def intersects(a,b):return a[0]<b[0]+b[2]+5 and a[0]+a[2]+5>b[0] and a[1]<b[1]+b[3]+5 and a[1]+a[3]+5>b[1]
    printed={}
    labels=[] if not needs_labels else [(f,g) for f,g in features if (g.geom_type=='Point' or f['properties'].get('place_role') in ('destination area','structure','neighbor field') or f['properties'].get('distance_label_visible')) and f['properties'].get('show_label') is not False]
    trail_geometry=unary_union([g for f,g in features if f['properties'].get('category')=='existing'])
    labels.sort(key=lambda item:(0 if item[0]['properties'].get('label_position_coordinates') else 1,-item[0]['properties'].get('label_priority',0),item[1].centroid.y))
    for f,g in labels:
        p=f['properties'];distance_label=p.get('category')=='existing';name=p['distance_label_text'] if distance_label else p['name'];size=7.5 if distance_label else 9.5
        anchor_coordinates=p.get('label_anchor_coordinates',p.get('label_coordinates'))
        anchor=PROJECT(*anchor_coordinates) if anchor_coordinates else g.coords[0] if g.geom_type=='Point' else g.representative_point().coords[0]
        if p.get('place_role')=='neighbor field' and not visible_world.covers(Point(anchor)):
            visible=g.intersection(visible_world);center=visible.centroid
            anchor=(center if visible.covers(center) else visible.representative_point()).coords[0]
        ax,ay=xy(anchor);tw=stringWidth(name,font,size);pad_x=3.75;h=11.5 if distance_label else 14.5
        preference=p.get('label_direction',LABEL_DIRECTIONS.get(name,'right'))
        directions=[preference]+([] if p.get('label_direction_locked') else [d for d in ('right','left','top','bottom') if d!=preference])
        chosen=None
        pinned=p.get('label_position_coordinates')
        if pinned:
            qx,qy=xy(PROJECT(*pinned));chosen=((qx-tw/2-pad_x,qy-h/2,tw+2*pad_x,h),math.hypot(qx-ax,qy-ay),'center')
        else:
          for distance in ([2,5,9] if distance_label else [max(6,p.get('label_min_distance_px',8)*.75),16,26,40,56]):
            for shift in ([0,-6,6] if distance_label else [0,-14,14,-28,28]):
              for direction in directions:
                    sy=shift-p.get('label_offset_y',0)*.75
                    if direction=='center':lx,ly=ax-tw/2-pad_x,ay-h/2
                    elif direction=='left':lx,ly=ax-distance-tw-2*pad_x,ay-h/2+sy
                    elif direction=='right':lx,ly=ax+distance,ay-h/2+sy
                    elif direction=='top':lx,ly=ax-tw/2-pad_x+shift,ay+distance
                    else:lx,ly=ax-tw/2-pad_x+shift,ay-distance-h
                    rect=(lx,ly,tw+2*pad_x,h)
                    if lx<frame[0]+2 or ly<frame[1]+2 or lx+tw+2*pad_x>frame[2]-2 or ly+h>frame[3]-2 or any(intersects(rect,r) for r in occupied):continue
                    if p.get('label_avoid_trails'):
                        label_world=box(x1+(lx-left-1.5)/scale,y1+(ly-bottom-1.5)/scale,
                                        x1+(lx+tw+2*pad_x+1.5-left)/scale,y1+(ly+h+1.5-bottom)/scale)
                        if label_world.intersects(trail_geometry):continue
                    chosen=(rect,distance,direction);break
              if chosen:break
            if chosen:break
        if not chosen:
            if distance_label or p.get('place_role')=='neighbor field':
                skipped_labels.append({'name':name,'feature_id':f['id'],'kind':'distance' if distance_label else 'neighbor field'});continue
            raise ValueError(f'Could not place label: {name}')
        rect,distance,direction=chosen;lx,ly,w,h=rect;occupied.append(rect)
        # Hidden labels still hold their place, so switching one layer off doesn't move the others.
        group=PLACE_LAYERS.get(p.get('place_role'),'crossings')
        if 'distances' in hide if distance_label else 'names' in hide or group in hide:continue
        if not distance_label:printed[name]=group
        if parts is not None and ('labels-distances' if distance_label else f'labels-{group}') not in parts:continue
        if pinned or (not distance_label and (p.get('label_leader') or distance>16 or abs((ly+h/2)-ay)>22)):
            qx=max(lx,min(ax,lx+w));qy=max(ly,min(ay,ly+h))
            c.setStrokeColor(HexColor('#7c827c'));c.setLineWidth(.4);c.line(ax,ay,qx,qy)
        c.saveState();c.setFillColor(Color(1,1,1,alpha=.94));c.roundRect(lx,ly,w,h,2,stroke=0,fill=1);c.restoreState()
        c.setFillColor(SECONDARY if distance_label else MEADOW if p.get('place_role') in ('destination area','neighbor field') else WATER if 'crossing' in name.lower() else INK)
        c.setFont(font,size);c.drawString(lx+pad_x,ly+3.75,name)
        label_report.append({'name':name,'feature_id':f['id'],'kind':'distance' if distance_label else 'place','rect':rect,'anchor':[ax,ay],'pinned':bool(pinned)})
    # Zone names go last, around everything already placed.
    zone_report=None
    if zones and needs_labels:
        zone_report={'source':document.get('source'),'version':document.get('version'),'names':[],'named_by_place':[],'unplaced':[]}
        water=[transform(PROJECT,shape(f['geometry'])) for f in water_features(ROOT)]
        taken=prep(unary_union([trail_geometry,*water]).buffer(2/scale))
        font_name,zone_size='Helvetica-Bold',8.5
        def page_rect(label):
            (ax,ay),(bx,by)=xy(label.bounds[:2]),xy(label.bounds[2:]);return (ax,ay,bx-ax,by-ay)
        def blocked(label):
            r=page_rect(label)
            return r[0]<frame[0]+2 or r[1]<frame[1]+2 or r[0]+r[2]>frame[2]-2 or r[1]+r[3]>frame[3]-2 or any(intersects(r,o) for o in occupied) or taken.intersects(label)
        for name,polygon in [*[z for z in zone_areas if z[0] not in printed],*[z for z in zone_areas if z[0] in printed]]:
            # A zone named like a printed place doesn't need its name twice. Its sheet is placed last, around all the others.
            repeat=f'zone-names-extra-{printed[name]}' if name in printed else None
            if repeat and (parts is None or repeat not in parts):zone_report['named_by_place'].append(name);continue
            text_width=stringWidth(name,font_name,zone_size)
            spot=name_spot(transform(PROJECT,polygon),(text_width+4)/scale,12/scale,blocked)
            if not spot:zone_report['unplaced'].append(name);continue
            zx,zy=xy(spot);occupied.append((zx-text_width/2-2,zy-6,text_width+4,12))
            if on(repeat or 'zone-names'):c.setFillColor(SECONDARY);c.setFont(font_name,zone_size);c.drawCentredString(zx,zy-3,name)
            zone_report['names'].append(name)
    # North is exact in the Web Mercator projection used for this page.
    if on('scale'):
        c.setStrokeColor(INK);c.setFillColor(INK);c.setLineWidth(.8)
        nx,ny=562,704;c.line(nx,ny-8,nx,ny+7);p=c.beginPath();p.moveTo(nx-2.5,ny+3);p.lineTo(nx,ny+8);p.lineTo(nx+2.5,ny+3);c.drawPath(p,stroke=1)
        c.setFont('Helvetica',10);c.drawCentredString(nx,ny+14,'N')
        latitude=sum(shape(f['geometry']).centroid.y for f,_ in fitted)/len(fitted)
        bar_length=.1*1609.344/math.cos(math.radians(latitude))*scale
        sx,sy=38,91;c.setLineWidth(.8);c.line(sx,sy,sx+bar_length,sy);c.line(sx,sy-2,sx,sy+3);c.line(sx+bar_length,sy-2,sx+bar_length,sy+3)
        c.setFont('Helvetica',8);c.drawString(sx,sy+7,'0.1 mi')
    # A compact key and source note sit outside the map itself.
    if on('key'):
        c.setFont('Helvetica',8.5)
        x=26;y=49
        key=[('Trails',TRAIL,'line')]
        if 'meadows' not in hide:key.append(('Meadows',MEADOW,'area'))
        if 'water' not in hide:key.append(('Water',WATER,'dash'))
        if 'parcels' not in hide:key.append(('Owned parcels' if has_owned_parcels else 'Property outline',SECONDARY,'dash'))
        if has_neighbors and 'neighbors' not in hide:key.append(('Neighbor parcel',PARCEL,'line'))
        key.extend((drawn_references[layer],stroke,'dash' if dash else 'line')
                   for layer,(_,stroke,dash) in reference_styles.items() if layer in drawn_references)
        if zones:key.append(('Zones',ZONE_LINE,'dots'))
        # Added layers go last, as many as fit: the rest of the key is worth more than their names.
        width=lambda entries:sum(20+stringWidth(text,'Helvetica',8.5) for text,_,_ in entries)+6*(len(entries)-1)
        for layer in added.values():
            entry=(layer.title,HexColor(layer.color),'line')
            if width([*key,entry])<=frame[2]-x:key.append(entry)
        # The longest key has to stay inside the map's width.
        gap=min(17,(frame[2]-x-sum(20+stringWidth(text,'Helvetica',8.5) for text,_,_ in key))/max(1,len(key)-1))
        for text,color,kind in key:
            c.setStrokeColor(color);c.setFillColor(color);c.setLineWidth(1.2)
            if kind=='area':c.setFillColor(HexColor('#dce8d9'));c.rect(x,y-2,13,6,stroke=1,fill=1)
            else:
                if kind=='dash':c.setDash(3,2)
                if kind=='dots':c.setLineCap(1);c.setLineWidth(.7);c.setDash(0,1.8)
                c.line(x,y+1,x+14,y+1);c.setDash()
            c.setFillColor(INK);c.drawString(x+20,y-2,text);x+=20+stringWidth(text,'Helvetica',8.5)+gap
    if on('notes'):
        c.setFillColor(SECONDARY);c.setFont('Helvetica',7)
        sources='Owner data; USGS 3DEP terrain and NHD water references'
        c.drawString(26,29,sources if 'distances' in hide else f'Segment numbers: miles, rounded to 0.1. | {sources}')
        footnote=('Map positions approximate.' if 'parcels' in hide else
                  'Municipal tax parcel boundaries; map positions approximate.' if from_town else
                  f'{CONFIG.credits.pdf_footer} and owner outline are reference only.'
                  if has_neighbors else 'Property outline unverified. Map positions approximate.')
        c.drawString(26,17,f'{footnote} | {revision}')
    return {'labels':label_report,'skipped_labels':skipped_labels,'zones':zone_report,'vector_map_geometry':True,'map_frame_wgs84':list(transform(Transformer.from_crs(3857,4326,always_xy=True).transform,visible_world).bounds)}


if __name__=='__main__':main()
