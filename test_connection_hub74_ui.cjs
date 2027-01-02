'use strict';
const fs=require('node:fs'),vm=require('node:vm');
const assert=require('node:assert/strict');
const test=require('node:test');
const {JSDOM}=require('jsdom');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
async function start(t){
  const dom=new JSDOM(fs.readFileSync('admin_static/index.html','utf8'),
    {url:'http://localhost:8790/#connections',runScripts:'outside-only'});
  const w=dom.window,d=w.document,root=d.getElementById('hub74'),calls=[],errors=[];
  w.scrollTo=w.HTMLElement.prototype.scrollIntoView=w.setInterval=()=>{};
  w.addEventListener('error',e=>errors.push(e.message));w.TextEncoder=TextEncoder;
  w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
  w.HTMLDialogElement.prototype.close=function(){this.open=false;this.dispatchEvent(new w.Event('close'));};
  d.cookie='sync_admin_csrf=fixture';
  const fields=[{key:'url',label:'URL'},{key:'authorization',label:'Authorization',secret:true}];
  const fixtures={
    '/api/session':{initialized:true,authenticated:true},'/api/modules':{events:[],notices:[],errors:[],timeline:{}},
    '/api/status':{published_at:1690000000,summary:{mapped:1,healthy:true,blocked:0,waiting:0},admin:{},books:[],
      podcasts:{enabled:true,episodes:[]},schedule:{revision:1,values:{interval_seconds:60,podcast_start_hour:22,podcast_end_hour:2}}},
    '/api/events':{events:[]},'/api/connections':{profiles:[],schemas:{audiobookshelf:{fields},ntfy:{fields}},mapping_provider:'bookorbit',podcasts:{enabled:true}},
    '/api/folders':{access_roots:[],rows:[],kinds:[]},
    '/api/connections74/state':{profiles:[],edges:[],companions:[],conflicts:[{kind:'ntfy',message:'<img src=secret>'}]},
    '/api/connections74/inventory':{sources:[],total:1,checked:1700000000,candidates:[
      {label:'Audiobookshelf',kind:'audiobookshelf',origin:'Test',url:'http://abs:80',status:'new',actionable:true,aliases:[],alternatives:[],message:'Möglich'}]},
    '/api/connections74/profiles':{links:[],revision:'r1',sources:[
      {label:'Quelle',id:'s1',address:'http://sonarr:8989',targets:[{id:'queue',label:'Prüfung',fields:[{key:'name',label:'Name',required:true}]}]}]},
    '/api/connections74/link':{}
  };
  w.fetch=async(path,options)=>{
    if(path.startsWith('/api/connections74/')){
      if(options.method!=='POST'||options.headers['X-CSRF-Token']!=='fixture')errors.push('unsafe '+path);
      calls.push([path.split('/').at(-1),JSON.parse(options.body)]);
    }
    const value=fixtures[path];
    if(!value)errors.push(path);
    return {ok:true,status:200,json:async()=>value};
  };
  t.after(()=>{w.close();assert.deepEqual(errors,[]);});
  for(const s of d.querySelectorAll('script[src]')){
    new vm.Script(fs.readFileSync('admin_static'+s.getAttribute('src'),'utf8')).runInContext(dom.getInternalVMContext());
  }
  await tick();
  const click=async name=>{
    const button=[...root.querySelectorAll('button')].find(x=>x.textContent===name);
    assert.ok(button,name+' fehlt');button.click();await tick();
  };
  return {w,d,click,calls,root,fixtures};
}
test('Start liest nur lokale Quellen. Ein erkannter Dienst wird nur als Entwurf geöffnet.',async t=>{
  const {root,click,calls,d}=await start(t);
  assert.deepEqual(calls.map(x=>x[0]),['state','inventory','profiles']);
  assert.ok(root.textContent.includes('<img src=secret>'));
  assert.equal(root.querySelector('img'),null);
  await click('Erkennung');await click('Übernehmen · Audiobookshelf');
  assert.equal(d.querySelector('#connection-fields [data-key=url]').value,'http://abs:80');
  assert.equal(d.querySelector('#connection-dialog').open,true);
  assert.equal(calls.length,3);
});
test('Suchfilter, Netzwerkweg und Anmeldung führen in das richtige Formular.',async t=>{
  const {root,click,d,w,calls}=await start(t);
  await click('Programme');
  const term=root.querySelector('input[type=search]');term.value='Audiobookshelf';term.oninput();
  await click('Audiobookshelf');
  const mode=root.querySelector('.h74grid select');
  mode.value='docker';mode.onchange();
  const input=root.querySelector('input[type=url]');input.value='http://user:pass@abs';
  await click('Neues Dienstprofil');assert.equal(d.querySelector('#connection-dialog').open,false);
  input.value='http://abs:80';input.oninput();await click('Neues Dienstprofil');
  assert.equal(d.querySelector('#connection-fields [data-key=url]').value,'http://abs:80');
  assert.equal(calls.length,3);
  const kind=d.querySelector('#connection-kind');kind.value='ntfy';kind.dispatchEvent(new w.Event('change'));
  const login=d.querySelector('#ntfy-auth74');login.value='basic';login.onchange();
  assert.equal(d.querySelector('#ntfy-user74').required,true);
});
test('Kein Zugriff ohne Bestätigung. Zustimmung übermittelt genau eine Aufgabe und keine Anmeldedaten.',async t=>{
  const {root,click,d,calls}=await start(t);
  await click('Zugriffe');
  root.querySelector('input').value='Musik';
  await click('Freigabe prüfen');d.querySelector('#confirm-cancel').click();await tick();
  assert.equal(calls.length,3);
  await click('Freigabe prüfen');d.querySelector('#confirm-accept').click();await tick();
  assert.deepEqual(calls[3],['link',{source:'s1',target:'queue',fields:{name:'Musik'},revision:'r1',confirm:true}]);
  assert.equal(calls.filter(x=>x[0]==='link').length,1);
});
test('Eine ausstehende Abfrage darf nach Abmeldung keine Verbindungsdaten anzeigen.',async t=>{
  const {w,root,fixtures}=await start(t);
  let resolve;
  fixtures['/api/connections74/profiles']=new Promise(done=>{resolve=done;});
  const loading=w.BAhub74.reload();w.BAhub74.reset();resolve({sources:[],links:[]});await loading;
  assert.equal(root.textContent,'');
});

