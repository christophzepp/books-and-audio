'use strict';
const assert=require('node:assert/strict');
const test=require('node:test');
const fs=require('node:fs');
const vm=require('node:vm');

class Element {
  constructor(tag){this.tagName=tag;this.children=[];this.textContent='';this.value=tag==='select'?'0':'';}
  append(child){child.parent=this;this.children.push(child);}
  replaceChildren(...children){this.children=children;}
  remove(){if(this.parent)this.parent.children=this.parent.children.filter(c=>c!==this);}
  contains(child){return this.nodes().includes(child);}
  setAttribute(name,val){this[name]=val;}
  nodes(){return [this,...this.children.flatMap(n=>n.nodes())];}
}
async function fixture() {
  const calls=[],root=new Element('main');
  const context={window:{},document:{createElement:t=>new Element(t)},confirm:()=>false};
  vm.runInNewContext(fs.readFileSync(__dirname+'/admin_static/imports23.js','utf8'),context);
  const settings={revision:'original',labels:{singles:'Single'},keys:{singles:'SINGLES_EXTRA_WORDS'},
    policy:{ACTIVE_FILTERS:[],SINGLES_MAX_TRACKS:2,SINGLES_EXTRA_WORDS:[],exceptions:{singles:[]}},
    options:{media:['CD'],countries:['DE'],interval:0,similarity:82,confidence:85,cooldown:720,match_percent:90,review_interval:900,daily:10}};
  const choice={id:'5',title:'Song',score:100,album:'Album',album_id:4};
  async function call(action,data) {
    calls.push({action,data});
    if(action==='imports.clients')return {suggestions:[{name:'Audio',kind:'nzbget',url:'https://local',category:'audio',revision:'fixed'}]};
    if(action==='imports.add_client')return {ok:true};
    if(action==='imports.inventory')return {summary:'Geprüft',items:[{label:'Video',count:1}],warnings:[]};
    if(action==='imports.settings'||action==='imports.configure')return settings;
    if(action==='imports.shares'||action==='imports.share_settings')return {ready:true,revision:'r1',delay:900,state:'disabled'};
    if(action==='imports.queue')return {history:[],searches:[],counts:{'Import blockiert':1},
      rows:[{job:'myjob',title:'<img onerror=alert()>',client:'SAB',status:'Import blockiert'}]};
    if(action==='imports.sources')return {entries:[{id:'one',name:'Titel.flac'}],jobs:[{id:'two',files:['Test.flac'],artist:2}]};
    if(action==='imports.resolve')return {title:'Song',choices:[choice]};
    if(action==='imports.mapper.rescans')return {rows:[{state:'waiting',folder:'/a',revision:'r0',count:1}]};
    if(action==='imports.mapper.scan_cancel')return {rows:[]};
    if(action==='imports.mapper.preview')return {count:1,items:[]};
    if(action==='imports.mapper.scan'||action==='imports.mapper.resume')return {total:1,page:1,counts:{pending:1},revision:'frozen',
      rows:[{folder:'/music/song',state:'pending',count:1}]};
    if(action==='imports.gaps.start')return {total:1,page:1,start:1,finished:2,cached:0,tracks:1,artists:1,
      completed:1,errors:[],items:[{key:'verified',artist_id:3,track_id:4,album:'Album',title:'Song',choices:[choice]}]};
    if(action==='imports.gaps.ai')return {recommended:'5',confidence:.99,reason:'Nur Bericht'};
    if(action==='metadata_preview')return {album:'Album',artist:'Musiker',actions:[{tags:{title:'Song'}}],revision:'checked'};
    throw new Error('Ungeplanter Aufruf '+action);
  }
  await context.window.BAimports23(root,call);
  assert.deepEqual(calls,[]);
  function click(text) {
    const button=root.nodes().find(c=>c.tagName==='button'&&c.textContent===text);
    assert.ok(button,text);
    return button.onclick();
  }
  const input=text=>root.nodes().find(c=>c.tagName==='label'&&c.textContent.startsWith(text)).children[0];
  const includes=text=>root.nodes().some(n=>String(n.textContent).includes(text));
  return {click,input,includes,context,calls,root};
}

test('Importregeln verwenden aktuelle Revision und erfordern eine extra KI-Freigabe', async()=>{
  const {click,input,context,calls}=await fixture();
  await click('Regeln laden');
  input('Single zurückhalten').checked=true;
  input('Zusätzliche Begriffe').value='Extended, Maxi';
  input('KI für blockierte').checked=true;
  await click('Regeln speichern');
  assert.equal(calls.length,1);
  context.confirm=()=>true;
  await click('Regeln speichern');
  assert.equal(calls.at(-1).action,'imports.configure');
  assert.equal(calls.at(-1).data.revision,'original');
  assert.equal(calls.at(-1).data.policy.SINGLES_EXTRA_WORDS.join('/'),'Extended/Maxi');
  assert.equal(calls.at(-1).data.confirm,true);
});

