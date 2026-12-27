'use strict';
const assert=require('node:assert/strict');
const test=require('node:test');
const fs=require('node:fs');
const vm=require('node:vm');

class Element {
  constructor(tag){this.tagName=tag;this.children=[];this.style={};}
  append(child){this.children.push(child);}
  replaceChildren(...children){this.children=children;}
  setAttribute(name,val){this[name]=val;}
  nodes(){return [this,...this.children.flatMap(n=>n.nodes())];}
}
test('Importarr übergibt die Ausgabe ohne erneute KI-Anfrage und wartet auf die Bestätigung pro Datei', async()=>{
  const host=new Element('main'),calls=[];
  const context={window:{},document:{createElement:t=>new Element(t)},confirm:()=>false};
  vm.runInNewContext(fs.readFileSync(__dirname+'/admin_static/helpers23.js','utf8'),context);
  async function call(a,p){
    calls.push({a,p});
    if(a==='helpers.state')return {jobs:[{id:'one',title:'Künstler',checkable:true}],settings:{},history:[]};
    if(a==='helpers.agent'&&p.ai)return {classification:'mapping',count:1,reason:'x',proposal:{tracks:1,edition:9,ticket:'oneUse'}};
    if(a==='helpers.agent'&&p.handoff==='tracks')return {tracks:[{id:7,title:'Wahl',number:'1',disc:1}],files:['a.flac'],artist:'Musiker',album:'Album',edition:9};
    if(a==='helpers.agent'&&p.handoff==='preview')return {body:{ids:['copy'],artist:2,album:4,edition:9,track:7},preview:{revision:'current',changes:[{name:'a.flac',before:{},after:{album:'Album'}}]}};
    if(a==='imports.stage'||a==='batch_apply')return {added:1};
    throw new Error('Ungeplanter Aufruf '+a);
  }
  await context.window.BAhelpers23(host,call);
  const select=name=>host.nodes().find(n=>n.tagName==='label'&&n.textContent===name).children[0];
  const click=name=>host.nodes().find(n=>n.tagName==='button'&&n.textContent===name).onclick();
  select('Download').value='one';
  await click('Mit KI vergleichen');
  await click('Empfehlung zur Titelprüfung übernehmen');
  assert.equal(calls.at(-1).p.ticket,'oneUse');
  select('Datei im Download').value='0';
  await click('Arbeitskopie vormerken');
  await click('Metadaten vergleichen');
  assert.equal(calls.length,3);
  context.confirm=()=>true;
  await click('Arbeitskopie vormerken');
  assert.equal(calls.at(-1).a,'imports.stage');
  select('Freie Titelposition').value='7';
  await click('Metadaten vergleichen');
  assert.equal(calls.at(-1).p.track,7);
  context.confirm=()=>false;
  await click('Korrektur vormerken');
  assert.equal(calls.length,5);
  context.confirm=()=>true;
  await click('Korrektur vormerken');
  assert.equal(calls.at(-1).a,'batch_apply');
  assert.equal(calls.at(-1).p.revision,'current');
  assert.equal(calls.at(-1).p.edition,9);
  assert.equal(calls.filter(c=>c.p.ai).length,1);
});

test('Importarr übermittelt eine Sperre nur für den gewählten Download nach Einzelbestätigung', async()=>{
  const host=new Element('main'),calls=[];
  const context={window:{},document:{createElement:t=>new Element(t)},confirm:()=>false};
  vm.runInNewContext(fs.readFileSync(__dirname+'/admin_static/helpers23.js','utf8'),context);
  async function call(a,p){
    calls.push({a,p});
    if(a==='helpers.state')return {jobs:[{id:'one',title:'Künstler',checkable:true}],settings:{},history:[]};
    if(a==='helpers.agent'&&p.ai)return {classification:'mapping',count:1,reason:'x',removal:{ticket:'scoped',artist:'Musiker',album:'Album',title:'Titel',indexer:'Quelle'}};
    if(a==='helpers.agent'&&p.handoff==='remove_release')return {blocked:92};
    throw new Error('Ungeplanter Aufruf '+a);
  }
  await context.window.BAhelpers23(host,call);
  const job=host.nodes().find(n=>n.tagName==='label'&&n.textContent==='Download').children[0];
  const button=name=>host.nodes().find(n=>n.tagName==='button'&&n.textContent===name);
  job.value='one';
  await button('Mit KI vergleichen').onclick();
  const action='Veröffentlichung sperren und aus der Liste entfernen';
  await button(action).onclick();
  assert.equal(calls.length,2);
  job.value='another';
  context.confirm=()=>true;
  await button(action).onclick();
  assert.equal(calls.length,2);
  job.value='one';
  await button(action).onclick();
  assert.equal(calls.length,3);
  assert.equal(calls.at(-1).p.ticket,'scoped');
  assert.equal(calls.at(-1).p.confirm,true);
  assert.equal(calls.at(-1).p.handoff,'remove_release');
  assert.equal(button(action),undefined);
});
