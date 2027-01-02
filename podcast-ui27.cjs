'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm');
const {JSDOM}=require('jsdom');
const wait=()=>new Promise(resolve=>setImmediate(resolve));
const initial={
  minuspod:{url:'https://minus.test',proxy_base:'https://feeds.test',has_secret:true,configured:true,
    interval:900,enabled:true,last:1700000000,stats:{feeds:51,matched:27,approved:20,conflicts:1}},
  rpodder:{url:'https://rp.test',username:'Gisela',has_secret:true,configured:true,interval:600,
    enabled:true,last:1700000010,stats:{devices:2,subscriptions:41,matched:25,changes:9,identified:8,cursor:1700000000}}
};
async function page(t,respond=()=>initial) {
  const dom=new JSDOM(fs.readFileSync('admin_static/index.html','utf8'),
    {url:'http://localhost:8790/#podcasts',runScripts:'outside-only'});
  const w=dom.window,d=w.document;
  const calls=[],errors=[];
  t.after(()=>{w.close();assert.deepEqual(errors,[]);});
  w.scrollTo=w.HTMLElement.prototype.scrollIntoView=w.setInterval=()=>{};
  w.addEventListener('error',e=>errors.push(e.message));
  w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
  w.HTMLDialogElement.prototype.close=function(){this.open=false;this.dispatchEvent(new w.Event('close'));};
  d.cookie='sync_admin_csrf=fixture';
  const fixtures={
    '/api/connections74/state':{profiles:[],edges:[],conflicts:[],companions:[]},
    '/api/connections74/inventory':{sources:[],candidates:[],total:0},
    '/api/connections74/profiles':{links:[],sources:[]},
    '/api/minusabs74/state':{configured:false,paused:false,dedicated:false},
    '/api/session':{initialized:true,authenticated:true},'/api/modules':{events:[],notices:[],errors:[],timeline:{}},
    '/api/status':{published_at:1690000000,summary:{mapped:1,healthy:true,blocked:0,waiting:0},admin:{},books:[],
      podcasts:{enabled:true,episodes:[]},schedule:{revision:1,values:{interval_seconds:60,podcast_start_hour:22,podcast_end_hour:2}}},
    '/api/events':{events:[]},'/api/connections':{profiles:[],mapping_provider:'bookorbit',podcasts:{enabled:true}},
    '/api/folders':{access_roots:[],rows:[],kinds:[]}
  };
  w.fetch=async(path,options)=>{
    let data=fixtures[path];
    if(path.startsWith('/api/podcast27/')) {
      if(options.method!=='POST'||options.headers['X-CSRF-Token']!=='fixture') errors.push('unsafe '+path);
      const call=[path.split('/').at(-1),JSON.parse(options.body)];
      calls.push(call);
      data=await respond(...call);
    } else if(!data) errors.push('unexpected API '+path);
    return {ok:!data.error,status:data.error?409:200,json:async()=>data};
  };
  for(const script of d.querySelectorAll('script[src]')){
    const name='admin_static'+script.getAttribute('src');
    new vm.Script(fs.readFileSync(name,'utf8'),{filename:name}).runInContext(dom.getInternalVMContext());
  }
  await wait();
  const root=d.getElementById('podcast27');
  const change=(card,key,value)=>{
    const node=card.querySelector('[name="'+key+'"]');
    node.value=value;
    node.dispatchEvent(new w.Event('input',{bubbles:true}));
  };
  return {d,root,change,calls,minus:root.querySelector('[aria-label=MinusPod]'),rp:root.querySelector('[aria-label=rPodder]')};
}
function button(parent,text) {
  const result=[...parent.querySelectorAll('button')].find(x=>x.textContent.startsWith(text));
  assert.ok(result,text+' fehlt');
  return result;
}

test('Status wird ohne Zugangsdaten geladen. Eine einzelne Prüfung lässt andere Entwürfe erhalten.',async t=>{
  const {calls,minus,rp,change}=await page(t);
  assert.deepEqual(calls,[['state',{}]]);
  assert.match(minus.textContent,/51/);
  assert.match(rp.textContent,/Zugeordnet8/);
  assert.equal(minus.querySelector('input[type=password]').value,'');
  rp.querySelector('details').open=true;
  change(rp,'username','Neues Konto');
  button(minus,'Jetzt prüfen').click();
  await wait();
  assert.deepEqual(calls[1],['refresh',{provider:'minuspod'}]);
  assert.equal(rp.querySelector('[name=username]').value,'Neues Konto');
});

