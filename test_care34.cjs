const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

test('One outstanding preview, newest selection wins and scrub warning is visible',async()=>{
  let timer;
  const calls=[], controls=new Map(), descriptions=[], responses=[];
  const helpers={
    panel:()=>({open:true}),
    div:()=>({setAttribute(){},replaceChildren(){}}),
    button:(_,name,press)=>controls.set(name,press),
    field:(_,name,value='')=>{
      const control={value};controls.set(name,control);return control;
    },
    choose:(_,name,options)=>helpers.field(_,name,Object.keys(options)[0]),
    info:(_,message)=>descriptions.push(message),el:()=>{},
  };
  const api=async(op,p)=>{
    if(op==='inline32')return {revision:'r',fields:['title'],targets:['title'],presets:{},
      methods:['strip'],functions:['sorted']};
    assert.equal(op,'preview32');
    calls.push(p);
    return new Promise(resolve=>responses.push(resolve));
  };
  const context={window:{},setTimeout:f=>{timer=f;},clearTimeout:()=>{timer=null;},confirm:()=>true};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,'admin_static/beets31.js'),'utf8'),context);
  let selected=['one'];
  const form=context.window.BAbeets32Inline({},api,()=>selected,()=>({scrub:true}),()=>({}),helpers);
  await controls.get('Vorlagen und Felder öffnen')();
  controls.get('Ausdruck hinzufügen')();
  const first=timer();
  selected=['two'];
  form.schedule();await timer();
  selected=['three'];
  form.schedule();await timer();
  assert.equal(calls.length,1);
  responses.shift()({changed:1,rows:[{name:'first',diff:{title:['a','stale']}}]});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(calls.length,2);
  assert.equal(calls[1].ids[0],'three');
  responses.shift()({changed:1,rows:[{name:'third',diff:{title:['a','latest']}}]});
  await first;
  assert.ok(descriptions.includes('title · a → latest'));
  assert.ok(descriptions.some(line=>line.includes('Tagbereinigung aktiv')));
  assert.ok(!descriptions.some(line=>line.includes('stale')));
});

