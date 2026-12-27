'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const test=require('node:test');
class Node {
  constructor(tag){this.tagName=tag;this.children=[];this.value=tag==='select'?'0':'';this.textContent='';}
  append(child){this.children.push(child);child.parent=this;}
  replaceChildren(...children){this.children=children;}
  remove(){if(this.parent)this.parent.children=this.parent.children.filter(c=>c!==this);}
  setAttribute(name,val){this[name]=val;}
  nodes(){return [this,...this.children.flatMap(n=>n.nodes())];}
  get valueAsNumber(){return Number(this.value);}
}


async function setup(){
  const calls=[],root=new Node('main');
  const config={interval:0,dry:true,scope:'queue',workers:2,watch:['/in/one'],clients:{},links:{},auto:[],limit:20,beets_write:false};
  const data={config,revision:'abc',choices:{scope:['both','queue']},actions:['stage','queue'],counts:{'Import blockiert':2},history:[],backups:[],
    limits:{workers:[1,8]},profiles:[],running:{},trash:[],inbox:'/in'};
  const context={window:{},document:{createElement:t=>new Node(t)},confirm:()=>false};
  for(const name of ['imports25','imports23'])vm.runInNewContext(fs.readFileSync(__dirname+'/admin_static/'+name+'.js','utf8'),context);
  await context.window.BAimports23(root,async (action,p)=>{
    calls.push({action,p});
    if(action==='imports.care.status')return data;
    if(action==='imports.care.results')return {total:1,counts:{Offen:1},rows:[{kind:'Import',title:'<script>bad()</script>',ref:'abc',tools:['history'],proof:'Offen'}]};
    if(action==='imports.care.mapper.archive')return {folder:'private',logs:['beets.log']};
    if(action==='imports.care.pipeline.preview')return {inputs:[],changes:[],mapper_enabled:p.mapper,token:'ok'};
    if(action==='imports.care.pipeline.start')return {started:true};
    if(action==='imports.care.preview')return {approved:true,token:'token',until:42,rows:[{key:'entry',title:'<script>bad()</script>',action:'stage',path:'/in/one'}]};
    if(action==='imports.care.apply')return {started:1};
    if(action==='imports.care.save')return data;
    if(action==='imports.care.mapper.status')return {available:true,defaults:{write:false,cover:false},revision:'v',rows:[]};
    if(action==='imports.care.mapper.resume')return {active:true};
    throw Error('unexpected '+action);
  });
  assert.equal(calls.length,0);
  const click=async text=>{
    const button=root.nodes().find(n=>n.tagName==='button'&&n.textContent===text);
    assert.ok(button,text);
    await button.onclick();
    assert.deepEqual(root.nodes().filter(n=>n.className==='notice error').map(n=>n.textContent),[]);
  };
  const input=text=>root.nodes().find(n=>n.tagName==='label'&&n.textContent.startsWith(text)).children[0];
  return {calls,root,context,input,click};
}
test('Kein Zugriff beim Öffnen, Vorschau und Auswahl haben getrennte Freigaben',async()=>{
  const {calls,root,context,input,click}=await setup();
  await click('Pflege öffnen oder aktualisieren');
  assert.equal(calls.length,1);
  input('Nur diesen Titel').value='Sample';
  await click('Vorschau erstellen');
  assert.equal(calls[1].p.target,'Sample');
  assert.equal(root.nodes().filter(n=>n.tagName==='script').length,0);
  input('Übergabe ·').checked=true;input('Übergabe ·').onchange();
  await click('Auswahl vormerken');
  assert.equal(calls.length,2);
  context.confirm=()=>true;
  await click('Auswahl vormerken');
  assert.equal(calls[2].p.token,'token');
  assert.equal(calls[2].p.keys[0],'entry');
});
test('Laufregeln behalten den Umfang und werden mit aktueller Revision bestätigt',async()=>{
  const {calls,context,input,click}=await setup();
  await click('Pflege öffnen oder aktualisieren');
  input('Parallele Ordnerprüfungen').value='4';
  await click('Pflegeprofil speichern');
  assert.equal(calls.length,1);
  context.confirm=()=>true;
  await click('Pflegeprofil speichern');
  const {p}=calls[1];assert.equal(p.config.workers,4);assert.equal(p.config.scope,'queue');
  assert.equal(p.revision,'abc');assert.equal(p.auto_confirm,false);
});
test('Bibliotheksschreiben verlangt eine zweite ausdrückliche Bestätigung',async()=>{
  const {calls,context,input,click}=await setup();
  await click('Stapel öffnen oder aktualisieren');
  input('Tags in Bibliothek').checked=true;
  let n=0;
  context.confirm=()=>++n===1;
  await click('Offene Ordner abarbeiten');
  assert.equal(calls.length,1);
  context.confirm=()=>true;
  await click('Offene Ordner abarbeiten');
  assert.equal(calls[1].p.write_confirm,true);
  assert.equal(calls[1].p.revision,'v');
});

test('Beets als Schreiber für Albumtags ist optional und wird mit dem Profil gespeichert',async()=>{
  const {calls,context,input,click}=await setup();
  await click('Pflege öffnen oder aktualisieren');
  const writer=input('Bestätigte Albumtags mit Beets');
  assert.equal(writer.checked,false);
  writer.checked=true;
  await click('Pflegeprofil speichern');
  assert.equal(calls.length,1);
  context.confirm=()=>true;
  await click('Pflegeprofil speichern');
  assert.equal(calls[1].p.config.beets_write,true);
});
test('Freigabe für Ablage und lokale Ergebnisse getrennt',async()=>{
  const {calls,root,context,click}=await setup();
  await click('Berichte und Prüfungen laden');
  assert.equal(calls[0].action,'imports.care.results');
  assert.equal(root.nodes().filter(n=>n.tagName==='script').length,0);
  await click('Stapel öffnen oder aktualisieren');
  await click('Textprotokolle auf der NVMe ablegen');
  assert.equal(calls.length,2);
  context.confirm=()=>true;
  await click('Textprotokolle auf der NVMe ablegen');
  assert.equal(calls[2].p.confirm,true);
});
test('Gesamtlauf mit externer Beets-Freigabe',async()=>{
  const {calls,context,click,input}=await setup();
  input('Beets-Bestandsprüfung').checked=true;
  await click('Gesamtlauf simulieren');
  let times=0;
  context.confirm=()=>++times===1;
  await click('Geprüften Gesamtlauf vormerken');
  assert.equal(calls.length,1);
  context.confirm=()=>true;
  await click('Geprüften Gesamtlauf vormerken');
  assert.equal(calls[1].p.external,true);
  assert.equal(calls[1].p.token,'ok');
});