test('Ersetzen einer Beets-Arbeitskopie benötigt eigene Bestätigung', async()=>{
  const {click,input,context,calls}=await fixture();
  await click('Regeln laden');
  input('Doppelte Ausgaben im Beets-Abgleich').value='2';
  await click('Regeln speichern');
  assert.equal(calls.length,1);
  context.confirm=message=>message.includes('temporären Beets-Abgleich');
  await click('Regeln speichern');
  assert.equal(calls.at(-1).action,'imports.configure');
  assert.equal(calls.at(-1).data.options.duplicate_action,'remove');
  assert.equal(calls.at(-1).data.remove_confirm,true);
});

test('Mapper übermittelt erst nach expliziter Freigabe und bleibt an den Ordnerstand gebunden', async()=>{
  const {click,input,calls,context}=await fixture();
  await click('Vorschau erstellen');
  assert.equal(calls[0].data.disk,false);
  input('Nach der Tonprüfung').checked=true;
  input('Fehlende Genres').checked=true;
  await click('Nächsten Stapel vormerken');
  assert.equal(calls.length,1);
  let prompts=0;context.confirm=()=>++prompts===1;
  await click('Nächsten Stapel vormerken');
  assert.equal(prompts,2);
  assert.equal(calls.length,1);
  context.confirm=()=>true;
  await click('Nächsten Stapel vormerken');
  assert.equal(calls.at(-1).data.lastfm,true);
  assert.equal(calls.at(-1).data.external,true);
  assert.equal(calls.at(-1).data.revision,'frozen');
});

test('Arbeitskopien, Queue und KI-Einschätzung ohne versehentliche Übernahme',async()=>{
  const {click,input,includes,calls,root}=await fixture();
  await click('Gespeicherten Stand anzeigen');
  assert.ok(includes('<img onerror=alert()>'));
  assert.ok(!root.nodes().some(n=>n.tagName==='img'));
  await click('Neu vergleichen');
  await click('KI-Vergleich anfordern');
  assert.ok(includes('Nur Bericht'));
  assert.equal(calls.at(-1).data.key,'verified');
  await click('Arbeitskopien und Importfehler laden');
  input('Künstlernummer').value=2;
  await click('Mit Diskografie vergleichen');
  assert.equal(calls.at(-1).data.ai,false);
  await click('Import prüfen');
  await click('Import freigeben');
  await click('Beets-Vorschau');
  assert.equal(calls.at(-1).action,'metadata_preview');
  const entry=input('Eingang');
  entry.value='1';entry.onchange();
  assert.equal(input('Künstlernummer').disabled,true);
  await click('Einzeldatei zur Korrektur vormerken');
  assert.equal(calls.at(-1).action,'metadata_preview');
});


test('Client aus Lidarr ergänzt neue Profile erst nach Bestätigung und entfernt den Schlüssel aus dem Formular',async()=>{
  const {click,input,context,calls,includes}=await fixture();
  await click('Verbindungen aus Lidarr lesen');
  const key=input('Passwort oder API-Schlüssel');
  key.value='temporary';
  await click('Als neues Clientprofil speichern');
  assert.equal(calls.length,1);
  context.confirm=()=>true;
  await click('Als neues Clientprofil speichern');
  assert.equal(calls.at(-1).action,'imports.add_client');
  assert.equal(calls.at(-1).data.revision,'fixed');
  assert.equal(key.value,'');
  assert.ok(includes('Gespeichert'));
});

test('Ordnerdiagnose und Abbruch der Nachprüfung verwenden nur aktuelle IDs',async()=>{
  const {click,context,calls,includes}=await fixture();
  await click('Gespeicherten Stand anzeigen');
  await click('Downloadordner prüfen');
  assert.equal(calls.at(-1).data.job,'myjob');
  assert.ok(includes('Video'));
  await click('Nachprüfungen nach dem Import');
  await click('Nachprüfung abbrechen');
  assert.equal(calls.at(-1).action,'imports.mapper.rescans');
  context.confirm=()=>true;
  await click('Nachprüfung abbrechen');
  assert.equal(calls.at(-1).data.revision,'r0');
  assert.equal(calls.at(-1).action,'imports.mapper.scan_cancel');
});


test('slskd liest alle Freigaben nur nach eigener Bestätigung neu ein',async()=>{
  const {click,input,context,calls}=await fixture();
  await click('slskd-Status laden');
  input('Nur nach bestätigten Importen').checked=true;
  input('Wartezeit nach dem letzten Import').value=300;
  await click('slskd-Regel speichern');
  assert.equal(calls.length,1);
  context.confirm=()=>true;
  await click('slskd-Regel speichern');
  assert.equal(calls.at(-1).action,'imports.share_settings');
  assert.equal(calls.at(-1).data.revision,'r1');
  assert.equal(calls.at(-1).data.confirm,true);
  assert.equal(calls.at(-1).data.delay,300);
});
