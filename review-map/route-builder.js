/* Route selection is independent of notes, labels and geographic publications. */
'use strict';
window.createRouteBuilder = ({map, source, displayFeature, download, leaveOverview, beforeOpen, renderDetails, canSelectFromMap, isTrailVisible, combine}) => {
  const $=id=>document.getElementById(id), revision=()=>window.MAP_CONFIG.revision;
  const trails=source.features.filter(f=>f.properties.category==='existing'&&f.geometry.type==='LineString'&&f.properties.render_on_map!==false&&f.properties.disposition!=='exclude');
  const places=source.features.filter(f=>f.properties.category==='points'&&f.geometry.type==='Point'&&f.properties.render_on_map!==false);
  const byId=new Map(trails.map(f=>[f.id,f]));
  const key=(window.MAP_PROPERTY?.prefix||'silva')+'-route-draft-v1';
  const ROUTE_COLOR='#287bb5', HIT_PX=10, DOUBLE_CLICK_MS=300, PLACE_NEAR_M=25, SYNC_POLL_MS=1000, SYNC_POLLS=60;
  // A panel opened from the Routes button stays until closed; one opened by a click follows the selection.
  let open=false, pinned=false, busy=false, available=false, historical=false, dirty=false;
  let store={store_version:0,routes:[]}, lengths={}, routeId=null, segments=[], savedRevision=null;
  let visibleTrails=[], hoverId=null, cardId=null, lastClick={id:null,at:0}, hoverMasked=false, syncTimer=0, syncGeneration=0;
  const selectedLayer=L.featureGroup().addTo(map), hoverLayer=L.featureGroup().addTo(map), hitLayer=L.featureGroup().addTo(map);
  map.createPane('route-hits');map.getPane('route-hits').style.zIndex=440;
  map.createPane('route-highlight');map.getPane('route-highlight').style.zIndex=460;
  map.getPane('route-highlight').style.pointerEvents='none';
  // SVG hit paths leave empty map space clickable; a full Canvas blocks it.
  const hitRenderer=L.svg({pane:'route-hits'});
  const highlightRenderer=L.svg({pane:'route-highlight'});
  // One map-owned tooltip: a tooltip bound to a path makes that path focusable, which draws a browser focus ring.
  const hoverTip=L.tooltip({direction:'auto',offset:[12,0]});
  const hoverText=document.createElement('span');hoverTip.setContent(hoverText);
  const clone=value=>JSON.parse(JSON.stringify(value));
  const canEdit=()=>!historical&&!busy;
  const isSelected=id=>segments.some(s=>s.feature_id===id);
  const segmentMode=()=>open&&!pinned&&!routeId&&!historical&&segments.length===1;
  const nodeKey=c=>c.slice(0,2).map(x=>x.toFixed(8)).join(',');
  // A trail can end part way along another, so any trail end on a line is a junction on it.
  const junctions=new Set(trails.flatMap(f=>[nodeKey(f.geometry.coordinates[0]),nodeKey(f.geometry.coordinates.at(-1))]));
  const nodesOf=geometry=>{const cs=geometry.coordinates;return cs.filter((c,i)=>i===0||i===cs.length-1||junctions.has(nodeKey(c))).map(nodeKey);};
  function message(text,error=false){$('route-message').textContent=text;$('route-message').setAttribute('role',error?'alert':'status');}
  function retainDraft(){
    try{localStorage.setItem(key,JSON.stringify({routeId,name:$('route-name').value,segments,savedRevision,historical,dirty}));}
    catch{message('Browser draft could not be kept. Save to the project before closing.',true);}
  }
  function restoreDraft(){
    try{
      const d=JSON.parse(localStorage.getItem(key));
      if(!d||typeof d.name!=='string'||!Array.isArray(d.segments)||d.segments.length>200)return;
      if(!d.segments.every(s=>s&&typeof s.feature_id==='string'&&[1,2].includes(s.traversals)&&s.geometry?.type==='LineString'&&Array.isArray(s.geometry.coordinates)&&Number.isFinite(s.length_m)&&typeof s.name==='string'))return;
      // A saved route with no changes, or a lone unnamed selection, isn't work worth restoring.
      if(!d.dirty||(typeof d.routeId!=='string'&&d.segments.length<2&&!d.name.trim()))return;
      routeId=typeof d.routeId==='string'?d.routeId:null;segments=d.segments;savedRevision=d.savedRevision;
      historical=!!d.historical||(!!savedRevision&&savedRevision!==revision());dirty=!!d.dirty;$('route-name').value=d.name;
    }catch{}
  }
  const lengthOf=f=>lengths[f.id]??f.properties.segment_length_m??f.geometry.coordinates.slice(1).reduce((sum,c,i)=>sum+map.distance([c[1],c[0]],[f.geometry.coordinates[i][1],f.geometry.coordinates[i][0]]),0);
  const milesText=meters=>{const miles=meters/1609.344;return miles<.01?'under 0.01 mi':miles.toFixed(2)+' mi';};
  function segmentOf(f,count=1){return {feature_id:f.id,name:f.properties.name,traversals:count,length_m:lengthOf(f),geometry:clone(f.geometry)};}
  function markDirty(){
    savedRevision ||= revision();dirty=true;
    if(open&&!pinned&&!routeId&&!segments.length){close();return;}
    message(routeId?'Unsaved changes.':'');retainDraft();render();drawSelection();
  }
  function componentsOf(list){
    const adj=new Map();
    const link=(a,b)=>{if(!adj.has(a))adj.set(a,new Set());if(!adj.has(b))adj.set(b,new Set());adj.get(a).add(b);adj.get(b).add(a);};
    for(const s of list){const nodes=nodesOf(s.geometry);nodes.slice(1).forEach((node,i)=>link(nodes[i],node));}
    const component=new Map();let count=0;
    for(const n of adj.keys()){if(component.has(n))continue;const queue=[n];while(queue.length){const k=queue.pop();if(component.has(k))continue;component.set(k,count);queue.push(...adj.get(k));}count++;}
    return {component,count};
  }
  function connectionStatus(){
    if(!segments.length)return '';
    const degrees=new Map(),add=(k,n)=>degrees.set(k,(degrees.get(k)||0)+n);
    for(const s of segments){const nodes=nodesOf(s.geometry);nodes.slice(1).forEach((node,i)=>{add(nodes[i],s.traversals);add(node,s.traversals);});}
    const {count}=componentsOf(segments);
    if(count>1)return `${count} separate sections — choose connecting segments if you want one walk.`;
    const odd=[...degrees.values()].filter(n=>n%2).length;
    return odd===0?'Connected · closed walk possible':odd===2?'Connected path · start and finish differ':'Connected selection with branches · some segments may need a return traversal';
  }
  // The pointer belongs to the closest line: hit paths are wide enough to overlap at junctions.
  let projected=new Map(),projectedZoom=null;
  function pointsOf(f){
    const zoom=map.getZoom();if(zoom!==projectedZoom){projected=new Map();projectedZoom=zoom;}
    if(!projected.has(f.id))projected.set(f.id,displayFeature(f).geometry.coordinates.map(c=>map.project([c[1],c[0]],zoom)));
    return projected.get(f.id);
  }
  function nearestTrail(latlng){
    const p=map.project(latlng,map.getZoom());let best=null,bestDistance=HIT_PX;
    for(const f of visibleTrails){
      const points=pointsOf(f);let distance=Infinity;
      for(let i=1;i<points.length;i++)distance=Math.min(distance,L.LineUtil.pointToSegmentDistance(p,points[i-1],points[i]));
      if(distance<bestDistance){bestDistance=distance;best=f.id;}
    }
    return best;
  }
  function drawHover(){
    hoverLayer.clearLayers();
    if(!hoverId||isSelected(hoverId))return;
    L.geoJSON(displayFeature(byId.get(hoverId)),{pane:'route-highlight',renderer:highlightRenderer,interactive:false,style:{color:ROUTE_COLOR,weight:6,opacity:.5,lineCap:'round'}}).addTo(hoverLayer);
    if(!hoverMasked){hoverMasked=true;map.fire('cartographychange');}
  }
  function setHover(id,latlng){
    if(id!==hoverId){hoverId=id;drawHover();}
    if(!id){if(map.hasLayer(hoverTip))map.removeLayer(hoverTip);return;}
    const f=byId.get(id);hoverText.textContent=`${f.properties.name} · ${milesText(lengthOf(f))}`;hoverTip.setLatLng(latlng);
    if(!map.hasLayer(hoverTip))hoverTip.addTo(map);
  }
  if(matchMedia('(hover:hover)').matches){
    map.on('mousemove',event=>{setHover(canSelectFromMap()&&!map.dragging.moving()?nearestTrail(event.latlng):null,event.latlng);});
    map.on('mouseout dragstart zoomstart',()=>setHover(null));
  }
  function drawSelection(){
    selectedLayer.clearLayers();drawHover();
    if(!canSelectFromMap())return;
    for(const s of segments){
      const current=byId.get(s.feature_id);
      const feature=historical||!current?{type:'Feature',properties:{},geometry:s.geometry}:displayFeature(current);
      L.geoJSON(feature,{pane:'route-highlight',renderer:highlightRenderer,interactive:false,style:{color:ROUTE_COLOR,weight:7,opacity:1,lineCap:'round',dashArray:s.traversals===2?'10 4':null}}).addTo(selectedLayer);
    }
    map.fire('cartographychange');
  }
  function draw(){
    hitLayer.clearLayers();setHover(null);projected=new Map();
    visibleTrails=canSelectFromMap()?trails.filter(isTrailVisible):[];
    for(const f of visibleTrails){
      L.geoJSON(displayFeature(f),{renderer:hitRenderer,pane:'route-hits',style:{weight:HIT_PX*2,opacity:0},onEachFeature:(_,layer)=>{layer.on('click',event=>{L.DomEvent.stopPropagation(event);selectFromMap(nearestTrail(event.latlng)||f.id);});}}).addTo(hitLayer);
    }
    drawSelection();
  }
  function renderSavedList(){
    const select=$('saved-route');select.replaceChildren(new Option('Choose a saved route',''));
    for(const r of [...store.routes].sort((a,b)=>a.name.localeCompare(b.name)))select.add(new Option(`${r.name} · ${r.total_miles.toFixed(2)} mi`,r.id));
    select.value=routeId||'';
  }
  function connectsTo(f){
    const ends=[f.geometry.coordinates[0],f.geometry.coordinates.at(-1)],keys=new Set(nodesOf(f.geometry)),names=new Set();
    for(const place of places)if(ends.some(c=>map.distance([c[1],c[0]],[place.geometry.coordinates[1],place.geometry.coordinates[0]])<PLACE_NEAR_M))names.add(place.properties.name);
    for(const g of trails)if(g!==f&&nodesOf(g.geometry).some(node=>keys.has(node)))names.add(g.properties.name);
    return [...names];
  }
  function renderCard(){
    const single=segmentMode(),id=single?segments[0].feature_id:null,f=byId.get(id);
    $('route-card').hidden=!single;$('route-builder').hidden=single;$('route-library').hidden=single;
    $('route-title').textContent=single?segments[0].name:'Routes';
    $('save-single-route').hidden=location.protocol==='file:';$('save-single-route').disabled=!available||busy;
    // Rebuilding on every render would interrupt a note being typed.
    if(id===cardId)return;
    cardId=id;$('route-card-details').replaceChildren();
    if(!f)return;
    $('route-card-length').textContent=milesText(lengthOf(f));
    const names=connectsTo(f);$('route-card-connects').textContent=names.length?'Connects to '+names.join(', '):'';
    renderDetails($('route-card-details'),f);
  }
  // Trails in one end-to-end line: every meeting point shared by two, and only the two far ends left open.
  function isChain(){
    if(routeId||historical||location.protocol==='file:'||segments.length<2||segments.some(s=>!byId.has(s.feature_id)))return false;
    const seen=new Map();
    for(const s of segments){const cs=byId.get(s.feature_id).geometry.coordinates;for(const c of [cs[0],cs.at(-1)])seen.set(nodeKey(c),(seen.get(nodeKey(c))||0)+1);}
    const degrees=[...seen.values()];
    return seen.size===segments.length+1&&degrees.every(n=>n<=2)&&degrees.filter(n=>n===1).length===2;
  }
  function render(){
    renderCard();
    const total=segments.reduce((n,s)=>n+s.length_m*s.traversals,0)/1609.344;
    $('route-mileage').textContent=total.toFixed(2)+' mi';$('route-count').textContent=segments.length+' segment'+(segments.length===1?'':'s');
    $('route-connections').textContent=connectionStatus();
    $('route-instructions').hidden=segments.length>0;
    const missing=segments.filter(s=>!byId.has(s.feature_id)).length;
    $('route-revision').hidden=!historical;
    $('route-revision').textContent=`Saved with ${savedRevision}; showing its original trails. Edit using the current map to update this route.`;
    $('rebase-route').hidden=!historical;$('rebase-route').disabled=busy;
    $('route-name').disabled=historical||busy;
    $('save-route').disabled=!available||busy||historical||!segments.length||missing>0||!$('route-name').value.trim();
    $('save-route').textContent=busy?'Saving…':routeId?'Save changes':'Save route';
    $('copy-route').disabled=$('save-route').disabled||!routeId;
    $('clear-route').disabled=busy||historical||!segments.length;
    $('combine-trails').hidden=!isChain();$('combine-trails').disabled=busy;
    $('delete-route').hidden=!routeId;$('delete-route').disabled=busy||!available;
    for(const id of ['saved-route','new-route','refresh-routes','backup-routes'])$(id).disabled=busy;
    $('route-segments').replaceChildren();
    segments.forEach((s,index)=>{
      const item=document.createElement('li');item.className='route-segment';
      const head=document.createElement('div');head.className='route-segment-heading';
      const title=document.createElement('span');title.textContent=s.name+(byId.has(s.feature_id)?'':' (not in current map)');head.append(title);
      const remove=document.createElement('button');remove.textContent='Remove';remove.setAttribute('aria-label',`Remove ${s.name}`);remove.disabled=!canEdit();remove.addEventListener('click',()=>{segments.splice(index,1);markDirty();});head.append(remove);
      const detail=document.createElement('div');detail.className='route-segment-detail';
      const mileage=document.createElement('span');mileage.textContent=(s.length_m*s.traversals/1609.344).toFixed(2)+' mi';
      const label=document.createElement('label');const twice=document.createElement('input');twice.type='checkbox';twice.checked=s.traversals===2;twice.disabled=!canEdit();twice.addEventListener('change',()=>{s.traversals=twice.checked?2:1;markDirty();});label.append(twice,document.createTextNode('Walk twice'));detail.append(mileage,label);item.append(head,detail);$('route-segments').append(item);
    });
    $('route-trail-list').replaceChildren();
    for(const f of [...trails].sort((a,b)=>a.properties.name.localeCompare(b.properties.name))){
      const button=document.createElement('button');button.className='feature-row';button.dataset.id=f.id;
      const added=isSelected(f.id);button.setAttribute('aria-pressed',String(added));button.textContent=`${added?'✓ ':''}${f.properties.name}`;button.disabled=!canEdit();button.addEventListener('click',()=>toggle(f.id));$('route-trail-list').append(button);
    }
  }
  function toggle(id){
    if(!byId.has(id))return;
    if(!canEdit()){message(historical?'Choose “Edit using current map” before changing this saved route.':'Wait for the save to finish.');return;}
    const index=segments.findIndex(s=>s.feature_id===id);
    if(index>=0)segments.splice(index,1);else segments.push(segmentOf(byId.get(id)));
    markDirty();
  }
  async function refresh(){
    available=false;$('route-storage').textContent='Loading saved routes…';render();
    if(location.protocol==='file:'){$('route-storage').textContent='Open with launch-map.command to save routes in the application. Your selection stays as a browser draft.';return;}
    try{
      const response=await fetch('/api/routes',{cache:'no-store'});const data=await response.json();
      if(!response.ok||data.schema_version!==1||!Array.isArray(data.routes))throw new Error(data.error||'Route saving is unavailable. Restart with launch-map.command.');
      store=data;lengths=data.trail_lengths_m||{};available=true;
      if(data.map_revision!==revision()){
        available=false;message('The map changed. Reload this page before saving; your draft is retained.',true);
      }
      if(!historical){segments=segments.map(s=>byId.has(s.feature_id)?segmentOf(byId.get(s.feature_id),s.traversals):s);}
      $('route-storage').textContent=available?'':'Reload the map to enable saving.';
      renderSavedList();render();drawSelection();retainDraft();watchSync(data.sync);
    }catch(error){$('route-storage').textContent=error.message||'Saved routes could not load. Your selection is retained.';render();}
  }
  // Routes sync with the hosted map on the server's own time, so a list or a save never waits for it.
  function showSync(state){if(available)$('route-storage').textContent=state==='failed'?'Saved on this Mac. The hosted map could not be reached, so routes will catch up next time.':'';}
  function watchSync(sync){
    clearTimeout(syncTimer);
    if(!sync||sync.state==='off')return;
    syncGeneration=sync.generation;showSync(sync.state);
    const poll=tries=>{syncTimer=setTimeout(async()=>{
      try{
        const now=await (await fetch('/api/routes-sync',{cache:'no-store'})).json();
        if(now.state==='running'){if(tries<SYNC_POLLS)poll(tries+1);return;}
        showSync(now.state);
        if(now.generation!==syncGeneration)await reloadSynced(now.generation);
      }catch{}
    },SYNC_POLL_MS);};
    poll(0);
  }
  // What a sync brought in shows up on its own. Unsaved work in the panel is never replaced.
  async function reloadSynced(generation){
    if(busy)return;
    const response=await fetch('/api/routes?sync=0',{cache:'no-store'}),data=await response.json();
    if(busy||!response.ok||data.schema_version!==1||!Array.isArray(data.routes))return;
    store=data;lengths=data.trail_lengths_m||lengths;syncGeneration=generation;
    if(routeId&&!dirty){
      const current=store.routes.find(r=>r.id===routeId);
      if(current){segments=clone(current.segments);savedRevision=current.map_revision;historical=current.map_revision!==revision();$('route-name').value=current.name;message('Updated from the hosted map.');}
      else{reset();message('This route was deleted on the hosted map.');}
    }
    renderSavedList();render();drawSelection();retainDraft();
  }
  async function save(action='save',asNew=false){
    if(!available||busy)return;
    retainDraft();busy=true;render();message(action==='delete'?'Deleting route…':'Saving route…');
    try{
      const stateResponse=await fetch('/api/map-state',{cache:'no-store'});if(!stateResponse.ok)throw new Error('Restart using launch-map.command to enable saving.');
      const state=await stateResponse.json();
      const response=await fetch('/api/routes',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,id:asNew?null:routeId,store_version:store.store_version,base_revision:revision(),layout_token:state.layout_token,name:$('route-name').value,segments:segments.map(s=>({feature_id:s.feature_id,traversals:s.traversals}))})});
      const result=await response.json();if(!response.ok)throw new Error(result.error||'Could not save the route.');
      store=result;watchSync(result.sync);
      if(action==='delete'){routeId=null;segments=[];savedRevision=revision();$('route-name').value='';historical=false;pinned=true;}
      else {
        const r=asNew||!routeId?store.routes.at(-1):store.routes.find(r=>r.id===routeId);
        routeId=r.id;segments=clone(r.segments);savedRevision=r.map_revision;$('route-name').value=r.name;
      }
      dirty=false;retainDraft();renderSavedList();drawSelection();message(action==='delete'?'Route deleted.':'Route saved in application.');
    }catch(error){message(error.message||'Could not save. Your selection is retained.',true);}
    finally{busy=false;render();}
  }
  // Only real work asks before being replaced: edits to a saved route, or a route of several segments.
  const hasWork=()=>dirty&&(!!routeId||segments.length>1);
  function canReplace(){return !hasWork()||confirm('Discard the unsaved route changes?');}
  function reset(){routeId=null;segments=[];savedRevision=revision();historical=false;dirty=false;$('route-name').value='';renderSavedList();}
  function close(){
    if(busy)return;
    if(!hasWork())reset();
    open=false;pinned=false;$('route-panel').hidden=true;document.body.classList.remove('routes-open');$('routes-button').setAttribute('aria-expanded','false');
    message('');retainDraft();render();drawSelection();
  }
  function openBuilder(pin){
    if(pin)pinned=true;
    if(open)return;
    beforeOpen();open=true;$('route-panel').hidden=false;document.body.classList.add('routes-open');$('routes-button').setAttribute('aria-expanded','true');render();drawSelection();refresh();
  }
  function selectFromMap(id){
    if(!canSelectFromMap()||!byId.has(id))return;
    const now=performance.now();if(id===lastClick.id&&now-lastClick.at<DOUBLE_CLICK_MS)return;lastClick={id,at:now};
    openBuilder(false);toggle(id);
    // Two frames, so the map has taken its new size from the panel opening.
    requestAnimationFrame(()=>requestAnimationFrame(()=>keepClear(id)));
  }
  // At phone width the panel covers the lower part of the map, so bring what was just chosen out from under it.
  function keepClear(id){
    if(!open||!isSelected(id)||!matchMedia('(max-width:700px)').matches)return;
    const box=L.geoJSON(displayFeature(byId.get(id))).getBounds(),margin=12;
    const limit=$('sidebar').getBoundingClientRect().top-map.getContainer().getBoundingClientRect().top-margin;
    const shift=Math.min(map.latLngToContainerPoint(box.getSouthWest()).y-limit,map.latLngToContainerPoint(box.getNorthEast()).y-margin);
    if(shift<=0)return;
    map.panBy([0,shift],{animate:false});leaveOverview();
  }
  // Clicking away only dismisses a lone selection, so a stray click can't lose a route.
  function dismissSingle(){if(!segmentMode())return false;close();return true;}
  function escape(){
    const focused=document.activeElement;
    if(focused&&$('route-panel').contains(focused)&&/INPUT|TEXTAREA|SELECT/.test(focused.tagName)){focused.blur();return;}
    if(segments.length&&!canReplace())return;
    dirty=false;close();
  }
  map.on('click',()=>{if(canSelectFromMap())dismissSingle();});
  $('routes-button').addEventListener('click',()=>{
    if(segmentMode()){pinned=true;render();return;}
    if(open){close();return;}openBuilder(true);
  });
  $('close-routes').addEventListener('click',close);
  $('route-name').addEventListener('input',()=>{savedRevision ||= revision();dirty=true;message(routeId?'Unsaved changes.':'');retainDraft();$('save-route').disabled=!available||busy||historical||!segments.length||segments.some(s=>!byId.has(s.feature_id))||!$('route-name').value.trim();$('copy-route').disabled=$('save-route').disabled||!routeId;});
  $('combine-trails').addEventListener('click',async()=>{if(busy)return;busy=true;render();const error=await combine(segments.map(s=>s.feature_id),$('route-name').value.trim());if(error){busy=false;message(error,true);render();}});
  $('save-single-route').addEventListener('click',()=>{pinned=true;$('route-name').value=segments[0].name;retainDraft();render();$('route-name').focus();$('route-name').select();});
  $('route-name').addEventListener('keydown',event=>{if(event.key==='Enter'&&!$('save-route').disabled)save();});
  $('save-route').addEventListener('click',()=>save());$('copy-route').addEventListener('click',()=>save('save',true));
  $('delete-route').addEventListener('click',()=>{if(confirm('Delete this saved route?'))save('delete');});
  $('clear-route').addEventListener('click',()=>{segments=[];markDirty();});
  $('new-route').addEventListener('click',()=>{if(!canReplace())return;pinned=true;reset();retainDraft();render();drawSelection();message('Choose trail segments to build a route.');$('route-name').focus();});
  $('saved-route').addEventListener('change',()=>{
    const id=$('saved-route').value,r=store.routes.find(r=>r.id===id);
    if(!r||!canReplace()){$('saved-route').value=routeId||'';return;}
    routeId=r.id;segments=clone(r.segments);savedRevision=r.map_revision;historical=r.map_revision!==revision();dirty=false;$('route-name').value=r.name;retainDraft();render();drawSelection();message('Saved route loaded.');
    const bounds=L.geoJSON({type:'FeatureCollection',features:segments.map(s=>({type:'Feature',properties:{},geometry:s.geometry}))}).getBounds();if(bounds.isValid())map.fitBounds(bounds,{paddingTopLeft:[innerWidth>700?380:50,50],paddingBottomRight:[50,50],maxZoom:18,animate:false});
  });
  $('rebase-route').addEventListener('click',()=>{segments=segments.map(s=>byId.has(s.feature_id)?segmentOf(byId.get(s.feature_id),s.traversals):s);historical=false;savedRevision=revision();markDirty();message('Editing with current trails. Remove any unavailable segments before saving.');});
  $('refresh-routes').addEventListener('click',refresh);
  $('backup-routes').addEventListener('click',()=>{download({schema_version:1,store_version:store.store_version,routes:store.routes},(window.MAP_PROPERTY?.prefix||'silva')+'-saved-routes.json','application/json');message('Saved-route backup downloaded.');});
  // A new selection isn't a save in progress; only edits to a saved route warrant a leave prompt.
  window.addEventListener('beforeunload',event=>{if(!dirty)return;retainDraft();if(routeId){event.preventDefault();event.returnValue='';}});
  restoreDraft();render();
  if(segments.length)setTimeout(()=>{if(canSelectFromMap())openBuilder(false);},0);
  return {draw,toggle,close,escape,dismissSingle,selectFromMap,renderCardAgain:()=>{cardId=null;renderCard();},isOpen:()=>open,hasSelection:()=>segments.length>0,isBusy:()=>busy};
};
