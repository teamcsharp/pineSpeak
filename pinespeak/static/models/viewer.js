import * as THREE from './vendor/build/three.module.js';
import {OrbitControls} from './vendor/examples/jsm/controls/OrbitControls.js';
import {OBJLoader} from './vendor/examples/jsm/loaders/OBJLoader.js';
import {MTLLoader} from './vendor/examples/jsm/loaders/MTLLoader.js';
import {GLTFLoader} from './vendor/examples/jsm/loaders/GLTFLoader.js';
import {FBXLoader} from './vendor/examples/jsm/loaders/FBXLoader.js';
import {STLLoader} from './vendor/examples/jsm/loaders/STLLoader.js';
import {PLYLoader} from './vendor/examples/jsm/loaders/PLYLoader.js';
import {ColladaLoader} from './vendor/examples/jsm/loaders/ColladaLoader.js';
import {TDSLoader} from './vendor/examples/jsm/loaders/TDSLoader.js';
import {TGALoader} from './vendor/examples/jsm/loaders/TGALoader.js';
import {DRACOLoader} from './vendor/examples/jsm/loaders/DRACOLoader.js';
import {KTX2Loader} from './vendor/examples/jsm/loaders/KTX2Loader.js';
import {MeshoptDecoder} from './vendor/examples/jsm/libs/meshopt_decoder.module.js';

export const modelFile = name => /\.(obj|glb|gltf|fbx|stl|ply|dae|3ds|blend)$/i.test(name || '');
const MAX_FILE = 256 * 1024 * 1024, MAX_TOTAL = 512 * 1024 * 1024;
const own = (tag, attrs={}, ...children) => {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) key === 'class' ? node.className=value : node.setAttribute(key,value);
  node.append(...children.filter(x=>x!==null));
  return node;
};

// Asset documents never get to choose a network origin. Every resource is an
// authenticated page attachment, a self-contained data URI, or an embedded blob.
export function resourcePath(value) {
  value=String(value || '').replaceAll('\\','/');
  try {value=decodeURIComponent(value);} catch {}
  if (/^[a-z][a-z\d+.-]*:|^\/|[\u0000-\u001f]/i.test(value)) return null;
  const parts=[];
  for (const part of value.split('/')) {
    if (!part || part==='.') continue;
    if (part==='..') {if (!parts.length) return null;parts.pop();} else parts.push(part);
  }
  return parts.join('/');
}
export function resourceResolver(resources, urls, base='') {
  const paths=new Map(), leaves=new Map();
  for (const r of resources) {
    const key=resourcePath(r.path || [r.folder,r.name].filter(Boolean).join('/'));
    if (!key || !urls.has(r.id)) continue;
    paths.set(key,urls.get(r.id));
    const leaf=key.split('/').at(-1);
    leaves.set(leaf,leaves.has(leaf)?null:urls.get(r.id));
  }
  return value => {
    // Three creates these URLs itself for embedded GLB/FBX images.
    if (/^blob:/i.test(value) && value.startsWith('blob:'+location.origin+'/')) return value;
    if (/^data:(?:image\/(?:png|jpe?g|webp|gif|bmp)|application\/(?:octet-stream|gltf-buffer));base64,[a-z\d+/=\s]*$/i.test(value)) return value;
    const key=resourcePath(value);
    if (key===null) throw Error('External model resources are blocked. Add the texture or buffer files to this page with the model.');
    const exact=paths.get(key) || paths.get(resourcePath(base+key));
    if (exact) return exact;
    // FBX commonly stores the exporter's absolute Windows texture path; those
    // paths are deliberately not opened. A relative unambiguous basename works.
    if (!key.includes('/') && leaves.get(key)) return leaves.get(key);
    throw Error('Missing model resource: '+key+'. Add the model and its companion files together.');
  };
}

function disposeObject(object) {
  const geometries=new Set(), materials=new Set(), textures=new Set();
  object?.traverse(node=>{
    if(node.geometry)geometries.add(node.geometry);
    for(const material of Array.isArray(node.material)?node.material:[node.material])if(material)materials.add(material);
  });
  for(const material of materials)for(const value of Object.values(material))if(value?.isTexture)textures.add(value);
  for(const texture of textures){texture.source?.data?.close?.();texture.dispose();}
  for(const material of materials)material.dispose();
  for(const geometry of geometries)geometry.dispose();
}

