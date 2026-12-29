/* Click trails to retire them in a new reviewed revision; earlier revisions stay archived. */
'use strict';
window.createTrailRemover = ({map, source, displayFeature, isTrailVisible, beforeOpen, redraw}) => {
  const $=id=>document.getElementById(id);
  const trails=source.features.filter(f=>['existing','potential'].includes(f.properties.category)&&f.geometry.type==='LineString'&&f.properties.render_on_map!==false&&f.properties.disposition!=='exclude');
  const byId=new Map(trails.map(f=>[f.id,f]));
  const panel=document.createElement('section');panel.id='removal-panel';panel.hidden=true;panel.setAttribute('aria-label','Remove trails');
  panel.innerHTML=`<div class="removal-heading"><strong>Remove trails</strong><button id="removal-close">Close</button></div>
    <p>Click trails on the map to mark them. Click one again to keep it.</p>
    <p id="removal-message" role="status" aria-live="polite"></p>
    <ul id="removal-list" aria-label="Segments to remove"></ul>
    <button id="removal-confirm" disabled>Choose segments on the map</button>
    <button id="removal-undo" hidden>Undo last removal</button>
    <p class="import-note">Removing saves a new map revision right away. Exports refresh in the background; earlier revisions keep a copy.</p>`;
  document.querySelector('.workspace aside').prepend(panel);
  map.createPane('removal-hits');map.getPane('removal-hits').style.zIndex=445;
  map.createPane('removal-highlight');map.getPane('removal-highlight').style.zIndex=465;map.getPane('removal-highlight').style.pointerEvents='none';
  // SVG hit paths leave empty map space draggable, as in the route builder.
  const hitRenderer=L.svg({pane:'removal-hits'}),highlightRenderer=L.svg({pane:'removal-highlight'});
  const hits=L.featureGroup().addTo(map),highlights=L.featureGroup().addTo(map);
  const marked=new Set();let open=false,busy=false,last=null,token=null;
  const note=(text,error=false)=>{$('removal-message').textContent=text;$('removal-message').setAttribute('role',error?'alert':'status');};
  const miles=f=>{const cs=f.geometry.coordinates;return (cs.slice(1).reduce((n,c,i)=>n+map.distance([c[1],c[0]],[cs[i][1],cs[i][0]]),0)/1609.344).toFixed(2)+' mi';};
  async function request(path,body){
    if(!token){const response=await fetch('/api/map-state',{cache:'no-store'});const state=await response.json();if(!response.ok)throw Error('Restart the preview with launch-map.command to remove trails.');token=state.layout_token;}
    const response=await fetch(path,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...body,layout_token:token})}:{cache:'no-store'});
    const value=await response.json();if(!response.ok)throw Error(value.error||'Could not save. The map is unchanged.');return value;
  }
  function drawMarked(){
    highlights.clearLayers();
    for(const id of marked)L.geoJSON(displayFeature(byId.get(id)),{renderer:highlightRenderer,pane:'removal-highlight',interactive:false,style:{color:'#d13438',weight:6,opacity:1,dashArray:'8 6'}}).addTo(highlights);
  }
  function drawHits(){
    hits.clearLayers();
    if(!open)return;
    // Built once per opening: replacing a line under the pointer loses the next click.
    for(const f of trails.filter(isTrailVisible))L.geoJSON(displayFeature(f),{renderer:hitRenderer,pane:'removal-hits',style:{weight:18,opacity:0},onEachFeature:(_,layer)=>{layer.bindTooltip(f.properties.name,{sticky:true});layer.on('click',event=>{L.DomEvent.stopPropagation(event.originalEvent);toggle(f.id);});}}).addTo(hits);
  }
  function render(){
    const list=$('removal-list');list.replaceChildren();
    for(const id of marked){
      const f=byId.get(id),item=document.createElement('li'),text=document.createElement('span'),keep=document.createElement('button');
      text.textContent=f.properties.name;const size=document.createElement('small');size.textContent=miles(f);text.append(size);
      keep.textContent='Keep';keep.setAttribute('aria-label','Keep '+f.properties.name);keep.disabled=busy;keep.onclick=()=>toggle(id);item.append(text,keep);list.append(item);
    }
    const count=marked.size,confirm=$('removal-confirm');
    confirm.textContent=!count?'Choose segments on the map':`Remove ${count} segment${count===1?'':'s'}`;confirm.disabled=busy||!count;
    const undo=$('removal-undo');undo.hidden=!(last?.kind==='removal'&&last.can_undo);undo.disabled=busy;$('removal-close').disabled=busy;
  }
  function toggle(id){if(busy)return;if(marked.has(id))marked.delete(id);else marked.add(id);note('');render();drawMarked();}
  async function submit(undo){
    if(busy)return;busy=true;render();note(undo?'Restoring the previous map…':'Saving the map without these segments…');
    try{
      const body={base_revision:window.MAP_CONFIG.revision};
      const result=undo?await request('/api/import-undo',{...body,job_id:last.id}):await request('/api/trails-remove',{...body,feature_ids:[...marked]});
      try{sessionStorage.setItem((window.MAP_PROPERTY?.prefix||'silva')+'-removal-result',JSON.stringify({undo,revision:result.revision,count:result.removed_sections,routes:result.affected_routes||[]}));}catch{}
      location.reload();
    }catch(error){busy=false;note(error.message,true);render();}
  }
  async function loadState(){
    if(location.protocol==='file:'){note('Open with launch-map.command to remove trails from this project.');return;}
    try{last=(await request('/api/import-state')).last_import;render();}catch(error){note(error.message,true);}
  }
  function show(){
    if(open)return;
    beforeOpen();open=true;panel.hidden=false;document.body.classList.add('removal-open');$('remove-trails-button').setAttribute('aria-expanded','true');
    redraw();drawHits();render();loadState();setTimeout(()=>map.invalidateSize({pan:false}),0);
  }
  function close(){
    if(!open||busy)return;
    open=false;marked.clear();panel.hidden=true;document.body.classList.remove('removal-open');$('remove-trails-button').setAttribute('aria-expanded','false');
    note('');drawHits();drawMarked();redraw();setTimeout(()=>map.invalidateSize({pan:false}),0);
  }
  $('remove-trails-button').addEventListener('click',()=>{open?close():show();});
  $('removal-close').addEventListener('click',close);
  $('removal-confirm').addEventListener('click',()=>submit(false));
  $('removal-undo').addEventListener('click',()=>submit(true));
  document.addEventListener('keydown',event=>{if(open&&event.key==='Escape')close();});
  try{
    const result=JSON.parse(sessionStorage.getItem((window.MAP_PROPERTY?.prefix||'silva')+'-removal-result'));
    if(result){
      sessionStorage.removeItem((window.MAP_PROPERTY?.prefix||'silva')+'-removal-result');show();
      const routes=result.routes.length?` Saved routes still show their original trails: ${result.routes.join(', ')}.`:'';
      note(result.undo?`Removal undone. The map is back to ${result.revision}.`:`Removed ${result.count} segment${result.count===1?'':'s'}. The map is now ${result.revision}.${routes}`);
    }
  }catch{}
  return {close,isOpen:()=>open};
};