test('Verbindungstest speichert nichts. Ein leerer Zugang bei gleicher Adresse behält das Geheimnis.',async t=>{
  const {calls,minus,change}=await page(t,op=>op==='test'?{...initial,minuspod:{...initial.minuspod,tested:true}}:initial);
  minus.querySelector('details').open=true;
  change(minus,'interval','299');
  button(minus,'Verbindung testen').click();
  assert.equal(calls.length,1);
  change(minus,'interval','1200');
  button(minus,'Verbindung testen').click();
  await wait();
  const body={provider:'minuspod',url:'https://minus.test',secret:'',proxy_base:'https://feeds.test',interval:1200};
  assert.deepEqual(calls.slice(1),[['test',body]]);
  assert.match(minus.textContent,/Verbindung bestätigt/);
  button(minus,'Prüfen und speichern').click();
  await wait();
  assert.deepEqual(calls[2],['save',body]);
  assert.ok(!minus.querySelector('details').open);
});

test('Für neue Zielkonten und Server ist ein neuer Zugang nötig. Fehlversuche behalten die Eingaben.',async t=>{
  const {calls,rp,change,minus}=await page(t,op=>op==='save'?{error:'Anmeldung fehlgeschlagen'}:initial);
  rp.querySelector('details').open=true;
  change(rp,'username','Neu');
  assert.ok(rp.querySelector('[name=secret]').required);
  button(rp,'Prüfen und speichern').click();
  assert.equal(calls.length,1);
  change(minus,'proxy_base','https://feeds.other.test');
  assert.ok(minus.querySelector('[name=secret]').required);
  change(minus,'proxy_base',initial.minuspod.proxy_base);
  change(minus,'url','https://other.test');
  assert.ok(minus.querySelector('[name=secret]').required);
  change(rp,'secret','temporary-fixture');
  button(rp,'Prüfen und speichern').click();
  await wait();
  assert.deepEqual(calls[1],['save',{provider:'rpodder',url:'https://rp.test',username:'Neu',secret:'temporary-fixture',interval:600,bidirectional:false}]);
  assert.match(rp.textContent,/Anmeldung fehlgeschlagen/);
  assert.ok(!rp.textContent.includes('temporary-fixture'));
  assert.ok(rp.querySelector('details').open);
  assert.equal(rp.querySelector('[name=username]').value,'Neu');
});

test('Nur ausgewählte Feeds erhalten nach Vorschau und Bestätigung eine Freigabe.',async t=>{
  const preview={candidates:[{id:'one',title:'Titel <img src=x>',host:'one.test'},{id:'two',title:'Zwei',host:'two.test'}],
    conflicts:[{title:'Drei',reason:'Konflikt'}],token:'approval-proof'};
  const {calls,minus,d}=await page(t,op=>op==='preview'?{...initial,minuspod:{...initial.minuspod,preview}}:initial);
  button(minus,'Feeds zuordnen').click();
  await wait();
  assert.deepEqual(calls[1],['preview',{provider:'minuspod'}]);
  assert.ok(!minus.querySelector('img'));
  assert.ok(!minus.outerHTML.includes('approval-proof'));
  assert.match(minus.textContent,/Konflikt/);
  const apply=button(minus,'Auswahl freigeben');
  assert.ok(apply.disabled);
  const choices=minus.querySelectorAll('input[type=checkbox]');
  assert.equal(choices.length,3);
  choices[0].click();
  choices[1].click();
  assert.ok(choices[0].indeterminate);
  apply.click();
  assert.equal(calls.length,2);
  d.getElementById('confirm-accept').click();
  await wait();
  assert.deepEqual(calls[2],['approve',{provider:'minuspod',token:'approval-proof',ids:['two'],confirm:true}]);
  apply.click();
  assert.equal(calls.length,3);
  assert.ok(!minus.textContent.includes('one.test'));
});

test('Deaktivieren erfordert eine Bestätigung und betrifft nur die gewählte Verbindung.',async t=>{
  const {calls,rp,d,minus}=await page(t,op=>op==='disable'?{...initial,rpodder:{...initial.rpodder,enabled:false}}:initial);
  button(rp,'Deaktivieren').click();
  d.getElementById('confirm-cancel').click();
  await wait();
  assert.equal(calls.length,1);
  button(rp,'Deaktivieren').click();
  d.getElementById('confirm-accept').click();
  await wait();
  assert.deepEqual(calls[1],['disable',{provider:'rpodder',confirm:true}]);
  assert.ok(button(rp,'Prüfen und aktivieren'));
  assert.ok(button(minus,'Feeds zuordnen'));
});

