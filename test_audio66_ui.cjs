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
const ui={window:{confirm:()=>false},document:{createElement:t=>new Element(t)}};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'admin_static/audio66.js'),'utf8'),ui);
const calls=[];
async function call(action,data){
  calls.push([action,data]);
  return {ticket:'server',ready:action==='audio66_preview'?1:0,applied:action==='audio66_apply',
    tracks:[{title:'<img>',artist:'Name',duration:5000,file:'id',match:{},label:'bereit'}]};
}
(async()=>{
  const root=new Element('div');
  ui.window.BAaudio66Job(root,call,{id:'job'});
  const press=text=>root.nodes().find(n=>n.tagName==='button'&&n.textContent.includes(text)).onclick();
  assert.equal(calls.length,0);
  await press('analysieren');
  assert.equal(calls[0][0],'audio66_preview');
  await press('übernehmen');
  assert.equal(calls.length,1);
  ui.window.confirm=()=>true;
  await press('übernehmen');
  assert.equal(calls[1][0],'audio66_apply');
  assert.equal(calls[1][1].ticket,'server');
  assert.equal(calls[1][1].id,'job');
  assert.equal(calls[1][1].confirmed,true);
  assert(!root.nodes().some(n=>n.tagName==='button'&&n.textContent.includes('übernehmen')));
})().catch(err=>{console.error(err);process.exitCode=1;});
