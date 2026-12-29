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
async function call(action,data){
  calls.push([action,data]);
  if(action==='status')return {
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
  console.log('Musikansicht und abgebrochene Freigabe ohne Schreibzugriff geprüft');
})().catch(err=>{console.error(err);process.exitCode=1;});
