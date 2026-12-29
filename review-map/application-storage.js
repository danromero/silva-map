/* Application records live on the local service; standalone files retain a draft. */
'use strict';
window.applicationRequest=async(path,body,keepalive=false)=>{
  const response=await fetch(path,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...body,layout_token:window.APPLICATION_TOKEN}),keepalive}:{cache:'no-store'});
  if(!response.ok){let message;try{message=(await response.json()).error;}catch{}const error=Error(message||'Open or restart launch-map.command to load the saved application.');error.conflict=response.status===409;throw error;}
  return response.json();
};
window.loadApplicationMap=async()=>{
  if(location.protocol==='file:')return;
  const value=await window.applicationRequest('/api/map-data');
  window.ONX_DATA=value.core;window.RAW_MAP_DATA=value.raw;window.MAP_CONFIG=value.config;
  window.SMOOTHED_TRAILS={type:'FeatureCollection',features:value.display.features.filter(f=>f.properties.category==='existing'&&f.geometry.type==='LineString')};
  window.APPLICATION_NOTES=value.notes;window.APPLICATION_TOKEN=value.layout_token;
};
window.createApplicationNotes=({decisions,knownIds,signature,onChange})=>{
  const initial=window.APPLICATION_NOTES||{},versions={},snapshots={},pending=new Map(),blocked=new Set(),states=new Map();
  const key=(window.MAP_PROPERTY?.prefix||'silva')+'-pending-notes-'+signature.slice(0,12);
  const clean=value=>({category:value.category,disposition:value.disposition,note:value.note});
  const equal=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
  let busy=false,timer;
  function retain(){try{localStorage.setItem(key,JSON.stringify(Object.fromEntries(pending)));}catch{} }
  function changed(id){onChange(id);retain();}
  for(const [id,value] of Object.entries(initial)){versions[id]=value.version;snapshots[id]=clean(value);}
  try{
    const saved=JSON.parse(localStorage.getItem(key)||'{}');
    for(const [id,p] of Object.entries(saved)){
      if(!knownIds.has(id)||!p?.value||typeof p.value.note!=='string'||p.value.note.length>10000||!['existing','points','boundary'].includes(p.value.category)||!['keep','review','exclude'].includes(p.value.disposition)||!Number.isInteger(p.version))continue;
      if(equal(snapshots[id],p.value))continue;
      decisions[id]=clean(p.value);pending.set(id,p);
      if((versions[id]||0)!==p.version){blocked.add(id);states.set(id,{text:'This note changed in another window. Choose which text to keep.',conflict:true,error:true});}
      else states.set(id,{text:'Saving…'});
    }
  }catch{}
  async function flush(){
    if(busy||location.protocol==='file:')return;busy=true;
    try{
      for(const [id,p] of [...pending]){
        if(blocked.has(id))continue;
        try{
          const result=await window.applicationRequest('/api/notes',{entries:[{feature_id:id,version:p.version,value:p.value}]});
          const saved=result.notes[id];versions[id]=saved.version;snapshots[id]=clean(saved);
          if(pending.get(id)===p)pending.delete(id);else if(pending.has(id))pending.get(id).version=saved.version;
          states.set(id,{text:pending.has(id)?'Saving…':'Saved in application.'});changed(id);
        }catch(error){
          if(error.conflict)blocked.add(id);
          states.set(id,{text:error.conflict?'This note changed in another window. Choose which text to keep.':'Could not save. Your text is retained; retry when the application is available.',error:true,conflict:!!error.conflict});changed(id);
        }
      }
    }finally{busy=false;if([...pending.keys()].some(id=>!blocked.has(id)&&states.get(id)?.text==='Saving…'))timer=setTimeout(flush,100);}
  }
  function saveAll(){
    for(const [id,value] of Object.entries(decisions)){
      if(equal(snapshots[id],clean(value)))continue;
      pending.set(id,{version:versions[id]||0,value:clean(value)});states.set(id,blocked.has(id)?{text:'This note changed in another window. Choose which text to keep.',error:true,conflict:true}:{text:'Saving…'});changed(id);
    }
    clearTimeout(timer);timer=setTimeout(flush,350);
  }
  async function resolve(id,keepMine){
    try{
      const result=await window.applicationRequest('/api/notes');const saved=result.notes[id];
      versions[id]=saved?.version||0;snapshots[id]=saved?clean(saved):null;blocked.delete(id);
      if(keepMine){pending.set(id,{version:versions[id],value:clean(decisions[id])});await flush();}
      else{pending.delete(id);if(saved)decisions[id]=clean(saved);else delete decisions[id];states.set(id,{text:'Using the saved note.'});changed(id);}
    }catch(error){states.set(id,{text:error.message,error:true});changed(id);}
  }
  addEventListener('beforeunload',event=>{if(pending.size){retain();event.preventDefault();event.returnValue='';}});
  addEventListener('pagehide',()=>{retain();for(const [id,p] of pending)if(!blocked.has(id))window.applicationRequest('/api/notes',{entries:[{feature_id:id,version:p.version,value:p.value}]},true).catch(()=>{});});
  if(pending.size)setTimeout(flush,0);
  return {saveAll,retry:flush,resolve,status:id=>states.get(id)||(initial[id]?{text:'Saved in application.'}:{text:''})};
};
