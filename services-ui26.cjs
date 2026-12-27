/* NODE_PATH must include jsdom, as for the other full interface checks. No external requests. */
'use strict';
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const test=require('node:test');
const {JSDOM}=require('jsdom');
const wait=()=>new Promise(r=>setTimeout(r,20));
const html=fs.readFileSync('admin_static/index.html','utf8');
async function page(t,hash,handle) {
  const dom=new JSDOM(html,{url:'http://localhost:8790/#'+hash,runScripts:'outside-only'});
  const w=dom.window,d=w.document;
  t.after(()=>dom.window.close());
  w.scrollTo=w.HTMLElement.prototype.scrollIntoView=()=>{};
  w.setInterval=()=>{};
  w.confirm=()=>true;
  w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
  w.HTMLDialogElement.prototype.close=function(){this.open=false;this.dispatchEvent(new w.Event('close'));};
  d.cookie='sync_admin_csrf=fixture';
  const base={
    '/api/session':{initialized:true,authenticated:true},
    '/api/status':{published_at:1690000000,summary:{mapped:1,healthy:true,blocked:0,waiting:0},admin:{},paused:false,
      books:[],podcasts:{enabled:true,episodes:[]},schedule:{revision:1,values:{interval_seconds:60,podcast_start_hour:22,podcast_end_hour:2}}},
    '/api/connections':{profiles:[],mapping_provider:'bookorbit',podcasts:{enabled:true}},
    '/api/modules':{events:[],notices:[],errors:[],timeline:{}},
    '/api/events':{events:[]},
    '/api/folders':{access_roots:[],rows:[],kinds:[]},
    '/api/podcast-delivery/open?offset=0':{state:'ok',rows:[],total:0},
    '/api/dav26/status':{available:false,accounts:[],pairs:[],history:[],last:null,job:null,running:false},
  };
  const writes=[],errors=[];
  w.addEventListener('error',e=>errors.push(e.message));
  w.fetch=async (path,options)=>{
    if(path.startsWith('/api/') && path.includes('26/')) {
      if(options.method!=='POST'||options.headers['X-CSRF-Token']!=='fixture')errors.push('unsafe request '+path);
      if(!path.endsWith('/status')&&!path.endsWith('/state'))writes.push([path,JSON.parse(options.body)]);
    }
    const result=base[path]||await handle(path,options);
    if(!result)errors.push('unexpected API '+path);
    return {ok:!!result,status:result?200:400,json:async()=>result||{error:'Fehler'}};
  };
  for(const script of d.querySelectorAll('script[src]')){
    const name='admin_static'+script.getAttribute('src');
    new vm.Script(fs.readFileSync(name,'utf8'),{filename:name}).runInContext(dom.getInternalVMContext());
  }
  await wait();
  t.after(()=>assert.deepEqual(errors,[]));
  const root=d.getElementById('page-'+hash);
  assert(!root.hidden);
  function button(label) {
    const node=[...root.querySelectorAll('button')].find(x=>x.textContent===label);
    assert(node,label+' in '+root.textContent.slice(0,320));
    return node;
  }
  return {d,root,button,writes,w};
}

test('Tracking übernimmt nur eine sichtbare, bestätigte Vorschau und startet erst dann',async t=>{
  const data={available:true,ready:true,running:false,enabled:false,mode:'native-state',initial:false,
    acknowledged:1800000000,baseline:1799913600,last_poll:1800000001,pending_actions:3,blocked:1,outstanding_events:7,
    endpoint:'http://books-audio-tracking:8791'};
  const {root,button,writes}=await page(t,'deliveries',url=>{
    if(url.endsWith('/status'))return data;
    if(url.endsWith('/preview'))return {...data,token:'one-use-secret'};
    if(url.endsWith('/enable'))return {...data,enabled:true,running:true};
  });
  assert.equal(writes.length,0);
  assert(!root.textContent.includes('one-use-secret'));
  button('Übernahme prüfen').click();await wait();
  assert(button('Stand übernehmen und starten').disabled);
  root.querySelector('#tracking26 input').click();
  assert(!root.textContent.includes('one-use-secret'));
  button('Stand übernehmen und starten').click();await wait();
  assert.deepEqual(writes,[['/api/tracking26/preview',{}],['/api/tracking26/enable',{confirm:true,token:'one-use-secret'}]]);
  assert(button('Tracking anhalten'));
});

test('Übernahme der Aufgaben startet manuell und verlangt zuerst die Prüfung',async t=>{
  const data={ready:true,revision:'r1',enabled:false,interval:300,automatic:false,legacyAutomatic:true};
  const {d,root,button,writes}=await page(t,'cardcal26',url=>{
    if(url.endsWith('/state'))return data;
    if(url.endsWith('/settings'))return {...data,revision:'r2',enabled:true};
    if(url.endsWith('/check'))return {...data,revision:'r3',enabled:true,checked:true,last:{at:1800000000,status:'ok',action:'check',
        counts:{hub_tasks:17},issues:[{code:'<img src=x>',peer:'test',fields:[]}]}};
    if(url.endsWith('/once'))return {...data,revision:'r4',enabled:true,queued:true};
  });
  assert(!root.textContent.includes('Jetzt abgleichen'));
  assert(button('Für Prüfung aktivieren').disabled);
  assert(root.querySelector('#cardcal26 input[type=checkbox]').disabled);
  root.querySelector('#cardcal26 input[type=checkbox]:not([disabled])').click();
  button('Für Prüfung aktivieren').click();await wait();
  assert.deepEqual(writes[0],['/api/cardcal26/settings',{revision:'r1',enabled:true,automatic:false,interval:300,confirm:true,exclusive:true,backup:true}]);
  button('Ohne Übertragung prüfen').click();await wait();
  assert.deepEqual(writes[1],['/api/cardcal26/check',{revision:'r2',confirm:true}]);
  assert(!root.querySelector('#cardcal26 img'));
  assert(root.textContent.includes('17'));
  button('Jetzt abgleichen').click();await wait();
  assert.equal(writes.length,2);
  d.getElementById('confirm-accept').click();await wait();
  assert.deepEqual(writes[2],['/api/cardcal26/once',{revision:'r3',confirm:true}]);
});

