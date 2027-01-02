'use strict';
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const test = require('node:test');
const {JSDOM} = require('jsdom');

function script(w,name) {
  w.eval(fs.readFileSync(path.join(__dirname,'admin_static',name+'.js'),'utf8'));
}
function make(t) {
  const dom=new JSDOM('<div id="minusabs74"></div><div id="podcast27"></div>',{runScripts:'outside-only'});
  t.after(()=>dom.window.close());
  const w=dom.window;
  w.state={page:'podcasts',authenticated:true};
  w.$=id=>w.document.getElementById(id);
  w.element=(tag,cls='',text='')=>Object.assign(w.document.createElement(tag),{className:cls,textContent:text});
  w.badge=(text,cls)=>w.element('span','badge '+cls,text);
  w.formatDate=t=>String(t);
  const root=w.$('minusabs74'), calls=[];
  const data={
    configured:true,dedicated:false,host:'https://minus.example',paused:false,revision:'basis',
    settings:{enabled:true,libraryId:'lib',folderId:'folder',syncSubscribed:true,syncYoutube:false,syncLocal:false,
      address:'local',maxEpisodesToKeep:10,updateMaxEpisodes:false,enforceEpisodeLimit:false,removeOnDelete:false,
      apiKeyConfigured:true,feedAuthEnabled:true},
    server:'http://abs',libraries:{lib:{name:'Podcasts',folders:['folder']}},
    status:{state:'idle',podcasts:20,episodes:36},
    report:{feeds:2,checked:1,overlap:1,missing:1,noPin:1,unlimited:1,unmatched:0,ambiguous:0,
      audio:1,duplicate:0,queued:0,unverified:0,
      rows:[{id:'one',revision:'feed',title:'Erstes Beispiel',kind:'subscribed',excluded:false,push:true,
        editable:true,auto:true,pin:false,overlap:true,limit:0,audio:1,ready:1,queued:0,unverified:0,duplicate:0,
        sample:[{title:'Erste Folge',state:'Audio im Katalog'}]},
        {id:'two',title:'Zweites Beispiel',kind:'local',problem:'Zuordnung fehlt.'}]}
  };
  w.api=async(url,payload)=>{
    const action=url.split('/').pop();
    calls.push({action,payload:structuredClone(payload)});
    if(action==='state')return {configured:true,host:'https://minus.example'};
    if(action==='refresh')return structuredClone(data);
    if(action==='test')return {tested:true};
    if(action==='preview')return {preview:{token:'one-use',lines:['Auswahl prüfen'],warnings:['Löschwirkung prüfen']}};
    if(action==='sync'||action==='apply')return {configured:true};
    throw new Error('unknown action');
  };
  const button=text=>{
    const action=[...root.querySelectorAll('button')].find(x=>x.textContent===text);
    assert.ok(action, text);
    return action;
  };
  const click=async text=>{
    const action=button(text);
    assert(!action.disabled);
    await action.onclick();
  };
  script(w,'minusabs74');
  return {w,root,calls,data,button,click};
}

test('Native Übergabe öffnet lokal und erfordert Freigabe mit Risikoquittung',async t=>{
  const {w,root,calls,button,click}=make(t);
  await w.initMinusAbs74(root);
  assert.deepEqual(calls.map(c=>c.action),['state']);
  await click('Downloads vergleichen');
  assert.match(root.textContent,/Doppelte Automatik/);
  assert.match(root.textContent,/Ein doppelter Download ist damit nicht belegt/);
  assert.match(root.textContent,/Erste Folge · Audio im Katalog/);
  assert.match(root.textContent,/Zuordnung fehlt/);
  const policy=[...root.querySelectorAll('select')].find(sel=>sel.options[0]?.value==='keep');
  policy.value='push';
  await click('Regeln für diesen Feed prüfen');
  assert.deepEqual(calls.at(-1),{action:'preview',payload:{
    proposal:{kind:'feed',id:'one',feedRevision:'feed',revision:'basis',mode:'push',limit:0}}});
  assert(button('Änderung freigeben').disabled);
  root.querySelector('.service26-approval input').click();
  await click('Änderung freigeben');
  assert.deepEqual(calls.slice(-2).map(c=>c.action),['apply','refresh']);
  const approval=calls.at(-2).payload;
  assert.equal(approval.token,'one-use');
  assert.equal(approval.confirm,true);
  assert.equal(approval.acceptRisk,true);
});