test('Auswahl eines Buchdiensts erreicht das Katalogformular ohne Direktzugriff.',async t=>{
  const {w,d,click,root}=await start(t);
  let jobs=[];
  w.BAopen=async page=>{
    assert.equal(page,'series22');
    await w.BAseries22(d.querySelector('#page-series22'),async action=>{
      jobs.push(action);
      return {config:{rules:[],sources:{}},summary:{},libraries:[],counts:{},progress:{},history:[],entries:[],total:0,
        catalog:{revision:1,services:[],events:[],config:{leader:'',targets:[],guards:{},interval:60,batch:25}}};
    });
  };
  await click('Programme');await click('Chaptarr');
  const mode=root.querySelector('.h74grid select');
  mode.value='lan';mode.onchange();
  root.querySelector('input[type=url]').value='http://chaptarr.lan:8090';await click('Einstellungen öffnen');
  const url=d.querySelector('#page-series22 input[type=url]');
  assert.equal(url.value,'http://chaptarr.lan:8090');
  assert.equal(url.closest('details').open,true);
  assert.equal(url.closest('details').querySelector('select').value,'chaptarr');
  assert.equal(w.BAhub74.wants('catalog'),false);assert.deepEqual(jobs,['status']);
});
test('KI-Verbindung verwendet ausgewählten Anbieter und URL, kein früheres Bearbeitungsprofil.',async t=>{
  const {w,d,click,root}=await start(t);
  let jobs=[];
  w.BAopen=async page=>{
    assert.equal(page,'ai22');
    await w.BAai22(d.querySelector('#page-ai22'),async action=>{
      jobs.push(action);
      return {profiles:{},presets:{Ollama:['ollama','http://ollama:11434',true],OpenAI:['openai','https://server.example',false]},
              tasks:{},mcp:{requests:[]},pending:0,areas:{}};
    });
  };
  await click('Programme');await click('OpenAI');
  const mode=root.querySelector('.h74grid select');
  mode.value='https';mode.onchange();
  root.querySelector('input[type=url]').value='https://ai.example/v1';await click('Einstellungen öffnen');
  const panel=d.querySelector('#page-ai22');
  assert.equal(panel.querySelector('select').value,'OpenAI');
  assert.ok([...panel.querySelectorAll('input')].some(n=>n.value==='https://ai.example/v1'));
  assert.equal(panel.querySelector('input[type=password]').value,'');
  assert.deepEqual(jobs,['state']);
});