test('Der Seitenwechsel verwirft den Zugang und verspätete Antworten.',async t=>{
  let resolve;
  const pending=new Promise(r=>{resolve=r;});
  const {calls,root,d,minus,rp,change}=await page(t,op=>op==='refresh'?pending:initial);
  change(rp,'secret','test-only');
  button(minus,'Jetzt prüfen').click();
  d.querySelector('[data-page=connections]').click();
  resolve(initial);
  await wait();
  assert.equal(root.childElementCount,0);
  button(d.getElementById('page-connections'),'MinusPod und rPodder').click();
  await wait();
  assert.deepEqual(calls.at(-1),['state',{}]);
  assert.equal(root.querySelector('[aria-label=rPodder] [name=secret]').value,'');
});

test('Gesundheitsprüfung bei vorgegebener Adresse braucht keinen Zugang und aktiviert keinen Dienst.',async t=>{
  const {calls,minus,rp}=await page(t,op=>({
    minuspod:{configured:false,url:'https://minus.test',checked:1700000000,healthy:op==='refresh'},
    rpodder:{configured:false,url:'',healthy:null}
  }));
  assert.ok(!rp.querySelector('[name=bidirectional]').checked);
  assert.ok(!minus.textContent.includes('Feeds zuordnen'));
  button(minus,'Erreichbarkeit prüfen').click();
  await wait();
  assert.deepEqual(calls.slice(1),[['refresh',{provider:'minuspod'}]]);
  assert.match(minus.textContent,/Erreichbar · Zugang fehlt/);
  assert.equal(minus.querySelector('[name=url]').value,'https://minus.test');
  assert.ok(minus.querySelector('[name=secret]').required);
  assert.equal(minus.querySelector('[name=interval]').value,'900');
});

test('Schreibabgleich nach beidseitiger Freigabe mit getrennter Anzeige beider Richtungen.',async t=>{
  const {calls,rp,d}=await page(t,op=>({...initial,rpodder:{
    ...initial.rpodder,tested:op==='test',bidirectional:op==='save'||op==='refresh',differences:[],
    stats:{sent:17,received:12,identified:0,conflicts:0}
  }}));
  assert.match(rp.textContent,/Wartet auf eine neue/);
  assert.doesNotMatch(rp.textContent,/Keine Abweichungen/);
  assert.match(rp.textContent,/Nur lesen/);
  rp.querySelector('form').parentNode.open=true;
  rp.querySelector('[name=bidirectional]').click();
  button(rp,'Verbindung testen').click();
  await wait();
  assert.equal(calls[1][1].bidirectional,true);
  assert.match(rp.textContent,/Nur lesen/);
  button(rp,'Prüfen und speichern').click();
  assert.match(d.getElementById('confirm-description').textContent,/anderen verbundenen Apps/);
  assert.match(d.getElementById('confirm-description').textContent,/neuen Ausgangsstand/);
  assert.match(d.getElementById('confirm-description').textContent,/Änderungen aus der Pause werden nicht übertragen/);
  d.getElementById('confirm-cancel').click();
  await wait();
  assert.equal(calls.length,2);
  button(rp,'Prüfen und speichern').click();
  d.getElementById('confirm-accept').click();
  await wait();
  assert.deepEqual(calls[2],['save',{provider:'rpodder',url:'https://rp.test',username:'Gisela',secret:'',interval:600,bidirectional:true}]);
  assert.match(rp.textContent,/Beidseitig/);
  assert.match(rp.textContent,/PinePods → rPodder17/);
  assert.match(rp.textContent,/rPodder → PinePods12/);
  assert.ok(rp.querySelector('[name=bidirectional]').checked);
  assert.match(rp.textContent,/Gerät „books-audio“/);
  button(rp,'Abgleich vormerken').click();
  await wait();
  assert.deepEqual(calls[3],['refresh',{provider:'rpodder'}]);
  assert.match(rp.textContent,/Abgleich für den nächsten Durchlauf vorgemerkt/);
});

test('Abweichungen zeigen beide Stände sicher ohne automatische Übertragung.',async t=>{
  const {rp,calls}=await page(t,op=>({...initial,rpodder:{
    ...initial.rpodder,differences:op==='refresh'?[]:[{title:'Test<script>',local:'Gehört',remote:'Angefangen'}]
  }}));
  assert.ok(!rp.querySelector('script'));
  assert.match(rp.textContent,/Books & Audio · Gehört/);
  assert.match(rp.textContent,/rPodder · Angefangen/);
  button(rp,'Prüfung vormerken').click();
  await wait();
  assert.match(rp.textContent,/Prüfung für den nächsten Durchlauf vorgemerkt/);
  assert.match(rp.textContent,/Keine Abweichungen/);
  assert.deepEqual(calls,[['state',{}],['refresh',{provider:'rpodder'}]]);
});
