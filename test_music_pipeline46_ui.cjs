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
let confirmed=false;
const ctx={window:{},document:{createElement:t=>new Element(t)},confirm:()=>confirmed};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'admin_static/pipeline46.js'),'utf8'),ctx);
const root=new Element('div');
const calls=[];
const record={state:'check',source:'SAB',kind:'watch',id:'case',retryable:true,proof:'p1',
  label:'Prüfen',title:'<script>test</script>',binding:'binding',fingerprint:{cached:5},
  ai:{model:'local',confidence:0.98,tokens:22},candidates:[
    {artist:'A',title:'B',edition:'C',exact:true,id:'A'},
    {artist:'A',title:'D',edition:'E',exact:false,id:'D'}]};
let state={options:{ai:true,enabled:true,interval:600,second:true,fingerprints:true,catalogue:false,
  permissions:{import:true,add:false,rename:false,repair:true}},
  revision:'rev',offset:0,records:[record],rules:[],summary:{records:1,waiting:1},
  model:{routes:[{model:'A',provider:'B',role:'second'}]},patterns:{sources:[],issues:[],releases:[]}};
async function call(action,data){
  calls.push({action,data});
  if(action==='pipeline46_save')state={...state,options:data.options};
  return state;
}
const button=txt=>root.nodes().find(e=>e.tagName==='button'&&e.textContent===txt);
(async()=>{
  ctx.window.BApipeline46(root,call);
  assert.equal(calls.length,0);
  await button('Prüfregeln und Verlauf laden').onclick();
  assert.equal(calls.length,1);
  assert.ok(root.nodes().some(e=>e.textContent.includes('<script>')));
  assert.ok(!root.nodes().some(e=>e.tagName==='script'));
  assert.ok(!button('Bevorzugen · A · D · E'));
  await button('Prüfregeln speichern').onclick();
  assert.equal(calls.length,1);
  confirmed=true;
  const interval=root.nodes().find(e=>e.type==='number');
  interval.value=99;
  await button('Prüfregeln speichern').onclick();
  assert.equal(calls.length,1);
  interval.value=900;
  await button('Prüfregeln speichern').onclick();
  assert.equal(calls.at(-1).data.options.interval,900);
  assert.equal(calls.at(-1).data.options.permissions.import,true);
  await button('Bevorzugen · A · B · C').onclick();
  assert.equal(calls.at(-1).data.choice,'A');
  assert.equal(calls.at(-1).data.proof,'p1');
  await button('Ausgabe immer manuell prüfen').onclick();
  assert.equal(calls.at(-1).data.choice,'hold');
  await button('Erneute Prüfung vormerken').onclick();
  assert.equal(calls.at(-1).action,'pipeline46_retry');
  console.log('Pipeline 46 · Einwilligung, Regeln, Wiedervorlage und Textausgabe geprüft');
})().catch(err=>{console.error(err);process.exitCode=1;});
