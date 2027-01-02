'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
class Element {
  constructor(tag){this.tagName=tag;this.children=[];this.textContent='';}
  append(child){this.children.push(child);}
  replaceChildren(...children){this.children=children;}
  setAttribute(name,val){this[name]=val;}
  nodes(){return [this,...this.children.flatMap(n=>n.nodes())];}
}
const ui={window:{},document:{createElement:t=>new Element(t)},confirm:()=>false};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'admin_static/music22.js'),'utf8'),ui);
const calls=[];
let trial={profile:'profile-a',available:true,armed:false,state:'off',reason:'Test ausstehend'};
let monitor={revision:'v1',inbox:'/ssd_downloads',profiles:[
  {name:'Alt',kind:'folder',folder:'/ssd_downloads/Alt',enabled:true,auto:false,
   interval:3600,minimum_age:300,waiting:2,verified:3,held:4,count:9,at:1767000000,
   error:'Hinweis <img>',reason:'Ordner geprüft',trial:'Test läuft'}]};
async function call(action,data){
  calls.push([action,data]);
  if(action==='monitor45_status')return monitor;
  if(action==='monitor45_save'){
    monitor={inbox:monitor.inbox,revision:'v2',profiles:data.profiles};
    return monitor;
  }
  if(action==='first_trial45'){
    trial={...trial,armed:data.enabled,available:!data.enabled,state:data.enabled?'armed':'off'};
    return call('status');
  }
  if(action==='status')return {
    wav53:{active:true,command:638,formats:['mp3','flac','wav']},
    first_trial45:trial,
    batch43:{options:{collections:true,variations:true,fingerprints:true,repairs:true},
      report:{at:1767000000,verified:7,ai:{held:1,suggestions:1,assessed:3,
        examples:[{artist:'A',album:'B',release:4321}]}}},
    config:{enabled:true,formats:['mp3','flac']},page:1,history:[],total:1,orphan40:{at:1767000000,folders:27,verified:3},
    jobs:[{id:'one',title:'<img onerror=alert()>',status:'ready',download:'abc',reason:'OK'}]};
  if(action==='history')return {row:{warnings:[]},plan:{artist:'One',album:'Song',mbid:'abc',incoming:[],issues:[],tracks:[],actions:[]}};
  if(action==='profiles')return {profiles:[]};
  if(action==='batch_list')return {inputs:{Takeout:{kind:'takeout',folder:'/ssd_downloads/Takeout',enabled:true}},batch:[]};
  if(action==='metadata_list')return {entries:[{id:'xx',name:'test.flac',status:'inspected',editable:true}]};
  if(action==='metadata_inspect')return {proof:{tags:{artist:'Artist',title:'Test'}},beets:{version:'Beets',description:'Track'}};
  if(action==='metadata_candidates')return {title:'Album',release:'release',entries:[{disc:1,position:1,title:'Track',score:85,track:1}]};
  if(action==='batch_preview')return {revision:'r',changes:[{name:'first',after:{title:'Track'},before:{title:'Test'}}]};
  throw new Error('Unplanned call '+action);
}
(async()=>{
  const root=new Element('main');
  await ui.window.BAmusic22(root,call);
  assert.deepEqual(calls.map(c=>c[0]),['status']);
  assert.ok(root.nodes().some(n=>n.textContent.includes('Lidarr-Auftrag 638')&&n.textContent.includes('MP3, FLAC, WAV')));
  assert.ok(root.nodes().some(n=>n.textContent==='3 am Ziel bestätigte Titel'));
  const button=text=>root.nodes().find(n=>n.tagName==='button'&&n.textContent===text);
  assert.ok(root.nodes().some(n=>n.textContent.includes('<img onerror=alert()>')));
  assert.equal(button('Testimport und Automatik freigeben'),undefined);
  assert.ok(button('Importoptionen speichern'));
  assert.ok(root.nodes().some(n=>n.textContent.includes('Lidarr-Ausgabe 4321')));
  assert.ok(root.nodes().some(n=>n.textContent.includes('7 Titel am Ziel bestätigt')));
  await button('Nachweise anzeigen').onclick();
  await button('Testimport und Automatik freigeben').onclick();
  assert.deepEqual(calls.map(c=>c[0]),['status','history']);
  await button('Eingänge und Aufträge anzeigen').onclick();
  assert.ok(button('Dateien vormerken'));
  await button('Arbeitskopien anzeigen').onclick();
  await button('Ton und Metadaten prüfen').onclick();
  await button('Kandidaten vergleichen').onclick();
  await button('Metadaten vergleichen').onclick();
  await button('Korrekturen vormerken').onclick();
  assert.equal(calls.at(-1)[0],'batch_preview');
  assert.ok(root.nodes().some(n=>n.textContent.includes('Test → Track')));
  const field=(title,index=0)=>root.nodes().filter(n=>n.tagName==='label'&&n.textContent===title)[index].children[0];
  const wire=x=>JSON.parse(JSON.stringify(x));
  await button('Automatischen Testimport vormerken').onclick();
  assert.equal(calls.at(-1)[0],'batch_preview');
  ui.confirm=()=>true;
  await button('Automatischen Testimport vormerken').onclick();
  assert.deepEqual(wire(calls.at(-2)),['first_trial45',{profile:'profile-a',enabled:true}]);
  await button('Vormerkung aufheben').onclick();
  assert.deepEqual(wire(calls.at(-2)),['first_trial45',{profile:'profile-a',enabled:false}]);
  await button('Ordnerwächter laden').onclick();
  assert.equal(calls.at(-1)[0],'monitor45_status');
  assert.ok(root.nodes().some(n=>n.textContent.includes('3 bestätigt · 4 zurückgestellt')));
  assert.ok(root.nodes().some(n=>n.textContent==='Test läuft'));
  assert.ok(root.nodes().some(n=>n.textContent==='Hinweis <img>'));
  await button('Wächter hinzufügen').onclick();
  field('Kanalname',1).value='SAB';
  const sab=field('Eingangsart',1);
  sab.value='sab';sab.onchange();
  assert.equal(field('Absoluter Ordner im Downloadpfad',1).disabled,true);
  assert.equal(field('Absoluter Ordner im Downloadpfad',1).value,monitor.inbox);
  field('Wächter aktiv',1).checked=true;
  field('Eindeutige Lücken automatisch importieren',1).checked=true;
  ui.confirm=()=>false;
  await button('Wächter entfernen').onclick();
  await button('Ordnerwächter speichern').onclick();
  assert.equal(calls.at(-1)[0],'monitor45_status');
  ui.confirm=()=>true;
  field('Prüfintervall in Sekunden').value=299;
  await button('Ordnerwächter speichern').onclick();
  assert.equal(calls.at(-1)[0],'monitor45_status');
  field('Prüfintervall in Sekunden').value=300;
  field('Kanalname').value='Musik';
  field('Eingangsart').value='tidarr';
  field('Eingangsart').onchange();
  await button('Ordnerwächter speichern').onclick();
  const expectedSab={name:'SAB',kind:'sab',folder:'/ssd_downloads',interval:3600,minimum_age:120,enabled:true,auto:true};
  assert.deepEqual(wire(calls.at(-1)),['monitor45_save',{revision:'v1',confirmed:true,profiles:[
    {name:'Musik',kind:'tidarr',folder:'/ssd_downloads/Alt',interval:300,minimum_age:300,enabled:true,auto:false},
    expectedSab]}]);
  await button('Wächter entfernen').onclick();
  await button('Ordnerwächter speichern').onclick();
  assert.deepEqual(wire(calls.at(-1)),['monitor45_save',{revision:'v2',confirmed:true,profiles:[expectedSab]}]);
  // A central problem can point at an order on a different results page.
  ui.window.BAfocusMusic70='outside';
  let outcome='waiting';
  const actions=[];
  await ui.window.BAmusic22(root,async(action,data)=>{
    actions.push([action,data]);
    if(action==='status')return call('status');
    if(action==='resolution_preview')return {title:'Album',status:'unbekannt',outcome,tracks:[],events:0,revision:'r70'};
    if(action==='resolution')return {outcome};
    throw Error('Unexpected '+action);
  });
  assert.equal(ui.window.BAfocusMusic70,undefined);
  assert.deepEqual(actions.map(a=>a[0]),['status']);
  const compare='Auftrag und Ziel erneut vergleichen',accept='Import mit vollständigen Belegen bestätigen';
  await button(compare).onclick();
  assert.deepEqual(wire(actions.at(-1)),['resolution_preview',{id:'outside',observe70:true}]);
  assert.equal(button(accept),undefined);
  outcome='verified';
  await button(compare).onclick();
  ui.confirm=()=>false;
  await button(accept).onclick();
  assert.equal(actions.length,3);
  ui.confirm=()=>true;
  await button(accept).onclick();
  assert.deepEqual(wire(actions.at(-2)),['resolution',{id:'outside',revision:'r70',confirm:true}]);
  assert.deepEqual(actions.map(a=>a[0]),['status','resolution_preview','resolution_preview','resolution','status']);
  ui.window.BAfocusMusic70='one';
  const checks=[];
  await ui.window.BAmusic22(root,async(action,data)=>{
    checks.push([action,data]);
    if(action==='status'){
      const d=await call('status');
      d.jobs[0].status='verified';
      d.jobs[0].missing_index71=true;
      return d;
    }
    if(action==='resolution_preview')return {title:'Album',status:'completed',outcome:'verified',
        reindex71:true,time71:'partial',tracks:[],events:1,revision:'r71'};
    throw Error('Unexpected '+action);
  });
  assert.equal(root.nodes().filter(n=>n.tagName==='button'&&n.textContent===compare).length,1);
  await button(compare).onclick();
  assert.ok(root.nodes().some(n=>n.textContent.includes('Zeitstempel unvollständig')));
  assert.ok(button('Ton prüfen und Medienindex ergänzen'));
  assert.equal(button(accept),undefined);
  assert.deepEqual(wire(checks.at(-1)),['resolution_preview',{id:'one',observe70:true}]);
  for(const [initial,detail] of [['index_missing','index_missing'],['','index_conflict'],['','']]){
    await ui.window.BAmusic22(root,async(action,data)=>{
      if(action==='status'){
        const d=await call('status');
        Object.assign(d.jobs[0],{status:'verified',index_issue72:initial,missing_index71:!!initial});
        return d;
      }
      if(action==='history')return {row:{warnings:[]},status:'verified',expires:1,index_issue72:detail};
      throw Error('Unexpected '+action);
    });
    await button('Nachweise anzeigen').onclick();
    assert.equal(!!button('Abgelaufene Arbeitskopien entfernen'),!detail);
    assert.equal(!!button(compare),!!detail);
  }
  for(const stale of [false,true]){
    const trace=[];
    await ui.window.BAmusic22(root,async(action,data)=>{
      trace.push([action,data]);
      if(action==='status'){
        const d=await call(action);
        Object.assign(d.jobs[0],{status:'verified',superseded73:29});
        return d;
      }
      if(action==='metadata_list')return {entries:[
        {id:'xx',name:'test.wav',status:'inspected',editable:true,protected_trash73:true}]};
      if(action==='metadata_suggest')return {reason:'Erkannt',recognition52:{artist:2,identity:{artist:'Band'},
        choices:[{id:'4',album_id:3,title:'Blue',album:'Chords',disc:1,number:'4',status:'Ähnlicher Titel'},
          {id:'5',album_id:3,title:'Green',album:'Chords',disc:1,number:'5',existing:true},
          {id:'6',album_id:3,title:'Live',album:'Chords',disc:1,number:'6',conflict:true}]}};
      if(action==='metadata_candidates'&&data.artist===2)return {title:'Chords',release:'other',
        entries:stale?[]:[{disc:1,position:4,title:'Blue',score:85,track:4}]};
      return call(action,data);
    });
    assert.ok(root.nodes().some(n=>n.textContent.includes('Wiederaufnahme abgelöst · Lidarr #29')));
    await button('Arbeitskopien anzeigen').onclick();
    assert.equal(button('Arbeitskopie entfernen'),undefined);
    assert.equal(button('In den Papierkorb'),undefined);
    await button('Ton und Metadaten prüfen').onclick();
    await button('Kandidaten vergleichen').onclick();
    await button('KI · Aufnahme mit Kandidaten vergleichen').onclick();
    const open='Ziel zur Prüfung öffnen';
    assert.equal(root.nodes().filter(n=>n.tagName==='button'&&n.textContent===open).length,1);
    assert.ok(root.nodes().some(n=>n.textContent.includes('Band · Künstler #2 · Chords (#3) · 1.4 · Blue · Lidarr #4')));
    await button(open).onclick();
    assert.deepEqual(wire(trace.at(-1)),['metadata_candidates',{id:'xx',artist:2,album:3}]);
    assert.equal(root.nodes().some(n=>n.open&&n.children[0]?.textContent.includes('1.4 · Blue')),!stale);
    assert.equal(root.nodes().some(n=>n.textContent.includes('nicht mehr in dieser Ausgabe')),stale);
    assert.equal(trace.some(([op])=>op==='metadata_preview'||op==='metadata_submit'),false);
  }
  console.log('Musikansicht, Zielprüfung und abgebrochene Freigabe ohne erneuten Import geprüft');
})().catch(err=>{console.error(err);process.exitCode=1;});
