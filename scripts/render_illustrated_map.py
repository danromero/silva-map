"""Render reviewed geography as an illustrated SVG, vector PDF and native 4x PNG.

Rendering never mutates a revision. Trails and areas use display.geojson; pinned
label positions come from the same snapshot. Terrain tint and decorative tree /
grass marks are the only illustrative elements without individual field records.
"""
from pathlib import Path
import argparse
import base64
import hashlib
import html
import io
import json
import math
import subprocess
import sys

import numpy as np
from PIL import Image
from pyproj import Transformer
from scipy.ndimage import gaussian_filter, gaussian_filter1d
import rasterio
from rasterio.warp import reproject, Resampling
from rasterio.transform import from_bounds
from shapely import force_2d
from shapely.geometry import Point, Polygon, LineString, box, shape
from shapely.ops import transform, unary_union

try:
    from reportlab.pdfgen import canvas
except ImportError:
    sys.path.append(str(Path(sys.base_prefix) / 'lib' / f'python{sys.version_info.major}.{sys.version_info.minor}' / 'site-packages'))
    from reportlab.pdfgen import canvas
from reportlab.lib.colors import HexColor
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from map_versions import read
from illustrated_scene import Scene
from illustrated_model import typed_inputs, measured_trails, network_review, visibility_hidden

ROOT = Path(__file__).resolve().parents[1]
PROJECT = Transformer.from_crs(4326, 3857, always_xy=True).transform
UNPROJECT = Transformer.from_crs(3857, 4326, always_xy=True).transform
INK = '#352e27'
PAPER = '#fffef9'
WATER = '#36b9dc'
NEIGHBOR = '#f0efb8'
MEADOW = '#fff0a0'
W = 1200
HEADER = 112
FONT = 'IllustratedSerif'
BOLD = 'IllustratedSerifBold'


def register_fonts(preferred=None):
    choices=[
        ('Georgia','/System/Library/Fonts/Supplemental/Georgia.ttf','/System/Library/Fonts/Supplemental/Georgia Bold.ttf'),
        ('DejaVu Serif','/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf','/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf'),
        ('Liberation Serif','/usr/share/fonts/truetype/liberation2/LiberationSerif-Regular.ttf','/usr/share/fonts/truetype/liberation2/LiberationSerif-Bold.ttf'),
    ]
    found=next(((family,Path(regular),Path(bold)) for family,regular,bold in choices if (preferred is None or family==preferred) and Path(regular).exists() and Path(bold).exists()),None)
    if found is None:raise RuntimeError('Install Georgia, DejaVu Serif or Liberation Serif to render this edition.')
    family,regular,bold=found
    pdfmetrics.registerFont(TTFont(FONT,str(regular)))
    pdfmetrics.registerFont(TTFont(BOLD,str(bold)))
    return family


def members(g, wanted):
    if g.is_empty:
        return []
    if g.geom_type in wanted:
        return [g]
    return [p for child in getattr(g, 'geoms', []) for p in members(child, wanted)]


def overlap(a, b, pad=3):
    return a[0] < b[2]+pad and a[2]+pad > b[0] and a[1] < b[3]+pad and a[3]+pad > b[1]



def terrain(bounds, width, height, profile):
    """Gentle colored terrain relief from the actual local 1 m DEM."""
    elev=np.full((height,width),np.nan,dtype=np.float32)
    with rasterio.open(ROOT/profile['reference_files']['terrain']) as src:
        reproject(source=rasterio.band(src,1), destination=elev,
                  src_transform=src.transform, src_crs=src.crs,
                  dst_transform=from_bounds(*bounds,width,height), dst_crs='EPSG:3857',
                  src_nodata=src.nodata,dst_nodata=np.nan,resampling=Resampling.bilinear)
    valid=np.isfinite(elev)
    if not valid.all(): elev[~valid]=np.nanmedian(elev)
    soft=gaussian_filter(elev,5)
    gy,gx=np.gradient(soft)
    # Soft low-frequency tint, rather than the analytical map's gray hillshade.
    light=np.clip((gx-gy)*2,-1,1)
    broad=gaussian_filter(elev,32)
    variation=(broad-np.percentile(broad,45))/max(1,float(np.ptp(broad)))
    base=np.array(profile['terrain']['base_rgb'],dtype=float)
    rgb=base[None,None,:]+light[:,:,None]*np.array(profile['terrain']['light_rgb'])+variation[:,:,None]*np.array(profile['terrain']['variation_rgb'])
    return Image.fromarray(np.clip(rgb,0,255).astype(np.uint8)), float(valid.mean())



