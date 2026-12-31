const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const {PineLinkUpdater,PINELINK_FILES}=require('../integrations/pinespeak-live-link.cjs');
const read=file=>fs.readFileSync(file,'utf8');
function setup({installed='old',offered='new',bad=[],busy=()=>false}={}){
  const root=fs.mkdtempSync(path.join(os.tmpdir(),'pl-upd-')),dir=n=>path.join(root,n),runs=[],traces=[];
  const put=(base,text,flat)=>{for(const name of PINELINK_FILES){const to=path.join(base,flat?path.basename(name):name);fs.mkdirSync(path.dirname(to),{recursive:true});fs.writeFileSync(to,text+' '+path.basename(name));}};
  if(installed)put(dir('installed'),installed,true);else fs.mkdirSync(dir('installed'));
  if(offered)put(dir('share'),offered);
  const live=()=>read(path.join(dir('installed'),'pinelink_service.py')).split(' ')[0];
  const make=extra=>new PineLinkUpdater({sources:[dir('share'),dir('bundled')],installDir:dir('installed'),workDir:dir('work'),wait:async()=>{},settleMs:0,healthTries:2,
    isBusy:busy,isRunning:async()=>!bad.includes(live()),trace:(...t)=>traces.push(t),
    runInstaller:async file=>{runs.push(path.basename(path.dirname(path.dirname(file))));  // what the real script copies
      for(const name of PINELINK_FILES)fs.copyFileSync(path.join(path.dirname(file),name.startsWith('pinelink/')?path.basename(name):'../'+name),path.join(dir('installed'),path.basename(name)));},...extra});
  return {dir,put,live,make,runs,traces,done:()=>fs.rmSync(root,{recursive:true,force:true})};
}
test('a new version is installed once and then left alone',async()=>{
  const f=setup(),u=f.make();assert.equal(await u.check(),'updated');assert.equal(f.live(),'new');
  assert.equal(await u.check(),'current');assert.deepEqual(f.runs,['next']);assert.deepEqual(f.traces,[['pinelink_updated','updated']]);f.done();
});
test('a version that does not start is replaced by the previous one and not retried forever',async()=>{
  const f=setup({bad:['new']}),u=f.make();
  assert.equal(await u.check(),'restored');assert.equal(f.live(),'old');
  assert.equal(await f.make().check(),'restored');assert.equal(await f.make().check(),'rejected');assert.equal(f.live(),'old');
  f.put(f.dir('share'),'fixed');assert.equal(await u.check(),'updated');assert.equal(f.live(),'fixed');f.done();
});
test('nothing is touched while a capture is running, or on a PC without PineLink',async()=>{
  let busy=true;const f=setup({busy:()=>busy}),u=f.make();
  assert.equal(await u.check(),'waiting');assert.equal(f.live(),'old');busy=false;assert.equal(await u.check(),'updated');f.done();
  const g=setup({installed:null});assert.equal(await g.make().check(),'not_installed');assert.deepEqual(g.runs,[]);g.done();
});
test('files still being replaced on Spark, or missing there, are not installed',async()=>{
  const f=setup();let n=0;assert.equal(await f.make({wait:async()=>f.put(f.dir('share'),'mid'+n++)}).check(),'no_source');assert.equal(f.live(),'old');f.done();
  const g=setup({offered:null});g.put(g.dir('bundled'),'bundled');assert.equal(await g.make().check(),'updated');assert.equal(g.live(),'bundled');g.done();
});
test('Spark sends every file an update needs',()=>{
  const sync=read(path.join(__dirname,'../bin/pinespeak_deploy_sync'));
  for(const name of PINELINK_FILES)assert.ok(sync.includes(path.basename(name)),name);
});
test('when the folder cannot be read, Spark is asked, and never this program\'s own older copy',async()=>{
  const f=setup({offered:null}),spark=async()=>new Map(PINELINK_FILES.map(n=>[n,Buffer.from('spark '+path.basename(n))]));
  assert.equal(await f.make({sources:[f.dir('share'),spark]}).check(),'updated');assert.equal(f.live(),'spark');
  assert.equal(await f.make({sources:[f.dir('share'),async()=>{throw Error('away');}]}).check(),'no_source');assert.equal(f.live(),'spark');f.done();
  assert.doesNotMatch(read(path.join(__dirname,'../integrations/pinespeak-live-link.cjs')),/sources:\[[^\]]*__dirname/);
});