export async function readModel(meta, adapter, renderer, cleanup, signal) {
  const records=[meta.file,...(meta.resources || [])].filter(r=>!meta.preview_id || r.id!==meta.file.id);
  const unique=[...new Map(records.map(x=>[x.id,x])).values()];
  if(unique.length>1000)throw Error('This model has more than 1,000 companion files. Export a self-contained GLB.');
  const primary=unique.find(x=>x.id===(meta.preview_id || meta.file.id));
  if(!primary)throw Error('This model preview is missing. Import it from Blender again.');
  const ending=primary.name.split('.').at(-1).toLowerCase();
  if(ending==='blend')throw Error('Use Paste from Blender to keep the original Blender objects with a viewable GLB preview.');
  const blobs=new Map(),urls=new Map();let total=0;
  // Fetch in bounded batches; file IDs are the only server paths we construct.
  let next=0;
  await Promise.all(Array.from({length:Math.min(4,unique.length)},async()=>{
    while(next<unique.length){
      const record=unique[next++];
      if(record.size>MAX_FILE)throw Error('This asset is over 256 MB. Use a smaller preview for the page.');
      const blob=await adapter.blob(record,signal);
      total+=blob.size;
      if(blob.size>MAX_FILE || total>MAX_TOTAL)throw Error('The model and its resources are too large for an inline preview (512 MB total).');
      if(signal?.aborted)throw new DOMException('Aborted','AbortError');
      blobs.set(record.id,blob);
      const url=URL.createObjectURL(blob);urls.set(record.id,url);cleanup.push(()=>URL.revokeObjectURL(url));
    }
  }));
  const manager=new THREE.LoadingManager();
  const base=(resourcePath(primary.path || [primary.folder,primary.name].filter(Boolean).join('/')) || primary.name).split('/').slice(0,-1).join('/');
  const prefix=base?base+'/':'';
  manager.setURLModifier(resourceResolver(unique,urls,prefix));
  manager.addHandler(/\.tga$/i,new TGALoader(manager));
  let failed='',loading=false,loaded;
  manager.onError=url=>{failed ||= url;};
  manager.onStart=()=>{loading=true;};
  manager.onLoad=()=>{loading=false;loaded?.();};
  const buffer=await blobs.get(primary.id).arrayBuffer();
  let object,animations=[];
  if(ending==='glb' || ending==='gltf') {
    // Decoder files are fixed application files, with a separate manager from
    // the untrusted model's resource resolver.
    const draco=new DRACOLoader().setDecoderPath(new URL('./vendor/examples/jsm/libs/draco/gltf/',import.meta.url).href);
    const ktx=new KTX2Loader().setTranscoderPath(new URL('./vendor/examples/jsm/libs/basis/',import.meta.url).href).detectSupport(renderer);
    cleanup.push(()=>draco.dispose(),()=>ktx.dispose());
    const result=await new GLTFLoader(manager).setDRACOLoader(draco).setKTX2Loader(ktx).setMeshoptDecoder(MeshoptDecoder).parseAsync(buffer,prefix);
    object=result.scene;animations=result.animations || [];
  } else if(ending==='obj') {
    const text=new TextDecoder().decode(buffer), loader=new OBJLoader(manager), allMaterials={};
    const libs=[...text.matchAll(/^\s*mtllib\s+(.+)$/gm)].map(x=>x[1].trim());
    for(const lib of libs){
      const wanted=resourcePath(prefix+lib),record=unique.find(r=>resourcePath(r.path || [r.folder,r.name].filter(Boolean).join('/'))===wanted) || unique.find(r=>r.name===lib);
      if(!record)throw Error('Missing material library: '+lib+'. Add the OBJ, MTL and textures together.');
      const folder=(resourcePath(record.path || [record.folder,record.name].filter(Boolean).join('/')) || record.name).split('/').slice(0,-1).join('/');
      const materials=new MTLLoader(manager).parse(await blobs.get(record.id).text(),folder?folder+'/':'');materials.preload();Object.assign(allMaterials,materials.materials);
    }
    if(libs.length)loader.setMaterials({create:name=>allMaterials[name] || new THREE.MeshPhongMaterial({color:0xbacdbf})});
    object=loader.parse(text);
  } else if(ending==='fbx') {object=new FBXLoader(manager).parse(buffer,prefix);animations=object.animations || [];}
  else if(ending==='dae') {const result=new ColladaLoader(manager).parse(new TextDecoder().decode(buffer),prefix);object=result.scene;animations=result.animations || [];}
  else if(ending==='3ds') object=new TDSLoader(manager).parse(buffer,prefix);
  else if(ending==='stl' || ending==='ply') {
    const geometry=(ending==='stl'?new STLLoader(manager):new PLYLoader(manager)).parse(buffer);
    if(!geometry.attributes.normal)geometry.computeVertexNormals();
    object=new THREE.Mesh(geometry,new THREE.MeshStandardMaterial({color:geometry.attributes.color?0xffffff:0x9ec8ad,vertexColors:!!geometry.attributes.color,roughness:.7,metalness:.05}));
  } else throw Error('Preview supports OBJ, GLB, glTF, FBX, STL, PLY, DAE and 3DS.');
  if(loading)await new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>reject(Error('A model texture took too long to load.')),30000);
    const abort=()=>{clearTimeout(timer);reject(new DOMException('Aborted','AbortError'));};
    signal?.addEventListener('abort',abort,{once:true});
    loaded=()=>{clearTimeout(timer);signal?.removeEventListener('abort',abort);resolve();};
  });
  if(failed){disposeObject(object);throw Error('A model resource could not be loaded. Add its textures and buffers together with the model.');}
  return {object,animations};
}