def compile_map(core, display, profile, catalog, layout_name='print'):
    """Prepare layout completely before exporting any artifact."""
    source_labels={f['id']:f['properties'].get('label_position_coordinates') for f in core['features']}
    font_family=register_fonts(profile['font_family'])
    if font_family != profile['font_family']:
        raise ValueError('Requested font is unavailable; choose and review a fallback in the style profile')
    layout=profile['label_layouts'][layout_name]
    core,data=typed_inputs(core,display,catalog)
    for f in data['features']:
        f['properties'].update(layout.get('overrides',{}).get(f['id'],{}))
    measurements=measured_trails(core)
    for f in data['features']:
        if f['id'] in measurements:
            m=measurements[f['id']]; p=f['properties']
            p['distance_label_text']=m['text'];p['distance_label_visible']=bool(m['text'])
            if not p.get('label_anchor_coordinates'):
                midpoint=shape(next(c['geometry'] for c in core['features'] if c['id']==f['id'])).interpolate(.5,normalized=True)
                p['label_anchor_coordinates']=list(midpoint.coords[0])[:2]
    palette=profile['palette'];sizes=profile['sizes']
    INK,PAPER,WATER,NEIGHBOR,MEADOW=(palette[k] for k in ('ink','paper','water','neighbor','meadow'))
    W=profile['layout']['width_px'];HEADER=profile['layout']['header_px']
    HIDDEN_FEATURE_IDS=set(profile['visibility']['hidden_features'])
    HIDDEN_LABEL_IDS=set(profile['visibility']['hidden_labels'])
    features=[(f,transform(PROJECT,force_2d(shape(f['geometry'])))) for f in data['features']
              if f['properties'].get('disposition')!='exclude' and f['properties'].get('render_on_map') is not False
              and not visibility_hidden(f,HIDDEN_FEATURE_IDS)]
    west,south,east,north=profile['layout']['frame_wgs84']
    x0,y0=PROJECT(west,south);x1,y1=PROJECT(east,north)
    s=W/(x1-x0); map_h=round((y1-y0)*s); H=HEADER+map_h
    # Make the exact geospatial frame fill the map rectangle without changing aspect.
    def xy(p):return ((p[0]-x0)*s,HEADER+(y1-p[1])*s)
    def to_world(p):return (x0+p[0]/s,y1-(p[1]-HEADER)/s)
    visible=box(x0,y0,x1,y1)
    extent=box(0,HEADER,W,H)
    d=Scene(W,H,HEADER,profile['layers'],profile.get('hidden_layers',[]))
    d.layer('paper')
    d.path([(0,0),(W,0),(W,H),(0,H)],fill=PAPER,closed=True)
    d.layer('page')
    d.text((W/2,43),profile['layout']['title'],sizes['title'],color=INK,bold=True)
    d.text((W/2,86),profile['layout']['subtitle'],sizes['subtitle'],color=palette['secondary'])
    d.text((W-56,38),'N',18,color=INK,bold=True)
    d.path([(W-56,58),(W-63,78),(W-56,73),(W-49,78)],fill=INK,closed=True)
    d.layer('base')
    bg,coverage=terrain((x0,y0,x1,y1),W,map_h,profile)
    d.image(bg,0,HEADER,W,map_h)

    def draw_geometry(g,**kw):
        for part in members(g,{'Polygon','LineString','LinearRing'}):
            if part.geom_type=='Polygon':
                if part.interiors:
                    d.polygon([[xy(c) for c in ring.coords] for ring in [part.exterior,*part.interiors]],**kw)
                else:
                    d.path([xy(c) for c in part.exterior.coords],closed=True,**kw)
            else: d.path([xy(c) for c in part.coords],**kw)

    # Generalize background contours only. Geographic feature paths stay exact.
    d.layer('topo')
    contour_max_shift_px=0.
    for f in read(ROOT/profile['reference_files']['contours'])['features']:
        if f['properties']['elevation_ft']%20 and not f['properties'].get('index'):continue
        g=transform(PROJECT,shape(f['geometry'])).intersection(visible)
        if g.is_empty:continue
        for part in members(g,{'LineString'}):
            n=max(4,int(part.length*s/2.5))
            samples=np.array([part.interpolate(t,normalized=True).coords[0] for t in np.linspace(0,1,n)])
            smoothed=gaussian_filter1d(samples,1.5,axis=0,mode='nearest')
            smoothed[0]=samples[0];smoothed[-1]=samples[-1]
            curve=LineString(smoothed)
            contour_max_shift_px=max(contour_max_shift_px,part.hausdorff_distance(curve)*s)
            draw_geometry(curve,stroke=palette['contour'],width=.65 if f['properties'].get('index') else .55,
                          opacity=.25 if f['properties'].get('index') else .19)
    d.layer('fields')
    areas=[]; structures=[]; trails=[]; boundaries=[]
    for f,g in features:
        p=f['properties'];role=p.get('place_role')
        if p['feature_type'] in ('meadow','neighbor_field'):
            areas.append((f,g));neighbor=p['feature_type']=='neighbor_field'
            d.begin(f'data-feature-id="{f["id"]}" data-kind="area"')
            draw_geometry(g.intersection(visible),fill=NEIGHBOR if neighbor else MEADOW)
            d.end()
        elif p['feature_type']=='structure': structures.append((f,g))
        elif p['feature_type']=='trail': trails.append((f,g))
        elif p['feature_type']=='boundary': boundaries.append((f,g))
    trail_world=unary_union([g for _,g in trails])
    trail_px=transform(lambda x,y:((x-x0)*s,HEADER+(y1-y)*s),trail_world)
    polygons_world=unary_union([g for _,g in areas+structures])
    structures_px=transform(lambda x,y:((x-x0)*s,HEADER+(y1-y)*s),unary_union([g for _,g in structures]))

    # Establish text rectangles before decorative placement or distance labels.
    layout_issues=[]
    label_specs=[];occupied=[(W-95,HEADER+5,W-15,HEADER+75),(25,H-75,230,H-5)]
    water_label_specs=[]
    for spec in profile.get('water_labels',[]):
        q=xy(PROJECT(*spec['anchor_coordinates']));offset=spec.get('offset_px',[0,0])
        center=(q[0]+offset[0],q[1]+offset[1]);size=sizes['water_label']
        angle=math.radians(spec.get('rotation_degrees',0))
        tw=stringWidth(spec['text'],FONT,size);th=size*1.13
        ww=abs(tw*math.cos(angle))+abs(th*math.sin(angle))
        hh=abs(tw*math.sin(angle))+abs(th*math.cos(angle))
        rect=(center[0]-ww/2,center[1]-hh/2,center[0]+ww/2,center[1]+hh/2)
        occupied.append(rect);water_label_specs.append((spec,center,rect))
    line_breaks=layout.get('line_breaks',{})
    for f,g in features:
        p=f['properties']
        if p['feature_type'] != 'trail' and p.get('label_position_coordinates') and p.get('show_label') is not False and not visibility_hidden(f,HIDDEN_LABEL_IDS):
            center=xy(PROJECT(*p['label_position_coordinates']))
            text=line_breaks.get(p['name'],[p['name']]);size=sizes['place_label']
            width=max(stringWidth(t,FONT,size) for t in text)
            height=len(text)*size*1.13
            rect=(center[0]-width/2-2,center[1]-height/2-2,center[0]+width/2+2,center[1]+height/2+2)
            if not box(*rect).within(extent):
                layout_issues.append({'severity':'review','kind':'label_outside_frame','feature_ids':[f['id']]})
            occupied.append(rect);label_specs.append((f,g,center,text,size,rect,True))

    # Neighbor labels sit within the visible part of their field, at lower emphasis.
    neighbor_report=[]
    for f,g in areas:
        if f['properties']['feature_type']!='neighbor_field':continue
        if visibility_hidden(f,HIDDEN_LABEL_IDS) or f['properties'].get('show_label') is False:continue
        fragment=g.intersection(visible)
        if fragment.is_empty:neighbor_report.append({'name':f['properties']['name'],'visible':False});continue
        pg=transform(lambda x,y:((x-x0)*s,HEADER+(y1-y)*s),fragment)
        center=pg.centroid
        if not pg.covers(center):center=pg.representative_point()
        text=[f['properties']['name']];size=sizes['neighbor_label']
        tw=stringWidth(text[0],FONT,size)
        q=(max(tw/2+12,min(W-tw/2-12,center.x)),max(HEADER+15,min(H-20,center.y)))
        rect=(q[0]-tw/2-2,q[1]-11,q[0]+tw/2+2,q[1]+11)
        if any(overlap(rect,r,5) for r in occupied):
            for dy in [-24,24,-48,48]:
                trial=(rect[0],rect[1]+dy,rect[2],rect[3]+dy)
                if box(*trial).within(extent) and not any(overlap(trial,r,5) for r in occupied):q=(q[0],q[1]+dy);rect=trial;break
        occupied.append(rect);label_specs.append((f,g,q,text,size,rect,False))
        neighbor_report.append({'name':f['properties']['name'],'visible':True,'label_center':q})

    # New landmarks get deterministic candidates; existing pinned centers never
    # move to accommodate an addition. Pointers refer to the actual geometry.
    labeled={f['id'] for f,*_ in label_specs}
    for f,g in sorted(features,key=lambda item:item[0]['id']):
        p=f['properties']
        if f['id'] in labeled or visibility_hidden(f,HIDDEN_LABEL_IDS) or p.get('show_label') is False:continue
        if p['feature_type'] in ('trail','boundary','neighbor_field'):continue
        if g.intersection(visible).is_empty:continue
        anchor=g if g.geom_type=='Point' else g.representative_point()
        a=xy(anchor.coords[0]);text=line_breaks.get(p['name'],[p['name']]);size=sizes['place_label']
        tw=max(stringWidth(t,FONT,size) for t in text);th=len(text)*size*1.13
        chosen=None
        for dx,dy in [(0,-35),(40,-35),(-40,-35),(55,0),(-55,0),(0,35),(55,35),(-55,35),(0,-65),(85,0),(-85,0)]:
            q=(a[0]+dx,a[1]+dy);rect=(q[0]-tw/2-2,q[1]-th/2-2,q[0]+tw/2+2,q[1]+th/2+2)
            if not box(*rect).within(extent) or any(overlap(rect,r,5) for r in occupied):continue
            if box(*rect).buffer(3).intersects(trail_px) or box(*rect).intersects(structures_px.buffer(3)):continue
            chosen=(q,rect);break
        if chosen:
            q,rect=chosen;occupied.append(rect);label_specs.append((f,g,q,text,size,rect,False))
            p.setdefault('label_anchor_coordinates',list(UNPROJECT(*anchor.coords[0])))
            p['label_leader']=True
        else:
            layout_issues.append({'severity':'review','kind':'unplaced_label','feature_ids':[f['id']]})

    # Sparse tree marks are decorative vegetation texture; not individual tree data.
    d.layer('texture')
    trees=0; grasses=0;decoration_rects=[]
    spacing=profile['texture']['spacing_projected_m']
    seed=profile['texture'].get('seed',0)
    for ix in range(math.floor(x0/spacing),math.ceil(x1/spacing)):
        for iy in range(math.floor(y0/spacing),math.ceil(y1/spacing)):
            h=(ix*73856093 ^ iy*19349663 ^ seed)&0xffffffff
            p=Point(ix*spacing+(h%61-30),iy*spacing+((h//61)%61-30))
            q=xy(p.coords[0])
            if not visible.contains(p) or h%3==0 or trail_world.distance(p)*s<15:continue
            if any(overlap((q[0]-8,q[1]-12,q[0]+8,q[1]+12),r,8) for r in occupied):continue
            containing=[(f,g) for f,g in areas if g.contains(p)]
            if containing:
                if containing[0][0]['id'] not in profile['texture']['grass_area_ids'] or h%2:continue
                x,y=q
                for dx,dy in [(-5,-5),(-2,-8),(2,-7),(5,-4)]:d.path([(x,y),(x+dx,y+dy)],stroke=palette['grass'],width=1.1,opacity=.8)
                decoration_rects.append((x-6,y-10,x+6,y+2))
                grasses+=1;continue
            if polygons_world.distance(p)*s<8:continue
            x,y=q
            d.path([(x,y+8),(x,y-9)],stroke=palette['tree'],width=1.1,opacity=.8)
            for yy,half in [(-5,4),(0,6),(5,7)]:
                d.path([(x-half,y+yy+3),(x,y+yy-3),(x+half,y+yy+3)],stroke=palette['tree'],width=1.1,opacity=.8)
            trees+=1
            decoration_rects.append((x-8,y-11,x+8,y+10))

    d.layer('water')
    for f in read(ROOT/profile['reference_files']['water'])['features']:
        g=transform(PROJECT,shape(f['geometry'])).intersection(visible)
        if not g.is_empty:draw_geometry(g,stroke=WATER,width=sizes['water'])
    # Crossing locations: named reviewed points plus the owner-confirmed mid-brook split.
    crossing_specs=[]
    for f,g in features:
        if f['properties']['feature_type']=='crossing':
            crossing_specs.append((f['id'],f['properties']['name'],g))
    diamonds=[]
    for uid,name,p in crossing_specs:
        if not trails:
            raise ValueError('A crossing needs a maintained trail for orientation')
        line=min([g for _,g in trails],key=lambda g:g.distance(p))
        if line.distance(p)*s>8:
            layout_issues.append({'severity':'review','kind':'crossing_off_trail','name':name,'distance_px':line.distance(p)*s})
        t=line.project(p);a=xy(line.interpolate(max(0,t-8)).coords[0]);b=xy(line.interpolate(min(line.length,t+8)).coords[0])
        dx,dy=b[0]-a[0],b[1]-a[1];length=math.hypot(dx,dy)
        ux,uy=dx/length,dy/length;vx,vy=-uy,ux
        cx,cy=xy(p.coords[0])
        def diamond(long,short):return [(cx+ux*long,cy+uy*long),(cx+vx*short,cy+vy*short),(cx-ux*long,cy-uy*long),(cx-vx*short,cy-vy*short)]
        diamonds.append({'id':uid,'name':name,'center':(cx,cy),'shape':diamond(profile['crossing']['long_radius_px'],profile['crossing']['short_radius_px']),'cut':diamond(profile['crossing']['gap_long_radius_px'],profile['crossing']['gap_short_radius_px'])})
    symbol_rects=[(min(x for x,y in z['cut']),min(y for x,y in z['cut']),
                   max(x for x,y in z['cut']),max(y for x,y in z['cut'])) for z in diamonds]
    occupied.extend(symbol_rects)
    d.layer('trails')
    d.trail_gaps(diamonds if 'crossings' not in d.hidden else [])
    for color,width in [(PAPER,sizes['trail_halo']),(INK,sizes['trail'])]:
        for f,g in trails:
            d.begin(f'data-feature-id="{f["id"]}" data-kind="trail" data-pass="{"halo" if color==PAPER else "ink"}"')
            draw_geometry(g,stroke=color,width=width)
            d.end()
    d.end()
    d.layer('property')
    for f,g in boundaries:
        d.begin(f'data-feature-id="{f["id"]}" data-kind="boundary"')
        draw_geometry(g,stroke=palette['boundary'],width=sizes['boundary'],opacity=.78,dash='6 5')
        d.end()
    d.layer('structures')
    for f,g in structures:
        d.begin(f'data-feature-id="{f["id"]}" data-kind="structure"')
        draw_geometry(g,fill=palette['structure_fill'],stroke=palette['structure_stroke'],width=sizes['structure'])
        d.end()
    d.layer('crossings')
    for z in diamonds:
        d.begin(f'data-feature-id="{z["id"]}" data-kind="crossing" data-crossing-name="{html.escape(z["name"])}"')
        d.path(z['shape'],closed=True,stroke=PAPER,width=3.8)
        d.path(z['shape'],closed=True,stroke=INK,width=1.65)
        d.end()

    # All pinned label centers remain exactly at their recorded coordinates.
    d.layer('labels')
    place_report=[]
    for f,g,center,text,size,rect,pinned in label_specs:
        p=f['properties'];neighbor=p['feature_type']=='neighbor_field'
        anchor_geo=p.get('label_anchor_coordinates',p.get('label_coordinates'))
        if p.get('label_leader') and anchor_geo:
            anchor=xy(PROJECT(*anchor_geo))
            near=(max(rect[0],min(rect[2],anchor[0])),max(rect[1],min(rect[3],anchor[1])))
            if math.dist(anchor,near)>4:
                d.path([anchor,near],stroke=palette['leader'],width=.85)
        color=palette['neighbor_label'] if neighbor else INK
        d.text(center,text,size,color=color,halo=.6 if not neighbor else .35)
        place_report.append({'id':f['id'],'name':p['name'],'center_px':center,'rect':rect,'pinned':pinned,
                             'layout_override':f['id'] in layout.get('overrides',{}),
                             'source_label_position_coordinates':source_labels.get(f['id'])})

    d.layer('distances')
    distance_report=[]
    # Explicitly honor zero-rounded/hidden segments instead of recomputing labels.
    for f,g in trails:
        p=f['properties']
        if visibility_hidden(f,HIDDEN_LABEL_IDS) or p.get('show_label') is False:continue
        if not p.get('distance_label_visible') or not p.get('distance_label_text'):continue
        anchor=PROJECT(*p['label_anchor_coordinates']);q=xy(anchor);position=g.project(Point(anchor))
        a=xy(g.interpolate(max(0,position-8)).coords[0]);b=xy(g.interpolate(min(g.length,position+8)).coords[0])
        dx,dy=b[0]-a[0],b[1]-a[1];den=math.hypot(dx,dy);normal=(-dy/den,dx/den)
        size=sizes['distance_label'];text=p['distance_label_text'];tw=stringWidth(text,FONT,size)
        chosen=None
        for offset in [11,15,21,28,38,48]:
            for side in [1,-1]:
                for shift in [0,-16,16,-30,30]:
                    center=(q[0]+normal[0]*offset*side+dx/den*shift,q[1]+normal[1]*offset*side+dy/den*shift)
                    rect=(center[0]-tw/2-2,center[1]-8,center[0]+tw/2+2,center[1]+8)
                    if not box(*rect).within(extent) or any(overlap(rect,r,4) for r in occupied):continue
                    if box(*rect).intersects(structures_px.buffer(3)):continue
                    if any(overlap(rect,r,3) for r in decoration_rects):continue
                    if box(*rect).buffer(2).intersects(trail_px):continue
                    chosen=(center,rect);break
                if chosen:break
            if chosen:break
        if p.get('label_pinned') and p.get('label_position_coordinates'):
            center=xy(PROJECT(*p['label_position_coordinates']))
            chosen=(center,(center[0]-tw/2-2,center[1]-8,center[0]+tw/2+2,center[1]+8))
        if not chosen:
            layout_issues.append({'severity':'review','kind':'unplaced_distance','feature_ids':[f['id']]})
            continue
        center,rect=chosen;occupied.append(rect)
        d.text(center,text,size,color=palette['distance'],halo=1.5)
        distance_report.append({'id':f['id'],'text':text,'center_px':center,'rect':rect,
                                'pinned':bool(p.get('label_pinned'))})

    d.layer('labels')
    for water_label,center,rect in water_label_specs:
        d.text(center,water_label['text'],sizes['water_label'],
               color=palette['water_label'],rotate=water_label.get('rotation_degrees',0),halo=.2)
    # Ground scale at frame midpoint latitude; the labels' distance units are miles.
    d.layer('page')
    latitude=(south+north)/2
    bar=profile['layout']['scale_miles']*1609.344/math.cos(math.radians(latitude))*s
    sx,sy=34,H-30
    d.path([(sx,sy),(sx+bar,sy)],stroke=palette['scale'],width=1.2)
    for xx in [sx,sx+bar]:d.path([(xx,sy-4),(xx,sy+4)],stroke=palette['scale'],width=1)
    d.text((sx+bar/2,sy-15),f"{profile['layout']['scale_miles']:g} mi",15,color=palette['scale'],halo=.5)

    for i,a in enumerate(place_report+distance_report):
        for b in (place_report+distance_report)[i+1:]:
            if overlap(a['rect'],b['rect'],0):
                layout_issues.append({'severity':'review','kind':'label_collision','feature_ids':[a['id'],b['id']]})
        if box(*a['rect']).intersects(trail_px):
            layout_issues.append({'severity':'review','kind':'label_over_trail','feature_ids':[a['id']]})
        if any(overlap(a['rect'],r,0) for r in symbol_rects+[w[2] for w in water_label_specs]):
            layout_issues.append({'severity':'review','kind':'label_over_symbol_or_water_name','feature_ids':[a['id']]})
    for f,g in trails+structures:
        if not visible.buffer(.01).covers(g):
            layout_issues.append({'severity':'review','kind':'feature_outside_frame','feature_ids':[f['id']]})

    visible_fields=[f['properties']['name'] for f,g in areas if g.intersects(visible)]
    report={'font_family':font_family,'hidden_label_ids':sorted(HIDDEN_LABEL_IDS),
            'hidden_feature_ids':sorted(HIDDEN_FEATURE_IDS),'framing_wgs84':[west,south,east,north],
            'canvas_px':[W,H],'features_rendered':len(features),'trail_count':len(trails),
            'visible_areas':visible_fields,'neighbors':neighbor_report,'labels':place_report,
            'distances':distance_report,'crossings':diamonds,'measurements':measurements,
            'terrain_coverage':coverage,'decorative_tree_count':trees,'decorative_grass_count':grasses,
            'background_contour_max_generalization_px':contour_max_shift_px,
            'source_geometry_mutated':False,
            'source_pinned_label_positions_preserved':all(
                math.dist(p['center_px'],xy(PROJECT(*p['source_label_position_coordinates'])))<1e-8
                for p in place_report if p['pinned'] and p['source_label_position_coordinates']),
            'illustrative_elements':'terrain color treatment; schematic tree and grass marks',
            'crossing_style_override':'open diamond for illustrated edition; core marker data unchanged',
            'scale_bar':{'miles':profile['layout']['scale_miles'],'ground_meters':profile['layout']['scale_miles']*1609.344,'pixel_length':bar,'latitude':latitude},
            'network':network_review(core,data),'layout_issues':layout_issues}
    return d,report


def main():
    from build_illustrated_map import main as build
    build()


if __name__=='__main__':main()
