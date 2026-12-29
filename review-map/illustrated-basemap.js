/* Geographic presentation only. Maintained features and label positions stay owned by the app. */
'use strict';
window.createIllustratedBasemap=({map,source,displayFeature,onReady,onError})=>{
  const config=window.MAP_STYLE;
  if(!config)return null;
  const ns='http://www.w3.org/2000/svg',catalog=config.catalog||{};
  const theme=matchMedia('(prefers-color-scheme: dark)');
  const pane=(name,z)=>{if(!map.getPane(name))map.createPane(name);map.getPane(name).style.zIndex=z;};
  for(const [name,z] of [['illustrated-fields',310],['illustrated-boundary',320],['illustrated-structures',370],['illustrated-trails',400],['illustrated-links',410],['illustrated-symbols',620]])pane(name,z);
  // Links are solid and the pane fades them together, so crossing links don't stack up darker.
  map.getPane('illustrated-links').style.opacity=.45;
  map.getPane('illustrated-symbols').style.pointerEvents='none';
  // The Terrain background's images fade over the same distance the illustrated image has baked in.
  {
    const a=map.project(config.terrain.bounds[0],0),b=map.project(config.terrain.bounds[1],0),fade=config.terrain.edge_blend_px/config.terrain.width_px;
    map.getContainer().style.setProperty('--terrain-fade-x',fade*100+'%');
    map.getContainer().style.setProperty('--terrain-fade-y',fade*(b.x-a.x)/(a.y-b.y)*100+'%');
  }
  const trailRenderer=L.svg({pane:'illustrated-trails'}),linkRenderer=L.svg({pane:'illustrated-links'}),selectedRenderer=L.svg({pane:'selected'});
  const background=L.layerGroup(),symbols=L.layerGroup().addTo(map);
  const image=L.imageOverlay(config.terrain.url,config.terrain.bounds,{pane:'terrain',opacity:1,className:'illustrated-relief',interactive:false,attribution:'USGS 3DEP'}).addTo(background);
  image.on('load',onReady);image.on('error',onError);
  const contours=L.geoJSON(window.CONTOUR_DATA,{pane:'contoursPane',interactive:false,
    filter:f=>f.properties.index||f.properties.elevation_ft%20===0,
    style:{color:config.light.contour,weight:config.sizes.contour,opacity:.24}}).addTo(background);
  let active=false,visible=[],crossings=[],frame=null;
  const palette=()=>config[theme.matches?'dark':'light'];
  const kind=f=>f.properties.feature_type||catalog.feature_types?.[f.id]||
    (f.properties.marker_style==='crossing-bars'?'crossing':
      ({'structure':'structure','destination area':'meadow','neighbor field':'neighbor_field'}[f.properties.place_role])||
      ({existing:'trail',boundary:'boundary'}[f.properties.category])||'landmark');
  const isCrossing=f=>kind(f)==='crossing';
  const xy=c=>L.CRS.EPSG3857.project(L.latLng(c[1],c[0]));
  function orientation(coordinate){
    const p=xy(coordinate);let best=null,distance=Infinity;
    for(const f of source.features.filter(f=>kind(f)==='trail')){
      const cs=displayFeature(f).geometry.coordinates.map(xy);
      for(let i=1;i<cs.length;i++){
        const d=L.LineUtil.pointToSegmentDistance(p,cs[i-1],cs[i]);
        if(d<distance&&cs[i-1].distanceTo(cs[i])>0){distance=d;best={cs,i};}
      }
    }
    if(!best)return 0;
    // Follow the trail 8 m each way, as the phone map does, so a bend or short segment can't skew the diamond.
    const {cs,i}=best,start=L.LineUtil.closestPointOnSegment(p,cs[i-1],cs[i]);
    const reach=8/Math.cos(coordinate[1]*Math.PI/180); // Web Mercator stretches ground distance by latitude.
    const along=(next,step)=>{
      let here=start,left=reach;
      for(;next>=0&&next<cs.length;next+=step){
        const length=here.distanceTo(cs[next]);
        if(length>=left)return here.add(cs[next].subtract(here).multiplyBy(left/length));
        left-=length;here=cs[next];
      }
      return here;
    };
    const a=along(i-1,-1),b=along(i,1);
    return Math.atan2(a.y-b.y,b.x-a.x);
  }
  function resolveCrossings(pointsVisible){
    const result=visible.filter(isCrossing).map(f=>({id:f.id,name:f.properties.name,coordinate:f.geometry.coordinates}));
    if(!pointsVisible)return [];
    const trails=source.features.filter(f=>kind(f)==='trail');
    function endpoints(ref){
      const exact=trails.find(f=>f.id===ref.feature_id);
      if(exact)return [exact.geometry.coordinates[ref.endpoint==='start'?0:exact.geometry.coordinates.length-1].slice(0,2)];
      return trails.filter(f=>[f.properties.split_from_feature_id,...(f.properties.parent_segment_ids||[]),...(f.properties.ancestor_segment_ids||[])].includes(ref.feature_id))
        .flatMap(f=>[f.geometry.coordinates[0].slice(0,2),f.geometry.coordinates.at(-1).slice(0,2)]);
    }
    for(const spec of catalog.derived_features||[]){
      if(spec.feature_type!=='crossing')continue;
      const a=endpoints(spec.anchor),b=spec.anchor.shared_with?endpoints(spec.anchor.shared_with):a;
      const common=[...new Map(a.filter(c=>b.some(d=>c[0]===d[0]&&c[1]===d[1])).map(c=>[c.join(','),c])).values()];
      // Removing one side retires an anchor; the crossing stays if a trail still passes through.
      const onTrails=trails.flatMap(f=>f.geometry.coordinates.map(c=>c.slice(0,2)));
      const coordinate=common.length===1?common[0]:spec.coordinates&&onTrails.find(c=>Math.abs(c[0]-spec.coordinates[0])<1e-8&&Math.abs(c[1]-spec.coordinates[1])<1e-8);
      if(coordinate)result.push({id:spec.id,name:spec.name,coordinate});
    }
    return result.map(c=>({...c,angle:orientation(c.coordinate)}));
  }
  function diamond(point,long,short,angle){
    const ux=Math.cos(angle),uy=Math.sin(angle),vx=-uy,vy=ux;
    return [[point.x+ux*long,point.y+uy*long],[point.x+vx*short,point.y+vy*short],
      [point.x-ux*long,point.y-uy*long],[point.x-vx*short,point.y-vy*short]];
  }
  function iconFor(record,size=24){
    const c=palette(),factor=config.sizes.crossing_scale*(size/24);
    const points=diamond({x:0,y:0},config.crossing.long_radius_px*factor,config.crossing.short_radius_px*factor,record.angle);
    const path=points.map((p,i)=>(i?'L':'M')+p.join(' ')).join(' ')+'Z';
    return L.divIcon({className:'crossing-marker illustrated-crossing',iconSize:[size,size],iconAnchor:[size/2,size/2],
      html:`<svg width="${size}" height="${size}" viewBox="-${size/2} -${size/2} ${size} ${size}" aria-hidden="true"><path d="${path}" fill="none" stroke="${c.paper}" stroke-width="3.4"/><path d="${path}" fill="none" stroke="${c.ink}" stroke-width="1.35"/></svg>`});
  }
  function maskRenderer(renderer,id){
    const svg=renderer?._container,group=renderer?._rootGroup;
    if(!svg||!group||!map._loaded)return;
    svg.querySelector('defs[data-illustrated-mask]')?.remove();
    if(!active){group.removeAttribute('mask');return;}
    const defs=document.createElementNS(ns,'defs');defs.dataset.illustratedMask='true';
    const mask=document.createElementNS(ns,'mask'),size=map.getSize().multiplyBy(3),min=map.containerPointToLayerPoint([0,0]).subtract(map.getSize());
    mask.id=id;mask.setAttribute('maskUnits','userSpaceOnUse');
    for(const [key,value] of Object.entries({x:min.x,y:min.y,width:size.x,height:size.y}))mask.setAttribute(key,value);
    const rect=document.createElementNS(ns,'rect');
    for(const [key,value] of Object.entries({x:min.x,y:min.y,width:size.x,height:size.y,fill:'white'}))rect.setAttribute(key,value);
    mask.append(rect);
    for(const c of crossings){
      const point=map.latLngToLayerPoint([c.coordinate[1],c.coordinate[0]]),factor=config.sizes.crossing_scale;
      const polygon=document.createElementNS(ns,'polygon');polygon.setAttribute('fill','black');
      polygon.setAttribute('points',diamond(point,config.crossing.gap_long_radius_px*factor,config.crossing.gap_short_radius_px*factor,c.angle).map(p=>p.join(',')).join(' '));mask.append(polygon);
    }
    defs.append(mask);svg.prepend(defs);group.setAttribute('mask',`url(#${id})`);
  }
  // Contours and streams stop where the terrain does; fade them out with the terrain image.
  function fadeContours(){fadePane('contoursPane','contour-fade');fadePane('hydroPane','hydro-fade');}
  function fadePane(paneName,id){
    const pane=map.getPane(paneName),svg=pane?.querySelector('svg'),group=svg?.querySelector('g');
    if(!svg||!group||!map._loaded)return;
    svg.querySelector('defs[data-terrain-fade]')?.remove();
    const [south_west,north_east]=config.terrain.bounds,a=map.latLngToLayerPoint(south_west),b=map.latLngToLayerPoint(north_east);
    const fraction=config.terrain.edge_blend_px/config.terrain.width_px;
    const defs=document.createElementNS(ns,'defs');defs.dataset.terrainFade='true';
    const node=(name,attributes,...children)=>{const element=document.createElementNS(ns,name);for(const [key,value] of Object.entries(attributes))element.setAttribute(key,value);element.append(...children);return element;};
    const gradient=(id,x1,y1,x2,y2,edge)=>node('linearGradient',{id,gradientUnits:'userSpaceOnUse',x1,y1,x2,y2},...[[0,'black'],[edge,'white'],[1-edge,'white'],[1,'black']].map(([offset,color])=>node('stop',{offset,'stop-color':color})));
    const min=map.containerPointToLayerPoint([0,0]).subtract(map.getSize()),size=map.getSize().multiplyBy(3);
    const area={maskUnits:'userSpaceOnUse',x:min.x,y:min.y,width:size.x,height:size.y},rect=attributes=>node('rect',{x:min.x,y:min.y,width:size.x,height:size.y,...attributes});
    // Height is scaled to width, so the same pixel fade is a smaller fraction of the taller side.
    const vertical=fraction*(b.x-a.x)/(a.y-b.y);
    defs.append(gradient(id+'-x',a.x,0,b.x,0,fraction),gradient(id+'-y',0,b.y,0,a.y,vertical),
      node('mask',{id:id+'-v',...area},rect({fill:`url(#${id}-y)`})),
      node('mask',{id,...area},rect({fill:`url(#${id}-x)`,mask:`url(#${id}-v)`})));
    svg.prepend(defs);group.setAttribute('mask',`url(#${id})`);
  }
  function redrawMasks(){
    if(frame!==null)cancelAnimationFrame(frame);
    frame=requestAnimationFrame(()=>{
      frame=null;fadeContours();maskRenderer(trailRenderer,'illustrated-trail-gaps');maskRenderer(selectedRenderer,'illustrated-selected-gaps');
      for(const layer of Object.values(map._layers))if(layer instanceof L.SVG&&layer.options.pane==='route-highlight')maskRenderer(layer,'illustrated-route-gaps');
    });
  }
  map.on('moveend zoomend resize cartographychange',redrawMasks);
  function update(features,pointsVisible){
    visible=features;crossings=resolveCrossings(pointsVisible);symbols.clearLayers();
    if(active){
      for(const c of crossings.filter(c=>(catalog.derived_features||[]).some(d=>d.id===c.id)))
        L.marker([c.coordinate[1],c.coordinate[0]],{pane:'illustrated-symbols',icon:iconFor(c),interactive:false,title:c.name}).addTo(symbols);
    }
    map.getContainer().dataset.crossingCount=String(crossings.length);redrawMasks();
  }
  function setMode(mode){
    active=mode==='illustrated';const c=palette(),element=map.getContainer();
    element.classList.toggle('illustrated-map',active);element.dataset.cartographyMode=mode;
    for(const [key,value] of Object.entries(c))element.style.setProperty('--carto-'+key.replaceAll('_','-'),value);
    if(active)element.style.setProperty('--map',c.map);else element.style.removeProperty('--map');
    image.setUrl(theme.matches?config.terrain.dark_url:config.terrain.url);
    contours.setStyle({color:c.contour,weight:config.sizes.contour,opacity:.24});
    if(active){background.addTo(map);if(image._image?.complete)onReady();}
    else{map.removeLayer(background);symbols.clearLayers();}
    redrawMasks();
  }
  function color(f,fallback){
    if(!active)return fallback;
    const c=palette();return ({trail:c.ink,meadow:c.meadow,neighbor_field:c.neighbor,structure:c.structure_stroke,boundary:c.boundary,crossing:c.ink})[kind(f)]||c.ink;
  }
  function styleFor(f,fallback){
    if(!active)return fallback;
    const c=palette(),type=kind(f),size=config.sizes;
    return {...fallback,color:color(f,fallback.color),opacity:type==='boundary'?.65:1,
      weight:type==='trail'?size.trail:type==='structure'?size.structure:type==='boundary'?size.boundary:1,
      ...(f.properties.meadow_connector?{lineCap:'butt'}:{}),stroke:!['meadow','neighbor_field'].includes(type),fill:['meadow','neighbor_field','structure'].includes(type),fillColor:type==='structure'?c.structure_fill:type==='neighbor_field'?c.neighbor:c.meadow,
      fillOpacity:f.geometry.type==='Polygon'&&type!=='boundary'?1:0};
  }
  return {get active(){return active;},get palette(){return palette();},background,trailRenderer,selectedRenderer,setMode,update,color,styleFor,isCrossing,redrawMasks,
    rendererFor:f=>active&&kind(f)==='potential'?trailRenderer:active&&kind(f)==='trail'?(f.properties.meadow_connector?linkRenderer:trailRenderer):undefined,
    paneFor:f=>active?f.properties.meadow_connector?'illustrated-links':({trail:'illustrated-trails',potential:'illustrated-trails',boundary:'illustrated-boundary',structure:'illustrated-structures',meadow:'illustrated-fields',neighbor_field:'illustrated-fields'})[kind(f)]:undefined,
    crossingIcon:(f,size=24)=>iconFor(crossings.find(c=>c.id===f.id)||{angle:orientation(f.geometry.coordinates)},size),
    // Meadow-colored under links, drawn after the white halos, covers their caps at the meadow's edge.
    halo:features=>active?L.geoJSON({type:'FeatureCollection',features:features.filter(f=>kind(f)==='trail').sort((a,b)=>!!a.properties.meadow_connector-!!b.properties.meadow_connector).map(displayFeature)},
      {renderer:trailRenderer,pane:'illustrated-trails',interactive:false,style:f=>({color:f.properties.meadow_connector?palette().meadow:palette().paper,weight:config.sizes.trail_halo,opacity:1,lineCap:f.properties.meadow_connector?'butt':'round',lineJoin:'round'})}):null};
};