export function createModelViewer(meta, adapter) {
  const root=own('div',{class:'pine-model','data-model-id':meta.file.id,role:'group','aria-label':'3D model: '+meta.file.name});
  const head=own('div',{class:'pine-model-head'},own('strong',{title:meta.file.name},meta.file.name),own('small',{},'3D'));
  const stage=own('div',{class:'pine-model-stage'}),status=own('div',{class:'pine-model-status',role:'status'},'Loading 3D model…');stage.append(status);
  const tools=own('div',{class:'pine-model-tools'}),note=own('div',{class:'pine-model-note'},'Drag to rotate · Right-drag to pan · Scroll or pinch to zoom');
  root.append(head,stage,tools,note);
  const cleanup=[],abort=new AbortController();let disposed=false,renderer,controls,camera,scene,model,grid,mixer,frame=0,playing=false,last=0,defaultView=null;
  const action=(label,run,attrs={})=>{const button=own('button',{type:'button',...attrs},label);button.addEventListener('click',async e=>{e.stopPropagation();button.disabled=true;try{await run(button);}catch(err){adapter.notify(err.message || 'That did not work',true);}finally{button.disabled=false;}});return button;};
  const view=()=>({position:camera.position.toArray(),target:controls.target.toArray(),up:camera.up.toArray(),rotation:[model.rotation.x,model.rotation.y,model.rotation.z],fov:camera.fov,zoom:camera.zoom});
  const draw=()=>{if(renderer && !disposed)renderer.render(scene,camera);};
  const apply=v=>{
    camera.position.fromArray(v.position);controls.target.fromArray(v.target);camera.up.fromArray(v.up || [0,1,0]);
    model.rotation.set(...(v.rotation || [0,0,0]));camera.fov=v.fov || 45;camera.zoom=v.zoom || 1;
    for(const input of root.querySelectorAll('[data-model-axis]'))input.value=String(Math.round(THREE.MathUtils.radToDeg(model.rotation[input.dataset.modelAxis])));
    camera.updateProjectionMatrix();controls.update();draw();
  };
  const fit=()=>{
    const box=new THREE.Box3().setFromObject(model),sphere=box.getBoundingSphere(new THREE.Sphere());
    if(!Number.isFinite(sphere.radius) || sphere.radius<1e-10)throw Error('This file has no visible geometry.');
    const radius=sphere.radius,distance=radius/Math.sin(THREE.MathUtils.degToRad(camera.fov/2))*1.25;
    controls.target.copy(sphere.center);camera.up.set(0,1,0);camera.zoom=1;
    camera.position.copy(sphere.center).add(new THREE.Vector3(1,.7,1.3).normalize().multiplyScalar(distance));
    camera.near=Math.max(radius/10000,1e-7);camera.far=Math.max(radius*10000,camera.near*1000);controls.minDistance=radius*.01;controls.maxDistance=radius*1000;
    camera.updateProjectionMatrix();controls.update();draw();
  };
  const tick=t=>{if(disposed || !playing)return;mixer?.update(Math.min((t-last)/1000,.1));last=t;draw();frame=requestAnimationFrame(tick);};
  async function start(){
    try{
      renderer=new THREE.WebGLRenderer({antialias:true,alpha:false,preserveDrawingBuffer:true});renderer.setPixelRatio(Math.min(devicePixelRatio || 1,2));renderer.outputColorSpace=THREE.SRGBColorSpace;renderer.toneMapping=THREE.ACESFilmicToneMapping;
      scene=new THREE.Scene();scene.background=new THREE.Color(0x111d17);camera=new THREE.PerspectiveCamera(45,1,.001,1e6);
      scene.add(new THREE.HemisphereLight(0xe5f4ff,0x526953,2.3));
      const sun=new THREE.DirectionalLight(0xffffff,2.4);sun.position.set(3,5,4);scene.add(sun);
      const fill=new THREE.DirectionalLight(0xabc9ff,1.4);fill.position.set(-3,1,-4);scene.add(fill);
      controls=new OrbitControls(camera,renderer.domElement);controls.enableDamping=false;controls.addEventListener('change',draw);
      renderer.domElement.tabIndex=0;renderer.domElement.setAttribute('aria-label','Rotate '+meta.file.name+'. Drag to orbit; right-drag or arrow keys to pan; scroll to zoom.');
      controls.listenToKeyEvents(renderer.domElement);
      renderer.domElement.addEventListener('pointerdown',()=>renderer.domElement.focus({preventScroll:true}));
      renderer.domElement.addEventListener('keydown',e=>{if(e.key==='Home'){e.preventDefault();fit();}else if(e.key.toLowerCase()==='r'){e.preventDefault();apply(defaultView);}else if(['+','=','-'].includes(e.key)){e.preventDefault();camera.position.sub(controls.target).multiplyScalar(e.key==='-'?1.15:1/1.15).add(controls.target);controls.update();draw();}});
      const result=await readModel(meta,adapter,renderer,cleanup,abort.signal);
      if(disposed){disposeObject(result.object);return;}
      // A wrapper keeps model-space transforms separate from the imported scene.
      model=new THREE.Group();model.add(result.object);scene.add(model);
      const bounds=new THREE.Box3().setFromObject(model),size=bounds.getSize(new THREE.Vector3()),center=bounds.getCenter(new THREE.Vector3()),width=Math.max(size.x,size.y,size.z);
      if(!Number.isFinite(width) || width<1e-10)throw Error('This file has no visible geometry.');
      grid=new THREE.GridHelper(width*2,20,0x426951,0x253d2e);grid.position.set(center.x,bounds.min.y,center.z);scene.add(grid);
      fit();defaultView=meta.view || view();apply(defaultView);
      stage.replaceChildren(renderer.domElement);
      const resize=()=>{const w=stage.clientWidth,h=stage.clientHeight;if(w && h){renderer.setSize(w,h,false);camera.aspect=w/h;camera.updateProjectionMatrix();draw();}};
      const observer=new ResizeObserver(resize);observer.observe(stage);cleanup.push(()=>observer.disconnect());resize();
      tools.append(action('Fit',fit),action('Reset',()=>apply(defaultView)),action('Grid',b=>{grid.visible=!grid.visible;b.setAttribute('aria-pressed',String(grid.visible));draw();},{'aria-pressed':'true'}));
      const transforms=own('div',{class:'pine-model-transform',hidden:''});
      for(const [axis,index] of [['X',0],['Y',1],['Z',2]]){
        const input=own('input',{type:'number',step:'15',value:String(Math.round(THREE.MathUtils.radToDeg(model.rotation[['x','y','z'][index]]))),'aria-label':'Model rotation '+axis,'data-model-axis':['x','y','z'][index]});
        input.addEventListener('change',()=>{const n=Number(input.value);if(Number.isFinite(n)){model.rotation[['x','y','z'][index]]=THREE.MathUtils.degToRad(n);draw();}});transforms.append(own('label',{},axis,input,'°'));
      }
      tools.append(action('Orientation',b=>{transforms.hidden=!transforms.hidden;b.setAttribute('aria-expanded',String(!transforms.hidden));},{'aria-expanded':'false'}));root.insertBefore(transforms,note);
      if(result.animations.length){mixer=new THREE.AnimationMixer(result.object);for(const clip of result.animations)mixer.clipAction(clip).play();tools.append(action('Play animation',b=>{playing=!playing;b.textContent=playing?'Pause animation':'Play animation';if(playing){last=performance.now();frame=requestAnimationFrame(tick);}else cancelAnimationFrame(frame);}));}
      tools.append(action('Fullscreen',async()=>{if(document.fullscreenElement===root)await document.exitFullscreen();else await root.requestFullscreen();}));
      const save=action('Save default view',async()=>{const saved=await adapter.api('/notebook/files/'+meta.file.id+'/model/view',view());defaultView=saved.view || view();meta.view=defaultView;adapter.notify(saved.folder_pending?'Default view saved. The page folder will sync when storage is available.':'Default model view saved');},{class:'model-save primary'});tools.append(save);
      root.dataset.ready='true';
    }catch(error){
      if(disposed)return;
      status.textContent=error.message || 'This model could not be displayed.';status.classList.add('bad');stage.replaceChildren(status);root.dataset.error='true';
      if(renderer){renderer.dispose();renderer.forceContextLoss();renderer=null;}
    }
  }
  const exportSelect=own('select',{'aria-label':'Copy or export '+meta.file.name});
  exportSelect.append(own('option',{value:''},'Copy / export…'),own('option',{value:'download'},'Download original'));
  if(adapter.copy)exportSelect.append(own('option',{value:'blender'},'Copy to Blender'),own('option',{value:'files'},'Copy as file'),own('option',{value:'pineshare'},'Send to PineShare'));
  exportSelect.addEventListener('change',async()=>{const target=exportSelect.value;exportSelect.value='';if(!target)return;try{if(target==='download')await adapter.download(meta.file);else await adapter.copy(meta.file.id,target);}catch(e){adapter.notify(e.message,true);}});head.append(exportSelect);
  // Pointer events must not start page text selection or attachment dragging.
  for(const event of ['pointerdown','mousedown','dblclick','contextmenu','dragstart'])root.addEventListener(event,e=>{e.stopPropagation();if(event==='contextmenu'||event==='dragstart')e.preventDefault();});
  void start();
  return {element:root,dispose(){disposed=true;abort.abort();playing=false;cancelAnimationFrame(frame);controls?.dispose();disposeObject(scene);for(const close of cleanup)close();renderer?.dispose();renderer?.forceContextLoss();root.remove();}};
}

