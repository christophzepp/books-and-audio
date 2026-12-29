/* Offline DOM contract test. No server, media, browser profile or external package required. */
'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');

class Element {
  constructor(tag){ this.tag=tag; this.children=[]; this.textContent=''; }
  append(node){ this.children.push(node); }
  setAttribute(name,value){ this[name]=value; }
  removeAttribute(name){ delete this[name]; }
  replaceChildren(...nodes){ this.children=nodes; }
  get valueAsNumber(){ return Number(this.value); }
  list(){ return [this,...this.children.flatMap(n=>n.list())]; }
  find(tag,text=''){
    const result=this.list().find(n=>n.tag===tag&&(!text||n.textContent===text));
    assert.ok(result,tag+' '+text);
    return result;
  }
}
global.window={confirm:()=>true,prompt:()=>null};
global.document={createElement:tag=>new Element(tag)};
require('./admin_static/recovery50.js');
const root=new Element('main');
const wait=()=>new Promise(resolve=>setImmediate(resolve));

test('Lazy status, isolated permissions, receipt-only restore and separate purge approval',async()=>{
  const requests=[];
  const data={
    settings:{enabled:false,auto_purge:false,interval:900,max_files:2,max_mb:50,retention_days:7,stop_after:2},
    summary:{enabled:false,paused:false,pending:0,trashed:1,due:1,held:0,errors:0},revision:'a',
    rows:[{name:'a/<img src=x>',id:'b',signature:'receipt',state:'stored',track:2,size:1888,updated:200,until:300,due:true}],
    metadata:[],upgrades:[],offset:0,total:1,skipped:0,next:0,mounted:true,scope:'incoming',
  };
  await window.BArecovery50(root,async(action,payload)=>{
    requests.push([action,payload]);
    if(action==='recovery50_configure') {
      data.settings=payload.settings;
      data.summary.enabled=payload.settings.enabled;
    }
    return data;
  });
  assert.equal(requests.length,0);
  const panel=root.find('details');
  assert.equal(panel.id,'ba-recovery50');
  panel.open=true;
  panel.ontoggle();
  await wait();
  assert.deepEqual(requests,[['recovery50_status',{}]]);
  const inputs=Object.fromEntries(panel.list().filter(x=>x.tag==='input').map(x=>[x.name,x]));
  assert.equal(inputs.auto_purge.disabled,true);
  inputs.enabled.checked=true;
  inputs.enabled.onchange();
  assert.equal(inputs.auto_purge.disabled,false);
  inputs.auto_purge.checked=true;
  const submit=()=>panel.find('form').onsubmit({preventDefault(){}});
  window.prompt=()=> 'PAPIERKORB';
  submit();
  await wait();
  assert.equal(requests.length,1);
  inputs.auto_purge.checked=false;
  submit();
  await wait();
  assert.equal(requests[1][0],'recovery50_configure');
  assert.equal(requests[1][1].settings.auto_purge,false);
  assert.equal(requests[1][1].confirm,'PAPIERKORB');
  panel.find('button','Endgültig löschen').onclick();
  await wait();
  assert.equal(requests.length,2);
  panel.find('button','Wiederherstellen').onclick();
  await wait();
  assert.deepEqual(requests[2],['recovery50_restore',{id:'b',signature:'receipt',confirm:true}]);
  window.prompt=()=> 'ENDGÜLTIG LÖSCHEN';
  panel.find('button','Endgültig löschen').onclick();
  await wait();
  assert.deepEqual(requests[3],['recovery50_purge',{id:'b',signature:'receipt',confirm:'ENDGÜLTIG LÖSCHEN'}]);
});

test('Initial approval can wait for an idle media window',async()=>{
  const requests=[], dom=new Element('main');
  const data={settings:{enabled:false,auto_purge:false,interval:900,max_files:2,max_mb:50,retention_days:30,stop_after:2},
    summary:{enabled:false,paused:false,pending:0,trashed:0,due:0,held:0,errors:0},revision:'a',
    rows:[],metadata:[],upgrades:[],offset:0,total:0,skipped:0,next:0,mounted:true,scope:'fresh',can_defer:true};
  await window.BArecovery50(dom,async(action,payload)=>{
    requests.push([action,payload]);
    if(action==='recovery50_configure') Object.assign(data.summary,{enabled:true,wait_for_idle:true});
    return data;
  });
  const panel=dom.find('details');
  panel.open=true;
  panel.ontoggle();
  await wait();
  const inputs=Object.fromEntries(panel.list().filter(x=>x.tag==='input').map(x=>[x.name,x]));
  assert.equal(inputs.wait_for_idle.disabled,true);
  inputs.enabled.checked=true;
  inputs.enabled.onchange();
  inputs.wait_for_idle.checked=true;
  window.prompt=()=> 'PAPIERKORB';
  panel.find('form').onsubmit({preventDefault(){}});
  await wait();
  assert.equal(requests[1][1].wait_for_idle,true);
  assert.equal(requests[1][1].confirm,'PAPIERKORB');
  assert.ok(panel.list().some(n=>n.textContent.includes('wartet auf Leerlauf')));
});