test('LiveTV lädt beim Seitenaufruf nur Status und zeigt die Senderliste',async t=>{
  const {root,writes}=await page(t,'livetv26',url=>url==='/api/livetv26/status'?{
    hostEnabled:true,ready:true,enabled:false,approved:false,revision:0,cache:30,timeout:12,stale:300,
    rows:[{name:'Lokaler Testkanal',slug:'local',expected_height:720,channel_number:1,epg_id:'x'}],count:1
  }:null);
  assert.equal(writes.length,0);
  assert(root.textContent.includes('Lokaler Testkanal'),root.textContent);
  assert(!root.querySelector('img,iframe,video,audio'));
});

test('Nach verlassenem Tab bleibt eine verspätete Tracking-Antwort wirkungslos',async t=>{
  let resolve;
  const delayed=new Promise(r=>{resolve=r;});
  const {d,root,writes}=await page(t,'deliveries',()=>delayed);
  d.querySelector('[data-page=books]').click();
  resolve({enabled:true,available:true,reason:'privater Hinweis'});await wait();
  assert(!root.textContent.includes('privater Hinweis'));
  assert.equal(writes.length,0);
});

test('Keine automatische Wiederholung bei ungewissem Übertragungsstand',async t=>{
  const {button,root,writes}=await page(t,'cardcal26',url=>{
    if(url.endsWith('/state'))return {enabled:true,checked:true,ready:true,revision:'rev',interval:300};
    if(url.endsWith('/check'))throw new Error('test network error');
  });
  button('Ohne Übertragung prüfen').click();await wait();
  assert.equal(writes.length,1);
  assert(root.textContent.includes('Vor einer Wiederholung'));
  button('Status aktualisieren').click();await wait();
  assert.equal(writes.length,1);
});

test('Löschfreigabe erfordert sichtbare, passende Aufgaben und die genaue Bestätigung',async t=>{
  const data={ready:true,revision:'r1',enabled:true,checked:true,interval:300,detailsAvailable:true,
    deleteReady:true,deleteCount:1,detailsViewed:true,detailsUntil:Math.floor(Date.now()/1000)+300};
  const item={kind:'deletion',title:'Privat <img src=x>',list:'Projekt',targets:['nextcloud','opentodo'],fields:[]};
  const {root,button,writes,d}=await page(t,'cardcal26',url=>{
    if(url.endsWith('/state'))return data;
    if(url.endsWith('/details'))return {revision:'r1',items:[item]};
    if(url.endsWith('/settings'))return {...data,revision:'r2',deletions:true};
  });
  assert(!root.textContent.includes(item.title));
  assert(!root.textContent.includes('LÖSCHUNGEN ABGLEICHEN'));
  button('Betroffene Aufgaben anzeigen').click();await wait();
  assert.deepEqual(writes[0],['/api/cardcal26/details',{revision:'r1',confirm:true}]);
  assert(!root.querySelector('#cardcal26 img'));
  assert(root.textContent.includes(item.title));
  assert(root.textContent.includes('Löschen in Nextcloud, OpenTodo'));
  assert(root.textContent.includes('LÖSCHUNGEN ABGLEICHEN'));
  const phrase=root.querySelector('#cardcal26 details input');
  root.querySelectorAll('#cardcal26 input[type=checkbox]')[1].click();
  phrase.value='Ja';
  button('Zeitplan speichern').click();await wait();
  assert(!phrase.checkValidity());
  assert.equal(writes.length,1);
  phrase.value='LÖSCHUNGEN ABGLEICHEN';
  button('Zeitplan speichern').click();await wait();
  assert.equal(writes.length,1);
  d.getElementById('confirm-accept').click();await wait();
  assert.equal(writes.length,2);
  assert.deepEqual(writes[1],['/api/cardcal26/settings',{revision:'r1',enabled:true,automatic:false,interval:300,
    confirm:true,exclusive:true,backup:true,deletions:true,deleteLimit:1,deletePhrase:phrase.value}]);
  assert(!root.textContent.includes(item.title));
});
test('Konflikte werden bei Ablauf auch bei Verbindungsverlust ausgeblendet',async t=>{
  const data={ready:true,revision:'r2',enabled:true,checked:false,detailsAvailable:true,
    deleteReady:false,conflicts:1,detailsUntil:Math.floor(Date.now()/1000)+600};
  const item={kind:'conflict',title:'Privat',list:'Liste',targets:['nextcloud','vikunja'],fields:['due']};
  let expired,offline=false;
  const {w,root,button,writes}=await page(t,'cardcal26',url=>{
    if(offline) throw new Error('test network error');
    if(url.endsWith('/state'))return data;
    if(url.endsWith('/details'))return {revision:'r2',items:[item]};
  });
  const timer=w.setTimeout.bind(w);
  w.setTimeout=(f,delay,...args)=>delay>500000 && delay<=600000?(expired=f,1):timer(f,delay,...args);
  button('Betroffene Aufgaben anzeigen').click();await wait();
  assert(root.textContent.includes('Konflikt zwischen Nextcloud, Vikunja'));
  assert(root.textContent.includes('Fälligkeit'));
  assert(!root.textContent.includes('LÖSCHUNGEN ABGLEICHEN'));
  offline=true;
  expired();await wait();
  assert(!root.textContent.includes('Privat'));
  assert.equal(writes.length,1);
});
