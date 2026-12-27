/* Offline contract test. No browser, real configuration, network or media needed. */
'use strict';
const assert = require('node:assert/strict');
class Element {
  constructor(tag, text='') {
    Object.assign(this,{tag, textContent:text, children:[], dataset:{}});
  }
  append(...c){ this.children.push(...c); }
  prepend(...c){ this.children.unshift(...c); }
  replaceChildren(...c){ this.children=c; }
  setAttribute(k,v){ this[k]=v; }
  removeAttribute(k){ delete this[k]; }
  reportValidity(){return true;}
  querySelector(q){return this.querySelectorAll(q)[0];}
  querySelectorAll(q){
    return this.children.flatMap(e=>[...(q.split(',').includes(e.tag)?[e]:[]),...e.querySelectorAll(q)]);
  }
}
const root=new Element('main');
global.document={
  createElement:tag=>new Element(tag),
  createTextNode:text=>new Element('text',text),
  getElementById:name=>name==='livetv26'?root:null,
};
global.window={};
global.badge=value=>new Element('span',value);
global.confirmation=async()=>true;
const calls=[];
const data={
  ready:true, enabled:false, approved:false, hostEnabled:true,
  rows:[{name:'Probe',slug:'test',epg_id:'test',expected_height:1080,channel_number:1,selected:true}],
  revision:0, cache:30, stale:300, timeout:12, count:1
};
global.api=async(path,payload)=>{
  const action=path.split('/').pop();
  calls.push(action);
  assert.equal(path,'/api/livetv26/'+action);
  if(action==='preview')return {...data,ticket:'probe'};
  if(action==='apply'){
    assert.deepEqual(payload,{ticket:'probe',revision:0,enabled:true,selected:['test'],cache:30,stale:300,timeout:12});
    return {...data,enabled:true,approved:true,online:true,revision:1,playlist:'internal'};
  }
  if(action==='check'){
    assert.deepEqual(payload,{revision:1,slug:'test'});
    return {width:1920,height:1080,matches:true};
  }
  if(action==='disable') assert.deepEqual(payload,{revision:1});
  return data;
};
require('./admin_static/livetv26.js');
const click=label=>{
  const btn=root.querySelectorAll('button').find(e=>e.textContent===label);
  assert(btn && !btn.disabled,label);
  return btn.onclick();
};

(async()=>{
  await window.BAlivetv26.open();
  assert.equal(root.querySelectorAll('img').length,0);
  await click('Senderliste prüfen');
  root.querySelectorAll('input').find(e=>e.type==='checkbox').checked=true;
  await click('Auswahl freigeben und übernehmen');
  await click('HD-Quelle testen');
  assert(root.querySelectorAll('span').some(e=>e.textContent.includes('1920 × 1080')));
  await click('Jetzt pausieren');
  assert.deepEqual(calls,['status','preview','apply','check','disable']);
  let finish;
  global.api=()=>new Promise(resolve=>{finish=resolve;});
  const pending=window.BAlivetv26.open();
  window.BAlivetv26.reset();
  finish(data);
  await pending;
  assert.equal(root.children.length,0);
})().catch(err=>{console.error(err);process.exitCode=1;});
