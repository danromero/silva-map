(async () => {
  'use strict';
  const $ = id => document.getElementById(id);
  if(window.MAP_PROPERTY?.name){document.title=window.MAP_PROPERTY.name;document.querySelector('.property-name').textContent=window.MAP_PROPERTY.name;}
  try{await window.loadApplicationMap();}catch(error){$('map-state').textContent=error.message;$('map-state').setAttribute('role','alert');const retry=document.createElement('button');retry.textContent='Reload';retry.onclick=()=>location.reload();$('map-state').append(retry);return;}
  const source = window.ONX_DATA;
  if (!window.L || !source?.features?.length || !window.MAP_CONFIG) {
    $('map-state').setAttribute('role', 'alert');
    $('map-state').textContent = 'Map data couldn’t load.';
    document.querySelectorAll('button,input,select').forEach(el=>{el.disabled=true;});
    const retry=document.createElement('button');retry.textContent='Reload';retry.addEventListener('click',()=>location.reload());$('map-state').append(retry);
    return;
  }
  const signature = window.MAP_CONFIG.sourceSignature;
  const property={prefix:'silva',pdf:'trail-map.pdf',openingPlaces:[],labelDirections:{},brook:null,referenceTrail:null,landmarkNeighbors:[],...window.MAP_PROPERTY};
  const referenceFeatures=source.features.filter(f=>f.properties.category==='reference'&&f.properties.render_on_map!==false);
  const renderedFeatures=source.features.filter(f=>f.properties.category!=='reference'&&f.properties.render_on_map!==false);
  // Meadow links join trails on the map and in routes; they aren't places to look up.
  const listedFeatures=renderedFeatures.filter(f=>!f.properties.meadow_connector);
  const storageKey = property.prefix+'-onx-review-v1-' + signature.slice(0, 12);
  const categories = {existing:'Trails', potential:'Potential trails', points:'Places', boundary:'Property boundary'};
  const categoryOrder = {points:0,existing:1,potential:2,boundary:3};
  const ids = new Set(source.features.map(f => f.id));
  const knownIds = new Set([...ids,...(window.RAW_MAP_DATA?.features||[]).map(f=>f.id)]);
  const byId = new Map(source.features.map(f => [f.id, f]));
  const labelDraftKey=property.prefix+'-label-layout-v1-'+signature.slice(0,12);
  let labelPositions={},editingLabels=false,editStartPositions={},labelDrags=[];
  let routeBuilder=null,trailImporter=null,trailRemover=null;
  const dragByElement=new WeakMap();
  try{const draft=JSON.parse(localStorage.getItem(labelDraftKey));if(draft?.source_signature===signature)for(const [id,c] of Object.entries(draft.positions||{}))if(byId.has(id)&&Array.isArray(c)&&c.length===2&&c.every(Number.isFinite))labelPositions[id]=c;}catch{}
  const reduceMotion=window.matchMedia('(prefers-reduced-motion: reduce)');
  const theme = window.matchMedia('(prefers-color-scheme: dark)');
  const css = token => getComputedStyle(document.documentElement).getPropertyValue(token).trim();
  let decisions = {}, selected = null, filter = 'all', overview = true, storageError = false;
  const visibility = {existing:true, potential:false, points:true, boundary:true};
  // Combining potential trails reloads the page, and the result shouldn't vanish with it.
  const potentialShownKey=property.prefix+'-potential-shown';
  try{visibility.potential=sessionStorage.getItem(potentialShownKey)==='1';}catch{}
  function checkedBackup(input) {
    if (!input || input.version !== 1 || input.source_signature !== signature || !input.decisions || typeof input.decisions !== 'object' || Array.isArray(input.decisions)) throw new Error('This backup belongs to a different map.');
    const clean = {};
    for (const [id,d] of Object.entries(input.decisions)) {
      if (!knownIds.has(id) || !d || !['keep','review','exclude'].includes(d.disposition) || !Object.hasOwn(categories,d.category) || typeof d.note !== 'string' || d.note.length > 10000) throw new Error('This backup contains invalid notes.');
      clean[id] = {disposition:d.disposition, category:d.category, note:d.note};
    }
    return clean;
  }
  try { const saved = JSON.parse(localStorage.getItem(storageKey)); if(saved) decisions = checkedBackup(saved); } catch { storageError = true; }
  if(location.protocol!=='file:'){
    if(Object.keys(decisions).length){
      try{const merged=await window.applicationRequest('/api/notes',{action:'merge_legacy',entries:Object.entries(decisions).map(([feature_id,value])=>({feature_id,value}))});window.APPLICATION_NOTES=merged.notes;}
      catch{storageError=true;}
    }
    const saved=window.APPLICATION_NOTES||{};
    for(const [id,value] of Object.entries(saved))if(knownIds.has(id))decisions[id]={category:value.category,disposition:value.disposition,note:value.note};
  }
  let noteStore=null,detailId=null;
  function noteStatus(){
    const status=$('note-status'),noteId=detailId||selected;if(!status||!noteId||!noteStore)return;
    const value=noteStore.status(noteId);status.replaceChildren(document.createTextNode(value.text));status.setAttribute('role',value.error?'alert':'status');
    if(value.error){
      const id=noteId;
      const retry=document.createElement('button');retry.textContent=value.conflict?'Keep my text':'Retry save';retry.onclick=()=>value.conflict?noteStore.resolve(id,true):noteStore.retry();status.append(retry);
      if(value.conflict){const saved=document.createElement('button');saved.textContent='Use saved note';saved.onclick=async()=>{await noteStore.resolve(id,false);if(detailId===id)routeBuilder.renderCardAgain();else renderInspector(byId.get(id));};status.append(saved);}
    }
  }
  if(location.protocol!=='file:'){noteStore=window.createApplicationNotes({decisions,knownIds,signature,onChange:noteStatus});if(storageError)noteStore.saveAll();}
  const decision = f => decisions[f.id] || {disposition:f.properties.disposition, category:f.properties.category, note:''};
  const current = f => ({...f.properties, suggested_category:f.properties.category, category:decision(f).category, disposition:decision(f).disposition, review_note:decision(f).note});
  const backup = () => ({version:1, source_signature:signature, source_file:window.MAP_CONFIG.sourceFile, saved_at:new Date().toISOString(), decisions});
  function save() {
    try { localStorage.setItem(storageKey,JSON.stringify(backup())); storageError = false; }
    catch { storageError = true; }
    if(noteStore){noteStore.saveAll();noteStatus();return;}
    const status = $('note-status');
    if(status) { status.textContent = storageError ? 'Couldn’t save. Export a backup.' : 'Saved'; status.style.color = storageError ? css('--danger') : ''; }
  }
  // SVG paths let clicks reach features across ordered panes; a Canvas surface blocks lower panes.
  // The map is the default view. The list stays out of the way until asked for, then is remembered.
  function setList(open){document.body.classList.toggle('list-collapsed',!open);$('list-button').setAttribute('aria-expanded',String(open));try{localStorage.setItem(property.prefix+'-list-open',open?'1':'0');}catch{}}
  let listOpen=false;try{listOpen=localStorage.getItem(property.prefix+'-list-open')==='1';}catch{}
  setList(listOpen);
  $('list-button').addEventListener('click',()=>setList(document.body.classList.contains('list-collapsed')));
  // SVG layers redraw only when a move ends, so draw a full view beyond each edge to keep a drag from showing a cut-off.
  // The illustrated masks cover the same area: keep them in step if this changes.
  L.Renderer.mergeOptions({padding:1});
  const map = L.map('map',{zoomControl:false,preferCanvas:false,maxZoom:21,zoomSnap:.25,zoomDelta:.5,zoomAnimation:true,fadeAnimation:false,markerZoomAnimation:true});
  const {
    labels:labelStyle={size:11,overview_margin:.35,fade_duration_ms:200,max_gap:26,leader_gap:12},
    zoom:labelZoom={place_labels:15,compact_labels:16,neighbor_labels:17,distances:18},
    compact_label_ids:compactLabelIDs=[]
  }=window.MAP_STYLE||{};
  map.getContainer().style.setProperty('--map-label-size',labelStyle.size+'px');
  map.getContainer().style.setProperty('--label-fade',labelStyle.fade_duration_ms+'ms');
  let fittedZoom=Infinity;
  map.attributionControl.setPrefix(false);
  L.control.zoom({position:'topright'}).addTo(map);
  const milesScale=L.control.scale({imperial:true,metric:false,position:'bottomleft'});
  milesScale._updateImperial=function(maxMeters){const maximum=maxMeters/1609.344;this._iScale.style.display=maximum>=.1?'block':'none';if(maximum<.1)return;const power=10**Math.floor(Math.log10(maximum));const value=[1,2,3,5,10].map(n=>n*power).filter(n=>n<=maximum).pop();this._updateScale(this._iScale,value.toFixed(1)+' mi',value/maximum);};
  milesScale.addTo(map);
  for(const [name,z] of [['terrain',250],['contoursPane',300],['hydroPane',340],['selected',450]]) { map.createPane(name); map.getPane(name).style.zIndex=z; }
  map.getPane('selected').style.pointerEvents='none';
  const fitPadding={topLeft:[28,40],bottomRight:[60,40]};
  // The map opens on the places property.js names, not on the whole property.
  const openingFeatureNames=new Set(property.openingPlaces);
  const openingPadding={topLeft:[56,44],bottomRight:[72,88]};
  const boundsOf=features=>L.geoJSON({type:'FeatureCollection',features}).getBounds();
  const wholeBounds=()=>boundsOf(renderedFeatures.filter(f=>!f.properties.exclude_from_fit));
  // Terrain ends at the elevation crop, so zooming and panning stop where the screen would run past it. Fit always
  // works, and a location or import preview beyond the terrain widens the area while it is in use.
  const terrainArea=window.TERRAIN?.display_layers&&L.latLngBounds(window.TERRAIN.display_layers.hillshade.bounds);
  let locationOutside=null,importArea=null,clampingZoom=false;
  function applyViewLimits(){
    if(!terrainArea)return;
    const whole=wholeBounds();
    if(importArea)whole.extend(importArea);
    // getBoundsZoom clamps its answer to the current minimum, so clear that first.
    map.options.minZoom=0;
    const fit=map.getBoundsZoom(whole,false,L.point(fitPadding.topLeft).add(fitPadding.bottomRight));
    const minZoom=Math.min(fit,map.getBoundsZoom(terrainArea,true));
    // setMinZoom would otherwise animate up to it, leaving overlays out of step during a resize.
    // Its zoomstart isn't the owner leaving the opening view: a window that grows would otherwise stay at this minimum.
    if(map._loaded&&map.getZoom()<minZoom){clampingZoom=true;try{map.setZoom(minZoom,{animate:false});}finally{clampingZoom=false;}}
    map.setMinZoom(minZoom);
    const area=L.latLngBounds(terrainArea.getSouthWest(),terrainArea.getNorthEast()).extend(whole);
    if(locationOutside)area.extend(locationOutside);
    // setMaxBounds would otherwise animate there, leaving overlays out of step during a resize.
    if(map._loaded)map.panInsideBounds(area,{animate:false});
    map.setMaxBounds(area);
  }
  function allowViewOf(area){importArea=area;applyViewLimits();}
  map.on('resize',applyViewLimits);
  let overviewView=openingView;
  function showOverview(view,bounds,padding){
    stopFollowing();
    applyViewLimits();
    fittedZoom=map.getBoundsZoom(wholeBounds(),false,L.point(fitPadding.topLeft).add(fitPadding.bottomRight));
    map.fitBounds(bounds,{paddingTopLeft:padding.topLeft,paddingBottomRight:padding.bottomRight,animate:false});
    overviewView=view;
    overview=true;
    updateFitControl();
    scheduleLabels();
  }
  function fitAll(){showOverview(fitAll,wholeBounds(),fitPadding);}
  function openingView(){
    const features=renderedFeatures.filter(f=>openingFeatureNames.has(f.properties.name));
    if(features.length<2){fitAll();return;}
    showOverview(openingView,boundsOf(features),openingPadding);
  }
  // One control both ways: Fit shows every trail, and while they're showing it reads Home and goes back to the opening view.
  function showingAll(){return overview&&overviewView===fitAll;}
  function updateFitControl(){const home=showingAll();$('fit').textContent=home?'Home':'Fit';$('fit').setAttribute('aria-label',home?'Back to the opening view':'Fit trail network');}
  function fitOrHome(){if(showingAll())openingView();else fitAll();}
  function leaveOverview(){if(clampingZoom)return;overview=false;updateFitControl();}
  $('fit').addEventListener('click',fitOrHome);
  map.on('dragstart zoomstart',leaveOverview);

  const locate=$('locate'), gpsStatus=$('location-status');
  let gpsWatch=null, following=false, followRequested=false, gpsTrouble=false, gpsStale=null, locationDot=null;
  function updateLocate(message='') {
    locate.dataset.trouble=String(gpsTrouble);
    locate.setAttribute('aria-pressed',String(following));
    const action=following||followRequested?'Stop following your location':'Follow your location';
    locate.setAttribute('aria-label',action);
    locate.title=message||action;
    gpsStatus.textContent=message;
  }
  function stopFollowing() {
    following=false;
    followRequested=false;
    if(locationOutside){locationOutside=null;applyViewLimits();}
    updateLocate(gpsStatus.textContent);
  }
  function acceptLocation({coords,timestamp}) {
    clearTimeout(gpsStale);
    if(coords.accuracy>35||Date.now()-timestamp>15000){
      gpsTrouble=true;
      updateLocate('Weak or stale GPS signal');
      return;
    }
    gpsTrouble=false;
    const point=L.latLng(coords.latitude,coords.longitude);
    if(!locationDot) locationDot=L.circleMarker(point,{pane:'selected',interactive:false,radius:6,color:'#fff',weight:2,fillColor:'#007aff',fillOpacity:1}).addTo(map);
    else locationDot.setLatLng(point);
    if(followRequested){
      const outside=terrainArea&&!terrainArea.contains(point)?point:null;
      if(outside||locationOutside){locationOutside=outside;applyViewLimits();}
      const zoom=following?map.getZoom():Math.max(18,map.getZoom());
      following=true;
      leaveOverview();
      map.setView(point,zoom,{animate:false});
    }
    updateLocate();
    gpsStale=setTimeout(()=>{gpsTrouble=true;updateLocate('GPS unavailable');},Math.max(0,15000-(Date.now()-timestamp)));
  }
  locate.addEventListener('click',()=>{
    if(followRequested){stopFollowing();return;}
    if(!navigator.geolocation){
      gpsTrouble=true;
      updateLocate('Location unavailable in this browser');
      return;
    }
    followRequested=true;
    updateLocate('Finding location…');
    if(gpsWatch!==null) navigator.geolocation.clearWatch(gpsWatch);
    gpsWatch=navigator.geolocation.watchPosition(acceptLocation,error=>{
      clearTimeout(gpsStale);
      gpsTrouble=true;
      if(error.code===1) stopFollowing();
      updateLocate(error.code===1?'Location access is off':'GPS unavailable');
    },{enableHighAccuracy:true,maximumAge:0,timeout:10000});
  });
  map.on('dragstart',stopFollowing);
  addEventListener('pagehide',()=>{
    if(gpsWatch!==null) navigator.geolocation.clearWatch(gpsWatch);
    clearTimeout(gpsStale);
    gpsWatch=null;
    stopFollowing();
  });
  let tileErrors=0;
  const baseLayers = {
    topo:L.tileLayer('https://basemap.nationalmap.gov/arcgis/rest/services/USGSTopo/MapServer/tile/{z}/{y}/{x}',{maxNativeZoom:19,maxZoom:21,attribution:'USGS Topo'}),
    imagery:L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',{maxNativeZoom:19,maxZoom:21,attribution:'Esri, Vantor, Earthstar, GIS community'})
  };
  for(const layer of Object.values(baseLayers)) {
    layer.on('tileerror',()=>{if(++tileErrors>=3) $('basemap-status').hidden=false;});
    layer.on('tileload',()=>{tileErrors=0;$('basemap-status').hidden=true;});
  }
  const cartography=window.createIllustratedBasemap?.({map,source,displayFeature:f=>displayFeature(f),
    onReady:()=>{terrainReady=true;updateLoading();},onError:()=>{terrainReady=true;updateLoading();$('basemap-status').hidden=false;}});
  const woodland=L.layerGroup();
  function setBackground() {
    Object.values(baseLayers).forEach(layer=>map.removeLayer(layer));
    map.removeLayer(woodland);
    if($('basemap').value==='illustrated'&&!cartography)$('basemap').value='woodland';
    cartography?.setMode($('basemap').value);
    hydro.setStyle(hydroStyle);
    if($('basemap').value==='woodland') woodland.addTo(map);
    else baseLayers[$('basemap').value]?.addTo(map);
    $('basemap-status').hidden=true;
  }
  $('basemap').addEventListener('change',()=>{setBackground();applyTheme();});
  $('use-terrain').addEventListener('click',()=>{$('basemap').value='woodland';setBackground();applyTheme();});
  function hydroStyle(f){return {color:cartography?.active?cartography.palette.water:css('--water'),weight:property.brook&&f.properties.gnis_name===property.brook?1.5:1,opacity:.9,dashArray:cartography?.active?null:'4 3'};}
  const hydro=L.geoJSON(window.HYDRO_DATA,{pane:'hydroPane',style:f=>hydroStyle(f),onEachFeature:(f,l)=>{
    const label=document.createElement('span');label.textContent=f.properties.gnis_name||'Tributary';l.bindTooltip(label,{sticky:true});
  }}).addTo(map);
  $('hydro').addEventListener('change',()=>{$('hydro').checked?hydro.addTo(map):map.removeLayer(hydro);scheduleLabels();});
  const terrain=window.TERRAIN;
  let terrainReady=!terrain?.display_layers;
  let mapReady=false;
  function updateLoading(){if(mapReady&&terrainReady)$('map-state').hidden=true;}
  map.whenReady(()=>{mapReady=true;updateLoading();});
  let indexContours=null, detailedContours=null;
  if(terrain?.display_layers) {
    const relief=terrain.display_layers.hillshade;
    const image=L.imageOverlay(relief.url,relief.bounds,{pane:'terrain',opacity:.22,className:'woodland-relief',attribution:'USGS 3DEP'});
    image.on('load',()=>{terrainReady=true;updateLoading();});
    image.on('error',()=>{terrainReady=true;updateLoading();$('basemap-status').hidden=false;});
    image.addTo(woodland);
    $('terrain-controls').hidden=false;
    for(const key of ['hillshade','slope']) {
      const layer=terrain.display_layers[key];
      const overlay=L.imageOverlay(layer.url,layer.bounds,{pane:'terrain',opacity:key==='hillshade'?.5:.65,className:key==='hillshade'?'hillshade-layer':'slope-layer',attribution:'USGS 3DEP'});
      $(key).addEventListener('change',()=>{$(key).checked?overlay.addTo(map):map.removeLayer(overlay);});
    }
    // The elevation survey's name and year, from its first tile's title: "USGS one meter x1y2 <survey>".
    const tile=terrain.sources?.[0],project=tile?.title?.match(/\bx\d+y\d+\s+(.+)$/)?.[1],published=tile?.publication_date?.slice(0,4);
    const survey=(project?`, ${project}`:'')+(published?`, published ${published}`:'');
    $('terrain-description').textContent=`USGS 1 m bare-earth DEM${survey}. The checked crop has complete coverage. Terrain shows 50 ft index contours; 10 ft contours and slope are optional. Slope is land-surface slope, not trail grade. Vertical datum needs confirmation before survey integration.`;
  }
  if(window.CONTOUR_DATA) {
    indexContours=L.geoJSON(window.CONTOUR_DATA,{pane:'contoursPane',interactive:false,filter:f=>f.properties.index,style:()=>({color:css('--contour'),weight:.6,opacity:.22})}).addTo(woodland);
    detailedContours=L.geoJSON(window.CONTOUR_DATA,{pane:'contoursPane',interactive:false,style:f=>({color:css('--contour'),weight:f.properties.index?.8:.5,opacity:f.properties.index?.5:.3})});
    $('contours').addEventListener('change',()=>{$('contours').checked?detailedContours.addTo(map):map.removeLayer(detailedContours);});
  } else $('contours').closest('label').hidden=true;
  setBackground();
  const addedLayers=(window.MAP_CONFIG.layers||[]).map(layer=>({...layer,pane:'added-'+layer.id,z:332,style:()=>({color:layer.color,weight:1.2,opacity:.8,fillOpacity:.2})}));
  const referenceLayers=[
    ...addedLayers,
    {id:'stone-walls',name:'Stone walls',visible:true,z:335,style:()=>({color:css('--secondary'),weight:.75,opacity:.28})},
    ...(addedLayers.some(layer=>layer.id==='wetlands')?[]:[{id:'wetlands',name:'Wetlands',visible:false,z:330,style:()=>({color:css('--water'),weight:1,opacity:.65,fillOpacity:.22})}]),
    ...(property.referenceTrail?[{...property.referenceTrail,visible:true,z:350,style:()=>({color:theme.matches?'#e6aa92':'#923f36',weight:2,dashArray:'5 4',opacity:.88})}]:[])
  ];
  for(const layer of referenceLayers){
    const features=referenceFeatures.filter(f=>f.properties.reference_layer===layer.id);
    if(!features.length)continue;
    const pane=layer.pane||layer.id;
    map.createPane(pane).style.zIndex=layer.z;
    layer.overlay=L.geoJSON(features,{pane,style:layer.style,pointToLayer:(feature,at)=>L.circleMarker(at,{pane,radius:4}),
      onEachFeature:(feature,path)=>{const name=document.createElement('span');name.textContent=feature.properties.name;path.bindTooltip(name,{sticky:true});}});
    if(layer.visible)layer.overlay.addTo(map);
  }
  // Zones are read only here and load when first shown, so opening the map never waits on them. Editing is on the hosted map.
  const zoneLayer=L.layerGroup();
  let zoneLines=null,zoneNames=[],zonesLoading=null;
  map.createPane('zonesPane').style.zIndex=345;
  const zoneStyle=()=>({color:cartography?.active?cartography.palette.ink:css('--ink'),weight:1.5,opacity:.7,dashArray:'.1 4',lineCap:'round'});
  function drawZones({lines,zones}){
    zoneLines=L.polyline(lines.map(line=>line.map(([lng,lat])=>[lat,lng])),{pane:'zonesPane',interactive:false,...zoneStyle()}).addTo(zoneLayer);
    zoneNames=zones.map(({name,label})=>{
      const text=document.createElement('span');text.textContent=name;
      return {text,marker:L.marker([label[1],label[0]],{pane:'zonesPane',interactive:false,keyboard:false,icon:L.divIcon({className:'zone-name',iconSize:null,html:text})}).addTo(zoneLayer)};
    });
  }
  const groups={existing:L.featureGroup().addTo(map),potential:L.featureGroup().addTo(map),points:L.featureGroup().addTo(map),boundary:L.featureGroup().addTo(map)};
  const highlight=L.featureGroup().addTo(map), labelLeaders=L.featureGroup().addTo(map);
  const smoothedById=new Map((window.SMOOTHED_TRAILS?.features||[]).map(f=>[f.id,f]));
  const waypointLabels=[];
  const labelDirections=property.labelDirections;
  const displayFeature=f=>$('smooth-trails').checked?(smoothedById.get(f.id)||f):f;
  // A property polygon is data; its map hit area is only the dashed outline.
  // Leaflet Canvas tests polygon interiors even when fill is disabled.
  const mapFeature=f=>f.properties.category==='boundary'&&f.geometry.type==='Polygon'
    ?{...f,geometry:{type:'MultiLineString',coordinates:f.geometry.coordinates}}:displayFeature(f);
  const mapOrder=f=>f.properties.parcel_role==='neighbor'?-1:f.properties.category==='boundary'?0:f.properties.place_role==='neighbor field'?1:f.geometry.type==='Polygon'&&f.properties.place_role!=='structure'?2:['existing','potential'].includes(f.properties.category)?3:4;
  const categoryColor=f=>f.properties.category==='boundary'?'--secondary':f.geometry.type==='LineString'?'--trail':f.properties.place_role==='neighbor field'||/meadow/i.test(f.properties.name)?'--meadow':/brook|water|crossing/i.test(f.properties.name)?'--water':'--point';
  const color=f=>$('source-colors').checked&&/^rgba?\([\d., ]+\)$/.test(f.properties.color||'')?f.properties.color:(cartography?.color(f,css(categoryColor(f)))||css(categoryColor(f)));
  const isCrossing=f=>cartography?.isCrossing(f)||f.properties.marker_style==='crossing-bars';
  function crossingIcon(f,size=cartography?.active?24:14){if(cartography?.active)return cartography.crossingIcon(f,size);const angle=-(f.properties.marker_angle_deg||0);return L.divIcon({className:'crossing-marker',iconSize:[size,size],iconAnchor:[size/2,size/2],html:`<svg xmlns="http://www.w3.org/2000/svg" width="${size}" height="${size}" viewBox="-7 -7 14 14" aria-hidden="true"><g transform="rotate(${angle})" fill="none" stroke-linecap="round"><path d="M-4.5 -1.8H4.5M-4.5 1.8H4.5" stroke="${css('--map')}" stroke-width="3.1"/><path d="M-4.5 -1.8H4.5M-4.5 1.8H4.5" stroke="${color(f)}" stroke-width="1.2"/></g></svg>`});}
  const pointLayer=(f,ll)=>isCrossing(f)?L.marker(ll,{icon:crossingIcon(f),title:f.properties.name}):L.circleMarker(ll,{radius:4,color:color(f),fillColor:css('--map'),fillOpacity:1,weight:1.5});
  const legacyFeatureStyle=f=>({color:color(f),weight:f.properties.place_role==='neighbor field'?1:f.geometry.type==='Polygon'||f.properties.category==='boundary'?1.5:2.5,dashArray:f.properties.category==='boundary'?'6 5':null,opacity:f.properties.place_role==='neighbor field'?.7:.95,fill:f.geometry.type==='Polygon'&&f.properties.category!=='boundary',fillColor:color(f),fillOpacity:f.geometry.type==='Polygon'?(f.properties.place_role==='neighbor field'?.10:.18):0,lineCap:'round',lineJoin:'round'});
  const featureStyle=f=>({...cartography?.styleFor(f,legacyFeatureStyle(f))||legacyFeatureStyle(f),color:color(f),...(f.properties.meadow_connector&&!cartography?.active?{opacity:.45}:{}),// Thin, faint and dashed, as on the phone, so the owner's line leads.
    ...(f.properties.parcel_role==='neighbor'?{weight:.7,dashArray:'1.4 2.1',opacity:.36}:{}),...(f.properties.category==='potential'?{weight:2,dashArray:'4 6',lineCap:'butt',opacity:.85}:{})});
  let labelFrame=null;
  const LABEL_SETTLE_MS=120;let labelSettle=null;
  // Leaflet uses 256 px tiles and MapLibre uses 512 pt tiles.
  // Placement order: earlier labels claim space first, so neighbor names yield to the property's own.
  function labelPlacementZoom(f){
    const zoom=f.properties.distance_label_visible?labelZoom.distances:
      f.properties.place_role==='neighbor field'?labelZoom.neighbor_labels:
      compactLabelIDs.includes(f.id)?labelZoom.compact_labels:labelZoom.place_labels;
    return Math.max(fittedZoom+labelStyle.overview_margin,zoom+1);
  }
  const isNeighborField=f=>f.properties.place_role==='neighbor field';
  const isOverviewPlace=f=>!f.properties.distance_label_visible&&!compactLabelIDs.includes(f.id)&&(f.properties.name==='House'||f.properties.place_role==='destination area');
  // Zoomed out, the house, meadows and neighboring fields orient the map. Neighbor names then step aside for detail.
  const minLabelZoom=f=>isOverviewPlace(f)||(isNeighborField(f)&&!f.properties.distance_label_visible)?0:labelPlacementZoom(f);
  // A small meadow boxed in by trails may need its name farther out, joined by a leader line.
  const OVERVIEW_PLACE_REACH=96;
  const NEIGHBOR_LABEL_MAX_ZOOM=17.5, LANDMARK_NEIGHBORS=new Set(property.landmarkNeighbors);
  const neighborLabelRetired=(f,zoom)=>isNeighborField(f)&&!LANDMARK_NEIGHBORS.has(f.properties.name)&&zoom>=NEIGHBOR_LABEL_MAX_ZOOM;
  // USGS flowlines joined end to end, so the name can follow the brook across reach boundaries.
  const brookChains=(()=>{
    const pieces=(window.HYDRO_DATA?.features||[]).filter(f=>property.brook&&f.properties.gnis_name===property.brook&&f.geometry.type==='LineString').map(f=>[...f.geometry.coordinates]);
    const key=c=>c.join(),chains=[];
    while(pieces.length){
      const chain=pieces.pop();
      for(let joined=true;joined;){
        joined=false;
        for(let i=pieces.length-1;i>=0;i--){
          if(key(pieces[i][0])===key(chain.at(-1))){chain.push(...pieces.splice(i,1)[0].slice(1));joined=true;}
          else if(key(pieces[i].at(-1))===key(chain[0])){chain.unshift(...pieces.splice(i,1)[0].slice(0,-1));joined=true;}
        }
      }
      chains.push(chain);
    }
    return chains;
  })();
  const brookLabel=L.marker([0,0],{pane:'hydroPane',interactive:false,keyboard:false,icon:L.divIcon({className:'brook-label',iconSize:null,html:Object.assign(document.createElement('span'),{textContent:property.brook||''})})}).addTo(map);
  let brookAnchor=null;
  function placeBrookLabel(bounds,occupied,trailLines){
    const el=brookLabel.getElement(),span=el?.firstElementChild;
    if(!span)return;
    if(editingLabels||!$('waypoint-labels').checked||!map.hasLayer(hydro)){el.dataset.visible='false';return;}
    const width=span.offsetWidth,height=span.offsetHeight,inset=8;
    const view=L.bounds([0,0],[bounds.width,bounds.height]);
    const trailSegments=[];
    for(const line of trailLines)for(let i=1;i<line.length;i++)if(L.LineUtil.clipSegment(line[i-1],line[i],view,false))trailSegments.push([line[i-1],line[i]]);
    const previous=brookAnchor&&map.latLngToContainerPoint(brookAnchor),target=previous||view.getCenter();
    let best=null;
    for(const chain of brookChains){
      const points=chain.map(([lng,lat])=>map.latLngToContainerPoint([lat,lng])),lengths=[0];
      for(let i=1;i<points.length;i++)lengths.push(lengths[i-1]+points[i].distanceTo(points[i-1]));
      const total=lengths.at(-1);
      const at=distance=>{
        let i=1;while(i<points.length-1&&lengths[i]<distance)i++;
        const t=(distance-lengths[i-1])/Math.max(lengths[i]-lengths[i-1],1e-6);
        return L.point(points[i-1].x+(points[i].x-points[i-1].x)*t,points[i-1].y+(points[i].y-points[i-1].y)*t);
      };
      for(let i=1;i<points.length;i++){
        if(!L.LineUtil.clipSegment(points[i-1],points[i],view,false))continue;
        for(let d=Math.max(lengths[i-1],width/2);d<=Math.min(lengths[i],total-width/2);d+=24){
          const a=at(d-width/2),b=at(d+width/2);
          if(a.distanceTo(b)<width*.93)continue;
          let angle=Math.atan2(b.y-a.y,b.x-a.x);
          if(Math.cos(angle)<0)angle+=Math.PI;
          const ux=Math.cos(angle),uy=Math.sin(angle);
          for(const side of [-1,1]){
            const gap=side*(height/2+5),center=L.point((a.x+b.x)/2-uy*gap,(a.y+b.y)/2+ux*gap);
            const score=center.distanceTo(target);
            if(best&&score>=best.score)continue;
            const steps=Math.ceil(width/height);
            const clear=Array.from({length:steps+1},(_,n)=>n/steps-.5).every(t=>{
              const x=center.x+ux*t*width,y=center.y+uy*t*width,r=height/2+2;
              if(x-r<inset||y-r<inset||x+r>bounds.width-inset||y+r>bounds.height-inset)return false;
              if(occupied.some(o=>x+r>o.x&&x-r<o.x+o.w&&y+r>o.y&&y-r<o.y+o.h))return false;
              const box=L.bounds([x-r,y-r],[x+r,y+r]);
              return !trailSegments.some(([p,q])=>L.LineUtil.clipSegment(p,q,box,false));
            });
            if(clear)best={center,angle,score};
          }
        }
      }
    }
    el.dataset.visible=String(!!best);
    if(!best)return;
    brookAnchor=map.containerPointToLatLng(best.center);
    brookLabel.setLatLng(brookAnchor);
    span.style.setProperty('--brook-angle',best.angle+'rad');
  }
  function setLabelVisible(el,visible){
    el.dataset.visible=String(visible);
    el.setAttribute('aria-hidden',String(!visible));
  }
  function scheduleLabels(){if(labelFrame!==null)cancelAnimationFrame(labelFrame);labelFrame=requestAnimationFrame(layoutLabels);}
  const labelPosition=f=>labelPositions[f.id]||f.properties.label_position_coordinates;
  function pointAlongTrail(f,fraction){const cs=f.geometry.coordinates,lengths=cs.slice(1).map((c,i)=>L.latLng(cs[i][1],cs[i][0]).distanceTo(L.latLng(c[1],c[0])));let remaining=lengths.reduce((a,b)=>a+b,0)*fraction;for(let i=0;i<lengths.length;i++){if(remaining<=lengths[i]){const t=remaining/lengths[i];return L.latLng(cs[i][1]+(cs[i+1][1]-cs[i][1])*t,cs[i][0]+(cs[i+1][0]-cs[i][0])*t);}remaining-=lengths[i];}return L.latLng(cs.at(-1)[1],cs.at(-1)[0]);}
  function storeLabelDraft(){try{localStorage.setItem(labelDraftKey,JSON.stringify({version:1,source_signature:signature,positions:labelPositions}));}catch{}}
  function labelMessage(message){$('label-edit-status').hidden=!message;$('label-edit-status').textContent=message;}
  function drawLabelLeaders(){
    const origin=map.getContainer().getBoundingClientRect();
    for(const entry of waypointLabels){
      const {marker,f}=entry, el=marker.getTooltip()?.getElement();
      let visible=false;
      if(el?.dataset.visible==='true'){
        const p=map.latLngToContainerPoint(marker.getLatLng()), w=el.offsetWidth, h=el.offsetHeight;
        const b=editingLabels?el.getBoundingClientRect():null;
        const x=b?b.left-origin.left:p.x+entry.offset.x-w/2;
        const y=b?b.top-origin.top:p.y+entry.offset.y-h/2;
        const q=L.point(Math.max(x,Math.min(p.x,x+w)),Math.max(y,Math.min(p.y,y+h)));
        const gap=p.distanceTo(q);
        const saved=editingLabels&&labelPosition(f);
        if(gap>0&&(saved||(!f.properties.distance_label_visible&&gap>labelStyle.leader_gap))){
          const start=saved?p:p.add(q.subtract(p).multiplyBy(Math.min(8,gap)/gap));
          const endpoints=[map.containerPointToLatLng(start),map.containerPointToLatLng(q)];
          if(!entry.leader){
            entry.leader=L.polyline(endpoints,{color:cartography?.active?cartography.palette.leader:css('--secondary'),weight:.7,interactive:false,pane:'hydroPane',className:'map-label-leader'}).addTo(labelLeaders);
            getComputedStyle(entry.leader.getElement()).opacity;
          }else entry.leader.setLatLngs(endpoints);
          visible=true;
        }
      }
      if(entry.leader) entry.leader.getElement().dataset.visible=String(visible);
    }
  }
  function bindLabelDrag(marker,f){
    const el=marker.getTooltip()?.getElement();if(!el)return;
    let draggable=dragByElement.get(el);
    if(!draggable){
      draggable=new L.Draggable(el);dragByElement.set(el,draggable);labelDrags.push(draggable);
      L.DomEvent.disableClickPropagation(el);L.DomEvent.disableScrollPropagation(el);
      const capture=()=>{const b=el.getBoundingClientRect(),origin=map.getContainer().getBoundingClientRect();const ll=map.containerPointToLatLng(L.point(b.left-origin.left+b.width/2,b.top-origin.top+b.height/2));labelPositions[f.id]=[ll.lng,ll.lat];};
      draggable.on('dragstart',()=>{map.dragging.disable();if(labelFrame!==null){cancelAnimationFrame(labelFrame);labelFrame=null;}});
      draggable.on('drag',()=>{capture();drawLabelLeaders();});
      draggable.on('dragend',()=>{capture();map.dragging.enable();storeLabelDraft();scheduleLabels();labelMessage('Position set. Save labels when ready.');});
      el.addEventListener('keydown',event=>{if(!editingLabels||!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(event.key))return;event.preventDefault();const b=el.getBoundingClientRect(),origin=map.getContainer().getBoundingClientRect(),n=event.shiftKey?10:2;const ll=map.containerPointToLatLng(L.point(b.left-origin.left+b.width/2+(event.key==='ArrowLeft'?-n:event.key==='ArrowRight'?n:0),b.top-origin.top+b.height/2+(event.key==='ArrowUp'?-n:event.key==='ArrowDown'?n:0)));labelPositions[f.id]=[ll.lng,ll.lat];storeLabelDraft();scheduleLabels();});
    }
    const description=f.properties.distance_label_visible?'Distance '+f.properties.distance_label_text+' for '+f.properties.name:f.properties.name;
    el.tabIndex=editingLabels?0:-1;el.setAttribute('aria-label',editingLabels?'Move '+description:description);
    editingLabels?draggable.enable():draggable.disable();
  }
  function layoutLabels(){
    labelFrame=null;
    if(!Number.isFinite(map.getZoom()))return;
    const bounds=map.getContainer().getBoundingClientRect(),occupied=[{x:bounds.width-60,y:0,w:60,h:216}];
    if(!$('inspector').hidden){const b=$('inspector').getBoundingClientRect();occupied.push({x:b.left-bounds.left,y:b.top-bounds.top,w:b.width,h:b.height});}
    const intersects=(a,b)=>a.x<b.x+b.w+8&&a.x+a.w+8>b.x&&a.y<b.y+b.h+8&&a.y+a.h+8>b.y;
    const ordered=[...waypointLabels].sort((a,b)=>labelPlacementZoom(a.f)-labelPlacementZoom(b.f)||
      (b.f.properties.label_priority||0)-(a.f.properties.label_priority||0)||a.marker.getLatLng().lat-b.marker.getLatLng().lat);
    const lines=[], trailLines=[], structures=new Map();
    if(!editingLabels&&ordered.some(({f})=>map.getZoom()>=minLabelZoom(f))){
      const projected=coordinates=>coordinates.map(([lng,lat])=>map.latLngToContainerPoint([lat,lng]));
      const addLine=coordinates=>lines.push(projected(coordinates));
      const addTrailLine=coordinates=>{const line=projected(coordinates);lines.push(line);trailLines.push(line);};
      if(map.hasLayer(hydro))for(const {geometry} of window.HYDRO_DATA?.features||[]){
        if(geometry.type==='LineString')addLine(geometry.coordinates);
        else if(geometry.type==='MultiLineString')geometry.coordinates.forEach(addLine);
      }
      for(const f of renderedFeatures){
        if(!visibility[decision(f).category]||decision(f).disposition==='exclude')continue;
        const geometry=displayFeature(f).geometry;
        if(geometry.type==='LineString')addTrailLine(geometry.coordinates);
        else if(geometry.type==='MultiLineString')geometry.coordinates.forEach(addTrailLine);
        if(geometry.type==='Point'){
          const p=map.latLngToContainerPoint([geometry.coordinates[1],geometry.coordinates[0]]), r=isCrossing(f)?10:4;
          occupied.push({x:p.x-r,y:p.y-r,w:2*r,h:2*r});
        }else if(f.properties.place_role==='structure'){
          const area=L.geoJSON(f).getBounds(), a=map.latLngToContainerPoint(area.getNorthWest()), b=map.latLngToContainerPoint(area.getSouthEast());
          const rect={x:a.x,y:a.y,w:b.x-a.x,h:b.y-a.y};
          structures.set(f.id,rect);occupied.push(rect);
        }
      }
    }
    const hitsLine=rect=>{
      const box=L.bounds([rect.x-2,rect.y-2],[rect.x+rect.w+2,rect.y+rect.h+2]);
      return lines.some(line=>line.some((p,i)=>i>0&&L.LineUtil.clipSegment(line[i-1],p,box,false)));
    };
    for(const entry of ordered){
      const {marker,f}=entry, tooltip=marker.getTooltip(),distanceLabel=!!f.properties.distance_label_visible;
      const enabled=distanceLabel?$('segment-distances').checked:$('waypoint-labels').checked;
      const zoom=map.getZoom(), el=tooltip.getElement();
      if(!el)continue;
      if(!enabled||(!editingLabels&&(zoom<minLabelZoom(f)||neighborLabelRetired(f,zoom)))||
        (f.properties.place_role==='neighbor field'&&!map.getBounds().intersects(L.geoJSON(f).getBounds()))){
        setLabelVisible(el,false);continue;
      }
      const p=map.latLngToContainerPoint(marker.getLatLng());
      const reach=labelStyle.max_gap;
      if(!editingLabels&&!distanceLabel&&(p.x < -reach||p.y < -reach||p.x > bounds.width+reach||p.y > bounds.height+reach)){
        setLabelVisible(el,false);continue;
      }
      const pinned=editingLabels&&labelPosition(f);
      if(pinned){setLabelVisible(el,true);const q=map.latLngToContainerPoint(L.latLng(pinned[1],pinned[0]));tooltip.options.direction='center';tooltip.options.offset=L.point(q.x-p.x,q.y-p.y);tooltip.update();const b=el.getBoundingClientRect();occupied.push({x:b.left-bounds.left,y:b.top-bounds.top,w:b.width,h:b.height});bindLabelDrag(marker,f);continue;}
      const preferred=f.properties.label_direction||labelDirections[f.properties.name]||'right';
      const baseShift=editingLabels?(f.properties.label_offset_y||0):0;
      const directions=[preferred,...['right','left','top','bottom'].filter(v=>v!==preferred)];
      const w=el.offsetWidth, h=el.offsetHeight, structure=structures.get(f.id);
      const test=offset=>{
        const rect={x:p.x+offset.x-w/2,y:p.y+offset.y-h/2,w,h};
        if(rect.x<8||rect.y<12||rect.x+w>bounds.width-8||rect.y+h>bounds.height-32||
           occupied.some(o=>o!==structure&&intersects(rect,o))||hitsLine(rect))return null;
        if(structure&&intersects(rect,structure)&&
           (rect.x<structure.x||rect.y<structure.y||rect.x+w>structure.x+structure.w||rect.y+h>structure.y+structure.h))return null;
        const gap=Math.hypot(Math.max(rect.x-p.x,0,p.x-rect.x-w),Math.max(rect.y-p.y,0,p.y-rect.y-h));
        if(!editingLabels&&!distanceLabel&&gap>(isOverviewPlace(f)?OVERVIEW_PLACE_REACH:reach))return null;
        return {offset,rect};
      };
      const beside=(direction,gap,shift)=>{
        if(direction==='left')return L.point(-gap-w/2,shift+baseShift);
        if(direction==='right')return L.point(gap+w/2,shift+baseShift);
        if(direction==='top')return L.point(shift,-gap-h/2+baseShift);
        return L.point(shift,gap+h/2+baseShift);
      };
      let chosen=entry.offset&&!editingLabels?test(entry.offset):null;
      const area=structure||f.properties.place_role==='destination area'||f.properties.place_role==='neighbor field';
      if(!chosen&&area&&!editingLabels)chosen=test(L.point(0,0));
      const distances=editingLabels?[7,20,36,56,80,112,144]:isOverviewPlace(f)?[3,8,14,20,26,36,48,60,72,84,96]:[3,8,14,20,26];
      for(const distance of distances){
        if(chosen)break;
        for(const shift of [0,-8,8,-16,16]){
          for(const direction of directions){
            chosen=test(beside(direction,distance,shift));
            if(chosen)break;
          }
          if(chosen)break;
        }
      }
      if(!chosen&&distanceLabel){
        for(const fraction of [.35,.65,.2,.8]){
          const q=map.latLngToContainerPoint(pointAlongTrail(f,fraction));
          for(const direction of ['top','bottom','left','right']){
            chosen=test(q.subtract(p).add(beside(direction,4,0)));
            if(chosen)break;
          }
          if(chosen)break;
        }
      }
      if(chosen||editingLabels){
        tooltip.options.direction='center';
        tooltip.options.offset=chosen?.offset||L.point(0,0);
        tooltip.update();
        if(chosen){
          occupied.push(chosen.rect);
          const previous=entry.offset;
          entry.offset=chosen.offset;
          if(!editingLabels&&!reduceMotion.matches&&previous&&el.dataset.visible==='true'&&!previous.equals(chosen.offset)){
            const delta=previous.subtract(chosen.offset);
            entry.motion?.cancel();
            entry.motion=el.animate([{translate:`${delta.x}px ${delta.y}px`},{translate:'0px 0px'}],
              {duration:labelStyle.fade_duration_ms,easing:'ease-in-out'});
          }
        }
      }
      setLabelVisible(el,!!chosen||editingLabels);
      bindLabelDrag(marker,f);
    }
    placeBrookLabel(bounds,occupied,trailLines);
    // A zone's name steps aside for the names of what's actually on the ground.
    const named=new Set(waypointLabels.filter(({marker})=>marker.getTooltip()?.getElement()?.dataset.visible==='true').map(({f})=>f.properties.name));
    for(const {marker,text} of zoneNames){
      const el=marker.getElement();if(!el)continue;
      const p=map.latLngToContainerPoint(marker.getLatLng()),w=text.offsetWidth,h=text.offsetHeight;
      el.dataset.visible=String(!editingLabels&&!named.has(text.textContent)&&!occupied.some(o=>intersects({x:p.x-w/2,y:p.y-h/2,w,h},o)));
    }
    drawLabelLeaders();
  }
  // Placing labels is the slow part of a zoom: wait until the gesture has settled.
  map.on('zoomstart',()=>{clearTimeout(labelSettle);if(labelFrame!==null){cancelAnimationFrame(labelFrame);labelFrame=null;}});
  map.on('moveend zoomend resize',()=>{clearTimeout(labelSettle);labelSettle=setTimeout(scheduleLabels,LABEL_SETTLE_MS);});
  function drawMap(){
    labelDrags.forEach(d=>d.disable());labelDrags=[];
    labelLeaders.clearLayers();
    Object.values(groups).forEach(group=>group.clearLayers());highlight.clearLayers();waypointLabels.length=0;
    const visible=renderedFeatures.filter(f=>decision(f).disposition!=='exclude'&&visibility[decision(f).category]);
    cartography?.update(visible,visibility.points);
    const halo=cartography?.halo(visible);if(halo)groups.existing.addLayer(halo);
    for(const f of [...renderedFeatures].sort((a,b)=>mapOrder(a)-mapOrder(b))){const d=decision(f);if(d.disposition==='exclude'||!visibility[d.category])continue;
      const layer=L.geoJSON(mapFeature(f),{renderer:cartography?.rendererFor(f),pane:cartography?.paneFor(f),style:()=>featureStyle(f),pointToLayer:(_,ll)=>pointLayer(f,ll)});
      const label=document.createElement('span');label.textContent=f.properties.name;if(f.geometry.type!=='LineString'&&['--meadow','--water'].includes(categoryColor(f)))label.style.color=cartography?.active?cartography.palette.ink:color(f);
      if(f.geometry.type==='Point')layer.eachLayer(marker=>{marker.bindTooltip(label,{permanent:f.properties.show_label!==false,direction:labelDirections[f.properties.name]||'right',className:f.properties.show_label===false?'':'waypoint-label',opacity:.97});if(f.properties.show_label!==false)waypointLabels.push({marker,f});});
      else if(f.geometry.type==='Polygon'&&f.properties.category!=='boundary'){
        const c=f.properties.label_anchor_coordinates||f.properties.label_coordinates||L.geoJSON(f).getBounds().getCenter();
        const ll=Array.isArray(c)?L.latLng(c[1],c[0]):c;
        const marker=L.circleMarker(ll,{radius:0,opacity:0,fillOpacity:0,interactive:false}).addTo(layer);
        marker.bindTooltip(label,{permanent:f.properties.show_label!==false,direction:labelDirections[f.properties.name]||'right',className:f.properties.show_label===false?'':isNeighborField(f)?'waypoint-label neighbor-label':'waypoint-label',opacity:.97});if(f.properties.show_label!==false)waypointLabels.push({marker,f});
      }else layer.bindTooltip(label,{sticky:true});
      if(f.properties.category==='existing'&&f.properties.distance_label_visible){
        const c=f.properties.label_anchor_coordinates,marker=L.circleMarker([c[1],c[0]],{radius:0,opacity:0,fillOpacity:0,interactive:false}).addTo(layer);
        const text=document.createElement('span');text.textContent=f.properties.distance_label_text;
        marker.bindTooltip(text,{permanent:true,direction:'top',className:'waypoint-label distance-label',opacity:.97});waypointLabels.push({marker,f});
      }
      layer.on('click',()=>{if(trailImporter?.isOpen()||trailRemover?.isOpen())return;if(f.properties.category==='existing')routeBuilder.selectFromMap(f.id);else selectFeature(f.id,false);});groups[d.category].addLayer(layer);
    }
    if(selected){const f=byId.get(selected);if(decision(f).disposition!=='exclude')L.geoJSON(mapFeature(f),{pane:'selected',renderer:cartography?.active?cartography.selectedRenderer:undefined,interactive:false,style:{...featureStyle(f),weight:4,opacity:1,fillOpacity:0},pointToLayer:(_,ll)=>isCrossing(f)?L.marker(ll,{icon:crossingIcon(f,18),pane:'selected',interactive:false}):L.circleMarker(ll,{pane:'selected',radius:9,color:color(f),weight:1.5,fillOpacity:0})}).addTo(highlight);}
    routeBuilder?.draw();cartography?.redrawMasks();scheduleLabels();
  }
  for(const [key,name] of Object.entries(categories)){
    if(!renderedFeatures.some(f=>f.properties.category===key))continue;
    const label=document.createElement('label');label.className='check';const input=document.createElement('input');input.type='checkbox';input.checked=visibility[key];input.dataset.category=key;label.append(input,document.createTextNode(name));$('layers').append(label);input.addEventListener('change',()=>{visibility[key]=input.checked;if(key==='potential'&&!input.checked)try{sessionStorage.removeItem(potentialShownKey);}catch{}drawMap();});
  }
  if(location.protocol!=='file:'){
    const label=document.createElement('label');label.className='check';
    const input=document.createElement('input');input.type='checkbox';input.id='zones';
    const text=document.createTextNode('Zones');label.append(input,text);$('layers').append(label);
    input.addEventListener('change',async()=>{
      if(input.checked){
        try{await (zonesLoading||=window.applicationRequest('/api/zones').then(drawZones));text.textContent='Zones';}
        catch{zonesLoading=null;input.checked=false;text.textContent='Zones unavailable';return;}
      }
      if(input.checked)zoneLayer.addTo(map);else map.removeLayer(zoneLayer);
      scheduleLabels();
    });
  }
  for(const layer of referenceLayers){
    if(!layer.overlay)continue;
    const label=document.createElement('label');
    label.className='check';
    const input=document.createElement('input');
    input.type='checkbox';
    input.checked=layer.visible;
    label.append(input,document.createTextNode(layer.name));
    $('layers').append(label);
    input.addEventListener('change',()=>input.checked?layer.overlay.addTo(map):layer.overlay.remove());
    if(layer.id===property.referenceTrail?.id){
      const zoom=document.createElement('button');
      zoom.type='button';
      zoom.textContent=`Zoom to ${layer.name}`;
      zoom.addEventListener('click',()=>{
        input.checked=true;
        layer.overlay.addTo(map);
        closeLayers(true);
        map.fitBounds(layer.overlay.getBounds(),{padding:[40,40],maxZoom:18,animate:false});
      });
      $('layers').append(zoom);
    }
  }
  for(const id of ['source-colors','smooth-trails'])$(id).addEventListener('change',drawMap);
  for(const id of ['waypoint-labels','segment-distances'])$(id).addEventListener('change',scheduleLabels);
  const counts={all:listedFeatures.length,existing:listedFeatures.filter(f=>f.geometry.type==='LineString'&&f.properties.category==='existing').length,points:listedFeatures.filter(f=>f.properties.category==='points').length};
  $('all-count').textContent=counts.all;$('trail-count').textContent=counts.existing;$('place-count').textContent=counts.points;
  let visibleRows=[];
  function renderList(){
    const query=$('search').value.trim().toLowerCase();
    visibleRows=listedFeatures.filter(f=>(filter==='all'||decision(f).category===filter)&&[f.properties.name,f.properties.previous_name,f.properties.former_species_name,...(f.properties.merged_old_names||[]),f.properties.source_name,f.properties.source_notes,decision(f).note].join(' ').toLowerCase().includes(query)).sort((a,b)=>categoryOrder[decision(a).category]-categoryOrder[decision(b).category]||a.properties.name.localeCompare(b.properties.name));
    $('feature-list').replaceChildren();let group=null;
    for(const f of visibleRows){const d=decision(f);if(filter==='all'&&group!==d.category){group=d.category;const heading=document.createElement('div');heading.className='list-group';heading.textContent=categories[group];$('feature-list').append(heading);}
      const row=document.createElement('button');row.className='feature-row'+(selected===f.id?' active':'');row.dataset.id=f.id;row.setAttribute('aria-pressed',String(selected===f.id));row.textContent=f.properties.name;row.addEventListener('click',()=>selectFeature(f.id,true));$('feature-list').append(row);
    }
    if(!visibleRows.length){const empty=document.createElement('p');empty.className='empty-list';empty.textContent='No matches.';$('feature-list').append(empty);}
  }
  $('search').addEventListener('input',renderList);
  for(const button of $('filters').querySelectorAll('button'))button.addEventListener('click',()=>{filter=button.dataset.filter;$('filters').querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',String(b===button)));renderList();});
  function lineLength(f){if(f.properties.category==='potential'){const cs=f.geometry.coordinates;return (cs.slice(1).reduce((n,c,i)=>n+map.distance([c[1],c[0]],[cs[i][1],cs[i][0]]),0)/1609.344).toFixed(2)+' mi';}if(f.geometry.type!=='LineString'||f.properties.category!=='existing')return '';return f.properties.distance_label_text?f.properties.distance_label_text+' · approximate miles':'Short connector';}
  function closeInspector(){if(!selected)return;const previous=selected;selected=null;$('inspector').hidden=true;renderList();drawMap();$('feature-list').querySelector(`[data-id="${previous}"]`)?.focus({preventScroll:true});}
  function renderInspector(f){
    const root=$('inspector');root.replaceChildren();root.hidden=false;
    const head=document.createElement('div');head.className='inspect-header';const name=document.createElement('span');name.className='feature-name';name.textContent=f.properties.name;const close=document.createElement('button');close.textContent='Close';close.setAttribute('aria-label','Close feature');close.addEventListener('click',closeInspector);head.append(name,close);root.append(head);
    const length=lineLength(f);if(length){const meta=document.createElement('div');meta.className='inspect-meta';meta.textContent=length;root.append(meta);}
    if((f.properties.category==='potential'||f.properties.parts?.length)&&location.protocol!=='file:'){
      const problem=document.createElement('p');problem.className='import-note';problem.setAttribute('role','alert');problem.hidden=true;
      const action=(name,text,edit)=>{const button=document.createElement('button');button.className=name;button.textContent=text;button.addEventListener('click',async()=>{button.disabled=true;const error=await edit();if(error){button.disabled=false;problem.hidden=false;problem.textContent=error;}});root.append(button);};
      if(f.properties.category==='potential'){
        action('mark-cleared','Mark cleared',()=>trailImporter.mapEdit('/api/trail-cleared',{feature_id:f.id},'Marked cleared.'));
        for(const other of potentialTrailsMeeting(f))action('combine-trail','Combine with '+other.properties.name,()=>{try{sessionStorage.setItem(potentialShownKey,'1');}catch{}return trailImporter.mapEdit('/api/trails-combine',{feature_ids:[f.id,other.id]},'Combined.');});
      }
      if(f.properties.parts?.length){
        const parts=document.createElement('div');parts.className='inspect-meta';parts.textContent=f.properties.parts.map(part=>part.name).join(', ');root.append(parts);
        action('break-parts','Break into Parts',()=>trailImporter.mapEdit('/api/trail-split',{feature_id:f.id},'Broken into parts.'));
      }
      root.append(problem);
    }
    detailId=null;renderFeatureDetails(root,f);
  }
  // The same test the server makes: two different trails sharing exactly one end, so together they make one line.
  function potentialTrailsMeeting(f){
    const ends=g=>[g.geometry.coordinates[0],g.geometry.coordinates.at(-1)].map(c=>c.slice(0,2).join()),mine=ends(f);
    return renderedFeatures.filter(g=>g!==f&&g.properties.category==='potential'&&g.geometry.type==='LineString'&&decision(g).disposition!=='exclude'&&new Set([...mine,...ends(g)]).size===3&&ends(g)[0]!==ends(g)[1]&&mine[0]!==mine[1]);
  }
  function renderFeatureDetails(root,f){
    const noteLabel=document.createElement('label');noteLabel.className='note-field';noteLabel.textContent='Notes';const note=document.createElement('textarea');note.setAttribute('aria-label','Feature notes');note.placeholder='Add a note';note.maxLength=10000;note.value=decision(f).note;noteLabel.append(note);const status=document.createElement('div');status.id='note-status';status.className='note-status';status.setAttribute('role','status');if(storageError)status.textContent='Couldn’t save. Export a backup.';root.append(noteLabel,status);
    noteStatus();
    note.addEventListener('input',()=>{decisions[f.id]={...decision(f),note:note.value};save();});
    const details=document.createElement('details');details.className='source-details';const summary=document.createElement('summary');summary.textContent='?';summary.setAttribute('aria-label','Feature source');details.append(summary);
    const p=f.properties;
    const sourceDetails=p.parcel_role?['Source: '+p.source_name,p.accuracy,p.source_notes,f.id]:p.category==='boundary'?['Source: onX · '+p.source_name,p.source_notes,f.id]:[p.surface_status,'Source: '+p.source_name,p.acquisition,'Position accuracy unknown. Equipment access has not been assessed.',p.source_notes,f.id];
    for(const text of sourceDetails.filter(Boolean)){const p=document.createElement('p');p.textContent=text;details.append(p);}root.append(details);
  }
  function selectFeature(id,zoom){
    if(editingLabels||byId.get(id)?.properties.render_on_map===false)return;
    if(routeBuilder?.isOpen()&&!routeBuilder.dismissSingle()){routeBuilder.toggle(id);return;}
    selected=id;const f=byId.get(id),d=decision(f);if(d.disposition!=='exclude'&&!visibility[d.category]){visibility[d.category]=true;document.querySelector(`[data-category="${d.category}"]`).checked=true;}
    renderInspector(f);renderList();drawMap();
    if(zoom){stopFollowing();leaveOverview();const b=L.geoJSON(f).getBounds();if(f.geometry.type==='Point')map.setView(b.getCenter(),Math.max(map.getZoom(),17),{animate:false});else map.fitBounds(b,{padding:[40,40],maxZoom:18,animate:false});}
    else {const center=L.geoJSON(f).getBounds().getCenter();if(!map.getBounds().contains(center)){map.panTo(center,{animate:false});leaveOverview();}}
  }
  function focusRow(index){if(!visibleRows.length)return;const f=visibleRows[(index+visibleRows.length)%visibleRows.length];selectFeature(f.id,false);const row=$('feature-list').querySelector(`[data-id="${f.id}"]`);row.focus({preventScroll:true});row.scrollIntoView({block:'nearest',behavior:'auto'});}
  $('feature-list').addEventListener('keydown',event=>{if(!['ArrowDown','ArrowUp'].includes(event.key))return;event.preventDefault();const index=visibleRows.findIndex(f=>f.id===selected);focusRow(index+(event.key==='ArrowDown'?1:-1));});
  $('search').addEventListener('keydown',event=>{if(event.key==='ArrowDown'){event.preventDefault();focusRow(0);}else if(event.key==='Escape'){$('search').value='';renderList();}});
  function closeLayers(focus=false){$('layer-panel').hidden=true;$('layers-button').setAttribute('aria-expanded','false');if(focus)$('layers-button').focus();}
  function finishLabelEditing(message=''){
    editingLabels=false;document.body.classList.remove('label-editing');$('save-labels').hidden=true;$('cancel-labels').hidden=true;$('save-labels').disabled=false;$('cancel-labels').disabled=false;
    labelMessage(message);drawMap();if(message)setTimeout(()=>{if(!editingLabels&&$('label-edit-status').textContent===message)labelMessage('');},8000);
  }
  $('edit-labels').addEventListener('click',()=>{
    if(routeBuilder?.isBusy())return;
    trailImporter?.close();routeBuilder?.close();
    closeLayers();editStartPositions=JSON.parse(JSON.stringify(labelPositions));editingLabels=true;selected=null;$('inspector').hidden=true;visibility.points=true;document.querySelector('[data-category="points"]').checked=true;$('waypoint-labels').checked=true;
    document.body.classList.add('label-editing');$('segment-distances').checked=true;$('save-labels').hidden=false;$('cancel-labels').hidden=false;$('save-labels').textContent=location.protocol==='file:'?'Save layout':'Save labels';labelMessage('Drag names, then save. Arrow keys move a focused label.');renderList();drawMap();
  });
  $('cancel-labels').addEventListener('click',()=>{labelPositions=editStartPositions;storeLabelDraft();finishLabelEditing();});
  $('save-labels').addEventListener('click',async()=>{
    const positions=Object.fromEntries(Object.entries(labelPositions).filter(([id])=>byId.get(id)?.properties.render_on_map!==false));
    if(!Object.keys(positions).length){finishLabelEditing('No label changes.');return;}
    storeLabelDraft();
    if(location.protocol==='file:'){download({version:1,source_signature:signature,base_revision:window.MAP_CONFIG.revision,positions},property.prefix+'-label-layout.json','application/json');finishLabelEditing('Saved in this browser; layout backup downloaded. Use the launcher for map and PDF saving.');return;}
    $('save-labels').disabled=true;$('cancel-labels').disabled=true;labelDrags.forEach(d=>d.disable());labelMessage('Saving label positions…');
    try{
      const stateResponse=await fetch('/api/map-state',{cache:'no-store'});if(!stateResponse.ok)throw new Error('Restart using launch-map.command to enable saving. Your draft is retained.');
      const state=await stateResponse.json();const response=await fetch('/api/label-layout',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({base_revision:window.MAP_CONFIG.revision,layout_token:state.layout_token,positions})});
      const result=await response.json();if(!response.ok)throw new Error(result.error||'Could not save the layout.');
      for(const [id,properties] of Object.entries(result.labels))Object.assign(byId.get(id).properties,properties);
      window.MAP_CONFIG.revision=result.revision;for(const f of source.features)f.properties.map_revision=result.revision;labelPositions={};storeLabelDraft();finishLabelEditing(result.warning||'Labels saved to the map and PDF.');
    }catch(error){$('save-labels').disabled=false;$('cancel-labels').disabled=false;labelMessage(error.message||'Could not save. Your browser draft is retained.');scheduleLabels();}
  });
  function toggleLayers(){closeMore();const open=$('layer-panel').hidden;$('layer-panel').hidden=!open;$('layers-button').setAttribute('aria-expanded',String(open));if(open)$('layer-panel').querySelector('input').focus();}
  $('layers-button').addEventListener('click',toggleLayers);
  function closeMore(focus=false){if($('more-items').hidden)return;$('more-items').hidden=true;$('more-button').setAttribute('aria-expanded','false');if(focus)$('more-button').focus();}
  const moreRows=()=>[...$('more-items').querySelectorAll('button:not(:disabled)')].filter(row=>row.offsetParent);
  $('more-button').addEventListener('click',()=>{if(!$('more-items').hidden){closeMore();return;}closeLayers();$('more-items').hidden=false;$('more-button').setAttribute('aria-expanded','true');moreRows()[0]?.focus();});
  $('more-items').addEventListener('click',event=>{if(event.target.closest('button'))closeMore();});
  $('more-items').addEventListener('keydown',event=>{
    const rows=moreRows(),index=rows.indexOf(document.activeElement),step={ArrowDown:1,ArrowUp:-1}[event.key];
    if(step){event.preventDefault();rows[(index+step+rows.length)%rows.length].focus();}
    else if(event.key==='Home'||event.key==='End'){event.preventDefault();rows.at(event.key==='Home'?0:-1).focus();}
    else if(event.key==='Escape'){event.preventDefault();event.stopPropagation();closeMore(true);}
    else if(event.key==='Tab')closeMore();
  });
  document.addEventListener('pointerdown',event=>{if(!event.target.closest('.more-menu'))closeMore();if(!$('layer-panel').contains(event.target)&&!$('layers-button').contains(event.target))closeLayers();});
  const openDialog=id=>{closeLayers();$(id).showModal();};
  $('sources').addEventListener('click',()=>openDialog('source-dialog'));$('close-sources').addEventListener('click',()=>$('source-dialog').close());$('export').addEventListener('click',()=>openDialog('export-dialog'));$('close-export').addEventListener('click',()=>$('export-dialog').close());
  document.addEventListener('keydown',event=>{
    if(event.key==='Escape'){if(trailImporter?.isOpen())return;if(editingLabels){event.preventDefault();if(!$('cancel-labels').disabled)$('cancel-labels').click();return;}if((routeBuilder?.isOpen()||routeBuilder?.hasSelection())&&!$('source-dialog').open&&!$('export-dialog').open){routeBuilder.escape();return;}if(!$('layer-panel').hidden){event.preventDefault();closeLayers(true);}else if(!$('source-dialog').open&&!$('export-dialog').open)closeInspector();return;}
    if(event.metaKey||event.ctrlKey||event.altKey||/INPUT|TEXTAREA|SELECT/.test(event.target.tagName)||event.target.isContentEditable||$('source-dialog').open||$('export-dialog').open)return;
    if(event.key==='/'){event.preventDefault();setList(true);$('search').focus();}else if(event.key.toLowerCase()==='f'){event.preventDefault();fitOrHome();}else if(event.key.toLowerCase()==='l'){event.preventDefault();toggleLayers();}else if(event.key==='?'){event.preventDefault();openDialog('source-dialog');}
  });
  function download(data,name,type){const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type}));const a=document.createElement('a');a.href=url;a.download=name;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),10000);}
  function exportStatus(message,error=false){const el=$('export-message');el.textContent=message;el.setAttribute('role',error?'alert':'status');el.style.color=error?css('--danger'):'';}
  $('backup').addEventListener('click',()=>{download(backup(),property.prefix+'-focused-notes-backup.json','application/json');exportStatus('Notes downloaded.');});
  let exportPoll;
  async function refreshExportStatus(){
    clearTimeout(exportPoll);if(location.protocol==='file:')return;
    try{
      const state=await window.applicationRequest('/api/output-status');
      $('export-output-status').textContent=state.status==='failed'?'Your map is saved. Exports could not finish.':state.status==='ready'?'Exports are up to date.':'Your map is saved. PDF and offline exports are building…';
      $('retry-exports').hidden=state.status!=='failed';
      if($('export-dialog').open&&['pending','running'].includes(state.status))exportPoll=setTimeout(refreshExportStatus,1000);
    }catch{$('export-output-status').textContent='The application is unavailable. Saved records are retained.';}
  }
  $('export').addEventListener('click',refreshExportStatus);
  $('retry-exports').addEventListener('click',async()=>{try{await window.applicationRequest('/api/outputs-retry',{});refreshExportStatus();}catch(error){exportStatus(error.message,true);}});
  $('database-backup').addEventListener('click',()=>{if(location.protocol==='file:'){exportStatus('Open with launch-map.command to back up the application.',true);return;}const a=document.createElement('a');a.href='/api/database-backup';a.download=property.prefix+'-backup.sqlite3';a.click();exportStatus('Application backup requested.');});
  $('pdf-download').addEventListener('click',async()=>{
    try{
      if(location.protocol!=='file:'){
        const state=await window.applicationRequest('/api/output-status');
        if(state.status!=='ready'){exportStatus(state.status==='failed'?'The PDF could not finish. Your map is saved; choose Retry exports.':'The current PDF is still building. Your map is saved; try again shortly.',true);refreshExportStatus();return;}
      }
      const a=document.createElement('a');a.href=location.protocol==='file:'?'../output/pdf/'+property.pdf:'/map.pdf';a.download=property.pdf;a.click();
    }catch(error){exportStatus(error.message||'The PDF could not be downloaded.',true);}
  });
  $('pdf-options').addEventListener('click',()=>{if(location.protocol==='file:'){exportStatus('Open with launch-map.command to choose what prints.',true);return;}window.open('pdf.html');});
  $('kept').addEventListener('click',()=>{download({type:'FeatureCollection',name:source.name,features:source.features.map(f=>({...f,properties:current(f)}))},property.prefix+'-trails-and-waypoints.geojson','application/geo+json');exportStatus('GeoJSON downloaded.');});
  $('restore').addEventListener('change',async()=>{const file=$('restore').files[0];if(!file)return;try{if(file.size>2*1024*1024)throw new Error('Backup is too large.');const restored=checkedBackup(JSON.parse(await file.text()));for(const id of Object.keys(decisions))delete decisions[id];Object.assign(decisions,restored);save();renderList();drawMap();if(selected)renderInspector(byId.get(selected));exportStatus('Notes restored.');}catch(error){exportStatus(error.message||'Couldn’t restore notes.',true);}finally{$('restore').value='';}});
  function applyTheme(){cartography?.setMode($('basemap').value);hydro.setStyle(hydroStyle);zoneLines?.setStyle(zoneStyle());indexContours?.setStyle({color:css('--contour'),weight:.6,opacity:.22});detailedContours?.setStyle(f=>({color:cartography?.active?cartography.palette.contour:css('--contour'),weight:f.properties.index?.8:.5,opacity:f.properties.index?.5:.3}));drawMap();}
  theme.addEventListener('change',()=>{applyTheme();for(const layer of referenceLayers)layer.overlay?.setStyle(layer.style);});
  routeBuilder=window.createRouteBuilder({map,source,displayFeature,download,leaveOverview,
    combine:(ids,name)=>trailImporter.mapEdit('/api/trails-combine',{feature_ids:ids,...(name?{name}:{})},'Combined.'),
    canSelectFromMap:()=>!editingLabels&&!trailImporter?.isOpen()&&!trailRemover?.isOpen(),
    isTrailVisible:f=>decision(f).disposition!=='exclude'&&visibility[decision(f).category],
    renderDetails:(root,f)=>{detailId=f.id;renderFeatureDetails(root,f);},
    beforeOpen:()=>{const stale=selected||trailImporter?.isOpen()||trailRemover?.isOpen();trailImporter?.close();trailRemover?.close();closeLayers();selected=null;$('inspector').hidden=true;$('inspector').replaceChildren();renderList();if(stale)drawMap();}});
  trailImporter=window.createTrailImporter({map,redraw:drawMap,allowViewOf,beforeOpen:()=>{routeBuilder.close();trailRemover?.close();closeLayers();selected=null;$('inspector').hidden=true;renderList();}});
  trailRemover=window.createTrailRemover({map,source,displayFeature,redraw:drawMap,
    isTrailVisible:f=>decision(f).disposition!=='exclude'&&visibility[decision(f).category],
    beforeOpen:()=>{routeBuilder.close();trailImporter.close();closeLayers();selected=null;$('inspector').hidden=true;renderList();}});
  // A press that starts on a line focuses it; drop that so no ring or tooltip stays behind.
  document.addEventListener('mouseup',()=>{if(document.activeElement instanceof SVGElement)document.activeElement.blur();});
  renderList();drawMap();let initialFitDone=false;
  new ResizeObserver(()=>{map.invalidateSize({pan:false});if(!initialFitDone||overview){overviewView();initialFitDone=true;}}).observe($('map'));
})();