// The interactive elements sit outside contenteditable. Only the existing
// portable image/file reference is serialized by the editor and undo history.
export function attachNotebookModels(adapter) {
  const sections=new Map(),overlays=new Map();let queued=false,stopped=false;
  const place=()=>{
    const box=adapter.page.getBoundingClientRect();
    for(const [anchor,entry] of overlays){
      if(!anchor.isConnected)continue;const r=anchor.getBoundingClientRect();
      const css=`left:${r.left-box.left+adapter.page.scrollLeft}px;top:${r.top-box.top+adapter.page.scrollTop}px;width:${r.width}px;height:${r.height}px;`;
      if(entry.host.style.cssText!==css)entry.host.style.cssText=css;
    }
  };
  async function loadSection(section){
    const id=section.dataset.id,deck=own('div',{class:'model-deck'}),record={deck,models:[],cards:new Map(),loaded:false};sections.set(section,record);
    section.querySelector('.body')?.before(deck);
    await readSection(section,record);
  }
  async function readSection(section,record){
    const id=section.dataset.id;
    try{
      const result=await adapter.api('/notebook/pages/'+encodeURIComponent(id)+'/models');
      if(!section.isConnected || stopped || sections.get(section)!==record)return;
      record.models=result.items || [];record.loaded=true;adapter.models?.(id,record.models);queue();
    }catch(error){if(section.isConnected){record.deck.append(own('div',{class:'model-deck-error'},'3D assets: '+error.message));record.loaded=true;}}
  }
  const ensure=(host,meta)=>{const v=createModelViewer(meta,adapter);host.append(v.element);return v;};
  function scan(){
    queued=false;if(stopped)return;
    // PineNote may replace a section after a title/text/default-view save. Move
    // its live viewers to the replacement so an ongoing orbit is not discarded.
    for(const [section,record] of sections)if(!section.isConnected){
      const replacement=[...adapter.doc.querySelectorAll('.sec[data-id]')].find(s=>s.dataset.id===section.dataset.id);
      sections.delete(section);
      if(replacement && !sections.has(replacement)){
        sections.set(replacement,record);replacement.querySelector('.body')?.before(record.deck);
        for(const [anchor,entry]of overlays)if(section.contains(anchor)){
          const fresh=[...replacement.querySelectorAll('.body img[data-file]')].find(n=>n.dataset.file===entry.file&&!overlays.has(n));
          if(fresh){overlays.delete(anchor);overlays.set(fresh,entry);}
        }
        void readSection(replacement,record);
      }else{for(const v of record.cards.values())v.dispose();record.deck.remove();}
    }
    for(const [anchor,entry] of overlays)if(!anchor.isConnected || anchor.dataset.file!==entry.file){entry.viewer.dispose();entry.host.remove();overlays.delete(anchor);}
    for(const section of adapter.doc.querySelectorAll('.sec[data-id]')){
      if(!sections.has(section)){void loadSection(section);continue;}
      const record=sections.get(section);if(!record.loaded)continue;
      const anchors=[...section.querySelectorAll('.body img[data-file]')],inline=new Set(anchors.map(x=>x.dataset.file));
      const available=new Set(record.models.map(x=>x.file.id));
      for(const [id,v]of record.cards)if(!available.has(id)){v.dispose();record.cards.delete(id);}
      for(const [anchor,entry]of overlays)if(section.contains(anchor)&&!available.has(entry.file)){entry.viewer.dispose();entry.host.remove();overlays.delete(anchor);}
      for(const meta of record.models){
        if(inline.has(meta.file.id)){
          record.cards.get(meta.file.id)?.dispose();record.cards.delete(meta.file.id);
          for(const anchor of anchors.filter(x=>x.dataset.file===meta.file.id))if(!overlays.has(anchor)){
            const host=own('div',{class:'model-overlay'});adapter.page.append(host);const viewer=ensure(host,meta);overlays.set(anchor,{host,viewer,file:meta.file.id});
          }
        }else if(!record.cards.has(meta.file.id))record.cards.set(meta.file.id,ensure(record.deck,meta));
      }
    }
    place();
  }
  function queue(){if(!queued && !stopped){queued=true;requestAnimationFrame(scan);}}
  const observer=new MutationObserver(queue);observer.observe(adapter.doc,{childList:true,subtree:true,attributes:true,attributeFilter:['data-file','src','style']});
  const resize=new ResizeObserver(queue);resize.observe(adapter.doc);resize.observe(adapter.page);
  adapter.page.addEventListener('scroll',place,{passive:true});window.addEventListener('resize',queue);document.addEventListener('fullscreenchange',queue);queue();
  return {refresh(id){if(id)for(const [s,r]of sections)if(s.dataset.id===id){for(const v of r.cards.values())v.dispose();for(const [anchor,e]of overlays)if(s.contains(anchor)){e.viewer.dispose();e.host.remove();overlays.delete(anchor);}r.deck.remove();sections.delete(s);}queue();},dispose(){stopped=true;observer.disconnect();resize.disconnect();adapter.page.removeEventListener('scroll',place);window.removeEventListener('resize',queue);document.removeEventListener('fullscreenchange',queue);for(const r of sections.values()){for(const v of r.cards.values())v.dispose();r.deck.remove();}for(const e of overlays.values()){e.viewer.dispose();e.host.remove();}}};
}
