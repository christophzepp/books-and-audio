/* Offline DOM checks against the actual library entry point. */
'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const read = file => fs.readFileSync(path.join(__dirname, 'admin_static', file), 'utf8');
const base = '/api/book-sources30';
const names = ['listenarr','chaptarr','readarr','bookshelf','prowlarr','shelfmark','readmeabook','bookorbit'];

class Element {
  constructor(tag) {
    Object.assign(this,{tag, textContent:'', value:'', children:[], hidden:false, disabled:false});
  }
  append(...nodes) { this.children.push(...nodes); }
  set innerHTML(_) { throw Error('Unsafe HTML'); }
  replaceChildren(...nodes) { this.children=nodes; }
  setAttribute(k,v) { this[k]=v; }
  querySelectorAll(selector) {
    const tags=selector.split(',');
    return this.children.flatMap(n=>[...(tags.includes(n.tag)?[n]:[]), ...n.querySelectorAll(selector)]);
  }
  find(tag,text) {
    const el=this.querySelectorAll(tag).find(n=>n.textContent===text);
    assert.ok(el,tag+' '+text);
    return el;
  }
  field(label) { return this.find('label',label).children[0]; }
  reportValidity() {
    return this.querySelectorAll('input,select').every(el=>{
      if(!el.value && el.value!==0)return !el.required;
      if(el.pattern && !new RegExp('^(?:'+el.pattern+')$','v').test(el.value))return false;
      if(el.type==='number' && (+el.value<el.min || +el.value>el.max))return false;
      return true;
    });
  }
}
function initial() {
  const values=fn=>Object.fromEntries(names.map(k=>[k,fn(k)]));
  return {available:true,live_allowed:true,revision:82,
    profiles:values(k=>({enabled:k==='listenarr', live:false, language:'de',quality:'best', unabridged:true,
      audiobooks:true,dramas:true,approved_series:['Testreihe'],interval:300,cooldown_hours:24,
      category:k+'-tidarr',sab_category:k,tidarr_path:'/downloads',sab_enabled:k==='listenarr'})),
    credentials:values(k=>k==='listenarr'),endpoints:values(k=>({indexer:'http://internal/'+k,sab:'http://internal/sab/'+k}))};
}
const submit = el => el.onsubmit({preventDefault(){}});
async function mount({page='audiobooks', data=initial(), api, confirm=true}={}) {
  const calls=[], confirms=[];
  const hosts={'extra-books':new Element('div'),'extra-audiobooks':new Element('div')};
  const ctx=vm.createContext({
    window:{}, document:{createElement:t=>new Element(t)}, $:id=>hosts[id],
    state:{authenticated:true},confirmation:async (...args)=>{confirms.push(args);return confirm;},
    api:async (url,body)=>{
      calls.push([url,body===undefined?body:JSON.parse(JSON.stringify(body))]);
      return api?api(url,body):data;
    }
  });
  for (const script of ['bookgui30.js','modules22.js']) vm.runInContext(read(script),ctx);
  await ctx.window.BAopen(page);
  const panel=hosts['extra-'+page].querySelectorAll('details')[0];
  panel.find('summary','Quellen & Indexer');
  assert.equal(calls.length,0);
  panel.open=true;
  await panel.ontoggle();
  assert.deepEqual(calls,[[base,undefined]]);
  const [form,search]=panel.querySelectorAll('form');
  return {panel,calls,confirms,data,ctx,form,search};
}

test('Both library pages lazily expose all eight services, without leaking stored keys', async()=>{
  assert.match(read('index.html'),/src="\/bookgui30\.js" defer.*src="\/modules22\.js" defer/);
  for (const page of ['books','audiobooks']) {
    const {panel,calls}=await mount({page});
    const pick=panel.field('Buchdienst');
    assert.deepEqual(pick.children.map(n=>n.value),names);
    panel.find('code','http://internal/listenarr');
    panel.find('code','http://internal/sab/listenarr');
    const key=panel.field('API-Schlüssel für Listenarr');
    assert.ok(!key.value && !key.name && key.type==='password' && key.autocomplete==='new-password');
    assert.deepEqual(panel.field('Audioqualität').children.map(n=>n.value),['best','lossless']);
    pick.value='readmeabook';
    await pick.onchange();
    panel.find('code','http://internal/readmeabook');
    assert.equal(calls.length,1);
  }
});

test('Saves one profile only, preserving the stored secret with an empty password',async()=>{
  const {panel,calls,form,data}=await mount();
  form.field('Sprache (leer für alle)').value='EN';
  form.field('Freigegebene Hörspielreihen (eine pro Zeile, leer für alle)').value='  Erste \n\nZweite ';
  form.field('Suchergebnisse zwischenspeichern (Sekunden)').value='0';
  form.field('Wiederholungssperre (Stunden)').value='168';
  form.oninput();
  assert.equal(panel.find('button','Verbindung prüfen').disabled,true);
  assert.equal(panel.find('button','Treffer prüfen').disabled,true);
  await submit(form);
  assert.deepEqual(calls[1],[base+'/save',{revision:82,service:'listenarr',key:'',
    profile:{...data.profiles.listenarr,language:'en',approved_series:['Erste','Zweite'],interval:0,cooldown_hours:168}}]);
  panel.find('p','Profil für Listenarr gespeichert.');
});