test('ABS-Abruf bleibt ohne MinusPod-Anmeldung lesbar und trennt Hinweise vom Nachweis',async t=>{
  const {w,root,click}=make(t);
  const requests=[];
  w.api=async(url,payload)=>{
    requests.push({url,payload:structuredClone(payload)});
    if(url.endsWith('/state'))return {configured:false};
    return {configured:false,absReport:{total:3,automatic:1,possible:1,duplicate:1,unknown:1,partial:1,
      rows:[{title:'Aktuell',auto:true,feed:true,possible:true,episodes:2,duplicate:0},
            {title:'Archiv',auto:false,feed:false,possible:false,episodes:1,duplicate:1},
            {title:'Unklar',auto:null,possible:false,duplicate:0,partial:true}]}};
  };
  await w.initMinusAbs74(root);
  await click('ABS-Autodownload prüfen');
  assert.match(root.textContent,/Teilprüfung/);
  assert.match(root.textContent,/keinen doppelten Download/);
  const list=root.querySelector('ul');
  assert.match(list.textContent,/Aktuell · ABS-Autodownload an · MinusPod-Feed/);
  assert.match(list.textContent,/Doppelabruf möglich/);
  assert.doesNotMatch(list.textContent,/Archiv|Unklar/);
  const filter=root.querySelector('select');
  filter.value='duplicate';
  filter.onchange();
  assert.match(list.textContent,/Archiv · ABS-Autodownload aus/);
  assert.doesNotMatch(list.textContent,/Doppelabruf möglich/);
  filter.value='partial';
  filter.onchange();
  assert.match(list.textContent,/Unklar · ABS-Autodownload ungeprüft/);
  assert.doesNotMatch(root.textContent,/Regeln für diesen Feed prüfen|Einmaligen Lauf prüfen/);
  assert.deepEqual(requests,[{url:'/api/minusabs74/state',payload:{}},
    {url:'/api/minusabs74/refresh',payload:{absOnly:true}}]);
});

test('Änderungen verwerfen Vorschau, Sync läuft nie beim Test oder Abbruch',async t=>{
  const {w,root,calls,click}=make(t);
  await w.initMinusAbs74(root);
  await click('Status abrufen');
  await click('Einstellungen prüfen');
  assert.equal(calls.at(-1).payload.proposal.settings.libraryId,'lib');
  const input=root.querySelector('input[type=number]');
  input.value='12';
  input.dispatchEvent(new w.Event('input',{bubbles:true}));
  assert(root.querySelector('.service26-approval').hidden);
  await click('Einmaligen Lauf prüfen');
  await click('Abbrechen');
  assert(!calls.some(c=>['sync','apply'].includes(c.action)));
  await click('Einmaligen Lauf prüfen');
  root.querySelector('.service26-approval input').click();
  await click('Lauf jetzt freigeben');
  assert.equal(calls.at(-2).action,'sync');
});

test('Logout entfernt sensible Eingaben und verwirft nachlaufende Antworten',async t=>{
  const {w,root,click}=make(t);
  await w.initMinusAbs74(root);
  await click('Status abrufen');
  const secret=root.querySelector('input[type=password]');
  secret.value='sensitive-value';
  let finish;
  w.api=()=>new Promise(resolve=>{finish=resolve;});
  const update=click('Downloads vergleichen');
  w.state.authenticated=false;
  await w.initMinusAbs74(null);
  assert.equal(root.children.length,0);
  assert(!secret.isConnected);
  finish({configured:true});
  await update;
  assert.equal(root.children.length,0);
});

test('Erreichbarkeit ist keine Anmeldung, Dienstfund wird nur im unkonfigurierten Formular angeboten',async t=>{
  const {w}=make(t), calls=[];
  w.api=async(url,payload)=>{
    calls.push(url);
    return {minuspod:{url:'https://old.example',configured:false,enabled:false,reachable74:true},
            rpodder:{url:'https://saved.example',configured:true,enabled:true,has_secret:true,healthy:true,authenticated74:true}};
  };
  w.BAhub74={take:(kind,form,provider)=>{
    assert(form.isConnected);
    assert.equal(kind,'companion');
    assert.equal(provider,'minuspod');
    return {url:'https://new.example'};
  }};
  script(w,'podcast27');
  await w.BApodcast27.open();
  const panel=w.$('podcast27');
  assert.match(panel.querySelector('.badge.warning').textContent,/Zugang fehlt/);
  const inputs=panel.querySelectorAll('input[name=url]');
  assert.equal(inputs[0].value,'https://new.example');
  assert.equal(inputs[1].value,'https://saved.example');
  assert.deepEqual(calls,['/api/podcast27/state']);
});
