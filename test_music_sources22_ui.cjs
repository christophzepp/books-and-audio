'use strict';
// Trusted UI operations are simulated locally. No network and no stored credentials.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
class Element {
  constructor(tag){this.tagName=tag;this.children=[];this.textContent='';}
  append(child){this.children.push(child);}
  replaceChildren(...children){this.children=children;}
  setAttribute(name,val){this[name]=val;}
  nodes(){return [this,...this.children.flatMap(n=>n.nodes())];}
}
const ui={window:{confirm:()=>false},document:{createElement:t=>new Element(t)}};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'admin_static/music_discovery.js'),'utf8'),ui);
const calls=[];
async function call(action,data){
  calls.push([action,data]);
  if(action==='list')return {sources:{lastfm:{title:'Last.fm'}}};
  if(action==='care_list')return {services:{sonarr:'Sonarr'},profiles:{sonarr:{revision:'1',days:7}},
      scopes:{},actions:{sonarr:{status:'Status',packages:'Pakete und Lücken'}}};
  if(action==='enrichment')return {config:{cover:false,lyrics:false,limit:10},last:{}};
  if(action==='smart_preview')return {titles:['Song'],key:'abc'};
  if(action==='metamix')return {rows:[{artist:'A',title:'<foo>',provider:'Discogs'}],notes:[]};
  if(action==='care_read')return {summary:'Ein Paket',tracks:[{title:'Title',ref:'x'}]};
  throw new Error('Unplanned call '+action);
}
(async()=>{
  const root=new Element('main');
  await ui.window.BAmusicDiscovery(root,call);
  assert.deepEqual(calls.map(c=>c[0]),['list','care_list']);
  const button=text=>root.nodes().find(n=>n.tagName==='button'&&n.textContent===text);
  const input=text=>root.nodes().find(n=>n.tagName==='label'&&n.textContent===text).children[0];
  await button('Einstellungen laden').onclick();
  input('Cover Art Archive').value='true';
  await button('Quellen speichern').onclick();
  await button('Dynamische Liste prüfen').onclick();
  await button('Regel in Plex speichern').onclick();
  await button('Kataloge vergleichen').onclick();
  assert.ok(root.nodes().some(n=>n.textContent==='<foo>'));
  const check=input('Prüfung');
  check.value='packages';check.onchange();
  await button('Prüfen').onclick();
  assert.ok(button('Ausgewählte Pakete vormerken'));
  assert.deepEqual(calls.map(c=>c[0]),['list','care_list','enrichment','smart_preview','metamix','care_read']);
  console.log('Musikquellen, Paketprüfung, MetaMix und abgebrochene Freigaben geprüft.');
})().catch(err=>{console.error(err);process.exitCode=1;});