test('BookOrbit receives a client base URL because BookOrbit appends /api itself',async()=>{
  const data=initial();
  data.endpoints.bookorbit.sab='http://internal/bookorbit/sab/api';
  const {panel,calls}=await mount({data});
  const pick=panel.field('Buchdienst');
  pick.value='bookorbit';
  await pick.onchange();
  panel.find('code','http://internal/bookorbit/sab');
  assert.ok(panel.querySelectorAll('li').some(row=>row.textContent.includes('„bookorbit-tidarr“')));
  assert.ok(panel.querySelectorAll('p').some(row=>row.textContent.includes('mehreren NZB-Clients nur die Vorschau')));
  assert.ok(panel.querySelectorAll('li').some(row=>row.textContent.includes('Client manuell auswählen')));
  assert.equal(calls.length,1);
});

test('A profile without credentials can be tested but enabling requires a valid key',async()=>{
  const data=initial();
  data.credentials.listenarr=false;
  data.profiles.listenarr.enabled=false;
  const {panel,calls,form}=await mount({api:url=>url.endsWith('test')?{ok:true,message:'Verfügbar'}:data});
  await panel.find('button','Verbindung prüfen').onclick();
  panel.find('p','Verfügbar');
  assert.deepEqual(calls[1],[base+'/test',{service:'listenarr',revision:82}]);
  form.field('Betrieb').value='preview';
  await submit(form);
  panel.find('p','Gib zum Aktivieren einen API-Schlüssel ein.');
  const key=form.field('API-Schlüssel für Listenarr');
  key.value='short';
  await submit(form);
  assert.equal(calls.length,2);
  key.value='new-test-key_123456789';
  await submit(form);
  assert.equal(calls[2][1].key,key.value);
  assert.equal(panel.field('API-Schlüssel für Listenarr').value,'');
});

test('Live changes need confirmation and cannot claim host approval',async()=>{
  const data=initial();
  data.live_allowed=false;
  data.profiles.listenarr.live=true;
  const {panel,calls,form,confirms}=await mount({data,confirm:false});
  panel.find('option','Listenarr · Livebetrieb vorgemerkt');
  form.field('Betrieb').value='off';
  await submit(form);
  assert.equal(confirms.length,1);
  assert.equal(calls.length,1);
});

test('Only valid absolute mapped paths, media and approved lists can be saved',async()=>{
  const {form,calls}=await mount();
  const path=form.field('Tidarr-Pfad im Buchdienst');
  for(const sample of ['/','relative','/downloads/..','/var//media','/path/']) {
    path.value=sample;
    await submit(form);
  }
  path.value='/downloads';
  const lines=form.querySelectorAll('textarea')[0];
  lines.value='X'.repeat(129);
  await submit(form);
  lines.value='Test\n'.repeat(129);
  await submit(form);
  lines.value='';
  const boxes=form.querySelectorAll('input').filter(el=>el.type==='checkbox');
  boxes[0].checked=boxes[1].checked=false;
  await submit(form);
  assert.equal(calls.length,1);
});

test('Search preview displays classifications as text, handles album links, never queues work',async()=>{
  const data=initial();
  const results=[{title:'<img src=x>',reason:'Sprache unklar',accepted:false},
    {title:'Reihe – Folge 003',artist:'Testsprecher',accepted:true}];
  const {search,calls}=await mount({api:url=>url.endsWith('search')?{results}:data});
  const q=search.querySelectorAll('input')[0];
  q.value='https://tidal.com/browse/album/1';
  await submit(search);
  assert.deepEqual(calls[1],[base+'/search',{service:'listenarr',revision:82,query:q.value}]);
  search.find('strong','<img src=x> ');
  search.find('div','Sprache unklar');
  search.find('span','Passend');
  search.find('span','Zur Prüfung');
  assert.equal(search.querySelectorAll('img,a').length,0);
  q.oninput();
  assert.equal(search.querySelectorAll('li').length,0);
  assert.equal(calls.length,2);
});

test('Dirty changes are not silently discarded and failed saves restore controls',async()=>{
  const data=initial();
  const {form,panel,calls,confirms}=await mount({confirm:false,api:url=>{
    if(url.endsWith('save'))throw Error('Profil wurde inzwischen geändert.');
    return data;
  }});
  form.oninput();
  const picker=panel.field('Buchdienst');
  picker.value='prowlarr';
  await picker.onchange();
  assert.equal(picker.value,'listenarr');
  await panel.find('button','Profile neu laden').onclick();
  assert.equal(calls.length,1);
  assert.equal(confirms.length,2);
  await submit(form);
  panel.find('p','Profil wurde inzwischen geändert.');
  assert.equal(form.find('button','Profil speichern').disabled,false);
  assert.equal(panel.find('button','Treffer prüfen').disabled,true);
});

test('No duplicate preview or late responses on navigation or logout',async()=>{
  const data=initial();
  for(const logout of [true,false]){
    let finish;
    const {ctx,calls,search}=await mount({api:url=>url===base?data:new Promise(resolve=>{finish=resolve;})});
    search.querySelectorAll('input')[0].value='Buch';
    const pending=submit(search);
    await submit(search);
    assert.equal(calls.length,2);
    if(logout) {
      ctx.state.authenticated=false;
      ctx.window.BAreset();
    } else await ctx.window.BAopen('books');
    finish({results:[{title:'Privat',accepted:true}]});
    await pending;
    assert.equal(ctx.$('extra-audiobooks').children.length,0);
    assert.equal(search.querySelectorAll('li').length,0);
  }
});
